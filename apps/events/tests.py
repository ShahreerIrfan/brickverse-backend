from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.products.models import GroupedProductItem, Product, ProductLot
from apps.orders.models import Order

from .models import Event, EventProduct


class EventStockTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=SimpleNamespace(pk=1, is_authenticated=True, is_admin_role=True))
        self.event = Event.objects.create(name="Fair", start_date=date(2026, 12, 9), end_date=date(2026, 12, 9))
        self.url = reverse("event-products", args=[self.event.pk])
        self.product = Product.objects.create(name="Figure", stock=5)

    def test_dashboard_combines_store_and_event_financials_for_selected_dates(self):
        local_december_13 = datetime(2026, 12, 12, 20, tzinfo=timezone.utc)
        store_order = Order.objects.create(
            order_number="STORE-1", customer_name="Customer", customer_email="store@example.com",
            shipping_address="Dhaka", total_amount="100.00", shipping_cost="0.00",
        )
        Order.objects.filter(pk=store_order.pk).update(created_at=local_december_13)
        url = reverse("admin-stats")
        selected = {"start_date": "2026-12-13", "end_date": "2026-12-13"}
        baseline = self.client.get(url, selected).data["stats"]
        self.assertEqual(baseline["total_revenue"], 100)

        assigned = EventProduct.objects.create(event=self.event, product=self.product, quantity=5)
        for timestamp, flags in [
            (local_december_13, {}),
            (local_december_13, {"cancelled_at": local_december_13}),
            (local_december_13, {"deleted_at": local_december_13}),
            (datetime(2026, 12, 12, 12, tzinfo=timezone.utc), {}),
        ]:
            sale = self.event.orders.create(request_id=uuid4(), payment_method="cash", total="60.00", **flags)
            self.event.orders.filter(pk=sale.pk).update(created_at=timestamp)
            sale.items.create(event_product=assigned, product_name=self.product.name, quantity=2,
                              unit_price="30.00", unit_trade_price="10.00")
        self.event.expenses.create(title="Transport", date=date(2026, 12, 13), amount="7.25")
        self.event.expenses.create(title="Setup", date=date(2026, 12, 12), amount="4.50")

        stats = self.client.get(url, selected).data["stats"]
        self.assertEqual(stats["total_revenue"], 160)
        self.assertEqual(stats["total_net_income"], baseline["total_net_income"] + 32.75)
        self.assertEqual(stats["event_net_income"], 32.75)
        self.assertEqual(stats["all_time"]["total_revenue"], 220)
        self.assertEqual(self.client.get(url, {"range": "all_time"}).data["stats"]["event_net_income"], 68.25)

    def transfer(self, quantity, previous=0, product=None):
        return self.client.put(self.url, {
            "product_id": (product or self.product).pk,
            "previous_quantity": previous,
            "quantity": quantity,
        }, format="json")

    def test_edit_and_delete_order_keep_inventory_and_income_consistent(self):
        self.product.trade_price = "10.00"
        self.product.save(update_fields=["trade_price"])
        extra = Product.objects.create(name="Sticker", stock=3, trade_price="5.00")
        self.assertEqual(self.transfer(5).status_code, 200)
        self.assertEqual(self.transfer(3, product=extra).status_code, 200)
        orders = reverse("event-orders", args=[self.event.pk])
        payload = {
            "request_id": str(uuid4()), "payment_method": "cash",
            "items": [{"product_id": self.product.pk, "quantity": 5, "unit_price": "15.00"}],
        }
        created = self.client.post(orders, payload, format="json")
        self.assertEqual(created.status_code, 201)
        order_id = created.data["id"]
        detail = reverse("event-order-detail", args=[self.event.pk, order_id])
        self.assertEqual(self.client.get(detail).data["items"][0]["product_id"], self.product.pk)
        self.product.trade_price = "99.00"
        self.product.save(update_fields=["trade_price"])
        revised = {
            "payment_method": "card",
            "items": [
                {"product_id": self.product.pk, "quantity": 4, "unit_price": "25.00"},
                {"product_id": extra.pk, "quantity": 2, "unit_price": "15.00"},
            ],
        }
        edited = self.client.put(detail, revised, format="json")
        self.assertEqual(edited.status_code, 200, edited.data)
        self.assertEqual(edited.data["total"], "130.00")
        self.assertEqual(edited.data["items"][0]["unit_trade_price"], "10.00")
        invalid = {**revised, "items": [{**revised["items"][1], "quantity": 4}]}
        self.assertEqual(self.client.put(detail, invalid, format="json").status_code, 400)
        overview = reverse("event-overview", args=[self.event.pk])
        self.assertEqual(self.client.get(overview).data["net_income"], "80.00")
        revised["items"] = [revised["items"][1]]
        self.assertEqual(self.client.put(detail, revised, format="json").status_code, 200)
        self.assertEqual(self.event.products.get(product=self.product).sold_quantity, 0)
        self.assertEqual(self.event.products.get(product=extra).sold_quantity, 2)

        other = Event.objects.create(name="Other", start_date=self.event.start_date, end_date=self.event.end_date)
        foreign_detail = reverse("event-order-detail", args=[other.pk, order_id])
        self.assertEqual(self.client.get(foreign_detail).status_code, 404)
        self.assertEqual(self.client.delete(foreign_detail).status_code, 404)
        self.assertEqual(self.client.delete(detail).status_code, 204)
        self.assertEqual(self.client.delete(detail).status_code, 204)
        self.assertEqual(self.client.get(detail).status_code, 404)
        self.assertEqual(self.client.get(orders).data["orders"], [])
        self.assertEqual(self.client.get(overview).data["net_income"], "0.00")
        self.assertEqual(self.event.products.get(product=extra).sold_quantity, 0)
        self.assertEqual(self.client.post(orders, payload, format="json").status_code, 409)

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

    def test_sale_cancel_and_warehouse_return_preserve_inventory(self):
        self.assertEqual(self.transfer(5).status_code, 200)
        args = [self.event.pk]
        sales_url = reverse("event-orders", args=args)
        overview_url = reverse("event-overview", args=args)
        return_url = reverse("event-stock-return", args=args)
        payload = {
            "request_id": str(uuid4()),
            "payment_method": "cash",
            "items": [{"product_id": self.product.pk, "quantity": 3, "unit_price": "12.50"}],
        }
        sale = self.client.post(sales_url, payload, format="json")
        self.assertEqual(sale.status_code, 201, sale.data)
        self.assertEqual(sale.data["total"], "37.50")
        self.assertEqual(self.client.post(sales_url, payload, format="json").data["id"], sale.data["id"])
        self.assertEqual(self.client.post(sales_url, {**payload, "payment_method": "card"}, format="json").status_code, 409)
        self.assertEqual(self.client.post(sales_url, {**payload, "request_id": str(uuid4())}, format="json").status_code, 400)
        self.assertEqual(self.client.get(sales_url).data["summary"], {"orders": 1, "revenue": "37.50"})
        self.assertEqual(self.client.get(overview_url).data, {
            "sales": {"orders": 1, "revenue": "37.50"},
            "expenses": "0.00",
            "inventory": {"brought": 5, "sold": 3, "returned": 0, "remaining": 2},
            "product_trade_value": "0.00",
            "product_trade_value_estimated": False,
            "net_income": "37.50",
            "net_income_estimated": False,
        })
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 0)

        stock = {"product_id": self.product.pk, "previous_quantity": 0, "quantity": 2}
        self.assertEqual(self.client.put(return_url, {**stock, "quantity": 3}, format="json").status_code, 400)
        self.assertEqual(self.client.put(return_url, stock, format="json").status_code, 200)
        self.assertEqual(self.client.put(return_url, stock, format="json").status_code, 200)
        cancel_url = reverse("event-order-cancel", args=[*args, sale.data["id"]])
        self.assertEqual(self.client.post(cancel_url).status_code, 200)
        self.assertEqual(self.client.post(cancel_url).status_code, 200)
        self.assertEqual(self.client.get(sales_url).data["summary"], {"orders": 0, "revenue": "0.00"})
        self.assertEqual(self.client.get(overview_url).data["inventory"], {
            "brought": 5, "sold": 0, "returned": 2, "remaining": 3,
        })
        self.assertEqual(self.client.get(overview_url).data["sales"], {"orders": 0, "revenue": "0.00"})
        self.assertEqual(self.client.get(overview_url).data["net_income"], "0.00")
        line = self.client.get(self.url + "?assigned=1").data[0]
        self.assertEqual((line["quantity"], line["sold_quantity"], line["returned_quantity"], line["remaining_quantity"]), (5, 0, 2, 3))
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 2)

    def test_order_requires_assigned_products_and_admin(self):
        url = reverse("event-orders", args=[self.event.pk])
        payload = {
            "request_id": str(uuid4()), "payment_method": "cash",
            "items": [{"product_id": self.product.pk, "quantity": 1, "unit_price": "1.00"}],
        }
        self.assertEqual(self.client.post(url, payload, format="json").status_code, 400)
        self.client.force_authenticate(user=SimpleNamespace(
            pk=2, is_authenticated=True, is_admin_role=False, is_staff=False, is_superuser=False,
        ))
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, payload, format="json").status_code, 403)
        self.assertEqual(self.client.put(
            reverse("event-stock-return", args=[self.event.pk]), {}, format="json",
        ).status_code, 403)

    def test_trade_value_uses_transfer_lots_and_order_profit_is_snapshotted(self):
        ProductLot.objects.create(product=self.product, initial_quantity=2, remaining_quantity=2, trade_price="12.00")
        ProductLot.objects.create(product=self.product, initial_quantity=3, remaining_quantity=3, trade_price="20.00")
        self.assertEqual(self.transfer(4).status_code, 200)
        self.product.trade_price = "99.00"
        self.product.save(update_fields=["trade_price"])
        overview = reverse("event-overview", args=[self.event.pk])
        self.assertEqual(self.client.get(overview).data["product_trade_value"], "64.00")
        self.assertEqual(self.client.get(self.url + "?assigned=1").data[0]["trade_price"], "16.00")
        orders_url = reverse("event-orders", args=[self.event.pk])
        sale = self.client.post(orders_url, {
            "request_id": str(uuid4()), "payment_method": "cash",
            "items": [{"product_id": self.product.pk, "quantity": 2, "unit_price": "30.00"}],
        }, format="json")
        self.assertEqual(sale.status_code, 201, sale.data)
        self.assertEqual(sale.data["items"][0]["unit_trade_price"], "16.00")
        self.assertEqual(sale.data["items"][0]["net_profit"], "28.00")
        self.assertEqual(self.transfer(5, previous=4).status_code, 200)
        self.assertEqual(self.client.get(overview).data["product_trade_value"], "84.00")
        self.assertEqual(self.client.get(overview).data["net_income"], "28.00")
        expense = self.client.post(reverse("event-expenses", args=[self.event.pk]), {
            "title": "Transport", "date": "2026-12-09", "amount": "10.55",
        }, format="json")
        self.assertEqual(expense.status_code, 201)
        self.assertEqual(self.client.get(overview).data["net_income"], "17.45")
        self.assertEqual(self.client.get(orders_url).data["orders"][0]["items"][0]["net_profit"], "28.00")

    def test_existing_assignments_use_an_estimated_trade_value(self):
        self.product.trade_price = "৳1,250.50"
        self.product.save(update_fields=["trade_price"])
        EventProduct.objects.create(event=self.event, product=self.product, quantity=2)
        overview = self.client.get(reverse("event-overview", args=[self.event.pk])).data
        self.assertEqual(overview["product_trade_value"], "2501.00")
        self.assertTrue(overview["product_trade_value_estimated"])
        order = self.event.orders.create(request_id=uuid4(), payment_method="cash", total="1400.00")
        order.items.create(event_product=self.event.products.get(), product_name=self.product.name, quantity=1, unit_price="1400.00")
        overview_url = reverse("event-overview", args=[self.event.pk])
        self.assertEqual(self.client.get(overview_url).data["net_income"], "149.50")
        self.assertTrue(self.client.get(overview_url).data["net_income_estimated"])
        self.product.trade_price = ""
        self.product.save(update_fields=["trade_price"])
        self.assertIsNone(self.client.get(overview_url).data["net_income"])

    def test_bundle_return_uses_transferred_components(self):
        bundle = Product.objects.create(name="Bundle", product_type=Product.TYPE_GROUPED)
        item = GroupedProductItem.objects.create(group=bundle, child=self.product, quantity=2)
        self.assertEqual(self.transfer(2, product=bundle).status_code, 200)
        item.quantity = 1
        item.save(update_fields=["quantity"])
        response = self.client.put(reverse("event-stock-return", args=[self.event.pk]), {
            "product_id": bundle.pk, "previous_quantity": 0, "quantity": 1,
        }, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 3)

    def test_event_expense_crud_and_event_isolation(self):
        other = Event.objects.create(name="Another fair", start_date=self.event.start_date, end_date=self.event.end_date)
        url = reverse("event-expenses", args=[self.event.pk])
        payload = {"title": "Venue hire", "amount": "2500.50", "date": "2026-12-08", "notes": "Advance payment"}
        self.assertEqual(self.client.post(url, {**payload, "amount": "0"}, format="json").status_code, 400)
        response = self.client.post(url, payload, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        expense_id = response.data["id"]
        self.assertEqual(self.client.get(url).data, [response.data])
        overview_url = reverse("event-overview", args=[self.event.pk])
        self.assertEqual(self.client.get(overview_url).data["expenses"], "2500.50")
        self.assertEqual(self.client.get(overview_url).data["net_income"], "-2500.50")
        self.assertEqual(self.client.get(reverse("event-overview", args=[other.pk])).data["expenses"], "0.00")
        foreign_detail = reverse("event-expense-detail", args=[other.pk, expense_id])
        self.assertEqual(self.client.get(reverse("event-expenses", args=[other.pk])).data, [])
        self.assertEqual(self.client.patch(foreign_detail, {"amount": "1.00"}, format="json").status_code, 404)
        self.assertEqual(self.client.delete(foreign_detail).status_code, 404)
        detail = reverse("event-expense-detail", args=[self.event.pk, expense_id])
        self.assertEqual(self.client.patch(detail, {"amount": "2450.00"}, format="json").data["amount"], "2450.00")
        self.assertEqual(self.client.get(overview_url).data["net_income"], "-2450.00")
        self.assertEqual(self.client.delete(detail).status_code, 204)
        self.assertEqual(self.client.get(url).data, [])
        self.assertEqual(self.client.get(overview_url).data["net_income"], "0.00")
        self.client.force_authenticate(user=SimpleNamespace(
            pk=2, is_authenticated=True, is_admin_role=False, is_staff=False, is_superuser=False,
        ))
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.get(overview_url).status_code, 403)
        self.assertEqual(self.client.post(url, payload, format="json").status_code, 403)
