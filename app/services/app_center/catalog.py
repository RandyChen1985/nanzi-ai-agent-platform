"""Phase 0 服务端 App 清单（与前端 catalog.id 对齐）。

完整 `app_catalog` 表与运营后台属 Phase 1；本期用代码内配置 + 环境变量绑定 Agent。
运行停用状态持久化到 ``system_configs``（键 ``app_center.runtime_enabled_json``）。
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, replace
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

RUNTIME_CONFIG_KEY = "app_center.runtime_enabled_json"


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
    listing_status: str = "published"
    """draft | published | unpublished；目录发现态，与 runtime 分立。"""
    description: Optional[str] = None
    full_description: Optional[str] = None
    category: Optional[str] = None
    keywords: Tuple[str, ...] = ()
    capabilities: Tuple[str, ...] = ()
    icon: Optional[str] = None
    tone: Optional[str] = None
    publisher: Optional[str] = None
    permissions_hint: Optional[str] = None
    sort_order: int = 100
    app_type: str = "internal"
    external_url: Optional[str] = None
    bound_event_topics: Tuple[str, ...] = ()
    api_key_enabled: bool = False
    invoke_timeout_seconds: int = 25
    open_mode: str = "route"
    """route | tab | iframe。"""
    visibility_mode: str = "all"
    """all | dept | role。"""
    visibility_scope: Optional[str] = None
    sso_enabled: bool = True
    version_label: Optional[str] = None
    open_capability_packs: Tuple[str, ...] = ()
    """已开通能力包 code。默认空，表示未勾选。"""
    has_app_secret: bool = False
    """是否已签发 App 凭证。哈希本身不进入本结构。"""
    app_secret_prefix: Optional[str] = None
    """凭证展示前缀；无凭证时为 None。"""
    app_ip_allowlist: Tuple[str, ...] = ()
    """机器调用 IP/CIDR 白名单。空名单拒绝一切 App Key 调用。"""


# 与 frontend/src/constants/appCenterCatalog.ts 的 id 对齐（迁移未跑时的回退种子）
_DEFAULT_APPS: Dict[str, AppRecord] = {
    "approval": AppRecord(
        app_id="approval",
        name="智能审批中心",
        path="/dashboard/apps/approval",
        runtime_enabled=True,
        bound_agent_id=None,
        listing_status="published",
        description="人机结合待办分流 · 外链 picc 工作台",
        full_description=(
            "挂载于应用中心的智能审批场景 App（picc）。"
            "本期以独立 Vite 外链打开；SSO ticket 后置，需在 picc 侧配置门户 API Key 进入。"
        ),
        category="审批协作",
        keywords=("审批", "待办", "催办", "流转", "报销", "picc", "智能审批"),
        capabilities=("Agent", "事件"),
        icon="approval",
        tone="blue",
        publisher="平台内置",
        permissions_hint="打开后跳转 picc 外链；本期无 SSO，需在 picc 登录页配置门户 API Key。",
        sort_order=10,
        app_type="external",
        external_url=os.getenv("PICC_EXTERNAL_URL", "http://localhost:5188"),
        open_mode="tab",
        visibility_mode="all",
        sso_enabled=False,
    ),
    "expense": AppRecord(
        app_id="expense",
        name="费用分析",
        path="/dashboard/apps/expense",
        runtime_enabled=True,
        bound_agent_id=None,
        listing_status="published",
        sort_order=20,
    ),
    "inbox-digest": AppRecord(
        app_id="inbox-digest",
        name="消息摘要",
        path="/dashboard/apps/inbox-digest",
        runtime_enabled=True,
        bound_agent_id=None,
        listing_status="published",
        sort_order=30,
    ),
    "ops-checklist": AppRecord(
        app_id="ops-checklist",
        name="运维检查单",
        path="/dashboard/apps/ops-checklist",
        runtime_enabled=True,
        bound_agent_id=None,
        listing_status="published",
        sort_order=40,
    ),
    "platform-lab": AppRecord(
        app_id="platform-lab",
        name="平台能力验收台",
        path="/dashboard/apps/platform-lab",
        runtime_enabled=True,
        bound_agent_id=None,
        listing_status="published",
        description="矩阵试跑 · 跨域剧本 · 缺口可见 —— 验收平台能力 API",
        full_description=(
            "独立 Vite 应用，挂在应用中心为外链入口。"
            "打开时签发一次性 ticket，Lab 侧换票升门户会话后试跑真实 API。"
        ),
        category="平台工程",
        keywords=("验收", "Lab", "矩阵", "剧本", "SSO", "外链"),
        capabilities=("Agent", "事件", "API"),
        icon="tools",
        tone="slate",
        publisher="平台内置",
        permissions_hint="管理员可用；打开后经 ticket SSO 进入 Lab，无需二次密码登录。",
        sort_order=5,
        app_type="external",
        external_url=os.getenv("PLATFORM_LAB_EXTERNAL_URL", "http://localhost:5174/lab"),
        open_mode="tab",
        visibility_mode="all",
        sso_enabled=True,
        version_label="v0.1.0",
    ),
}

# 可被测试替换的登记表（DB 可用时以库为准；此处仅作降级种子）
_APP_REGISTRY: Dict[str, AppRecord] = dict(_DEFAULT_APPS)
_RUNTIME_LOADED = False
# 单测 reset_registry_for_tests 后强制走内存，避免本机开发库污染门禁断言
_FORCE_MEMORY_ONLY = False


def reset_registry_for_tests(records: Optional[Dict[str, AppRecord]] = None) -> None:
    """仅测试：重置或覆盖登记表。"""
    global _APP_REGISTRY, _RUNTIME_LOADED, _FORCE_MEMORY_ONLY
    _APP_REGISTRY = dict(records if records is not None else _DEFAULT_APPS)
    _RUNTIME_LOADED = True  # 测试不读库
    _FORCE_MEMORY_ONLY = True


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
    """同步读内存登记（测试 / DB 降级）。生产门禁请用 get_app_record_from_db。"""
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


def _record_from_cache_dict(data: Dict[str, Any]) -> AppRecord:
    """Redis catalog 缓存 dict → AppRecord。"""
    return AppRecord(
        app_id=str(data.get("app_id") or ""),
        name=str(data.get("name") or ""),
        path=str(data.get("path") or ""),
        runtime_enabled=bool(data.get("runtime_enabled", True)),
        bound_agent_id=(str(data["bound_agent_id"]).strip() or None)
        if data.get("bound_agent_id")
        else None,
        listing_status=str(data.get("listing_status") or "draft"),
        description=data.get("description"),
        full_description=data.get("full_description"),
        category=data.get("category"),
        keywords=tuple(data.get("keywords") or ()),
        capabilities=tuple(data.get("capabilities") or ()),
        icon=data.get("icon"),
        tone=data.get("tone"),
        publisher=data.get("publisher"),
        permissions_hint=data.get("permissions_hint"),
        sort_order=int(data.get("sort_order") or 100),
        app_type=str(data.get("app_type") or "internal"),
        external_url=(str(data["external_url"]).strip() or None) if data.get("external_url") else None,
        bound_event_topics=tuple(data.get("bound_event_topics") or ()),
        api_key_enabled=bool(data.get("api_key_enabled", False)),
        invoke_timeout_seconds=int(data.get("invoke_timeout_seconds") or 25),
        open_mode=str(data.get("open_mode") or "route"),
        visibility_mode=str(data.get("visibility_mode") or "all"),
        visibility_scope=(
            (str(data.get("visibility_scope")).strip() or None)
            if data.get("visibility_scope")
            else None
        ),
        sso_enabled=bool(data.get("sso_enabled", True)),
        version_label=(
            (str(data.get("version_label")).strip() or None)
            if data.get("version_label")
            else None
        ),
        open_capability_packs=tuple(str(x) for x in (data.get("open_capability_packs") or ())),
        has_app_secret=bool(data.get("has_app_secret", False)),
        app_secret_prefix=(
            (str(data.get("app_secret_prefix")).strip() or None)
            if data.get("app_secret_prefix")
            else None
        ),
        app_ip_allowlist=tuple(str(x) for x in (data.get("app_ip_allowlist") or ())),
    )


async def get_app_record_from_db(app_id: str) -> Optional[AppRecord]:
    """读库（Redis 短 TTL 缓存）；表不可用时回退内存种子。"""
    key = (app_id or "").strip()
    if not key:
        return None
    if _FORCE_MEMORY_ONLY:
        return get_app_record(key)
    try:
        from app.services.app_center.catalog_cache import get_cached_catalog_dict, set_cached_catalog_dict
        from app.services.app_center.catalog_store import (
            fetch_row_by_app_id,
            record_to_public_dict,
            row_to_record,
        )

        cached = await get_cached_catalog_dict(key)
        if cached is not None:
            rec = _record_from_cache_dict(cached)
            override = _env_bound_agent_id(key)
            if override:
                return replace(rec, bound_agent_id=override)
            return rec

        row = await fetch_row_by_app_id(key)
        if row is not None:
            rec = row_to_record(row)
            await set_cached_catalog_dict(key, record_to_public_dict(rec))
            override = _env_bound_agent_id(key)
            if override:
                return replace(rec, bound_agent_id=override)
            return rec
    except Exception as exc:  # noqa: BLE001
        logger.warning("app_center: get_app_record_from_db failed app_id=%s: %s", key, exc)
    return get_app_record(key)


def list_app_records() -> Tuple[AppRecord, ...]:
    keys = sorted(
        _APP_REGISTRY.keys(),
        key=lambda x: (_APP_REGISTRY[x].sort_order, x),
    )
    return tuple(r for k in keys if (r := get_app_record(k)) is not None)


def list_published_app_records() -> Tuple[AppRecord, ...]:
    """用户目录：仅已上架。"""
    return tuple(r for r in list_app_records() if r.listing_status == "published")


def set_listing_status(app_id: str, listing_status: str) -> Optional[AppRecord]:
    """同步改内存发现态（随后应 persist 到库）。"""
    key = (app_id or "").strip()
    if key not in _APP_REGISTRY:
        return None
    status = (listing_status or "").strip()
    if status not in ("draft", "published", "unpublished"):
        return None
    base = _APP_REGISTRY[key]
    _APP_REGISTRY[key] = replace(base, listing_status=status)
    return get_app_record(key)


#: Phase 0/1 最小权限码约定（ADR §11 #1 拍板）
APP_CENTER_OPEN_PERM = "element:app_center:open"
APP_CENTER_MANAGE_PERM = "element:app_center:manage"


def open_permission_code(app_id: str) -> str:
    """返回应用级可开权限码；未配置细分码时门禁仍可用全局码。"""
    return f"{APP_CENTER_OPEN_PERM}:{app_id.strip()}"


def set_runtime_enabled(app_id: str, enabled: bool) -> Optional[AppRecord]:
    """同步改内存登记（测试 / 调用方随后应 persist）。"""
    key = (app_id or "").strip()
    if key not in _APP_REGISTRY:
        return None
    base = _APP_REGISTRY[key]
    _APP_REGISTRY[key] = replace(base, runtime_enabled=bool(enabled))
    return get_app_record(key)


async def ensure_runtime_overrides_loaded() -> None:
    """优先从 ai_app_catalog 灌入内存；失败则保留种子，并兼容 system_configs 覆盖。"""
    global _RUNTIME_LOADED, _APP_REGISTRY, _FORCE_MEMORY_ONLY
    if _RUNTIME_LOADED:
        return
    try:
        from app.services.app_center.catalog_store import refresh_registry_from_db

        from_db = await refresh_registry_from_db()
        if from_db:
            _APP_REGISTRY = dict(from_db)
            _FORCE_MEMORY_ONLY = False
            _RUNTIME_LOADED = True
            return
    except Exception as exc:  # noqa: BLE001
        logger.warning("app_center: catalog DB load failed: %s", exc)

    try:
        from app.services.config_service import ConfigService

        raw = await ConfigService.get(RUNTIME_CONFIG_KEY, default="{}")
        data = json.loads(raw or "{}")
        if isinstance(data, dict):
            for k, v in data.items():
                app_id = str(k)
                base = _APP_REGISTRY.get(app_id)
                if base is not None:
                    _APP_REGISTRY[app_id] = replace(base, runtime_enabled=bool(v))
    except Exception as exc:  # noqa: BLE001
        logger.warning("app_center: load runtime overrides failed: %s", exc)
    _RUNTIME_LOADED = True


async def persist_runtime_enabled(
    app_id: str,
    enabled: bool,
    *,
    changed_by: str = "admin",
) -> Optional[AppRecord]:
    """运行停用/启用：写 ai_app_catalog，并双写 system_configs 兼容旧路径。"""
    await ensure_runtime_overrides_loaded()
    record = set_runtime_enabled(app_id, enabled)
    if record is None:
        return None
    try:
        from app.services.app_center.catalog_store import update_runtime_enabled

        db_rec = await update_runtime_enabled(app_id, enabled)
        if db_rec is not None:
            _APP_REGISTRY[app_id] = replace(
                _APP_REGISTRY.get(app_id, db_rec),
                runtime_enabled=bool(enabled),
                listing_status=db_rec.listing_status,
                bound_agent_id=db_rec.bound_agent_id,
            )
            record = get_app_record(app_id) or db_rec
    except Exception as exc:  # noqa: BLE001
        logger.error("app_center: persist runtime to DB failed: %s", exc, exc_info=True)
        raise

    payload = {
        k: bool(get_app_record(k).runtime_enabled)  # type: ignore[union-attr]
        for k in _APP_REGISTRY
        if get_app_record(k) is not None
    }
    try:
        from app.services.config_service import ConfigService

        await ConfigService.set_config(
            RUNTIME_CONFIG_KEY,
            json.dumps(payload, ensure_ascii=False, sort_keys=True),
            description="应用中心各 app 运行停用开关（JSON，兼容）",
            category="app_center",
            changed_by=changed_by,
            change_reason=f"runtime_enabled[{app_id}]={enabled}",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("app_center: dual-write system_configs failed: %s", exc)
    return record


async def persist_listing_status(
    app_id: str,
    listing_status: str,
) -> Optional[AppRecord]:
    """目录上架/下架（不影响 runtime_enabled）。"""
    await ensure_runtime_overrides_loaded()
    record = set_listing_status(app_id, listing_status)
    if record is None:
        return None
    from app.services.app_center.catalog_store import update_listing_status

    db_rec = await update_listing_status(app_id, listing_status)
    if db_rec is None:
        return None
    _APP_REGISTRY[app_id] = db_rec
    return get_app_record(app_id)


def set_bound_agent(app_id: str, bound_agent_id: Optional[str]) -> Optional[AppRecord]:
    key = (app_id or "").strip()
    if key not in _APP_REGISTRY:
        return None
    value = (bound_agent_id or "").strip() or None
    base = _APP_REGISTRY[key]
    _APP_REGISTRY[key] = replace(base, bound_agent_id=value)
    return get_app_record(key)


async def persist_bound_agent(
    app_id: str,
    bound_agent_id: Optional[str],
) -> Optional[AppRecord]:
    """管理台绑定/解绑通道② Agent（写库）。"""
    await ensure_runtime_overrides_loaded()
    record = set_bound_agent(app_id, bound_agent_id)
    if record is None:
        return None
    from app.services.app_center.catalog_store import update_bound_agent

    db_rec = await update_bound_agent(app_id, bound_agent_id)
    if db_rec is None:
        return None
    _APP_REGISTRY[app_id] = db_rec
    return get_app_record(app_id)


async def create_app(
    *,
    app_id: str,
    name: str,
    path: str,
    listing_status: str = "draft",
    runtime_enabled: bool = True,
    description: Optional[str] = None,
    full_description: Optional[str] = None,
    category: Optional[str] = None,
    keywords: Optional[Tuple[str, ...]] = None,
    capabilities: Optional[Tuple[str, ...]] = None,
    icon: Optional[str] = None,
    tone: Optional[str] = None,
    publisher: Optional[str] = None,
    permissions_hint: Optional[str] = None,
    sort_order: int = 100,
    bound_agent_id: Optional[str] = None,
    app_type: str = "internal",
    external_url: Optional[str] = None,
    bound_event_topics: Optional[Tuple[str, ...]] = None,
    api_key_enabled: bool = False,
    invoke_timeout_seconds: Optional[int] = None,
    open_mode: str = "route",
    visibility_mode: str = "all",
    visibility_scope: Optional[str] = None,
    sso_enabled: bool = True,
    version_label: Optional[str] = None,
) -> AppRecord:
    """新建登记行并刷新内存登记表。"""
    await ensure_runtime_overrides_loaded()
    key = (app_id or "").strip()
    if get_app_record(key) is not None:
        raise ValueError("conflict")
    from app.services.app_center.catalog_store import insert_catalog_row

    db_rec = await insert_catalog_row(
        app_id=key,
        name=name,
        path=path,
        listing_status=listing_status,
        runtime_enabled=runtime_enabled,
        description=description,
        full_description=full_description,
        category=category,
        keywords=keywords,
        capabilities=capabilities,
        icon=icon,
        tone=tone,
        publisher=publisher,
        permissions_hint=permissions_hint,
        sort_order=sort_order,
        bound_agent_id=bound_agent_id,
        app_type=app_type,
        external_url=external_url,
        bound_event_topics=bound_event_topics,
        api_key_enabled=api_key_enabled,
        invoke_timeout_seconds=invoke_timeout_seconds,
        open_mode=open_mode,
        visibility_mode=visibility_mode,
        visibility_scope=visibility_scope,
        sso_enabled=sso_enabled,
        version_label=version_label,
    )
    _APP_REGISTRY[key] = db_rec
    return get_app_record(key) or db_rec


async def persist_open_security_fields(app_id: str, **fields: Any) -> Optional[AppRecord]:
    """写开放安全列并刷新内存登记。未命中行返回 None，不把哈希放进登记表。"""
    await ensure_runtime_overrides_loaded()
    key = (app_id or "").strip()
    if not key:
        return None
    from app.services.app_center.catalog_store import update_open_security_fields

    db_rec = await update_open_security_fields(key, **fields)
    if db_rec is None:
        return None
    _APP_REGISTRY[key] = db_rec
    return get_app_record(key) or db_rec


async def persist_meta_fields(
    app_id: str,
    *,
    patches: Dict[str, Any],
) -> Optional[AppRecord]:
    """管理台修改展示/元数据字段（写库 + 内存）。"""
    await ensure_runtime_overrides_loaded()
    key = (app_id or "").strip()
    if get_app_record(key) is None:
        return None
    from app.services.app_center.catalog_store import update_meta_fields

    db_rec = await update_meta_fields(key, **patches)
    if db_rec is None:
        return None
    _APP_REGISTRY[key] = db_rec
    return get_app_record(key) or db_rec
