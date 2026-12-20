from django.db import transaction
from django.db.models import Sum
from django.shortcuts import get_object_or_404
from django.urls import path
from rest_framework import generics, serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.products.models import InsufficientStock, Product, deduct_stock, restock_product
from apps.users.permissions import IsAdminRole, HasModulePermission

from .costs import event_product_trade_value, event_unit_trade_price, transfer_trade_value
from .models import Event, EventProduct, EventStockTransfer
from .expenses import EventExpenseDetailView, EventExpenseListCreateView
from .orders import CancelEventOrderView, EventOrderDetailView, EventOrdersView, event_sales_profit, event_sales_summary


class EventSerializer(serializers.ModelSerializer):
    class Meta:
        model = Event
        fields = ("id", "name", "start_date", "end_date", "venue", "notes")

    def validate(self, attrs):
        if attrs["end_date"] < attrs["start_date"]:
            raise serializers.ValidationError(
                {"end_date": "End date must be on or after the start date."}
            )
        return attrs


class EventListCreateView(generics.ListCreateAPIView):
    permission_classes = [HasModulePermission]
    permission_map = {'GET': 'events.view', 'POST': 'events.create'}
    serializer_class = EventSerializer
    queryset = Event.objects.all()
    pagination_class = None


class EventDetailView(generics.RetrieveAPIView):
    permission_classes = [HasModulePermission]
    required_permission = 'events.view'
    serializer_class = EventSerializer
    queryset = Event.objects.all()


class EventOverviewView(APIView):
    permission_classes = [HasModulePermission]
    required_permission = 'events.view'

    def get(self, request, event_id):
        event = get_object_or_404(Event, pk=event_id)
        inventory = event.products.aggregate(
            brought=Sum("quantity", default=0),
            sold=Sum("sold_quantity", default=0),
            returned=Sum("returned_quantity", default=0),
        )
        inventory["remaining"] = inventory["brought"] - inventory["sold"] - inventory["returned"]
        expenses = event.expenses.aggregate(total=Sum("amount", default=0))["total"]
        values = [event_product_trade_value(line) for line in event.products.select_related("product").prefetch_related(
            "transfers", "product__group_items__child",
        )]
        total_value = sum(value for value, _ in values) if all(value is not None for value, _ in values) else None
        sales_profit, net_income_estimated, missing_costs = event_sales_profit(event.orders)
        return Response({
            "sales": event_sales_summary(event.orders),
            "expenses": f"{expenses:.2f}",
            "inventory": inventory,
            "product_trade_value": f"{total_value:.2f}" if total_value is not None else None,
            "product_trade_value_estimated": any(estimated for _, estimated in values),
            "net_income": None if missing_costs else f"{sales_profit - expenses:.2f}",
            "net_income_estimated": net_income_estimated and not missing_costs,
        })


class EventProductTransferSerializer(serializers.Serializer):
    product_id = serializers.CharField(max_length=150)
    previous_quantity = serializers.IntegerField(min_value=0, max_value=2147483647)
    quantity = serializers.IntegerField(min_value=1, max_value=2147483647)

    def validate(self, attrs):
        if attrs["quantity"] <= attrs["previous_quantity"]:
            raise serializers.ValidationError({"quantity": "Enter a positive quantity to add."})
        return attrs


def stock_components(product):
    if not product.is_grouped:
        return {product.pk: 1}
    return dict(product.group_items.values_list("child_id", "quantity"))


def restore_warehouse_stock(components, amount):
    products = Product.objects.select_for_update().filter(pk__in=components).order_by("pk")
    products = list(products)
    if not products or len(products) != len(components) or any(product.is_grouped for product in products):
        raise serializers.ValidationError({"quantity": "A warehouse product in this transfer was removed or changed type."})
    for product in products:
        quantity = components[product.pk] * amount
        if product.lots.filter(is_active=True).exists():
            restock_product(product, quantity)
        else:
            product.stock += quantity
            product.save(update_fields=["stock"])


class EventProductsView(APIView):
    permission_classes = [HasModulePermission]
    permission_map = {'GET': 'events.view', 'POST': 'events.manage_products'}

    def get(self, request, event_id):
        event = get_object_or_404(Event, pk=event_id)
        assigned_only = request.query_params.get("assigned") == "1"
        lines = event.products.all()
        if assigned_only:
            lines = lines.prefetch_related("transfers")
        assigned = {line.product_id: line for line in lines}
        products = Product.objects.prefetch_related("group_items__child").order_by("name", "id")
        if assigned_only:
            products = products.filter(pk__in=assigned)
        data = []
        for product in products:
            available = max(0, product.available_stock)
            line = assigned.get(product.pk)
            quantity = line.quantity if line else 0
            if available or quantity:
                image = product.image or product.image_file
                trade_price = None
                estimated = False
                if line and assigned_only:
                    line.product = product
                    trade_price, estimated = event_unit_trade_price(line)
                data.append({
                    "id": product.pk,
                    "name": product.name,
                    "sku": product.sku,
                    "image": image.url if image else None,
                    "available": available,
                    "quantity": quantity,
                    "sold_quantity": line.sold_quantity if line else 0,
                    "returned_quantity": line.returned_quantity if line else 0,
                    "remaining_quantity": line.remaining_quantity if line else 0,
                    "trade_price": f"{trade_price:.2f}" if trade_price is not None else None,
                    "trade_price_estimated": estimated,
                })
        return Response(data)

    @transaction.atomic
    def put(self, request, event_id):
        event = get_object_or_404(Event.objects.select_for_update(), pk=event_id)
        serializer = EventProductTransferSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        product = get_object_or_404(Product.objects.select_for_update(), pk=data["product_id"])
        line = event.products.filter(product=product).first()
        current = line.quantity if line else 0
        quantity = data["quantity"]
        if quantity == current:
            return Response({"quantity": current})
        if data["previous_quantity"] != current:
            raise serializers.ValidationError({"quantity": "Event quantity has changed. Refresh and try again."})
        components = stock_components(product)
        sources = {product.pk: product}
        if product.is_grouped:
            sources = Product.objects.select_for_update().filter(pk__in=components).in_bulk()
        try:
            deductions = deduct_stock(product, quantity - current, strict=True)
        except InsufficientStock as error:
            raise serializers.ValidationError({"quantity": str(error)}) from error
        line, _ = EventProduct.objects.update_or_create(event=event, product=product, defaults={"quantity": quantity})
        EventStockTransfer.objects.create(
            event_product=line, quantity=quantity - current, components=components,
            trade_value=transfer_trade_value(sources, components, quantity - current, deductions),
        )
        return Response({"quantity": quantity})


class ReturnEventStockView(APIView):
    permission_classes = [HasModulePermission]
    required_permission = 'events.return_stock'

    @transaction.atomic
    def put(self, request, event_id):
        event = get_object_or_404(Event.objects.select_for_update(), pk=event_id)
        serializer = EventProductTransferSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        line = get_object_or_404(event.products, product_id=data["product_id"])
        target = data["quantity"]
        if target == line.returned_quantity:
            return Response({"returned_quantity": target})
        if data["previous_quantity"] != line.returned_quantity:
            raise serializers.ValidationError({"quantity": "Returned stock has changed. Refresh and try again."})
        amount = target - line.returned_quantity
        if amount > line.remaining_quantity:
            raise serializers.ValidationError({"quantity": f"Only {line.remaining_quantity} unit(s) can be returned."})
        product = get_object_or_404(Product.objects.select_for_update(), pk=line.product_id)
        for transfer in line.transfers.order_by("-id"):
            units = min(amount, transfer.quantity - transfer.returned_quantity)
            if units:
                restore_warehouse_stock(transfer.components, units)
                transfer.returned_quantity += units
                transfer.save(update_fields=["returned_quantity"])
                amount -= units
            if not amount:
                break
        if amount:
            # Assignments made before transfer history was recorded use the current bundle composition.
            restore_warehouse_stock(stock_components(product), amount)
        line.returned_quantity = target
        line.save(update_fields=["returned_quantity"])
        return Response({"returned_quantity": target})


urlpatterns = [
    path("", EventListCreateView.as_view(), name="event-list-create"),
    path("<int:pk>/", EventDetailView.as_view(), name="event-detail"),
    path("<int:event_id>/overview/", EventOverviewView.as_view(), name="event-overview"),
    path("<int:event_id>/expenses/", EventExpenseListCreateView.as_view(), name="event-expenses"),
    path("<int:event_id>/expenses/<int:pk>/", EventExpenseDetailView.as_view(), name="event-expense-detail"),
    path("<int:event_id>/products/", EventProductsView.as_view(), name="event-products"),
    path("<int:event_id>/products/return/", ReturnEventStockView.as_view(), name="event-stock-return"),
    path("<int:event_id>/orders/", EventOrdersView.as_view(), name="event-orders"),
    path("<int:event_id>/orders/<int:order_id>/", EventOrderDetailView.as_view(), name="event-order-detail"),
    path("<int:event_id>/orders/<int:order_id>/cancel/", CancelEventOrderView.as_view(), name="event-order-cancel"),
]
