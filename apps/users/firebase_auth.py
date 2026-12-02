import json
import logging
import os
from threading import Lock

import firebase_admin
from django.conf import settings
from firebase_admin import auth as firebase_auth
from firebase_admin import credentials
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token

logger = logging.getLogger(__name__)
_firebase_lock = Lock()
_google_request = google_requests.Request()
_has_service_account_creds = False


def get_firebase_app():
    """
    Lazily initialize and return the singleton Firebase Admin app.

    Sets `_has_service_account_creds = True` only when explicit service account
    credentials are available (env JSON or local gitignored file).
    """
    global _has_service_account_creds

    try:
        return firebase_admin.get_app()
    except ValueError:
        pass

    with _firebase_lock:
        try:
            return firebase_admin.get_app()
        except ValueError:
            pass

        project_id = getattr(settings, "FIREBASE_PROJECT_ID", "kawaii-subete") or "kawaii-subete"
        raw_json = (getattr(settings, "FIREBASE_SERVICE_ACCOUNT_JSON", "") or "").strip()
        service_path = (getattr(settings, "FIREBASE_SERVICE_ACCOUNT_PATH", "") or "").strip()

        if raw_json:
            try:
                info = json.loads(raw_json)
                cred = credentials.Certificate(info)
                _has_service_account_creds = True
                return firebase_admin.initialize_app(
                    cred, options={"projectId": info.get("project_id", project_id)}
                )
            except Exception as exc:
                logger.warning("Invalid FIREBASE_SERVICE_ACCOUNT_JSON; falling back to file/public cert verification: %s", exc)

        if service_path and os.path.isfile(service_path):
            cred = credentials.Certificate(service_path)
            _has_service_account_creds = True
            return firebase_admin.initialize_app(cred, options={"projectId": project_id})

        _has_service_account_creds = False
        return firebase_admin.initialize_app(options={"projectId": project_id})


def verify_firebase_id_token(id_token: str) -> dict:
    """
    Verify a Firebase ID token and return its decoded claims.

    Uses Firebase Admin SDK when service-account credentials are configured,
    and falls back to Google's official `verify_firebase_token` (which verifies
    against Google's public x509 certificates without requiring ADC/private key).
    """
    app = get_firebase_app()
    project_id = (
        app.project_id
        or getattr(settings, "FIREBASE_PROJECT_ID", "kawaii-subete")
        or "kawaii-subete"
    )

    if _has_service_account_creds:
        return firebase_auth.verify_id_token(id_token, app=app, clock_skew_seconds=10)

    decoded = google_id_token.verify_firebase_token(
        id_token,
        _google_request,
        audience=project_id,
        clock_skew_in_seconds=10,
    )
    expected_issuer = f"https://securetoken.google.com/{project_id}"
    if decoded.get("iss") != expected_issuer:
        raise ValueError(f"Invalid Firebase token issuer: {decoded.get('iss')}")
    if not decoded.get("sub"):
        raise ValueError("Missing subject (uid) in Firebase token.")
    return decoded
