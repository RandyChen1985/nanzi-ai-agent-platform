"""HMAC-SHA256 webhook signature verification."""

from __future__ import annotations

import hashlib
import hmac

import pytest

from app.services.events.verify import EventVerifyError, verify_hmac_sha256


def _sign(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def test_valid_signature_with_default_prefix_passes():
    body = b'{"event":"paid","id":"42"}'
    secret = "whsec_test_secret"
    digest = _sign(body, secret)

    verify_hmac_sha256(
        body=body,
        headers={"X-Signature": f"sha256={digest}"},
        secret=secret,
        header_name="X-Signature",
    )


def test_invalid_signature_raises_event_verify_error():
    body = b'{"event":"paid"}'
    secret = "whsec_test_secret"

    with pytest.raises(EventVerifyError):
        verify_hmac_sha256(
            body=body,
            headers={"X-Signature": "sha256=deadbeef"},
            secret=secret,
            header_name="X-Signature",
        )


def test_missing_header_raises_event_verify_error():
    with pytest.raises(EventVerifyError):
        verify_hmac_sha256(
            body=b"{}",
            headers={},
            secret="secret",
            header_name="X-Signature",
        )


def test_header_lookup_is_case_insensitive():
    body = b'{"ok":true}'
    secret = "s3cret"
    digest = _sign(body, secret)

    verify_hmac_sha256(
        body=body,
        headers={"x-hub-signature-256": f"sha256={digest}"},
        secret=secret,
        header_name="X-Hub-Signature-256",
    )


def test_prefix_none_compares_raw_hex():
    body = b"payload"
    secret = "raw"
    digest = _sign(body, secret)

    verify_hmac_sha256(
        body=body,
        headers={"X-Signature": digest},
        secret=secret,
        header_name="X-Signature",
        prefix=None,
    )


def test_wrong_body_fails_even_with_valid_looking_header():
    secret = "whsec"
    good = _sign(b"original", secret)

    with pytest.raises(EventVerifyError):
        verify_hmac_sha256(
            body=b"tampered",
            headers={"X-Signature": f"sha256={good}"},
            secret=secret,
            header_name="X-Signature",
        )
