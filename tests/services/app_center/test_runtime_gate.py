"""应用中心 P0-0b 运行门禁单测。"""

from __future__ import annotations

import pytest

from app.services.app_center.catalog import (
    APP_CENTER_OPEN_PERM,
    AppRecord,
    reset_registry_for_tests,
    set_runtime_enabled,
)
from app.services.app_center.runtime import AppCenterGateError, assert_app_callable

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _restore_registry():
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
