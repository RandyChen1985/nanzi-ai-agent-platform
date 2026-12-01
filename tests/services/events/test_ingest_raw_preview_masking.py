"""事件入站 raw_preview 须对 JSON 正文脱敏。"""

from __future__ import annotations

import json

import pytest

from app.services.events.ingest_service import _raw_preview

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.parametrize(
    "payload,forbidden",
    [
        ({"secret": "top-secret-value", "event": "x"}, "top-secret-value"),
        ({"password": "p@ssw0rd", "user": "alice"}, "p@ssw0rd"),
        ({"access_token": "tok_abcdefghijklmnop", "ok": True}, "tok_abcdefghijklmnop"),
    ],
)
def test_raw_preview_masks_sensitive_json_fields(payload: dict, forbidden: str):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    preview = _raw_preview(body)
    assert forbidden not in preview
    assert "******" in preview


def test_raw_preview_masks_query_style_secret_in_text():
    body = b"user=alice&secret=leaked-value&event=ping"
    preview = _raw_preview(body)
    assert "leaked-value" not in preview
    assert "******" in preview