from django.urls import path
from rest_framework import generics, serializers

from apps.users.permissions import IsAdminRole

from .models import Event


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


urlpatterns = [path("", EventListCreateView.as_view(), name="event-list-create")]
