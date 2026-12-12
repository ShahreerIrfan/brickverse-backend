from django.db import transaction
from django.shortcuts import get_object_or_404
from django.urls import path
from rest_framework import generics, serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.products.models import InsufficientStock, Product, deduct_stock
from apps.users.permissions import IsAdminRole

from .models import Event, EventProduct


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
    permission_classes = [IsAdminRole]
    serializer_class = EventSerializer
    queryset = Event.objects.all()
    pagination_class = None


class EventDetailView(generics.RetrieveAPIView):
    permission_classes = [IsAdminRole]
    serializer_class = EventSerializer
    queryset = Event.objects.all()


class EventProductTransferSerializer(serializers.Serializer):
    product_id = serializers.CharField(max_length=150)
    previous_quantity = serializers.IntegerField(min_value=0, max_value=2147483647)
    quantity = serializers.IntegerField(min_value=1, max_value=2147483647)

    def validate(self, attrs):
        if attrs["quantity"] <= attrs["previous_quantity"]:
            raise serializers.ValidationError({"quantity": "Enter a positive quantity to add."})
        return attrs


class EventProductsView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request, event_id):
        event = get_object_or_404(Event, pk=event_id)
        assigned = dict(event.products.values_list("product_id", "quantity"))
        products = Product.objects.prefetch_related("group_items__child").order_by("name", "id")
        data = []
        for product in products:
            available = max(0, product.available_stock)
            quantity = assigned.get(product.pk, 0)
            if available or quantity:
                image = product.image or product.image_file
                data.append({
                    "id": product.pk,
                    "name": product.name,
                    "sku": product.sku,
                    "image": image.url if image else None,
                    "available": available,
                    "quantity": quantity,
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
        try:
            deduct_stock(product, quantity - current, strict=True)
        except InsufficientStock as error:
            raise serializers.ValidationError({"quantity": str(error)}) from error
        EventProduct.objects.update_or_create(event=event, product=product, defaults={"quantity": quantity})
        return Response({"quantity": quantity})


urlpatterns = [
    path("", EventListCreateView.as_view(), name="event-list-create"),
    path("<int:pk>/", EventDetailView.as_view(), name="event-detail"),
    path("<int:event_id>/products/", EventProductsView.as_view(), name="event-products"),
]
