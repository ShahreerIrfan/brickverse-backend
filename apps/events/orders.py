from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.users.permissions import IsAdminRole, HasModulePermission

from .costs import event_unit_trade_price
from .models import Event, EventExpense, EventOrder, EventOrderItem, EventProduct


class OrderItemSerializer(serializers.ModelSerializer):
    net_profit = serializers.SerializerMethodField()
    product_id = serializers.CharField(source="event_product.product_id", read_only=True)

    def get_net_profit(self, item):
        if item.unit_trade_price is None:
            return None
        return f"{(item.unit_price - item.unit_trade_price) * item.quantity:.2f}"

    class Meta:
        model = EventOrderItem
        fields = ("product_id", "product_name", "quantity", "unit_price", "unit_trade_price", "trade_price_estimated", "net_profit")


class OrderSerializer(serializers.ModelSerializer):
    items = OrderItemSerializer(many=True)

    class Meta:
        model = EventOrder
        fields = ("id", "request_id", "payment_method", "total", "created_at", "cancelled_at", "items")


class SaleLineSerializer(serializers.Serializer):
    product_id = serializers.CharField(max_length=150)
    quantity = serializers.IntegerField(min_value=1, max_value=1000000)
    unit_price = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=0)


class SaleFieldsSerializer(serializers.Serializer):
    payment_method = serializers.ChoiceField(choices=EventOrder.Payment.choices)
    items = SaleLineSerializer(many=True, allow_empty=False, max_length=100)

    def validate_items(self, items):
        if len({item["product_id"] for item in items}) != len(items):
            raise serializers.ValidationError("Each product can appear only once per order.")
        return items


class SaleSerializer(SaleFieldsSerializer):
    request_id = serializers.UUIDField()


def event_sales_summary(orders):
    summary = orders.filter(cancelled_at__isnull=True, deleted_at__isnull=True).aggregate(
        orders=Count("id"), revenue=Sum("total", default=0),
    )
    summary["revenue"] = f'{summary["revenue"]:.2f}'
    return summary


def event_sales_profit(orders):
    items = list(EventOrderItem.objects.filter(order__in=orders.filter(cancelled_at__isnull=True, deleted_at__isnull=True))
                 .values_list("event_product_id", "quantity", "unit_price", "unit_trade_price", "trade_price_estimated"))
    missing_ids = {product_id for product_id, _, _, trade_price, _ in items if trade_price is None}
    fallback_costs = {
        line.pk: event_unit_trade_price(line)[0]
        for line in EventProduct.objects.filter(pk__in=missing_ids).select_related("product")
        .prefetch_related("transfers", "product__group_items__child")
    }
    total = Decimal("0.00")
    estimated = False
    missing_costs = False
    for product_id, quantity, selling_price, trade_price, cost_estimated in items:
        if trade_price is None:
            trade_price = fallback_costs.get(product_id)
            cost_estimated = True
        if trade_price is None:
            missing_costs = True
            continue
        total += (selling_price - trade_price) * quantity
        estimated |= cost_estimated
    return total, estimated, missing_costs


def event_dashboard_financials(start_date, end_date):
    orders = EventOrder.objects.all()
    expenses = EventExpense.objects.all()
    if start_date:
        orders = orders.filter(created_at__date__gte=start_date)
        expenses = expenses.filter(date__gte=start_date)
    if end_date:
        orders = orders.filter(created_at__date__lte=end_date)
        expenses = expenses.filter(date__lte=end_date)
    revenue = Decimal(event_sales_summary(orders)["revenue"])
    profit, estimated, missing_costs = event_sales_profit(orders)
    expenses_total = expenses.aggregate(total=Sum("amount", default=0))["total"]
    return revenue, profit - expenses_total, estimated, missing_costs


def replace_order_items(event, order, items):
    previous = {item.event_product.product_id: item for item in order.items.select_related("event_product")}
    requested = {item["product_id"]: item for item in items}
    products = {
        line.product_id: line
        for line in event.products.select_related("product").prefetch_related("transfers", "product__group_items__child")
        .filter(product_id__in=previous.keys() | requested.keys())
    }
    for product_id, item in requested.items():
        line = products.get(product_id)
        if line is None:
            raise serializers.ValidationError({"items": "Choose products assigned to this event."})
        original = previous.get(product_id)
        available = line.remaining_quantity + (original.quantity if original else 0)
        if item["quantity"] > available:
            raise serializers.ValidationError({"items": f"{line.product.name} has only {available} unit(s) available for this order."})

    for product_id, line in products.items():
        original = previous.get(product_id)
        item = requested.get(product_id)
        line.sold_quantity += (item["quantity"] if item else 0) - (original.quantity if original else 0)
        line.save(update_fields=["sold_quantity"])
        if not item:
            original.delete()
            continue
        if original:
            original.quantity = item["quantity"]
            original.unit_price = item["unit_price"]
            original.save(update_fields=["quantity", "unit_price"])
        else:
            trade_price, estimated = event_unit_trade_price(line)
            order.items.create(event_product=line, product_name=line.product.name, quantity=item["quantity"],
                               unit_price=item["unit_price"], unit_trade_price=trade_price, trade_price_estimated=estimated)


def restore_order_event_stock(order):
    for item in order.items.select_related("event_product"):
        line = item.event_product
        line.sold_quantity -= item.quantity
        line.save(update_fields=["sold_quantity"])


class EventOrdersView(APIView):
    permission_classes = [HasModulePermission]
    permission_map = {'GET': 'events.view_orders', 'POST': 'events.create_order'}

    def get(self, request, event_id):
        event = get_object_or_404(Event, pk=event_id)
        orders = event.orders.filter(deleted_at__isnull=True).prefetch_related("items__event_product")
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
            if existing.deleted_at or original != submitted or existing.payment_method != data["payment_method"]:
                return Response(
                    {"detail": "A previous attempt already saved this order. Check order history before trying again."},
                    status=status.HTTP_409_CONFLICT,
                )
            return Response(OrderSerializer(existing).data)

        order = event.orders.create(
            request_id=data["request_id"],
            payment_method=data["payment_method"],
            total=sum(item["quantity"] * item["unit_price"] for item in data["items"]),
        )
        replace_order_items(event, order, data["items"])
        return Response(OrderSerializer(order).data, status=status.HTTP_201_CREATED)


class EventOrderDetailView(APIView):
    permission_classes = [HasModulePermission]
    required_permission = 'events.view_orders'

    def get(self, request, event_id, order_id):
        order = get_object_or_404(EventOrder.objects.prefetch_related("items__event_product"),
                                  event_id=event_id, pk=order_id, deleted_at__isnull=True)
        return Response(OrderSerializer(order).data)

    @transaction.atomic
    def put(self, request, event_id, order_id):
        event = get_object_or_404(Event.objects.select_for_update(), pk=event_id)
        order = get_object_or_404(event.orders, pk=order_id, deleted_at__isnull=True)
        if order.cancelled_at:
            raise serializers.ValidationError({"detail": "Cancelled orders cannot be edited."})
        serializer = SaleFieldsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        replace_order_items(event, order, data["items"])
        order.payment_method = data["payment_method"]
        order.total = sum(item["quantity"] * item["unit_price"] for item in data["items"])
        order.save(update_fields=["payment_method", "total"])
        return Response(OrderSerializer(order).data)

    @transaction.atomic
    def delete(self, request, event_id, order_id):
        event = get_object_or_404(Event.objects.select_for_update(), pk=event_id)
        order = get_object_or_404(event.orders, pk=order_id)
        if order.deleted_at is None:
            if order.cancelled_at is None:
                restore_order_event_stock(order)
            order.deleted_at = timezone.now()
            order.save(update_fields=["deleted_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class CancelEventOrderView(APIView):
    permission_classes = [HasModulePermission]
    required_permission = 'events.cancel_order'

    @transaction.atomic
    def post(self, request, event_id, order_id):
        event = get_object_or_404(Event.objects.select_for_update(), pk=event_id)
        order = get_object_or_404(event.orders, pk=order_id, deleted_at__isnull=True)
        if order.cancelled_at is None:
            restore_order_event_stock(order)
            order.cancelled_at = timezone.now()
            order.save(update_fields=["cancelled_at"])
        return Response(OrderSerializer(order).data)
