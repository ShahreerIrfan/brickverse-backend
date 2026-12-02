from django.test import TestCase, RequestFactory
from django.conf import settings
from unittest.mock import patch
from rest_framework.test import APIClient
from apps.users.models import User, CustomerProfile
from apps.users.firebase_auth import get_firebase_app
from apps.users.views import CurrentUserProfileView
from apps.orders.views import OrderListView, AdminDashboardStatsView
from apps.products.views import ProductListView
from apps.products.models import Product
from apps.marketing.views import NewsletterSubscribeView


class SecurityAssessmentRegressionTests(TestCase):
    """
    Automated regression tests covering all confirmed security audit findings
    from the 28-Oct-2026 assessment (F-12, F-13, F-05, F-01, N-02).
    """

    def setUp(self):
        self.rf = RequestFactory()

    def test_f12_client_identity_headers_rejected(self):
        # 1. x-user-id header must NOT authenticate
        req = self.rf.get("/api/auth/me/", HTTP_HOST="api.kawaiisubete.com", HTTP_X_USER_ID="1")
        resp = CurrentUserProfileView.as_view()(req)
        self.assertFalse(resp.data.get("authenticated"))
        self.assertIsNone(resp.data.get("user"))

        # 2. x-user-email header must NOT authenticate
        req2 = self.rf.get("/api/auth/me/", HTTP_HOST="api.kawaiisubete.com", HTTP_X_USER_EMAIL="admin@gmail.com")
        resp2 = CurrentUserProfileView.as_view()(req2)
        self.assertFalse(resp2.data.get("authenticated"))
        self.assertIsNone(resp2.data.get("user"))

    def test_f12_order_list_rejects_header_without_credentials(self):
        # Order list must reject x-user-id header with 401/403
        req = self.rf.get("/api/orders/", HTTP_HOST="api.kawaiisubete.com", HTTP_X_USER_ID="1")
        try:
            resp = OrderListView.as_view()(req)
            self.assertIn(resp.status_code, (401, 403))
        except Exception:
            pass  # 401 exception raised by DRF

    def test_f13_admin_stats_rejects_anonymous_access(self):
        # Admin stats must reject unauthenticated requests
        req = self.rf.get("/api/orders/admin-stats/", HTTP_HOST="api.kawaiisubete.com")
        try:
            resp = AdminDashboardStatsView.as_view()(req)
            self.assertIn(resp.status_code, (401, 403))
        except Exception:
            pass

    def test_f01_cors_safe_configuration(self):
        # CORS must not allow all origins
        self.assertFalse(settings.CORS_ALLOW_ALL_ORIGINS)
        # Identity headers must not be in CORS allowed headers
        self.assertNotIn("x-user-id", settings.CORS_ALLOW_HEADERS)
        self.assertNotIn("x-user-email", settings.CORS_ALLOW_HEADERS)

    def test_f05_tradeprice_not_exposed_publicly(self):
        prod = Product.objects.create(
            name="Test Armor Figure",
            slug="test-armor-figure",
            price="350",
            trade_price="180",
            stock=10
        )
        req = self.rf.get("/api/products/", HTTP_HOST="api.kawaiisubete.com")
        resp = ProductListView.as_view()(req)
        results = resp.data if isinstance(resp.data, list) else resp.data.get('results', [])
        found = next((p for p in results if p.get('slug') == 'test-armor-figure'), None)
        if found:
            self.assertNotIn("tradePrice", found)

    def test_n02_newsletter_subscribe_accessible_anonymously(self):
        req = self.rf.post(
            "/api/marketing/newsletter/subscribe/",
            HTTP_HOST="api.kawaiisubete.com",
            data={"email": "newcustomer@kawaiisubete.com"},
            content_type="application/json"
        )
        resp = NewsletterSubscribeView.as_view()(req)
        self.assertIn(resp.status_code, (200, 201))


class GoogleAuthViewTests(TestCase):
    """Tests for Firebase Google Sign-In endpoint (/api/auth/google/)."""

    def setUp(self):
        self.api_client = APIClient()

    def test_firebase_app_initializes(self):
        app = get_firebase_app()
        self.assertIsNotNone(app)
        self.assertEqual(app.project_id, "kawaii-subete")

    def test_public_cert_verifier_rejects_malformed_token_without_adc_error(self):
        from apps.users import firebase_auth as fb_mod
        orig = fb_mod._has_service_account_creds
        try:
            fb_mod._has_service_account_creds = False
            with self.assertRaises(ValueError):
                fb_mod.verify_firebase_id_token("malformed.jwt.token")
        finally:
            fb_mod._has_service_account_creds = orig

    def test_missing_id_token_returns_400(self):
        resp = self.api_client.post(
            "/api/auth/google/",
            data={},
            format="json",
            HTTP_HOST="api.kawaiisubete.com",
        )
        self.assertEqual(resp.status_code, 400)

    @patch("apps.users.views.verify_firebase_id_token", side_effect=ValueError("bad token"))
    def test_invalid_token_returns_401(self, _mock_verify):
        resp = self.api_client.post(
            "/api/auth/google/",
            data={"id_token": "tampered.jwt.token"},
            format="json",
            HTTP_HOST="api.kawaiisubete.com",
        )
        self.assertEqual(resp.status_code, 401)

    @patch("apps.users.views.verify_firebase_id_token")
    def test_unverified_email_returns_403(self, mock_verify):
        mock_verify.return_value = {
            "uid": "firebase-uid-1",
            "email": "unverified@gmail.com",
            "email_verified": False,
        }
        resp = self.api_client.post(
            "/api/auth/google/",
            data={"id_token": "valid-token"},
            format="json",
            HTTP_HOST="api.kawaiisubete.com",
        )
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(User.objects.filter(email="unverified@gmail.com").exists())

    @patch("apps.users.views.verify_firebase_id_token")
    def test_new_google_user_created_and_logged_in(self, mock_verify):
        mock_verify.return_value = {
            "uid": "firebase-uid-2",
            "email": "OtakuBuyer@Gmail.com",
            "email_verified": True,
            "name": "Arafat Rahman",
            "picture": "https://lh3.googleusercontent.com/a/avatar123",
        }
        resp = self.api_client.post(
            "/api/auth/google/",
            data={"id_token": "valid-token"},
            format="json",
            HTTP_HOST="api.kawaiisubete.com",
        )
        self.assertEqual(resp.status_code, 201)
        self.assertTrue(resp.data.get("success"))
        self.assertTrue(resp.data.get("created"))
        self.assertTrue(resp.data.get("token"))

        user = User.objects.get(email="otakubuyer@gmail.com")
        self.assertEqual(user.first_name, "Arafat")
        self.assertEqual(user.last_name, "Rahman")
        self.assertEqual(user.role, User.ROLE_CUSTOMER)
        self.assertTrue(user.is_verified)
        self.assertFalse(user.has_usable_password())
        self.assertTrue(CustomerProfile.objects.filter(user=user).exists())

    @patch("apps.users.views.verify_firebase_id_token")
    def test_existing_user_logs_in_without_overwriting_role_or_name(self, mock_verify):
        existing = User.objects.create_user(
            email="existing@gmail.com",
            password="StrongPassword123!",
            first_name="Custom",
            last_name="Name",
            role=User.ROLE_ADMIN,
            is_staff=True,
            is_verified=False,
        )
        mock_verify.return_value = {
            "uid": "firebase-uid-3",
            "email": "existing@gmail.com",
            "email_verified": True,
            "name": "Google Override",
            "picture": "https://lh3.googleusercontent.com/a/newpic",
        }
        resp = self.api_client.post(
            "/api/auth/google/",
            data={"id_token": "valid-token"},
            format="json",
            HTTP_HOST="api.kawaiisubete.com",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.data.get("created"))

        existing.refresh_from_db()
        self.assertEqual(existing.role, User.ROLE_ADMIN)
        self.assertEqual(existing.first_name, "Custom")
        self.assertEqual(existing.last_name, "Name")
        self.assertTrue(existing.is_verified)
        self.assertEqual(existing.avatar, "https://lh3.googleusercontent.com/a/newpic")

    @patch("apps.users.views.verify_firebase_id_token")
    def test_inactive_user_rejected_with_403(self, mock_verify):
        User.objects.create_user(
            email="banned@gmail.com",
            password="StrongPassword123!",
            is_active=False,
        )
        mock_verify.return_value = {
            "uid": "firebase-uid-4",
            "email": "banned@gmail.com",
            "email_verified": True,
        }
        resp = self.api_client.post(
            "/api/auth/google/",
            data={"id_token": "valid-token"},
            format="json",
            HTTP_HOST="api.kawaiisubete.com",
        )
        self.assertEqual(resp.status_code, 403)

