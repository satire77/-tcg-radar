from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings

SESSION_COOKIE_NAME = "tcg_radar_session"
SESSION_SALT = b"tcg-radar-auth-cookie-v1"
PBKDF2_ITERATIONS = 260_000


def derive_fernet_key(raw_key: str) -> bytes:
    """Return a valid 32-byte url-safe base64 Fernet key from any secret string."""
    candidate = raw_key.strip().encode("utf-8")
    try:
        decoded = base64.urlsafe_b64decode(candidate)
        if len(decoded) == 32:
            Fernet(candidate)
            return candidate
    except Exception:
        pass
    digest = hashlib.sha256(candidate).digest()
    return base64.urlsafe_b64encode(digest)


def _get_fernet() -> Fernet:
    return Fernet(derive_fernet_key(get_settings().encryption_key))


def encrypt_secret(plaintext: str | None) -> Optional[str]:
    if not plaintext:
        return None
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str | None) -> Optional[str]:
    if not ciphertext:
        return None
    try:
        return _get_fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("ascii"),
        PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str | None) -> bool:
    if not password or not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
        salt = parts[2]
        expected_hex = parts[3]
    except ValueError:
        return False
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("ascii"),
        iterations,
    )
    return hmac.compare_digest(dk.hex(), expected_hex)


def constant_time_equals(a: str | None, b: str | None) -> bool:
    if a is None or b is None:
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def _cookie_signing_key() -> bytes:
    secret = get_settings().secret_key.encode("utf-8")
    return hashlib.sha256(SESSION_SALT + b":" + secret).digest()


def create_session_token(username: str) -> str:
    """Create an HMAC-SHA256 signed session token with embedded issued-at timestamp."""
    payload = json.dumps({"u": username, "iat": int(time.time())}, separators=(",", ":")).encode("utf-8")
    b64_payload = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    sig = hmac.new(_cookie_signing_key(), b64_payload.encode("ascii"), hashlib.sha256).digest()
    b64_sig = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    return f"{b64_payload}.{b64_sig}"


def verify_session_token(token: str | None, max_age_days: int | None = None) -> Optional[str]:
    if not token or "." not in token:
        return None
    parts = token.split(".", 1)
    if len(parts) != 2:
        return None
    b64_payload, b64_sig = parts

    expected_sig = hmac.new(_cookie_signing_key(), b64_payload.encode("ascii"), hashlib.sha256).digest()
    expected_b64 = base64.urlsafe_b64encode(expected_sig).decode("ascii").rstrip("=")
    if not hmac.compare_digest(b64_sig, expected_b64):
        return None

    try:
        padded = b64_payload + "=" * (-len(b64_payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        username = data.get("u")
        iat = int(data.get("iat", 0))
    except Exception:
        return None

    days = max_age_days if max_age_days is not None else get_settings().session_days
    age = int(time.time()) - iat
    if age < -60 or age > days * 86400:
        return None
    return str(username) if username else None


def generate_token(nbytes: int = 24) -> str:
    return secrets.token_urlsafe(nbytes)
