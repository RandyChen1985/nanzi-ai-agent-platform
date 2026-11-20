"""应用中心：场景 App 登记、运行门禁与通道②调用。"""

from app.services.app_center.catalog import (
    APP_CENTER_OPEN_PERM,
    AppRecord,
    get_app_record,
    list_app_records,
    open_permission_code,
    set_runtime_enabled,
)
from app.services.app_center.invoke import invoke_app_channel2
from app.services.app_center.runtime import (
    AppCenterGateError,
    assert_app_callable,
    describe_app_for_user,
)

__all__ = [
    "APP_CENTER_OPEN_PERM",
    "AppRecord",
    "AppCenterGateError",
    "assert_app_callable",
    "describe_app_for_user",
    "get_app_record",
    "invoke_app_channel2",
    "list_app_records",
    "open_permission_code",
    "set_runtime_enabled",
]
