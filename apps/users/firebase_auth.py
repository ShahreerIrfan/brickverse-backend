import json
import logging
import os
from threading import Lock

import firebase_admin
from django.conf import settings
from firebase_admin import auth as firebase_auth
from firebase_admin import credentials

logger = logging.getLogger(__name__)
_firebase_lock = Lock()


def get_firebase_app():
    """
    Lazily initialize and return the singleton Firebase Admin app.

    Priority for credentials:
    1. FIREBASE_SERVICE_ACCOUNT_JSON environment variable (JSON string for Dokploy/Docker).
    2. FIREBASE_SERVICE_ACCOUNT_PATH file path (local gitignored service account file).
    3. Project ID option fallback (allows verify_id_token via Google's public x509 certificates).
    """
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
                return firebase_admin.initialize_app(cred, options={"projectId": info.get("project_id", project_id)})
            except Exception as exc:
                logger.warning("Invalid FIREBASE_SERVICE_ACCOUNT_JSON; falling back to file/projectId: %s", exc)

        if service_path and os.path.isfile(service_path):
            cred = credentials.Certificate(service_path)
            return firebase_admin.initialize_app(cred, options={"projectId": project_id})

        return firebase_admin.initialize_app(options={"projectId": project_id})


def verify_firebase_id_token(id_token: str) -> dict:
    """Verify a Firebase ID token and return its decoded claims."""
    app = get_firebase_app()
    return firebase_auth.verify_id_token(id_token, app=app)
