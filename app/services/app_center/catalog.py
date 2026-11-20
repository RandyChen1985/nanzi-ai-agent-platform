"""Phase 0 服务端 App 清单（与前端 catalog.id 对齐）。

完整 `app_catalog` 表与运营后台属 Phase 1；本期用代码内配置 + 环境变量绑定 Agent。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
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


def _env_bound_agent_id(app_id: str) -> Optional[str]:
    """从环境 / Settings 解析绑定 Agent（不入库，便于各环境配置）。"""
    key_suffix = app_id.strip().upper().replace("-", "_")
    candidates = [
        f"APP_CENTER_{key_suffix}_AGENT_ID",
        f"APP_CENTER_BOUND_AGENT_{key_suffix}",
    ]
    for env_key in candidates:
        raw = (os.environ.get(env_key) or "").strip()
        if raw:
            return raw
    if app_id == "expense":
        try:
            from app.core.config import settings

            value = getattr(settings, "APP_CENTER_EXPENSE_AGENT_ID", None)
            if value and str(value).strip():
                return str(value).strip()
        except Exception:
            pass
    return None


def get_app_record(app_id: str) -> Optional[AppRecord]:
    key = (app_id or "").strip()
    if not key:
        return None
    base = _APP_REGISTRY.get(key)
    if base is None:
        return None
    override = _env_bound_agent_id(key)
    if override:
        return replace(base, bound_agent_id=override)
    return base


def list_app_records() -> Tuple[AppRecord, ...]:
    return tuple(
        get_app_record(k)  # type: ignore[misc]
        for k in sorted(_APP_REGISTRY)
        if get_app_record(k) is not None
    )


#: Phase 0/1 最小权限码约定（ADR §11 #1 拍板）
#: - 可见：菜单 ``menu:app_center``（已有）
#: - 可开/可调用：``element:app_center:open``（全局）或 ``element:app_center:open:{app_id}``
APP_CENTER_OPEN_PERM = "element:app_center:open"


def open_permission_code(app_id: str) -> str:
    """返回应用级可开权限码；未配置细分码时门禁仍可用全局码。"""
    return f"{APP_CENTER_OPEN_PERM}:{app_id.strip()}"


def set_runtime_enabled(app_id: str, enabled: bool) -> Optional[AppRecord]:
    """运行停用/启用（D6 最小）：改内存登记表，不入库（Phase 1 再进 app_catalog）。"""
    key = (app_id or "").strip()
    base = _APP_REGISTRY.get(key)
    if base is None:
        return None
    updated = replace(base, runtime_enabled=bool(enabled))
    _APP_REGISTRY[key] = updated
    return get_app_record(key)
