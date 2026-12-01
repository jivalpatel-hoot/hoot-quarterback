"""Webhook signature verification.

HOOT-API-ASSUMPTION: Hoot signs each delivery with HMAC SHA-256 using a shared secret.
Header X-Hoot-Signature is "sha256=<hex>". If X-Hoot-Timestamp is present, the signed message
is "<timestamp>.<raw body>" and deliveries older than the tolerance are rejected.
"""

from __future__ import annotations

import hashlib
import hmac
import time

SIGNATURE_HEADER = "x-hoot-signature"
TIMESTAMP_HEADER = "x-hoot-timestamp"
TOLERANCE_SECONDS = 300


def compute_signature(secret: str, body: bytes, timestamp: str | None = None) -> str:
    message = f"{timestamp}.".encode() + body if timestamp else body
    digest = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_signature(
    secret: str,
    body: bytes,
    signature: str | None,
    timestamp: str | None = None,
    now: float | None = None,
) -> bool:
    if not secret or not signature:
        return False
    if timestamp is not None:
        try:
            age = abs((now if now is not None else time.time()) - float(timestamp))
        except ValueError:
            return False
        if age > TOLERANCE_SECONDS:
            return False
    expected = compute_signature(secret, body, timestamp)
    return hmac.compare_digest(expected, signature.strip())
