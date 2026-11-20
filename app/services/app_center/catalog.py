"""Phase 0 服务端 App 清单（与前端 catalog.id 对齐）。

完整 `app_catalog` 表与运营后台属 Phase 1；本期用代码内配置，便于接线最小集单测。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple


@dataclass(frozen=True)
class AppRecord:
    """稳定 App 登记。"""

    app_id: str
    name: str
    path: str
    runtime_enabled: bool
    """False = 运行停用：服务端拒绝该 app 的新执行。"""
    bound_agent_id: Optional[str] = None
    """通道②绑定的已发布 Agent id；未绑定时调用方应得到明确错误。"""


# 与 frontend/src/constants/appCenterCatalog.ts 的 id 对齐
_DEFAULT_APPS: Dict[str, AppRecord] = {
    "approval": AppRecord(
        app_id="approval",
        name="审批中心",
        path="/dashboard/apps/approval",
        runtime_enabled=True,
        bound_agent_id=None,
    ),
    "expense": AppRecord(
        app_id="expense",
        name="费用分析",
        path="/dashboard/apps/expense",
        runtime_enabled=True,
        bound_agent_id=None,
    ),
    "inbox-digest": AppRecord(
        app_id="inbox-digest",
        name="消息摘要",
        path="/dashboard/apps/inbox-digest",
        runtime_enabled=True,
        bound_agent_id=None,
    ),
    "ops-checklist": AppRecord(
        app_id="ops-checklist",
        name="运维检查单",
        path="/dashboard/apps/ops-checklist",
        runtime_enabled=True,
        bound_agent_id=None,
    ),
}

# 可被测试替换的登记表
_APP_REGISTRY: Dict[str, AppRecord] = dict(_DEFAULT_APPS)


def reset_registry_for_tests(records: Optional[Dict[str, AppRecord]] = None) -> None:
    """仅测试：重置或覆盖登记表。"""
    global _APP_REGISTRY
    _APP_REGISTRY = dict(records if records is not None else _DEFAULT_APPS)


def get_app_record(app_id: str) -> Optional[AppRecord]:
    key = (app_id or "").strip()
    if not key:
        return None
    return _APP_REGISTRY.get(key)


def list_app_records() -> Tuple[AppRecord, ...]:
    return tuple(_APP_REGISTRY[k] for k in sorted(_APP_REGISTRY))
