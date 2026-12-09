"""Encrypts client API tokens before they are stored in the database."""
import json

from cryptography.fernet import Fernet

from app.config import get_settings


def _fernet() -> Fernet | None:
    key = get_settings().secret_key
    return Fernet(key.encode()) if key else None


def encrypt_json(data: dict) -> str:
    raw = json.dumps(data or {})
    f = _fernet()
    return f.encrypt(raw.encode()).decode() if f else raw


def decrypt_json(blob: str | None) -> dict:
    if not blob:
        return {}
    f = _fernet()
    if f:
        try:
            return json.loads(f.decrypt(blob.encode()).decode())
        except Exception:
            pass  # stored before a key was set
    try:
        return json.loads(blob)
    except Exception:
        return {}
