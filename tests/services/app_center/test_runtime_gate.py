"""应用中心 P0-0b 运行门禁单测。"""

from __future__ import annotations

import pytest

from app.services.app_center.catalog import (
    APP_CENTER_OPEN_PERM,
    AppRecord,
    reset_registry_for_tests,
    set_runtime_enabled,
)
from app.services.app_center.runtime import (
    AppCenterGateError,
    assert_app_callable,
    assert_app_callable_async,
    enrich_user_app_permissions,
    user_can_open_app,
)

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _restore_registry(monkeypatch):
    # 本机 .env 常配 APP_CENTER_EXPENSE_AGENT_ID，会盖住登记表绑定，单测需隔离。
    monkeypatch.delenv("APP_CENTER_EXPENSE_AGENT_ID", raising=False)
    monkeypatch.delenv("APP_CENTER_BOUND_AGENT_EXPENSE", raising=False)
    monkeypatch.setattr(
        "app.core.config.settings.APP_CENTER_EXPENSE_AGENT_ID",
        None,
        raising=False,
    )
    reset_registry_for_tests()
    yield
    reset_registry_for_tests()


def test_unknown_app_id_raises_404():
    with pytest.raises(AppCenterGateError) as ei:
        assert_app_callable({"user_id": 7}, "no-such-app")
    assert ei.value.code == "unknown_app"
    assert ei.value.http_status == 404


def test_missing_user_raises_401():
    with pytest.raises(AppCenterGateError) as ei:
        assert_app_callable(None, "expense")
    assert ei.value.code == "unauthenticated"
    assert ei.value.http_status == 401


def test_user_id_zero_treated_as_unauthenticated():
    with pytest.raises(AppCenterGateError) as ei:
        assert_app_callable({"user_id": 0}, "expense")
    assert ei.value.code == "unauthenticated"


def test_runtime_disabled_rejects_new_execution():
    reset_registry_for_tests(
        {
            "expense": AppRecord(
                app_id="expense",
                name="费用分析",
                path="/dashboard/apps/expense",
                runtime_enabled=False,
                bound_agent_id="agent-1",
            )
        }
    )
    with pytest.raises(AppCenterGateError) as ei:
        assert_app_callable({"user_id": 7}, "expense")
    assert ei.value.code == "runtime_disabled"
    assert ei.value.http_status == 403


def test_enabled_app_passes_for_logged_in_user():
    record = assert_app_callable({"user_id": 7}, "expense")
    assert record.app_id == "expense"
    assert record.runtime_enabled is True


def test_require_agent_binding_when_unbound():
    with pytest.raises(AppCenterGateError) as ei:
        assert_app_callable(
            {"user_id": 7},
            "expense",
            require_agent_binding=True,
        )
    assert ei.value.code == "agent_unbound"
    assert ei.value.http_status == 409


def test_require_agent_binding_when_bound():
    reset_registry_for_tests(
        {
            "expense": AppRecord(
                app_id="expense",
                name="费用分析",
                path="/dashboard/apps/expense",
                runtime_enabled=True,
                bound_agent_id="agt_published_1",
            )
        }
    )
    record = assert_app_callable(
        {"user_id": 7},
        "expense",
        require_agent_binding=True,
    )
    assert record.bound_agent_id == "agt_published_1"


def test_env_override_binds_expense_agent(monkeypatch):
    monkeypatch.setenv("APP_CENTER_EXPENSE_AGENT_ID", "agt_from_env")
    reset_registry_for_tests()
    record = assert_app_callable(
        {"user_id": 7},
        "expense",
        require_agent_binding=True,
    )
    assert record.bound_agent_id == "agt_from_env"


def test_set_runtime_enabled_toggles_gate():
    """D6 最小：管理员可切换运行停用。"""
    assert assert_app_callable({"user_id": 7}, "expense").runtime_enabled is True
    updated = set_runtime_enabled("expense", False)
    assert updated is not None
    assert updated.runtime_enabled is False
    with pytest.raises(AppCenterGateError) as ei:
        assert_app_callable({"user_id": 7}, "expense")
    assert ei.value.code == "runtime_disabled"
    set_runtime_enabled("expense", True)
    assert assert_app_callable({"user_id": 7}, "expense").runtime_enabled is True


def test_open_permission_required_when_permissions_present():
    """D5 最小：带 permissions 时须有 element:app_center:open*。"""
    with pytest.raises(AppCenterGateError) as ei:
        assert_app_callable(
            {"user_id": 7, "permissions": ["menu:app_center"]},
            "expense",
        )
    assert ei.value.code == "open_denied"

    record = assert_app_callable(
        {"user_id": 7, "permissions": [APP_CENTER_OPEN_PERM]},
        "expense",
    )
    assert record.app_id == "expense"

    record2 = assert_app_callable(
        {"user_id": 7, "permissions": [f"{APP_CENTER_OPEN_PERM}:expense"]},
        "expense",
    )
    assert record2.app_id == "expense"


def test_user_can_open_app_for_catalog_filter():
    assert user_can_open_app({"user_id": 1, "role": "admin"}, "expense") is True
    assert user_can_open_app({"user_id": 7}, "expense") is True  # 无 permissions 不拦
    assert (
        user_can_open_app({"user_id": 7, "permissions": ["menu:app_center"]}, "expense")
        is False
    )
    assert (
        user_can_open_app(
            {"user_id": 7, "permissions": [APP_CENTER_OPEN_PERM]},
            "expense",
        )
        is True
    )


@pytest.mark.asyncio
async def test_db_read_reflects_runtime_change(monkeypatch):
    """内存 enabled、DB disabled 时 async 门禁以库为准。"""
    reset_registry_for_tests(
        {
            "expense": AppRecord(
                app_id="expense",
                name="费用分析",
                path="/dashboard/apps/expense",
                runtime_enabled=True,
                bound_agent_id="agt_demo",
                listing_status="published",
            )
        }
    )

    async def _db_disabled(app_id: str):
        assert app_id == "expense"
        return AppRecord(
            app_id="expense",
            name="费用分析",
            path="/dashboard/apps/expense",
            runtime_enabled=False,
            bound_agent_id="agt_demo",
            listing_status="published",
        )

    monkeypatch.setattr(
        "app.services.app_center.runtime.get_app_record_from_db",
        _db_disabled,
    )
    with pytest.raises(AppCenterGateError) as ei:
        await assert_app_callable_async({"user_id": 7}, "expense")
    assert ei.value.code == "runtime_disabled"


@pytest.mark.asyncio
async def test_enrich_failure_does_not_block(monkeypatch):
    """权限 DB 异常时不写 permissions=[]，门禁不应 open_denied。"""
    class _BoomSvc:
        def __init__(self, *_a, **_k):
            pass

        async def get_user_permissions(self, *_a, **_k):
            raise RuntimeError("db down")

    class _Sess:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

    monkeypatch.setattr("app.core.orm.AsyncSessionLocal", lambda: _Sess())
    monkeypatch.setattr("app.services.permission_service.PermissionService", _BoomSvc)
    enriched = await enrich_user_app_permissions({"user_id": 7})
    assert enriched is not None
    assert "permissions" not in enriched
    record = assert_app_callable(enriched, "expense")
    assert record.app_id == "expense"


def test_enrich_empty_permissions_still_blocks():
    with pytest.raises(AppCenterGateError) as ei:
        assert_app_callable({"user_id": 7, "permissions": []}, "expense")
    assert ei.value.code == "open_denied"
