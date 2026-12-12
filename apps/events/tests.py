from datetime import date
from types import SimpleNamespace

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.products.models import GroupedProductItem, Product, ProductLot

from .models import Event, EventProduct


class EventStockTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=SimpleNamespace(pk=1, is_authenticated=True, is_admin_role=True))
        self.event = Event.objects.create(name="Fair", start_date=date(2026, 12, 9), end_date=date(2026, 12, 9))
        self.url = reverse("event-products", args=[self.event.pk])
        self.product = Product.objects.create(name="Figure", stock=5)

    def transfer(self, quantity, previous=0, product=None):
        return self.client.put(self.url, {
            "product_id": (product or self.product).pk,
            "previous_quantity": previous,
            "quantity": quantity,
        }, format="json")

    def test_transfer_is_capped_and_retry_does_not_deduct_twice(self):
        self.assertEqual(self.transfer(6).status_code, 400)
        self.assertEqual(self.transfer(3).status_code, 200)
        self.assertEqual(self.transfer(3).status_code, 200)
        self.assertEqual(self.transfer(4).status_code, 400)
        self.assertEqual(self.transfer(6, previous=3).status_code, 400)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 2)
        self.assertEqual(EventProduct.objects.get().quantity, 3)
        self.assertEqual(self.client.get(self.url).data[0]["available"], 2)
        self.assertEqual(self.transfer(5, previous=3).status_code, 200)
        self.assertEqual(self.client.get(self.url).data[0]["available"], 0)

    def test_bundle_deducts_from_warehouse_lots(self):
        lot = ProductLot.objects.create(product=self.product, initial_quantity=5, remaining_quantity=5)
        bundle = Product.objects.create(name="Figure Bundle", product_type=Product.TYPE_GROUPED)
        GroupedProductItem.objects.create(group=bundle, child=self.product, quantity=2)
        self.assertEqual(self.transfer(3, product=bundle).status_code, 400)
        self.assertEqual(self.transfer(2, product=bundle).status_code, 200)
        lot.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(lot.remaining_quantity, 1)
        self.assertEqual(self.product.stock, 1)
        self.assertEqual(EventProduct.objects.get(product=bundle).quantity, 2)

    def test_stock_requires_admin_access(self):
        self.client.force_authenticate(user=SimpleNamespace(
            pk=2, is_authenticated=True, is_admin_role=False, is_staff=False, is_superuser=False,
        ))
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.transfer(1).status_code, 403)

    def test_event_detail_returns_only_the_requested_event(self):
        url = reverse("event-detail", args=[self.event.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["id"], self.event.pk)
        self.assertEqual(response.data["name"], "Fair")
        self.assertEqual(self.client.get(reverse("event-detail", args=[self.event.pk + 1])).status_code, 404)
        self.client.force_authenticate(user=SimpleNamespace(
            pk=2, is_authenticated=True, is_admin_role=False, is_staff=False, is_superuser=False,
        ))
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_stock_list_includes_product_thumbnail(self):
        self.assertIsNone(self.client.get(self.url).data[0]["image"])
        self.product.image_file = "products/legacy.png"
        self.product.save(update_fields=["image_file"])
        self.assertTrue(self.client.get(self.url).data[0]["image"].endswith("/products/legacy.png"))
        self.product.image = "products/primary.png"
        self.product.save(update_fields=["image"])
        self.assertTrue(self.client.get(self.url).data[0]["image"].endswith("/products/primary.png"))
