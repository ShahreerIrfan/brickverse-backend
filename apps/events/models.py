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


class EventExpense(models.Model):
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="expenses")
    title = models.CharField(max_length=150)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    date = models.DateField()
    notes = models.TextField(max_length=2000, blank=True)

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="event_expense_positive_amount"),
        ]


class EventProduct(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="products")
    product = models.ForeignKey("products.Product", on_delete=models.PROTECT)
    quantity = models.PositiveIntegerField()
    sold_quantity = models.PositiveIntegerField(default=0)
    returned_quantity = models.PositiveIntegerField(default=0)

    @property
    def remaining_quantity(self):
        return self.quantity - self.sold_quantity - self.returned_quantity

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["event", "product"], name="unique_event_product"),
            models.CheckConstraint(condition=models.Q(quantity__gte=1), name="event_product_positive_quantity"),
            models.CheckConstraint(
                condition=models.Q(quantity__gte=models.F("sold_quantity") + models.F("returned_quantity")),
                name="event_product_valid_balance",
            ),
        ]


class EventOrder(models.Model):
    class Payment(models.TextChoices):
        CASH = "cash", "Cash"
        BKASH = "bkash", "bKash"
        NAGAD = "nagad", "Nagad"
        CARD = "card", "Card"
        OTHER = "other", "Other"

    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="orders")
    request_id = models.UUIDField()
    payment_method = models.CharField(max_length=10, choices=Payment.choices)
    total = models.DecimalField(max_digits=18, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(fields=["event", "request_id"], name="unique_event_order_request"),
        ]


class EventStockTransfer(models.Model):
    event_product = models.ForeignKey(EventProduct, on_delete=models.CASCADE, related_name="transfers")
    quantity = models.PositiveIntegerField()
    returned_quantity = models.PositiveIntegerField(default=0)
    components = models.JSONField(default=dict)
    trade_value = models.DecimalField(max_digits=28, decimal_places=2, null=True)


class EventOrderItem(models.Model):
    order = models.ForeignKey(EventOrder, on_delete=models.CASCADE, related_name="items")
    event_product = models.ForeignKey(EventProduct, on_delete=models.PROTECT)
    product_name = models.CharField(max_length=150)
    quantity = models.PositiveIntegerField()
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    unit_trade_price = models.DecimalField(max_digits=20, decimal_places=2, null=True)
    trade_price_estimated = models.BooleanField(default=False)
