"""Phase 1：从 ``ai_app_catalog`` 读写登记（发现态 / 运行态分立）。"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.models.app_catalog import (
    APP_TYPES,
    LISTING_STATUSES,
    OPEN_MODES,
    VISIBILITY_MODES,
    AppCatalogEntry,
)
from app.models.app_execution import AppExecution
from app.services.app_center.catalog import AppRecord

logger = logging.getLogger(__name__)


def _naive_utc_now() -> datetime:
    """naive UTC，与 DateTime 列约定一致（替代 datetime.utcnow）。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def row_to_record(row: AppCatalogEntry) -> AppRecord:
    return AppRecord(
        app_id=str(row.app_id),
        name=str(row.name),
        path=str(row.path),
        runtime_enabled=bool(row.runtime_enabled),
        bound_agent_id=(str(row.bound_agent_id).strip() or None) if row.bound_agent_id else None,
        listing_status=str(row.listing_status or "draft"),
        description=row.description,
        full_description=row.full_description,
        category=row.category,
        keywords=_parse_json_list(row.keywords_json),
        capabilities=_parse_json_list(row.capabilities_json),
        icon=row.icon,
        tone=row.tone,
        publisher=row.publisher,
        permissions_hint=row.permissions_hint,
        app_type=str(getattr(row, "app_type", None) or "internal"),
        external_url=(str(row.external_url).strip() or None) if getattr(row, "external_url", None) else None,
        bound_event_topics=_parse_json_list(getattr(row, "bound_event_topics", None)),
        api_key_enabled=bool(getattr(row, "api_key_enabled", False)),
        invoke_timeout_seconds=int(getattr(row, "invoke_timeout_seconds", None) or 25),
        open_mode=str(getattr(row, "open_mode", None) or "route"),
        visibility_mode=str(getattr(row, "visibility_mode", None) or "all"),
        visibility_scope=(
            (str(row.visibility_scope).strip() or None)
            if getattr(row, "visibility_scope", None)
            else None
        ),
        sso_enabled=bool(getattr(row, "sso_enabled", True)),
        version_label=(
            (str(row.version_label).strip() or None)
            if getattr(row, "version_label", None)
            else None
        ),
        open_capability_packs=_parse_json_list(getattr(row, "open_capability_packs_json", None)),
        has_app_secret=bool(str(getattr(row, "app_secret_hash", None) or "").strip()),
        app_secret_prefix=(
            (str(getattr(row, "app_secret_prefix", None)).strip()[:16] or None)
            if getattr(row, "app_secret_prefix", None)
            else None
        ),
        app_ip_allowlist=_parse_json_list(getattr(row, "app_ip_allowlist_json", None)),
        sort_order=int(row.sort_order or 100),
    )


def _parse_json_list(raw: Any) -> tuple:
    if isinstance(raw, (list, tuple)):
        return tuple(str(x) for x in raw)
    if not raw or not isinstance(raw, str):
        return ()
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return tuple(str(x) for x in data)
    except Exception:  # noqa: BLE001
        pass
    return ()


def record_to_public_dict(record: AppRecord) -> Dict[str, Any]:
    """用户目录 / 管理列表共用字段。不含 ``app_secret_hash``。"""
    return {
        "app_id": record.app_id,
        "name": record.name,
        "path": record.path,
        "runtime_enabled": record.runtime_enabled,
        "bound_agent_id": record.bound_agent_id,
        "listing_status": record.listing_status,
        "description": record.description,
        "full_description": record.full_description,
        "category": record.category,
        "keywords": list(record.keywords or ()),
        "capabilities": list(record.capabilities or ()),
        "icon": record.icon,
        "tone": record.tone,
        "publisher": record.publisher,
        "permissions_hint": record.permissions_hint,
        "app_type": record.app_type,
        "external_url": record.external_url,
        "bound_event_topics": list(record.bound_event_topics or ()),
        "api_key_enabled": record.api_key_enabled,
        "invoke_timeout_seconds": record.invoke_timeout_seconds,
        "open_mode": record.open_mode,
        "visibility_mode": record.visibility_mode,
        "visibility_scope": record.visibility_scope,
        "sso_enabled": record.sso_enabled,
        "version_label": record.version_label,
        "open_capability_packs": list(record.open_capability_packs or ()),
        "has_app_secret": bool(record.has_app_secret),
        "app_secret_prefix": record.app_secret_prefix,
        "app_ip_allowlist": list(record.app_ip_allowlist or ()),
        "sort_order": record.sort_order,
    }


async def fetch_all_rows() -> List[AppCatalogEntry]:
    from app.core.orm import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(AppCatalogEntry).order_by(AppCatalogEntry.sort_order, AppCatalogEntry.app_id)
        )
        return list(result.scalars().all())


async def fetch_row_by_app_id(app_id: str) -> Optional[AppCatalogEntry]:
    """按 app_id 读单行；无行返回 None。表异常时抛给调用方决定降级。"""
    key = (app_id or "").strip()
    if not key:
        return None
    from app.core.orm import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        result = await db.execute(select(AppCatalogEntry).where(AppCatalogEntry.app_id == key))
        return result.scalar_one_or_none()


async def refresh_registry_from_db() -> Dict[str, AppRecord]:
    """拉取全表；表不存在或失败时返回空 dict（调用方保留内存种子）。"""
    try:
        rows = await fetch_all_rows()
    except Exception as exc:  # noqa: BLE001
        logger.warning("app_center: load ai_app_catalog failed: %s", exc)
        return {}
    out: Dict[str, AppRecord] = {}
    for row in rows:
        rec = row_to_record(row)
        out[rec.app_id] = rec
    return out


async def update_runtime_enabled(app_id: str, enabled: bool) -> Optional[AppRecord]:
    return await _update_fields(app_id, runtime_enabled=bool(enabled))


async def update_listing_status(app_id: str, listing_status: str) -> Optional[AppRecord]:
    status = (listing_status or "").strip()
    if status not in LISTING_STATUSES:
        raise ValueError(f"invalid listing_status: {listing_status}")
    return await _update_fields(app_id, listing_status=status)


async def update_bound_agent(app_id: str, bound_agent_id: Optional[str]) -> Optional[AppRecord]:
    value = (bound_agent_id or "").strip() or None
    return await _update_fields(app_id, bound_agent_id=value)


async def _update_fields(app_id: str, **fields: Any) -> Optional[AppRecord]:
    key = (app_id or "").strip()
    if not key or not fields:
        return None
    from app.core.orm import AsyncSessionLocal

    fields = dict(fields)
    fields["updated_at"] = _naive_utc_now()
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            update(AppCatalogEntry).where(AppCatalogEntry.app_id == key).values(**fields)
        )
        if result.rowcount == 0:
            await db.rollback()
            return None
        await db.commit()
        again = await db.execute(select(AppCatalogEntry).where(AppCatalogEntry.app_id == key))
        row = again.scalar_one_or_none()
        record = row_to_record(row) if row is not None else None
    try:
        from app.services.app_center.catalog_cache import invalidate_catalog_cache

        await invalidate_catalog_cache(key)
    except Exception:  # noqa: BLE001
        pass
    return record


def filter_published(records: Sequence[AppRecord]) -> tuple:
    return tuple(r for r in records if r.listing_status == "published")


def _json_list(values: Optional[Sequence[str]]) -> Optional[str]:
    if not values:
        return None
    return json.dumps([str(v) for v in values], ensure_ascii=False)


def _json_string_list(values: Any, field: str) -> str:
    """显式写入的列表，空列表落 ``[]``（与「从未配置」的 NULL 区分）。"""
    if values is None:
        values = []
    if isinstance(values, str) or not isinstance(values, (list, tuple)):
        raise ValueError(f"{field} must be a list")
    cleaned = [str(item).strip() for item in values if str(item).strip()]
    return json.dumps(cleaned, ensure_ascii=False)


class _Unset:
    pass


_UNSET = _Unset()


def build_open_security_updates(
    *,
    open_capability_packs: Any = _UNSET,
    app_ip_allowlist: Any = _UNSET,
    app_secret_hash: Any = _UNSET,
    app_secret_prefix: Any = _UNSET,
) -> Dict[str, Any]:
    """把开放安全入参收成列补丁。未传入的参数不出现在结果里。

    哈希只写 ``app_secret_hash``，不进对外字段。
    """
    patches: Dict[str, Any] = {}
    if open_capability_packs is not _UNSET:
        patches["open_capability_packs_json"] = _json_string_list(
            open_capability_packs, "open_capability_packs"
        )
    if app_ip_allowlist is not _UNSET:
        patches["app_ip_allowlist_json"] = _json_string_list(app_ip_allowlist, "app_ip_allowlist")
    if app_secret_hash is not _UNSET:
        raw = "" if app_secret_hash is None else str(app_secret_hash).strip()
        patches["app_secret_hash"] = raw or None
    if app_secret_prefix is not _UNSET:
        raw = "" if app_secret_prefix is None else str(app_secret_prefix).strip()
        patches["app_secret_prefix"] = (raw[:16] or None) if raw else None
    return patches


_META_PATCH_KEYS = frozenset(
    {
        "name",
        "description",
        "full_description",
        "category",
        "icon",
        "tone",
        "publisher",
        "permissions_hint",
        "sort_order",
        "path",
        "external_url",
        "app_type",
        "open_mode",
        "visibility_mode",
        "visibility_scope",
        "sso_enabled",
        "version_label",
    }
)


async def insert_catalog_row(
    *,
    app_id: str,
    name: str,
    path: str,
    listing_status: str = "draft",
    runtime_enabled: bool = True,
    description: Optional[str] = None,
    full_description: Optional[str] = None,
    category: Optional[str] = None,
    keywords: Optional[Sequence[str]] = None,
    capabilities: Optional[Sequence[str]] = None,
    icon: Optional[str] = None,
    tone: Optional[str] = None,
    publisher: Optional[str] = None,
    permissions_hint: Optional[str] = None,
    sort_order: int = 100,
    bound_agent_id: Optional[str] = None,
    app_type: str = "internal",
    external_url: Optional[str] = None,
    bound_event_topics: Optional[Sequence[str]] = None,
    api_key_enabled: bool = False,
    invoke_timeout_seconds: Optional[int] = None,
    open_mode: str = "route",
    visibility_mode: str = "all",
    visibility_scope: Optional[str] = None,
    sso_enabled: bool = True,
    version_label: Optional[str] = None,
) -> AppRecord:
    """插入新 catalog 行；唯一冲突抛 IntegrityError。"""
    key = (app_id or "").strip()
    atype = (app_type or "internal").strip() or "internal"
    if atype not in APP_TYPES:
        raise ValueError(f"invalid app_type: {app_type}")
    status = (listing_status or "draft").strip()
    if status not in LISTING_STATUSES:
        raise ValueError(f"invalid listing_status: {listing_status}")
    omode = (open_mode or "route").strip() or "route"
    if omode not in OPEN_MODES:
        raise ValueError(f"invalid open_mode: {open_mode}")
    vmode = (visibility_mode or "all").strip() or "all"
    if vmode not in VISIBILITY_MODES:
        raise ValueError(f"invalid visibility_mode: {visibility_mode}")
    timeout = int(invoke_timeout_seconds if invoke_timeout_seconds is not None else 25)
    if timeout <= 0:
        timeout = 25

    from app.core.orm import AsyncSessionLocal

    now = _naive_utc_now()
    row = AppCatalogEntry(
        app_id=key,
        name=str(name).strip(),
        path=str(path).strip(),
        listing_status=status,
        runtime_enabled=bool(runtime_enabled),
        description=description,
        full_description=full_description,
        category=category,
        keywords_json=_json_list(keywords),
        capabilities_json=_json_list(capabilities),
        icon=icon,
        tone=tone,
        publisher=publisher,
        permissions_hint=permissions_hint,
        sort_order=int(sort_order),
        bound_agent_id=(bound_agent_id or "").strip() or None,
        app_type=atype,
        external_url=(external_url or "").strip() or None,
        bound_event_topics=_json_list(bound_event_topics),
        api_key_enabled=bool(api_key_enabled),
        invoke_timeout_seconds=timeout,
        open_mode=omode,
        visibility_mode=vmode,
        visibility_scope=(visibility_scope or "").strip() or None,
        sso_enabled=bool(sso_enabled),
        version_label=(version_label or "").strip() or None,
        created_at=now,
        updated_at=now,
    )
    async with AsyncSessionLocal() as db:
        db.add(row)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            raise
        await db.refresh(row)
    try:
        from app.services.app_center.catalog_cache import invalidate_catalog_cache

        await invalidate_catalog_cache(key)
    except Exception:  # noqa: BLE001
        pass
    return row_to_record(row)


async def insert_app(**kwargs: Any) -> AppRecord:
    """``insert_catalog_row`` 别名（管理端新建 App）。"""
    return await insert_catalog_row(**kwargs)


_OPEN_SECURITY_KEYS = frozenset(
    {"open_capability_packs", "app_ip_allowlist", "app_secret_hash", "app_secret_prefix"}
)


async def update_open_security_fields(app_id: str, **fields: Any) -> Optional[AppRecord]:
    """更新能力包、IP 白名单、凭证哈希与前缀。

    未传入的键保持原值。哈希只落 ``app_secret_hash`` 列；返回的 ``AppRecord``
    只有 ``has_app_secret`` / ``app_secret_prefix``，不含哈希明文或摘要。
    """
    key = (app_id or "").strip()
    if not key:
        return None
    unknown = set(fields) - _OPEN_SECURITY_KEYS
    if unknown:
        raise ValueError(f"unknown open security fields: {sorted(unknown)}")
    patches = build_open_security_updates(**fields)
    if not patches:
        row = await fetch_row_by_app_id(key)
        return row_to_record(row) if row is not None else None
    return await _update_fields(key, **patches)


async def update_meta_fields(app_id: str, **fields: Any) -> Optional[AppRecord]:
    """仅更新展示/元数据字段（忽略未知键）。"""
    key = (app_id or "").strip()
    if not key:
        return None
    patches = {k: v for k, v in fields.items() if k in _META_PATCH_KEYS}
    if "app_type" in patches:
        atype = str(patches["app_type"] or "internal").strip()
        if atype not in APP_TYPES:
            raise ValueError(f"invalid app_type: {patches['app_type']}")
        patches["app_type"] = atype
    if "external_url" in patches:
        patches["external_url"] = (str(patches["external_url"]).strip() or None)
    if "open_mode" in patches:
        omode = str(patches["open_mode"] or "route").strip() or "route"
        if omode not in OPEN_MODES:
            raise ValueError(f"invalid open_mode: {patches['open_mode']}")
        patches["open_mode"] = omode
    if "visibility_mode" in patches:
        vmode = str(patches["visibility_mode"] or "all").strip() or "all"
        if vmode not in VISIBILITY_MODES:
            raise ValueError(f"invalid visibility_mode: {patches['visibility_mode']}")
        patches["visibility_mode"] = vmode
    if "visibility_scope" in patches:
        patches["visibility_scope"] = (
            str(patches["visibility_scope"] or "").strip() or None
        )
    if "version_label" in patches:
        patches["version_label"] = str(patches["version_label"] or "").strip() or None
    if "sso_enabled" in patches:
        patches["sso_enabled"] = bool(patches["sso_enabled"])
    if not patches:
        row = await fetch_row_by_app_id(key)
        return row_to_record(row) if row is not None else None
    return await _update_fields(key, **patches)


async def insert_execution(
    *,
    execution_id: str,
    app_id: str,
    status: str,
    agent_id: Optional[str] = None,
    user_id: Optional[int] = None,
    prompt_hash: Optional[str] = None,
    finished: bool = True,
) -> bool:
    """写入执行记录；失败不打断主流程。"""
    eid = (execution_id or "").strip()
    key = (app_id or "").strip()
    if not eid or not key:
        return False
    try:
        from app.core.orm import AsyncSessionLocal

        now = _naive_utc_now()
        async with AsyncSessionLocal() as db:
            db.add(
                AppExecution(
                    execution_id=eid,
                    app_id=key,
                    agent_id=(agent_id or "").strip() or None,
                    user_id=user_id,
                    status=str(status or "pending").strip(),
                    prompt_hash=prompt_hash,
                    created_at=now,
                    finished_at=now if finished else None,
                )
            )
            await db.commit()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "app_center execution insert failed app_id=%s execution_id=%s: %s",
            key,
            eid,
            exc,
        )
        return False


def execution_row_to_dict(row: AppExecution) -> Dict[str, Any]:
    """执行历史列表项（不含 prompt / hash）。"""
    return {
        "execution_id": row.execution_id,
        "app_id": row.app_id,
        "agent_id": row.agent_id,
        "status": row.status,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
    }


async def list_executions_for_user(
    *,
    user_id: Optional[int] = None,
    app_id: Optional[str] = None,
    limit: int = 50,
    only_user_id: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """按 ``created_at`` 倒序查询执行记录。

    ``only_user_id`` 非空时仅返回该用户的行（普通用户自查）。
    ``user_id`` 参数保留供后续扩展；当前筛选以 ``only_user_id`` 为准。
  """
    _ = user_id  # API 层传入当前用户；筛选由 only_user_id 控制
    cap = max(1, min(int(limit or 50), 200))
    key = (app_id or "").strip() or None
    try:
        from app.core.orm import AsyncSessionLocal

        stmt = select(AppExecution).order_by(AppExecution.created_at.desc()).limit(cap)
        if key:
            stmt = stmt.where(AppExecution.app_id == key)
        if only_user_id is not None:
            stmt = stmt.where(AppExecution.user_id == int(only_user_id))

        async with AsyncSessionLocal() as db:
            result = await db.execute(stmt)
            rows = list(result.scalars().all())
        return [execution_row_to_dict(r) for r in rows]
    except Exception as exc:  # noqa: BLE001
        logger.warning("app_center list executions failed app_id=%s: %s", key, exc)
        return []


async def update_execution_finished(
    execution_id: str,
    *,
    status: str,
    finished_at: Optional[datetime] = None,
) -> bool:
    """更新既有执行行状态（可选）。"""
    eid = (execution_id or "").strip()
    if not eid:
        return False
    try:
        from app.core.orm import AsyncSessionLocal

        values: Dict[str, Any] = {
            "status": str(status or "pending").strip(),
            "finished_at": finished_at or _naive_utc_now(),
        }
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                update(AppExecution).where(AppExecution.execution_id == eid).values(**values)
            )
            if result.rowcount == 0:
                await db.rollback()
                return False
            await db.commit()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "app_center execution update failed execution_id=%s: %s",
            eid,
            exc,
        )
        return False
