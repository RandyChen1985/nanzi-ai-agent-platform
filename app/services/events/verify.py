"""HMAC-SHA256 webhook signature verification (no IO)."""

from __future__ import annotations

import hashlib
import hmac
from typing import Mapping, Optional


class EventVerifyError(Exception):
    """Raised when webhook signature verification fails."""


def _header_value(headers: Mapping[str, str], header_name: str) -> Optional[str]:
    target = header_name.casefold()
    for key, value in headers.items():
        if key.casefold() == target:
            return value
    return None


def verify_hmac_sha256(
    *,
    body: bytes,
    headers: Mapping[str, str],
    secret: str,
    header_name: str,
    prefix: Optional[str] = "sha256=",
) -> None:
    """Verify HMAC-SHA256 signature from a webhook header.

    Expects the header value to be hex digest, optionally prefixed (default
    ``sha256=``). Comparison uses ``hmac.compare_digest`` (timing-safe).
    Raises ``EventVerifyError`` on any failure.
    """
    provided = _header_value(headers, header_name)
    if provided is None:
        raise EventVerifyError(f"missing signature header: {header_name}")

    signature = provided.strip()
    if prefix:
        if not signature.startswith(prefix):
            raise EventVerifyError("signature prefix mismatch")
        signature = signature[len(prefix) :]

    expected = hmac.new(
        secret.encode("utf-8"),
        body,
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(expected, signature):
        raise EventVerifyError("invalid HMAC-SHA256 signature")
