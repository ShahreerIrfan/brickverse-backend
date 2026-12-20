from decimal import Decimal

from django.shortcuts import get_object_or_404
from rest_framework import generics, serializers

from apps.users.permissions import IsAdminRole, HasModulePermission

from .models import Event, EventExpense


class EventExpenseSerializer(serializers.ModelSerializer):
    amount = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.01"))

    class Meta:
        model = EventExpense
        fields = ("id", "title", "amount", "date", "notes")


class EventExpenseListCreateView(generics.ListCreateAPIView):
    permission_classes = [HasModulePermission]
    permission_map = {'GET': 'events.view_expenses', 'POST': 'events.manage_expenses'}
    serializer_class = EventExpenseSerializer
    pagination_class = None

    def get_queryset(self):
        event = get_object_or_404(Event, pk=self.kwargs["event_id"])
        return event.expenses.all()

    def perform_create(self, serializer):
        event = get_object_or_404(Event, pk=self.kwargs["event_id"])
        serializer.save(event=event)


class EventExpenseDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [HasModulePermission]
    permission_map = {'GET': 'events.view_expenses', 'PATCH': 'events.manage_expenses', 'PUT': 'events.manage_expenses', 'DELETE': 'events.manage_expenses'}
    serializer_class = EventExpenseSerializer

    def get_queryset(self):
        return EventExpense.objects.filter(event_id=self.kwargs["event_id"])
