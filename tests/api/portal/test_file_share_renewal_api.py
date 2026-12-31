"""文件分享续期端点的接线契约：参数透传、返回新到期时间、错误状态码。

续期判定本身在 ``tests/ai/services/test_file_share_service.py`` 覆盖；这里只验证端点把
请求正确交给 service，并把「不存在 / 状态冲突 / 参数非法」映射成 404 / 409 / 400。
"""

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.portal.endpoints import file_shares as ep
from app.models.file_share import FileShare

pytestmark = pytest.mark.no_infrastructure


def _row(expires_at: datetime) -> FileShare:
    return FileShare(
        share_id="sid-renew-file",
        owner_user_id="1",
        owner_username="admin",
        workspace_key="admin__1",
        rel_path="docs/报表.md",
        file_name="报表.md",
        file_ext=".md",
        file_size=5,
        mime_type="text/markdown",
        access_mode="secret",
        expires_at=expires_at,
        status="active",
        created_at=datetime(2026, 12, 10, 9, 0, 0),
    )


def _payload() -> ep.RenewSharePayload:
    return ep.RenewSharePayload(expiry=ep.ExpiryPayload(mode="preset", preset="7d"))


async def _fake_public_url() -> str:
    return "https://portal.example.test"


async def test_renew_file_share_endpoint_returns_updated_expiry(monkeypatch):
    new_expiry = datetime.now() + timedelta(days=7)
    row = _row(new_expiry)
    captured = {}

    async def fake_renew(db, *, user_id, share_id, expiry, now=None):
        captured.update(user_id=user_id, share_id=share_id, expiry=expiry)
        return row

    monkeypatch.setattr(ep.share_service, "renew_share", fake_renew)
    monkeypatch.setattr(ep, "get_app_public_url", _fake_public_url)

    resp = await ep.renew_share(
        share_id=row.share_id,
        payload=_payload(),
        request=SimpleNamespace(base_url="http://testserver/"),
        user_info={"user_id": 1, "username": "admin"},
        db=object(),
    )

    assert captured == {
        "user_id": "1",
        "share_id": row.share_id,
        "expiry": {"mode": "preset", "preset": "7d", "value": None, "unit": None},
    }
    data = resp.data
    assert data["share_id"] == row.share_id
    assert data["expires_at"] == new_expiry.isoformat()
    assert data["url"].endswith(f"/s/{row.share_id}")
    assert "secret" in data


@pytest.mark.parametrize(
    "error, status_code",
    [
        (ep.share_service.FileShareNotFoundError("missing"), 404),
        (ep.share_service.FileShareConflictError("not renewable"), 409),
        (ValueError("bad expiry"), 400),
    ],
)
async def test_renew_file_share_endpoint_maps_errors(monkeypatch, error, status_code):
    async def fake_renew(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(ep.share_service, "renew_share", fake_renew)

    with pytest.raises(HTTPException) as exc:
        await ep.renew_share(
            share_id="sid-renew-file",
            payload=_payload(),
            request=SimpleNamespace(base_url="http://testserver/"),
            user_info={"user_id": 1, "username": "admin"},
            db=object(),
        )
    assert exc.value.status_code == status_code
