"""Symmetric encryption for stored credentials and webhook signing secrets."""

from __future__ import annotations

import base64
import hashlib
import hmac
import time

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings

_ENVELOPE = "enc1:"

# Reserved to keep the interface symmetric for future key rotation support.
_KEY_VERSIONS: tuple[int, ...] = (1,)


def _fernet() -> Fernet:
    key = hashlib.sha256(get_settings().secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_secret(plaintext: str) -> str:
    if not plaintext:
        return ""
    return _ENVELOPE + _fernet().encrypt(plaintext.encode()).decode()


def decrypt_secret(ciphertext: str) -> str:
    if not ciphertext:
        return ""
    if not ciphertext.startswith(_ENVELOPE):
        return ""
    try:
        return _fernet().decrypt(ciphertext[len(_ENVELOPE) :].encode()).decode()
    except InvalidToken:
        return ""


def fingerprint(secret: str) -> str:
    return hmac.new(b"cortex-fingerprint", secret.encode(), hashlib.sha256).hexdigest()[:32]


def sign_webhook(payload: bytes, secret: str, timestamp: int | None = None) -> dict[str, str]:
    """Return HMAC headers; timestamps older than REPLAY_WINDOW must be rejected."""
    ts = int(timestamp if timestamp is not None else time.time())
    mac = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    return {"X-Cortex-Timestamp": str(ts), "X-Cortex-Signature": f"sha256={mac}"}


def verify_webhook(payload: bytes, timestamp: str, signature: str, secret: str) -> bool:
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs(time.time() - ts) > REPLAY_WINDOW_SECONDS:
        return False
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={expected}", signature)


REPLAY_WINDOW_SECONDS = 300
