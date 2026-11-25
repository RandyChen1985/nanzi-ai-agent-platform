"""开放安全纯逻辑：能力包、凭证、IP 白名单、停用。"""

from __future__ import annotations

import hashlib

import pytest

from app.services.app_center.catalog import AppRecord, get_app_record, reset_registry_for_tests
from app.services.app_center.open_security import (
    AppOpenSecurityError,
    assert_machine_call_allowed,
    assert_session_capability_allowed,
    build_open_security_status,
    ip_allowed,
    is_open_security_configured,
    issue_or_rotate_app_secret,
    normalize_ip_allowlist,
    save_open_security_settings,
    verify_app_secret,
)

pytestmark = pytest.mark.no_infrastructure


def test_error_defaults_to_403():
    err = AppOpenSecurityError("capability_denied", "未开通")
    assert err.code == "capability_denied"
    assert err.message == "未开通"
    assert err.http_status == 403


def test_empty_allowlist_rejects_machine_call():
    with pytest.raises(AppOpenSecurityError) as ei:
        assert_machine_call_allowed(
            runtime_enabled=True,
            secret_hash_ok=True,
            allowlist=[],
            enabled_packs={"app.gate"},
            operation="app_center.gate",
            client_ip="1.2.3.4",
        )
    assert ei.value.code in {"ip_allowlist_empty", "ip_denied"}
    assert ei.value.http_status == 403


def test_blank_allowlist_entries_count_as_empty():
    with pytest.raises(AppOpenSecurityError) as ei:
        assert_machine_call_allowed(
            runtime_enabled=True,
            secret_hash_ok=True,
            allowlist=["", "  "],
            enabled_packs={"app.gate"},
            operation="app_center.gate",
            client_ip="127.0.0.1",
        )
    assert ei.value.code == "ip_allowlist_empty"


def test_localhost_explicitly_allowed():
    assert_machine_call_allowed(
        runtime_enabled=True,
        secret_hash_ok=True,
        allowlist=["127.0.0.1"],
        enabled_packs={"app.gate"},
        operation="app_center.gate",
        client_ip="127.0.0.1",
    )


def test_ipv6_loopback_explicitly_allowed():
    assert_machine_call_allowed(
        runtime_enabled=True,
        secret_hash_ok=True,
        allowlist=["::1"],
        enabled_packs=["app.invoke"],
        operation="app_center.invoke",
        client_ip="0:0:0:0:0:0:0:1",
    )


def test_ip_outside_allowlist_denied():
    with pytest.raises(AppOpenSecurityError) as ei:
        assert_machine_call_allowed(
            runtime_enabled=True,
            secret_hash_ok=True,
            allowlist=["10.0.0.8"],
            enabled_packs={"app.gate"},
            operation="app_center.gate",
            client_ip="10.0.0.9",
        )
    assert ei.value.code == "ip_denied"


def test_cidr_allows_address_in_range():
    assert ip_allowed("10.1.2.3", ["10.1.0.0/16"]) is True
    assert ip_allowed("10.2.0.1", ["10.1.0.0/16"]) is False
    assert_machine_call_allowed(
        runtime_enabled=True,
        secret_hash_ok=True,
        allowlist=["10.1.0.0/16"],
        enabled_packs={"app.catalog.read"},
        operation="app_center.catalog_read",
        client_ip="10.1.9.9",
    )


def test_runtime_disabled_blocks_machine_call():
    with pytest.raises(AppOpenSecurityError) as ei:
        assert_machine_call_allowed(
            runtime_enabled=False,
            secret_hash_ok=True,
            allowlist=["127.0.0.1"],
            enabled_packs={"app.gate"},
            operation="app_center.gate",
            client_ip="127.0.0.1",
        )
    assert ei.value.code == "runtime_disabled"


def test_bad_secret_blocks_machine_call():
    with pytest.raises(AppOpenSecurityError) as ei:
        assert_machine_call_allowed(
            runtime_enabled=True,
            secret_hash_ok=False,
            allowlist=["127.0.0.1"],
            enabled_packs={"app.gate"},
            operation="app_center.gate",
            client_ip="127.0.0.1",
        )
    assert ei.value.code == "secret_invalid"
    assert ei.value.http_status == 401


def test_machine_pack_not_enabled_denied():
    with pytest.raises(AppOpenSecurityError) as ei:
        assert_machine_call_allowed(
            runtime_enabled=True,
            secret_hash_ok=True,
            allowlist=["127.0.0.1"],
            enabled_packs=set(),
            operation="app_center.gate",
            client_ip="127.0.0.1",
        )
    assert ei.value.code == "capability_denied"


def test_session_path_skips_ip():
    assert_session_capability_allowed(
        runtime_enabled=True,
        enabled_packs={"app.gate"},
        operation="app_center.gate",
    )


def test_pack_not_enabled_denied():
    with pytest.raises(AppOpenSecurityError) as ei:
        assert_session_capability_allowed(
            runtime_enabled=True,
            enabled_packs=set(),
            operation="app_center.gate",
        )
    assert ei.value.code == "capability_denied"


def test_session_runtime_disabled():
    with pytest.raises(AppOpenSecurityError) as ei:
        assert_session_capability_allowed(
            runtime_enabled=False,
            enabled_packs={"app.gate"},
            operation="app_center.gate",
        )
    assert ei.value.code == "runtime_disabled"


def test_unknown_operation_denied():
    with pytest.raises(AppOpenSecurityError) as ei:
        assert_session_capability_allowed(
            runtime_enabled=True,
            enabled_packs={"app.gate"},
            operation="app_center.not_a_pack",
        )
    assert ei.value.code == "capability_denied"


def test_normalize_ip_allowlist_canonicalizes():
    assert normalize_ip_allowlist(
        ["  127.0.0.1 ", "", "127.0.0.1", "0:0:0:0:0:0:0:1", "10.1.2.3/16"]
    ) == ["127.0.0.1", "::1", "10.1.0.0/16"]


def test_normalize_rejects_invalid_entry():
    with pytest.raises(AppOpenSecurityError) as ei:
        normalize_ip_allowlist(["127.0.0.1", "not-an-ip"])
    assert ei.value.code == "invalid_ip"
    assert ei.value.http_status == 400


def test_is_open_security_configured():
    assert is_open_security_configured(has_secret=True, enabled_packs=[]) is True
    assert is_open_security_configured(has_secret=False, enabled_packs={"app.gate"}) is True
    assert is_open_security_configured(has_secret=False, enabled_packs=[]) is False
    assert is_open_security_configured(has_secret=False, enabled_packs=None) is False


def test_verify_app_secret_matches_platform_hash(monkeypatch):
    class _Mgr:
        def hash_api_key(self, api_key: str) -> str:
            return "hashed-" + api_key

    monkeypatch.setattr(
        "app.services.app_center.open_security.get_api_key_manager",
        lambda: _Mgr(),
    )
    assert verify_app_secret("plain-secret", "hashed-plain-secret") is True
    assert verify_app_secret("plain-secret", "other") is False
    assert verify_app_secret("", "hashed-") is False
    assert verify_app_secret("plain-secret", "") is False


def test_verify_app_secret_matches_real_sha256():
    from app.utils.encryption import get_api_key_manager

    plain = "app-secret-once"
    digest = hashlib.sha256(plain.encode()).hexdigest()
    assert get_api_key_manager().hash_api_key(plain) == digest
    assert verify_app_secret(plain, digest) is True
    assert verify_app_secret(plain, "0" * 64) is False


@pytest.fixture
def _restore_registry():
    import app.services.app_center.catalog as catalog_mod

    snap = (
        catalog_mod._FORCE_MEMORY_ONLY,
        catalog_mod._RUNTIME_LOADED,
        dict(catalog_mod._APP_REGISTRY),
    )
    reset_registry_for_tests()
    yield
    catalog_mod._FORCE_MEMORY_ONLY = snap[0]
    catalog_mod._RUNTIME_LOADED = snap[1]
    catalog_mod._APP_REGISTRY = snap[2]


def _sample_app(app_id: str = "expense") -> AppRecord:
    return AppRecord(
        app_id=app_id,
        name="费用分析",
        path="/dashboard/apps/expense",
        runtime_enabled=True,
        listing_status="published",
    )


def test_security_complete_needs_secret_allowlist_and_one_pack():
    empty = build_open_security_status(_sample_app())
    assert empty["security_complete"] is False
    assert empty["has_secret"] is False
    ready = build_open_security_status(
        AppRecord(
            app_id="expense",
            name="费用分析",
            path="/dashboard/apps/expense",
            runtime_enabled=False,
            has_app_secret=True,
            app_secret_prefix="nzi_abcd",
            open_capability_packs=("app.gate",),
            app_ip_allowlist=("127.0.0.1",),
        )
    )
    assert ready["security_complete"] is True
    assert ready["runtime_enabled"] is False
    assert ready["capability_packs"] == ["app.gate"]
    assert "app_secret_hash" not in ready
    missing_ip = build_open_security_status(
        AppRecord(
            app_id="expense",
            name="费用分析",
            path="/dashboard/apps/expense",
            runtime_enabled=True,
            has_app_secret=True,
            open_capability_packs=("app.gate",),
            app_ip_allowlist=(),
        )
    )
    assert missing_ip["security_complete"] is False


@pytest.mark.asyncio
async def test_issue_or_rotate_stores_hash_prefix_and_refreshes_registry(monkeypatch, _restore_registry):
    stored: list[dict] = []

    async def _update(app_id, **fields):
        stored.append({"app_id": app_id, **fields})
        return AppRecord(
            app_id=app_id,
            name="费用分析",
            path="/dashboard/apps/expense",
            runtime_enabled=True,
            has_app_secret=bool(fields.get("app_secret_hash")),
            app_secret_prefix=fields.get("app_secret_prefix"),
        )

    monkeypatch.setattr(
        "app.services.app_center.catalog_store.update_open_security_fields",
        _update,
    )
    plain = await issue_or_rotate_app_secret("expense")
    assert plain
    assert stored[-1]["app_secret_prefix"] == plain[:8]
    assert len(stored[-1]["app_secret_prefix"]) == 8
    assert verify_app_secret(plain, stored[-1]["app_secret_hash"]) is True
    assert "app_secret" not in stored[-1]
    assert get_app_record("expense") is not None
    assert get_app_record("expense").has_app_secret is True
    assert get_app_record("expense").app_secret_prefix == plain[:8]

    plain_again = await issue_or_rotate_app_secret("expense")
    assert plain_again != plain
    assert verify_app_secret(plain_again, stored[-1]["app_secret_hash"]) is True
    assert verify_app_secret(plain, stored[-1]["app_secret_hash"]) is False
    assert verify_app_secret(plain, stored[0]["app_secret_hash"]) is True


@pytest.mark.asyncio
async def test_issue_or_rotate_unknown_app(monkeypatch, _restore_registry):
    async def _missing(app_id, **fields):
        return None

    monkeypatch.setattr(
        "app.services.app_center.catalog_store.update_open_security_fields",
        _missing,
    )
    with pytest.raises(AppOpenSecurityError) as ei:
        await issue_or_rotate_app_secret("missing-app")
    assert ei.value.code == "unknown_app"
    assert ei.value.http_status == 404
    with pytest.raises(AppOpenSecurityError) as blank:
        await issue_or_rotate_app_secret("  ")
    assert blank.value.code == "unknown_app"


@pytest.mark.asyncio
async def test_save_open_security_normalizes_and_rejects_unknown(monkeypatch, _restore_registry):
    seen: list[dict] = []

    async def _update(app_id, **fields):
        seen.append(fields)
        return AppRecord(
            app_id=app_id,
            name="费用分析",
            path="/dashboard/apps/expense",
            runtime_enabled=True,
            open_capability_packs=tuple(fields.get("open_capability_packs") or ()),
            app_ip_allowlist=tuple(fields.get("app_ip_allowlist") or ()),
        )

    monkeypatch.setattr(
        "app.services.app_center.catalog_store.update_open_security_fields",
        _update,
    )
    saved = await save_open_security_settings(
        "expense",
        capability_packs=[" app.gate ", "app.gate", "app.invoke"],
        ip_allowlist=[" 10.1.2.3/16 ", "127.0.0.1"],
    )
    assert seen[-1]["open_capability_packs"] == ["app.gate", "app.invoke"]
    assert seen[-1]["app_ip_allowlist"] == ["10.1.0.0/16", "127.0.0.1"]
    assert "app_secret_hash" not in seen[-1]
    assert saved.open_capability_packs == ("app.gate", "app.invoke")

    with pytest.raises(AppOpenSecurityError) as bad_pack:
        await save_open_security_settings(
            "expense",
            capability_packs=["not.a.pack"],
            ip_allowlist=["127.0.0.1"],
        )
    assert bad_pack.value.code == "invalid_capability_pack"
    assert bad_pack.value.http_status == 400

    with pytest.raises(AppOpenSecurityError) as bad_ip:
        await save_open_security_settings(
            "expense",
            capability_packs=["app.gate"],
            ip_allowlist=["not-an-ip"],
        )
    assert bad_ip.value.code == "invalid_ip"


def test_core_wrapper_routes_machine_and_session():
    from app.core.app_open_access import assert_app_open_call

    assert_app_open_call(
        machine=False,
        runtime_enabled=True,
        enabled_packs={"event.publish"},
        operation="event.publish",
        allowlist=[],
        client_ip="8.8.8.8",
    )
    with pytest.raises(AppOpenSecurityError) as ei:
        assert_app_open_call(
            machine=True,
            runtime_enabled=True,
            secret_hash_ok=True,
            enabled_packs={"notify.test"},
            operation="notify.test",
            allowlist=[],
            client_ip="127.0.0.1",
        )
    assert ei.value.code == "ip_allowlist_empty"
