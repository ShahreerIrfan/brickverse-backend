from django.db import transaction
from django.db.models import Count, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.users.permissions import IsAdminRole

from .costs import event_unit_trade_price
from .models import Event, EventOrder, EventOrderItem


class OrderItemSerializer(serializers.ModelSerializer):
    net_profit = serializers.SerializerMethodField()

    def get_net_profit(self, item):
        if item.unit_trade_price is None:
            return None
        return f"{(item.unit_price - item.unit_trade_price) * item.quantity:.2f}"

    class Meta:
        model = EventOrderItem
        fields = ("product_name", "quantity", "unit_price", "unit_trade_price", "trade_price_estimated", "net_profit")


class OrderSerializer(serializers.ModelSerializer):
    items = OrderItemSerializer(many=True)

    class Meta:
        model = EventOrder
        fields = ("id", "request_id", "payment_method", "total", "created_at", "cancelled_at", "items")


class SaleLineSerializer(serializers.Serializer):
    product_id = serializers.CharField(max_length=150)
    quantity = serializers.IntegerField(min_value=1, max_value=1000000)
    unit_price = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=0)


class SaleSerializer(serializers.Serializer):
    request_id = serializers.UUIDField()
    payment_method = serializers.ChoiceField(choices=EventOrder.Payment.choices)
    items = SaleLineSerializer(many=True, allow_empty=False, max_length=100)

    def validate_items(self, items):
        if len({item["product_id"] for item in items}) != len(items):
            raise serializers.ValidationError("Each product can appear only once per order.")
        return items


def event_sales_summary(orders):
    summary = orders.filter(cancelled_at__isnull=True).aggregate(
        orders=Count("id"), revenue=Sum("total", default=0),
    )
    summary["revenue"] = f'{summary["revenue"]:.2f}'
    return summary


def event_net_income(event):
    items = list(EventOrderItem.objects.filter(order__event=event, order__cancelled_at__isnull=True)
                 .values_list("event_product_id", "quantity", "unit_price", "unit_trade_price", "trade_price_estimated"))
    missing_ids = {product_id for product_id, _, _, trade_price, _ in items if trade_price is None}
    fallback_costs = {
        line.pk: event_unit_trade_price(line)[0]
        for line in event.products.filter(pk__in=missing_ids).select_related("product")
        .prefetch_related("transfers", "product__group_items__child")
    }
    total = 0
    estimated = False
    for product_id, quantity, selling_price, trade_price, cost_estimated in items:
        if trade_price is None:
            trade_price = fallback_costs.get(product_id)
            cost_estimated = True
        if trade_price is None:
            return None, False
        total += (selling_price - trade_price) * quantity
        estimated |= cost_estimated
    return f"{total:.2f}", estimated


class EventOrdersView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request, event_id):
        event = get_object_or_404(Event, pk=event_id)
        orders = event.orders.prefetch_related("items")
        return Response({"orders": OrderSerializer(orders, many=True).data, "summary": event_sales_summary(orders)})

    @transaction.atomic
    def post(self, request, event_id):
        event = get_object_or_404(Event.objects.select_for_update(), pk=event_id)
        serializer = SaleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        existing = event.orders.filter(request_id=data["request_id"]).first()
        if existing:
            original = set(existing.items.values_list("event_product__product_id", "quantity", "unit_price"))
            submitted = {(item["product_id"], item["quantity"], item["unit_price"]) for item in data["items"]}
            if original != submitted or existing.payment_method != data["payment_method"]:
                return Response(
                    {"detail": "A previous attempt already saved this order. Check order history before trying again."},
                    status=status.HTTP_409_CONFLICT,
                )
            return Response(OrderSerializer(existing).data)

        products = {
            line.product_id: line
            for line in event.products.select_related("product").prefetch_related("transfers", "product__group_items__child").filter(
                product_id__in=[item["product_id"] for item in data["items"]],
            )
        }
        for item in data["items"]:
            line = products.get(item["product_id"])
            if not line:
                raise serializers.ValidationError({"items": "Choose products assigned to this event."})
            if item["quantity"] > line.remaining_quantity:
                raise serializers.ValidationError({
                    "items": f"{line.product.name} has only {line.remaining_quantity} unit(s) available at this event.",
                })

        order = event.orders.create(
            request_id=data["request_id"],
            payment_method=data["payment_method"],
            total=sum(item["quantity"] * item["unit_price"] for item in data["items"]),
        )
        for item in data["items"]:
            line = products[item["product_id"]]
            trade_price, estimated = event_unit_trade_price(line)
            line.sold_quantity += item["quantity"]
            line.save(update_fields=["sold_quantity"])
            order.items.create(
                event_product=line, product_name=line.product.name,
                quantity=item["quantity"], unit_price=item["unit_price"],
                unit_trade_price=trade_price,
                trade_price_estimated=estimated,
            )
        return Response(OrderSerializer(order).data, status=status.HTTP_201_CREATED)


class CancelEventOrderView(APIView):
    permission_classes = [IsAdminRole]

    @transaction.atomic
    def post(self, request, event_id, order_id):
        event = get_object_or_404(Event.objects.select_for_update(), pk=event_id)
        order = get_object_or_404(event.orders, pk=order_id)
        if order.cancelled_at is None:
            for item in order.items.select_related("event_product"):
                line = item.event_product
                line.sold_quantity -= item.quantity
                line.save(update_fields=["sold_quantity"])
            order.cancelled_at = timezone.now()
            order.save(update_fields=["cancelled_at"])
        return Response(OrderSerializer(order).data)
