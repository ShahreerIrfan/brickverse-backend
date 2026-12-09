from django.db import models


class Event(models.Model):
    name = models.CharField(max_length=200)
    start_date = models.DateField()
    end_date = models.DateField()
    venue = models.CharField(max_length=255, blank=True)
    notes = models.TextField(max_length=2000, blank=True)

    class Meta:
        ordering = ["-start_date", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(end_date__gte=models.F("start_date")),
                name="event_end_on_or_after_start",
            ),
        ]


class EventProduct(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="products")
    product = models.ForeignKey("products.Product", on_delete=models.PROTECT)
    quantity = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["event", "product"], name="unique_event_product"),
            models.CheckConstraint(condition=models.Q(quantity__gte=1), name="event_product_positive_quantity"),
        ]
