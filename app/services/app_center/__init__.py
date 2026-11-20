"""应用中心：场景 App 登记与运行门禁（ADR P0-0b）。"""

from app.services.app_center.catalog import AppRecord, get_app_record, list_app_records
from app.services.app_center.runtime import (
    AppCenterGateError,
    assert_app_callable,
    describe_app_for_user,
)

__all__ = [
    "AppRecord",
    "AppCenterGateError",
    "assert_app_callable",
    "describe_app_for_user",
    "get_app_record",
    "list_app_records",
]
