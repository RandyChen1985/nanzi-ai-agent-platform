"""应用开放安全 Admin API 与网关挂载。不连数据库。"""

from __future__ import annotations

import hashlib
from dataclasses import replace

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from unittest.mock import AsyncMock

from app.core.app_open_access import APP_ID_HEADER, APP_SECRET_HEADER
from app.core.dependencies import require_admin, require_api_key
from app.services.app_center.catalog import get_app_record, reset_registry_for_tests

pytestmark = pytest.mark.no_infrastructure

_ADMIN_KEY = "admin-key"
_MACHINE_SECRET = "nzi_goodsecret"


@pytest.fixture
def registry():
    import app.services.app_center.catalog as catalog_mod

    snap = (
        catalog_mod._FORCE_MEMORY_ONLY,
        catalog_mod._RUNTIME_LOADED,
        dict(catalog_mod._APP_REGISTRY),
    )
    reset_registry_for_tests()
    yield catalog_mod
    catalog_mod._FORCE_MEMORY_ONLY = snap[0]
    catalog_mod._RUNTIME_LOADED = snap[1]
    catalog_mod._APP_REGISTRY = snap[2]


@pytest.fixture
def store(monkeypatch, registry):
    class _Store:
        def __init__(self):
            self.hashes: dict[str, str] = {}
            self.calls: list[tuple[str, dict]] = []

        async def update(self, app_id, **fields):
            self.calls.append((app_id, dict(fields)))
            current = registry._APP_REGISTRY.get(app_id)
            if current is None:
                return None
            kwargs = {}
            if "open_capability_packs" in fields:
                kwargs["open_capability_packs"] = tuple(fields["open_capability_packs"])
            if "app_ip_allowlist" in fields:
                kwargs["app_ip_allowlist"] = tuple(fields["app_ip_allowlist"])
            if "app_secret_hash" in fields:
                raw = "" if fields["app_secret_hash"] is None else str(fields["app_secret_hash"])
                self.hashes[app_id] = raw
                kwargs["has_app_secret"] = bool(raw.strip())
            if "app_secret_prefix" in fields:
                kwargs["app_secret_prefix"] = fields["app_secret_prefix"]
            return replace(current, **kwargs)

    fake = _Store()
    monkeypatch.setattr(
        "app.services.app_center.catalog_store.update_open_security_fields",
        fake.update,
    )
    return fake


@pytest.fixture
def audit(monkeypatch):
    log = AsyncMock(return_value=True)
    monkeypatch.setattr(
        "app.api.portal.endpoints.app_center.AppCenterAuditService.log",
        log,
    )
    return log


@pytest.fixture
def session_auth(monkeypatch):
    async def _auth(request, response, api_key_header, authorization):
        if api_key_header == _ADMIN_KEY:
            return {"user_id": 7, "role": "admin", "user_name": "admin"}
        raise HTTPException(status_code=401, detail="Missing API Key or Token")

    monkeypatch.setattr("app.core.app_open_access.authenticate_portal_session", _auth)
    monkeypatch.setattr(
        "app.core.app_open_access.AuthService.resolve_client_ip",
        lambda request: "203.0.113.9",
    )

    async def _hash(app_id: str) -> str:
        return hashlib.sha256(_MACHINE_SECRET.encode()).hexdigest()

    monkeypatch.setattr("app.core.app_open_access.load_stored_app_secret_hash", _hash)
    monkeypatch.delenv("APP_CENTER_EXPENSE_AGENT_ID", raising=False)
    monkeypatch.setattr(
        "app.core.config.settings.APP_CENTER_EXPENSE_AGENT_ID",
        None,
        raising=False,
    )


def _app(*, admin: bool = True) -> FastAPI:
    from app.api.portal.endpoints import app_center as endpoints

    app = FastAPI()
    if admin:
        app.dependency_overrides[require_admin] = lambda: {
            "user_id": 1,
            "role": "admin",
            "user_name": "admin",
        }
    else:
        app.dependency_overrides[require_api_key] = lambda: {
            "user_id": 2,
            "role": "user",
            "user_name": "bob",
        }
    app.include_router(endpoints.router, prefix="/api/portal/app-center")
    app.include_router(endpoints.open_call_router, prefix="/api/portal/app-center")
    return app


def _configure_expense(registry, **overrides):
    current = dict(registry._APP_REGISTRY)
    base = current["expense"]
    current["expense"] = replace(base, **overrides)
    reset_registry_for_tests(current)


def _session_headers() -> dict[str, str]:
    return {"X-API-Key": _ADMIN_KEY}


def _machine_headers(*, app_id: str = "expense", secret: str = _MACHINE_SECRET) -> dict[str, str]:
    return {APP_ID_HEADER: app_id, APP_SECRET_HEADER: secret}


@pytest.mark.asyncio
async def test_machine_header_names():
    assert APP_ID_HEADER == "X-App-Id"
    assert APP_SECRET_HEADER == "X-App-Secret"


@pytest.mark.asyncio
async def test_non_admin_cannot_read_open_security(registry, store, audit, session_auth):
    app = _app(admin=False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/portal/app-center/admin/apps/expense/open-security")
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_get_put_rotate_open_security(registry, store, audit, session_auth):
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        initial = await client.get("/api/portal/app-center/admin/apps/expense/open-security")
        assert initial.status_code == 200, initial.text
        body = initial.json()
        assert body["security_complete"] is False
        assert body["has_secret"] is False
        assert body["capability_packs"] == []
        assert body["ip_allowlist"] == []
        assert "app_secret" not in body

        saved = await client.put(
            "/api/portal/app-center/admin/apps/expense/open-security",
            json={
                "capability_packs": ["app.gate", "app.invoke"],
                "ip_allowlist": ["10.1.2.3/16"],
                "app_secret": "must-not-be-stored",
            },
        )
        assert saved.status_code == 200, saved.text
        saved_body = saved.json()
        assert saved_body["security_complete"] is False
        assert saved_body["capability_packs"] == ["app.gate", "app.invoke"]
        assert saved_body["ip_allowlist"] == ["10.1.0.0/16"]
        assert saved_body["has_secret"] is False
        assert "must-not-be-stored" not in str(store.calls)
        assert "must-not-be-stored" not in str(store.hashes)

        rotated = await client.post(
            "/api/portal/app-center/admin/apps/expense/open-security/secret/rotate"
        )
        assert rotated.status_code == 200, rotated.text
        secret = rotated.json()["app_secret"]
        assert secret
        assert list(rotated.json()) == ["app_secret"]

        again = await client.get("/api/portal/app-center/admin/apps/expense/open-security")
        view = again.json()
        assert view["has_secret"] is True
        assert view["app_secret_prefix"] == secret[:8]
        assert view["security_complete"] is True
        assert secret not in again.text

    actions = [call.kwargs.get("action") for call in audit.await_args_list]
    assert actions == ["open_security", "open_security"]
    rotate_detail = audit.await_args_list[-1].kwargs["detail"]
    assert rotate_detail["op"] == "rotate"
    assert secret not in str(rotate_detail)
    assert get_app_record("expense").app_secret_prefix == secret[:8]


@pytest.mark.asyncio
async def test_put_rejects_unknown_pack_and_bad_ip(registry, store, audit, session_auth):
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        bad_pack = await client.put(
            "/api/portal/app-center/admin/apps/expense/open-security",
            json={"capability_packs": ["nope.pack"], "ip_allowlist": ["127.0.0.1"]},
        )
        bad_ip = await client.put(
            "/api/portal/app-center/admin/apps/expense/open-security",
            json={"capability_packs": ["app.gate"], "ip_allowlist": ["not-an-ip"]},
        )
        missing = await client.put(
            "/api/portal/app-center/admin/apps/missing-app/open-security",
            json={"capability_packs": ["app.gate"], "ip_allowlist": ["127.0.0.1"]},
        )
    assert bad_pack.status_code == 400
    assert bad_pack.json()["detail"]["code"] == "invalid_capability_pack"
    assert bad_ip.status_code == 400
    assert bad_ip.json()["detail"]["code"] == "invalid_ip"
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "unknown_app"
    assert audit.await_count == 0


@pytest.mark.asyncio
async def test_unconfigured_gate_is_disabled(registry, store, audit, session_auth):
    """未完成开放安全配置的 App：能力调用一律停用，不再走旧门禁旁路。"""
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        denied = await client.post(
            "/api/portal/app-center/apps/expense/gate",
            json={},
            headers=_session_headers(),
        )
        machine_denied = await client.post(
            "/api/portal/app-center/apps/expense/gate",
            json={},
            headers=_machine_headers(),
        )
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "open_security_required"
    assert machine_denied.status_code == 403
    assert machine_denied.json()["detail"]["code"] == "open_security_required"


@pytest.mark.asyncio
async def test_configured_session_requires_capability_pack(registry, store, audit, session_auth):
    _configure_expense(registry, has_app_secret=True, app_secret_prefix="nzi_abcd")
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        denied = await client.post(
            "/api/portal/app-center/apps/expense/gate",
            json={},
            headers=_session_headers(),
        )
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "capability_denied"


@pytest.mark.asyncio
async def test_configured_session_skips_ip_allowlist(registry, store, audit, session_auth):
    _configure_expense(
        registry,
        has_app_secret=True,
        open_capability_packs=("app.gate",),
        app_ip_allowlist=("127.0.0.1",),
    )
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        allowed = await client.post(
            "/api/portal/app-center/apps/expense/gate",
            json={},
            headers=_session_headers(),
        )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["ok"] is True


@pytest.mark.asyncio
async def test_configured_machine_call_checks_secret_ip_and_pack(registry, store, audit, session_auth):
    _configure_expense(
        registry,
        has_app_secret=True,
        app_secret_prefix="nzi_good",
        open_capability_packs=("app.gate",),
        app_ip_allowlist=("203.0.113.9",),
        runtime_enabled=True,
    )
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        ok = await client.post(
            "/api/portal/app-center/apps/expense/gate",
            json={},
            headers=_machine_headers(),
        )
        bad_secret = await client.post(
            "/api/portal/app-center/apps/expense/gate",
            json={},
            headers=_machine_headers(secret="nzi_wrong"),
        )
        mismatch = await client.post(
            "/api/portal/app-center/apps/expense/gate",
            json={},
            headers=_machine_headers(app_id="approval"),
        )
    assert ok.status_code == 200, ok.text
    assert ok.json()["ok"] is True
    assert bad_secret.status_code == 401
    assert bad_secret.json()["detail"]["code"] == "secret_invalid"
    assert mismatch.status_code == 403
    assert mismatch.json()["detail"]["code"] == "app_id_mismatch"


@pytest.mark.asyncio
async def test_configured_machine_empty_allowlist_denied(registry, store, audit, session_auth):
    _configure_expense(
        registry,
        has_app_secret=True,
        open_capability_packs=("app.gate",),
        app_ip_allowlist=(),
    )
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        denied = await client.post(
            "/api/portal/app-center/apps/expense/gate",
            json={},
            headers=_machine_headers(),
        )
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "ip_allowlist_empty"


@pytest.mark.asyncio
async def test_configured_invoke_ticket_and_catalog_require_packs(registry, store, audit, session_auth):
    _configure_expense(registry, open_capability_packs=("app.gate",))
    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        invoke = await client.post(
            "/api/portal/app-center/apps/expense/invoke",
            json={"prompt": "hi"},
            headers=_session_headers(),
        )
        ticket = await client.post(
            "/api/portal/app-center/apps/expense/external-ticket",
            headers=_session_headers(),
        )
        catalog = await client.get(
            "/api/portal/app-center/apps/expense",
            headers=_session_headers(),
        )
        # approval 未配置开放安全：能力面停用
        catalog_unconfigured = await client.get(
            "/api/portal/app-center/apps/approval",
            headers=_session_headers(),
        )
    assert invoke.status_code == 403
    assert invoke.json()["detail"]["code"] == "capability_denied"
    assert ticket.status_code == 403
    assert ticket.json()["detail"]["code"] == "capability_denied"
    assert catalog.status_code == 403
    assert catalog.json()["detail"]["code"] == "capability_denied"
    assert catalog_unconfigured.status_code == 403
    assert catalog_unconfigured.json()["detail"]["code"] == "open_security_required"


@pytest.mark.asyncio
async def test_event_publish_and_notify_require_packs(registry, store, audit, session_auth, monkeypatch):
    _configure_expense(
        registry,
        has_app_secret=True,
        app_secret_prefix="nzi_abcd",
        open_capability_packs=("app.gate",),
        app_ip_allowlist=("203.0.113.9",),
    )
    dry_run = AsyncMock(return_value={"ok": True, "events": []})
    notify = AsyncMock(return_value={"ok": True, "message": "测试连通成功"})
    monkeypatch.setattr(
        "app.services.app_center.open_capability_calls.run_event_publish_dry_run",
        dry_run,
    )
    monkeypatch.setattr(
        "app.services.app_center.open_capability_calls.run_notify_test",
        notify,
    )
    # endpoint imports inside function — patch where used after import path
    monkeypatch.setattr(
        "app.api.portal.endpoints.app_center.run_event_publish_dry_run",
        dry_run,
        raising=False,
    )

    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        denied_event = await client.post(
            "/api/portal/app-center/apps/expense/events/dry-run",
            json={"source_id": "src-1", "body": {"id": "1"}},
            headers=_session_headers(),
        )
        denied_notify = await client.post(
            "/api/portal/app-center/apps/expense/notify/test",
            json={"channel_type": "email", "config_data": {}},
            headers=_session_headers(),
        )

    assert denied_event.status_code == 403
    assert denied_event.json()["detail"]["code"] == "capability_denied"
    assert denied_notify.status_code == 403
    assert denied_notify.json()["detail"]["code"] == "capability_denied"
    dry_run.assert_not_awaited()
    notify.assert_not_awaited()


@pytest.mark.asyncio
async def test_event_publish_dry_run_when_pack_enabled(registry, store, audit, session_auth, monkeypatch):
    _configure_expense(
        registry,
        has_app_secret=True,
        open_capability_packs=("event.publish",),
        app_ip_allowlist=("203.0.113.9",),
    )

    async def _fake_dry_run(db, **kwargs):
        return {"ok": True, "app_id": kwargs["app_id"], "source_id": kwargs["source_id"], "events": []}

    monkeypatch.setattr(
        "app.services.app_center.open_capability_calls.run_event_publish_dry_run",
        _fake_dry_run,
    )

    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        ok = await client.post(
            "/api/portal/app-center/apps/expense/events/dry-run",
            json={"source_id": "src-1", "body": {"id": "1"}},
            headers=_session_headers(),
        )
        machine_ok = await client.post(
            "/api/portal/app-center/apps/expense/events/dry-run",
            json={"source_id": "src-1", "body": {"id": "1"}},
            headers=_machine_headers(),
        )
    assert ok.status_code == 200, ok.text
    assert ok.json()["ok"] is True
    assert machine_ok.status_code == 200, machine_ok.text


@pytest.mark.asyncio
async def test_notify_test_when_pack_enabled(registry, store, audit, session_auth, monkeypatch):
    from app.services.app_center.open_security import AppOpenSecurityError

    _configure_expense(
        registry,
        has_app_secret=True,
        open_capability_packs=("notify.test",),
        app_ip_allowlist=("203.0.113.9",),
    )

    async def _fake_notify(**kwargs):
        if str(kwargs["user"].get("auth_mode") or "") == "app_secret":
            raise AppOpenSecurityError(
                "notify_test_session_required",
                "通知试投需要用户会话，不支持纯 App 机器凭证",
                http_status=403,
            )
        return {"ok": True, "message": "测试连通成功"}

    monkeypatch.setattr(
        "app.services.app_center.open_capability_calls.run_notify_test",
        _fake_notify,
    )

    app = _app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        ok = await client.post(
            "/api/portal/app-center/apps/expense/notify/test",
            json={"channel_type": "email", "config_data": {}},
            headers=_session_headers(),
        )
        machine = await client.post(
            "/api/portal/app-center/apps/expense/notify/test",
            json={"channel_type": "email", "config_data": {}},
            headers=_machine_headers(),
        )
    assert ok.status_code == 200, ok.text
    assert ok.json()["ok"] is True
    assert machine.status_code == 403
    assert machine.json()["detail"]["code"] == "notify_test_session_required"