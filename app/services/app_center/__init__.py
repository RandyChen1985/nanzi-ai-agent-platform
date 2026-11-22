"""应用中心：场景 App 登记、运行门禁与通道②调用。"""

from app.models.app_execution import AppExecution  # noqa: F401 — ORM 映射注册

from app.services.app_center.catalog import (
    APP_CENTER_MANAGE_PERM,
    APP_CENTER_OPEN_PERM,
    AppRecord,
    get_app_record,
    get_app_record_from_db,
    list_app_records,
    list_published_app_records,
    open_permission_code,
    persist_bound_agent,
    persist_listing_status,
    persist_runtime_enabled,
    set_listing_status,
    set_runtime_enabled,
)
from app.services.app_center.invoke import get_invoke_outcome, invoke_app_channel2
from app.services.app_center.runtime import (
    AppCenterGateError,
    assert_app_callable,
    assert_app_callable_async,
    describe_app_for_user,
    describe_app_for_user_async,
    enrich_user_app_permissions,
    user_can_open_app,
)
from app.services.app_center.status_badge import compute_status_badge

__all__ = [
    "APP_CENTER_MANAGE_PERM",
    "APP_CENTER_OPEN_PERM",
    "AppRecord",
    "AppCenterGateError",
    "assert_app_callable",
    "assert_app_callable_async",
    "compute_status_badge",
    "describe_app_for_user",
    "describe_app_for_user_async",
    "enrich_user_app_permissions",
    "get_app_record",
    "get_app_record_from_db",
    "get_invoke_outcome",
    "invoke_app_channel2",
    "user_can_open_app",
    "list_app_records",
    "list_published_app_records",
    "open_permission_code",
    "persist_bound_agent",
    "persist_listing_status",
    "persist_runtime_enabled",
    "set_listing_status",
    "set_runtime_enabled",
]
