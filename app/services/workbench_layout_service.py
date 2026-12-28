from __future__ import annotations

import json
import logging
import math
import posixpath
import re
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence, Set
from urllib.parse import unquote, urlparse, urlsplit

from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import get_redis
from app.models.saved_report import PortalSavedReport, PortalSavedReportRun
from app.models.workbench_layout import PortalWorkbenchLayout
from app.services.workbench_personal_state_service import (
    WIDGET_ID_RE,
    mark_personal_widgets_expiring,
    restore_personal_widgets_ttl,
)

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
MAX_VIEWS = 8
MAX_WIDGETS_PER_VIEW = 24
MAX_REPORT_METRICS_BATCH = 200
MAX_QUICK_LINKS_PER_WIDGET = 24
MAX_PROMPT_CHIPS = 8
MAX_MULTI_KPI_ITEMS = 5
MAX_MARKDOWN_LEN = 8000
MAX_LAYOUT_JSON_BYTES = 2 * 1024 * 1024
MIN_WIDGET_HEIGHT_PX = 160
MAX_WIDGET_HEIGHT_PX = 960

ALLOWED_SPANS: Set[int] = {3, 4, 6, 8, 12}
ALLOWED_KPI_ACCENTS: Set[str] = {"blue", "emerald", "amber", "violet"}
ALLOWED_KPI_AGGREGATIONS: Set[str] = {"first", "last", "sum", "avg"}
PERSONAL_STATE_WIDGET_TYPES: Set[str] = {"notes", "focus_countdown"}
PERSONAL_WIDGET_ID_RE = WIDGET_ID_RE
SHARE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

ALLOWED_WIDGET_TYPES: Set[str] = {
    "kpi",
    "report_chart",
    "embed_web",
    "quick_ask",
    "attention",
    "feed",
    "resources",
    "quick_links",
    "notes",
    # 二期 12 款扩展组件
    "multi_kpi",
    "kb_search",
    "workspace_recent",
    "task_runner",
    "token_quota",
    "metric_alert",
    "scenario_launcher",
    "inbox_feed",
    "connector_health",
    "memory_pin",
    "markdown_note",
    "focus_countdown",
    # 下一批组件：审批闭环 / 团队协作 / 收藏汇聚
    "access_requests",
    "team_recent",
    "favorites",
}

DEFAULT_SPAN_BY_TYPE: Dict[str, int] = {
    "kpi": 3,
    "report_chart": 6,
    "embed_web": 8,
    "quick_ask": 4,
    "attention": 8,
    "feed": 8,
    "resources": 4,
    "quick_links": 4,
    "notes": 4,
    # 二期 12 款扩展组件默认栏宽
    "multi_kpi": 12,
    "kb_search": 6,
    "workspace_recent": 6,
    "task_runner": 6,
    "token_quota": 6,
    "metric_alert": 4,
    "scenario_launcher": 4,
    "inbox_feed": 4,
    "connector_health": 4,
    "memory_pin": 4,
    "markdown_note": 4,
    "focus_countdown": 4,
    "access_requests": 8,
    "team_recent": 8,
    "favorites": 4,
}


class WorkbenchLayoutValidationError(ValueError):
    """布局或组件配置不合法。"""


class WorkbenchLayoutStorageUnavailableError(RuntimeError):
    """工作台布局表尚未完成迁移。"""


class WorkbenchLayoutConflictError(RuntimeError):
    """布局已被其它保存请求更新，拒绝用旧快照整份覆盖。"""


def _layout_revision(row: Any) -> int:
    """读取一行的乐观锁修订号；迁移前的旧行（未备份字段）按 1 处理。"""
    raw = getattr(row, "revision", None)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 0
    return value if value > 0 else 1


def build_default_views() -> List[Dict[str, Any]]:
    """首次未自定义时的默认工作台视图。

    保留老用户熟悉的「待处理 + 活动流 + 我的资源 + 常用助手」心智模型，
    同时以 12 栏网格组织，支持随时点击「自定义工作台」增删数据卡与嵌入网页。
    """
    return [
        {
            "id": "default",
            "name": "日常总览",
            "preset": "classic",
            "widgets": [
                {
                    "id": "w-attention-default",
                    "type": "attention",
                    "title": "待处理与运行态",
                    "span": 8,
                    "config": {},
                },
                {
                    "id": "w-resources-default",
                    "type": "resources",
                    "title": "我的资源",
                    "span": 4,
                    "config": {},
                },
                {
                    "id": "w-feed-default",
                    "type": "feed",
                    "title": "最近活动",
                    "span": 8,
                    "config": {},
                },
                {
                    "id": "w-quick-ask-default",
                    "type": "quick_ask",
                    "title": "AI 快捷提问 & 常用助手",
                    "span": 4,
                    "config": {
                        "show_input": True,
                        "prompts": [
                            "总结我今天的待办和异常任务",
                            "帮我查一下最近一份固化报表要点",
                            "起草一份本周工作周报",
                        ],
                    },
                },
            ],
        }
    ]


def validate_safe_url(raw_url: str, *, allow_internal_dashboard: bool = False) -> str:
    """校验嵌入网页或快捷链接 URL，阻断 javascript:/data: 等危险协议。"""
    url = str(raw_url or "").strip()
    if not url:
        return ""
    if len(url) > 2048:
        raise WorkbenchLayoutValidationError("链接地址过长（最多 2048 字符）")

    # 禁止控制字符（含 DEL 0x7F）与协议相对路径（如 //evil.com）。反斜杠会被浏览器
    # 当作路径分隔符（`/s/..\dashboard` 等价于 `/s/../dashboard`），在路径判定里统一拒绝。
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise WorkbenchLayoutValidationError("链接包含非法控制字符")
    if url.startswith("//"):
        raise WorkbenchLayoutValidationError("不允许使用协议相对地址，请提供完整 https:// 或站内路径")

    def has_parent_segment(path: str) -> bool:
        try:
            decoded = unquote(path)
        except Exception:
            return True
        if "\\" in decoded:
            return True
        return any(part == ".." for part in decoded.split("/"))

    if url.startswith("/"):
        allowed_prefixes = ("/s/", "/share/")
        if allow_internal_dashboard:
            allowed_prefixes = ("/dashboard/", "/s/", "/share/")
        try:
            relative_path = urlsplit(url).path
        except ValueError as exc:
            raise WorkbenchLayoutValidationError("站内路径格式无效") from exc
        if has_parent_segment(relative_path):
            raise WorkbenchLayoutValidationError("站内路径不允许包含 .. 路径段")
        normalized_path = posixpath.normpath(unquote(relative_path))
        if not any(
            normalized_path == prefix.rstrip("/") or normalized_path.startswith(prefix)
            for prefix in allowed_prefixes
        ):
            raise WorkbenchLayoutValidationError("站内路径仅允许分享链接或平台页面路径")
        return url

    try:
        parsed = urlparse(url)
    except ValueError as exc:
        raise WorkbenchLayoutValidationError("外部网页地址格式无效") from exc
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("https", "http"):
        raise WorkbenchLayoutValidationError("仅支持 https://、http:// 或站内分享路径")
    if not parsed.netloc:
        raise WorkbenchLayoutValidationError("外部网页地址缺少有效域名")
    return url


def _clean_text(value: Any, max_len: int, default: str = "") -> str:
    text = str(value if value is not None else default).strip()
    return text[:max_len]


def _sanitize_widget_config(widget_type: str, raw_config: Any) -> Dict[str, Any]:
    cfg = raw_config if isinstance(raw_config, dict) else {}

    # 个人卡片的数据已迁到 user_id + widget_id 隔离的 Redis 状态；旧布局里的
    # 演示/历史 items、milestones、focus_minutes 一律丢弃，避免旧内容继续透出。
    if widget_type in {"notes", "focus_countdown"}:
        return {}

    if widget_type == "embed_web":
        source_mode = str(cfg.get("source_mode") or "share").strip().lower()
        if source_mode not in ("share", "url"):
            source_mode = "share"
        height = str(cfg.get("height") or "md").strip().lower()
        if height not in ("sm", "md", "lg"):
            height = "md"
        share_id = _clean_text(cfg.get("share_id"), 64)
        if share_id and not SHARE_ID_RE.match(share_id):
            raise WorkbenchLayoutValidationError("分享 ID 格式无效")
        # 不先截断：超长 URL 必须由 validate_safe_url 拒绝，否则会静默落库一条残缺地址。
        url = validate_safe_url(cfg.get("url") or "", allow_internal_dashboard=False)
        share_kind = _clean_text(cfg.get("share_kind"), 24)
        if share_kind not in ("", "file", "directory"):
            share_kind = ""
        content_mode = _clean_text(cfg.get("content_mode"), 24)
        if content_mode not in ("", "live", "snapshot"):
            content_mode = ""
        return {
            "source_mode": source_mode,
            "share_id": share_id,
            "share_name": _clean_text(cfg.get("share_name"), 120),
            "share_kind": share_kind,
            "content_mode": content_mode,
            "url": url,
            "height": height,
            "hide_chrome": bool(cfg.get("hide_chrome", False)),
            "clean_embed": bool(cfg.get("clean_embed", True)),
        }

    if widget_type == "kpi":
        style = str(cfg.get("style") or "spark").strip().lower()
        if style not in ("spark", "progress"):
            style = "spark"
        target_val = cfg.get("target_value")
        parsed_target: Optional[float] = None
        if target_val is not None and not isinstance(target_val, bool) and str(target_val).strip() != "":
            try:
                num = float(target_val)
                if math.isfinite(num) and num > 0:
                    parsed_target = num
            except (TypeError, ValueError):
                parsed_target = None
        accent = _clean_text(cfg.get("accent"), 20, "blue").lower()
        if accent not in ALLOWED_KPI_ACCENTS:
            accent = "blue"
        aggregation = _clean_text(cfg.get("aggregation"), 16, "first").lower()
        if aggregation not in ALLOWED_KPI_AGGREGATIONS:
            aggregation = "first"
        return {
            "report_id": _clean_text(cfg.get("report_id"), 64),
            "report_title": _clean_text(cfg.get("report_title"), 100),
            "value_column": _clean_text(cfg.get("value_column"), 100),
            "label_column": _clean_text(cfg.get("label_column"), 100),
            "unit": _clean_text(cfg.get("unit"), 24),
            "style": style,
            "aggregation": aggregation,
            "target_value": parsed_target,
            "accent": accent,
        }

    if widget_type == "report_chart":
        chart_type = str(cfg.get("chart_type") or "bar").strip().lower()
        if chart_type not in ("bar", "table"):
            chart_type = "bar"
        max_items = cfg.get("max_items", 7)
        try:
            max_items_int = max(3, min(15, int(max_items)))
        except (TypeError, ValueError):
            max_items_int = 7
        return {
            "report_id": _clean_text(cfg.get("report_id"), 64),
            "report_title": _clean_text(cfg.get("report_title"), 100),
            "label_column": _clean_text(cfg.get("label_column"), 100),
            "value_column": _clean_text(cfg.get("value_column"), 100),
            "chart_type": chart_type,
            "max_items": max_items_int,
        }

    if widget_type == "resources":
        raw_keys = cfg.get("visible_keys")
        if isinstance(raw_keys, list):
            keys = [_clean_text(k, 32) for k in raw_keys if _clean_text(k, 32)]
            return {"visible_keys": keys[:16]}
        return {}

    if widget_type == "quick_ask":
        raw_prompts = cfg.get("prompts")
        prompts: List[str] = []
        if isinstance(raw_prompts, list):
            for item in raw_prompts[:MAX_PROMPT_CHIPS]:
                txt = _clean_text(item, 120)
                if txt:
                    prompts.append(txt)
        return {
            "show_input": bool(cfg.get("show_input", True)),
            "default_agent_id": _clean_text(cfg.get("default_agent_id"), 64),
            "prompts": prompts,
        }

    if widget_type == "quick_links":
        raw_links = cfg.get("links")
        links: List[Dict[str, Any]] = []
        if isinstance(raw_links, list):
            for idx, item in enumerate(raw_links[:MAX_QUICK_LINKS_PER_WIDGET]):
                if not isinstance(item, dict):
                    continue
                name = _clean_text(item.get("name"), 40)
                raw_href = str(item.get("url") or "").strip()
                if not name or not raw_href:
                    continue
                safe_href = validate_safe_url(raw_href, allow_internal_dashboard=True)
                links.append(
                    {
                        "id": _clean_text(item.get("id"), 64) or f"lk-{idx + 1}",
                        "name": name,
                        "subtitle": _clean_text(item.get("subtitle"), 60),
                        "url": safe_href,
                        "icon": _clean_text(item.get("icon"), 16) or "link",
                        "open_in_new_tab": bool(item.get("open_in_new_tab", safe_href.startswith("http"))),
                    }
                )
        return {"links": links}

    if widget_type == "multi_kpi":
        raw_metrics = cfg.get("metrics")
        metrics: List[Dict[str, Any]] = []
        if isinstance(raw_metrics, list):
            for idx, item in enumerate(raw_metrics[:MAX_MULTI_KPI_ITEMS]):
                if not isinstance(item, dict):
                    continue
                rid = _clean_text(item.get("report_id"), 64)
                agg = _clean_text(item.get("aggregation"), 16, "first").lower()
                if agg not in ALLOWED_KPI_AGGREGATIONS:
                    agg = "first"
                metrics.append(
                    {
                        "id": _clean_text(item.get("id"), 64) or f"mk-{idx + 1}",
                        "label": _clean_text(item.get("label"), 40),
                        "report_id": rid,
                        "value_column": _clean_text(item.get("value_column"), 100),
                        "aggregation": agg,
                        "unit": _clean_text(item.get("unit"), 24),
                    }
                )
        return {"metrics": metrics}

    if widget_type == "kb_search":
        try:
            top_n = max(1, min(10, int(cfg.get("top_n", 4))))
        except (TypeError, ValueError):
            top_n = 4
        return {
            "default_dataset_id": _clean_text(cfg.get("default_dataset_id"), 128),
            "top_n": top_n,
        }

    if widget_type == "workspace_recent":
        tab = _clean_text(cfg.get("tab"), 16, "shares").lower()
        if tab not in ("shares", "files"):
            tab = "shares"
        try:
            limit = max(3, min(12, int(cfg.get("limit", 5))))
        except (TypeError, ValueError):
            limit = 5
        return {"tab": tab, "limit": limit}

    if widget_type in ("task_runner", "metric_alert"):
        try:
            limit = max(3, min(12, int(cfg.get("limit", 5))))
        except (TypeError, ValueError):
            limit = 5
        return {"limit": limit}

    if widget_type == "scenario_launcher":
        mode = _clean_text(cfg.get("mode"), 16, "all").lower()
        if mode not in ("all", "scenarios", "commands"):
            mode = "all"
        try:
            limit = max(4, min(12, int(cfg.get("limit", 6))))
        except (TypeError, ValueError):
            limit = 6
        return {"mode": mode, "limit": limit}

    if widget_type == "inbox_feed":
        try:
            limit = max(3, min(12, int(cfg.get("limit", 6))))
        except (TypeError, ValueError):
            limit = 6
        return {"unread_only": bool(cfg.get("unread_only", False)), "limit": limit}

    if widget_type == "markdown_note":
        raw_content = cfg.get("content")
        content = str(raw_content if raw_content is not None else "")[:MAX_MARKDOWN_LEN]
        return {"content": content}

    if widget_type == "access_requests":
        try:
            limit = max(3, min(20, int(cfg.get("limit", 5))))
        except (TypeError, ValueError, OverflowError):
            limit = 5
        return {"limit": limit}

    if widget_type == "team_recent":
        try:
            limit = max(3, min(12, int(cfg.get("limit", 8))))
        except (TypeError, ValueError, OverflowError):
            limit = 8
        try:
            days = max(1, min(30, int(cfg.get("days", 7))))
        except (TypeError, ValueError, OverflowError):
            days = 7
        return {"limit": limit, "days": days}

    if widget_type == "favorites":
        try:
            limit = max(3, min(20, int(cfg.get("limit", 6))))
        except (TypeError, ValueError, OverflowError):
            limit = 6
        return {"limit": limit}

    return {}


def normalize_and_validate_layout(
    *,
    views: Sequence[Dict[str, Any]],
    active_view_id: Optional[str] = None,
    default_view_id: Optional[str] = None,
    enforce_size_limit: bool = True,
) -> Dict[str, Any]:
    """校验并归一化前端提交的工作台布局载荷。"""
    if not isinstance(views, (list, tuple)) or len(views) == 0:
        raise WorkbenchLayoutValidationError("至少需要保留 1 个工作台视图")
    if len(views) > MAX_VIEWS:
        raise WorkbenchLayoutValidationError(f"最多允许创建 {MAX_VIEWS} 个工作台视图")

    normalized_views: List[Dict[str, Any]] = []
    seen_view_ids: Set[str] = set()
    # 整份布局内全局去重 widget.id：个人卡片（notes / focus_countdown）的状态在 Redis 中
    # 以 user_id + widget_id 为键隔离，若不同视图复用同一 widget_id 会导致数据串台。
    seen_widget_ids: Set[str] = set()

    for v_idx, raw_view in enumerate(views):
        if not isinstance(raw_view, dict):
            raise WorkbenchLayoutValidationError("视图格式无效")
        view_id = _clean_text(raw_view.get("id"), 64) or f"view-{v_idx + 1}"
        if view_id in seen_view_ids:
            raise WorkbenchLayoutValidationError(f"存在重复的视图 ID：{view_id}")
        seen_view_ids.add(view_id)

        name = _clean_text(raw_view.get("name"), 32)
        if not name:
            raise WorkbenchLayoutValidationError("视图名称不能为空")

        raw_widgets = raw_view.get("widgets")
        if raw_widgets is None:
            raw_widgets = []
        if not isinstance(raw_widgets, list):
            raise WorkbenchLayoutValidationError("视图组件列表格式无效")
        if len(raw_widgets) > MAX_WIDGETS_PER_VIEW:
            raise WorkbenchLayoutValidationError(f"单个视图最多包含 {MAX_WIDGETS_PER_VIEW} 个组件")

        widgets: List[Dict[str, Any]] = []
        for w_idx, raw_widget in enumerate(raw_widgets):
            if not isinstance(raw_widget, dict):
                raise WorkbenchLayoutValidationError("组件配置格式无效")
            w_type = _clean_text(raw_widget.get("type"), 32)
            if w_type not in ALLOWED_WIDGET_TYPES:
                raise WorkbenchLayoutValidationError(f"不支持的组件类型：{w_type}")
            raw_w_id = raw_widget.get("id")
            raw_w_id_str = str(raw_w_id).strip() if raw_w_id is not None else ""
            if w_type in PERSONAL_STATE_WIDGET_TYPES and raw_w_id_str:
                if not PERSONAL_WIDGET_ID_RE.match(raw_w_id_str):
                    raise WorkbenchLayoutValidationError(
                        "个人卡片组件 ID 格式无效，仅支持字母、数字、下划线和连字符"
                    )
                w_id = raw_w_id_str
            else:
                w_id = _clean_text(raw_w_id, 64) or f"w-{w_type}-{w_idx + 1}"
            if w_id in seen_widget_ids:
                # 只追加一次后缀会与用户自定义的 `xxx-2` 再次碰撞；循环找空位，
                # 同时保证加后缀后仍不超过 64 字符。
                base_id = w_id
                suffix = 2
                while w_id in seen_widget_ids:
                    suffix_text = f"-{suffix}"
                    w_id = f"{base_id[: 64 - len(suffix_text)]}{suffix_text}"
                    suffix += 1
            seen_widget_ids.add(w_id)

            try:
                span_int = int(raw_widget.get("span", DEFAULT_SPAN_BY_TYPE.get(w_type, 4)))
            except (TypeError, ValueError):
                span_int = DEFAULT_SPAN_BY_TYPE.get(w_type, 4)
            if span_int not in ALLOWED_SPANS:
                span_int = DEFAULT_SPAN_BY_TYPE.get(w_type, 4)

            title = _clean_text(raw_widget.get("title"), 60)
            config = _sanitize_widget_config(w_type, raw_widget.get("config"))
            item_payload: Dict[str, Any] = {
                "id": w_id,
                "type": w_type,
                "title": title,
                "span": span_int,
                "config": config,
            }
            if raw_widget.get("hide_header") is True:
                item_payload["hide_header"] = True
            raw_height = raw_widget.get("height_px")
            if raw_height is not None and raw_height != "" and not isinstance(raw_height, bool):
                try:
                    height_float = float(raw_height)
                    height_val = int(round(height_float)) if math.isfinite(height_float) else None
                except (TypeError, ValueError, OverflowError):
                    height_val = None
                if height_val is not None:
                    item_payload["height_px"] = max(
                        MIN_WIDGET_HEIGHT_PX,
                        min(MAX_WIDGET_HEIGHT_PX, height_val),
                    )
            widgets.append(item_payload)

        normalized_views.append(
            {
                "id": view_id,
                "name": name,
                "preset": _clean_text(raw_view.get("preset"), 32) or "custom",
                "widgets": widgets,
            }
        )

    resolved_active = _clean_text(active_view_id, 64)
    if resolved_active not in seen_view_ids:
        resolved_active = normalized_views[0]["id"]
    resolved_default = _clean_text(default_view_id, 64)
    if resolved_default not in seen_view_ids:
        resolved_default = None

    result = {
        "active_view_id": resolved_active,
        "default_view_id": resolved_default,
        "views": normalized_views,
        "schema_version": SCHEMA_VERSION,
    }
    # 24 个 8KB 的 markdown_note × 8 个视图在 UTF-8 下可到 4.6MB；
    # 没有总量上限的话单行 JSON 会撑爆事务/响应。这里按序列化后字节数兜底。
    if enforce_size_limit and (
        len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        > MAX_LAYOUT_JSON_BYTES
    ):
        raise WorkbenchLayoutValidationError("工作台布局数据过大，请精简卡片内容后重试")
    return result


def _to_number(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val) if math.isfinite(float(val)) else None
    if isinstance(val, Decimal):
        fval = float(val)
        return fval if math.isfinite(fval) else None
    if isinstance(val, str):
        cleaned = val.strip().replace(",", "").replace("¥", "").replace("$", "").replace("%", "")
        if not cleaned:
            return None
        try:
            fval = float(cleaned)
            return fval if math.isfinite(fval) else None
        except ValueError:
            return None
    return None


def _is_layout_column_missing_error(exc: Exception) -> bool:
    """新增 default_view_id 后，未执行迁移时数据库报的是缺列而不是缺表。"""
    msg = str(exc).lower()
    return "portal_workbench_layouts" in msg and (
        "unknown column" in msg or ("column" in msg and "does not exist" in msg)
    )


def _is_table_missing_error(exc: Exception) -> bool:
    if _is_layout_column_missing_error(exc):
        return False
    msg = str(exc).lower()
    return "portal_workbench_layouts" in msg and (
        "doesn't exist" in msg or "does not exist" in msg or "no such table" in msg
    )


def _is_lock_conflict_error(exc: Exception) -> bool:
    """MySQL 1213/1205、PostgreSQL 40P01 等可重试的锁冲突。

    首次并发创建没有现成行时，两个 SELECT ... FOR UPDATE 会分别对唯一索引
    拿 gap lock，再各自 INSERT 就可能互等成死锁；这不是覆盖数据的许可，
    但对调用方应表现为可刷新的 409，而不是 500。
    """
    origin = getattr(exc, "orig", None)
    code = getattr(origin, "errno", None) or getattr(origin, "pgcode", None)
    if code in (1205, 1213, "40P01"):
        return True
    message = str(exc).lower()
    return "deadlock" in message or "lock wait timeout" in message


def _extract_personal_widget_ids(views: Any) -> Set[str]:
    """提取布局中所有个人状态卡片（notes / focus_countdown）的 widget_id 集合。"""
    ids: Set[str] = set()
    if not isinstance(views, (list, tuple)):
        return ids
    for view in views:
        if not isinstance(view, dict):
            continue
        widgets = view.get("widgets")
        if not isinstance(widgets, (list, tuple)):
            continue
        for widget in widgets:
            if not isinstance(widget, dict):
                continue
            if widget.get("type") in PERSONAL_STATE_WIDGET_TYPES:
                wid = _clean_text(widget.get("id"), 64)
                if wid:
                    ids.add(wid)
    return ids


async def _sync_personal_widget_ttls(
    user_id: int,
    *,
    old_widget_ids: Set[str],
    new_widget_ids: Set[str],
) -> None:
    """布局落库后 best-effort 同步个人卡片在 Redis 中的 TTL。

    - 被移除的卡片设置 7 天短过期，既保留短期撤销/导入恢复窗口，又避免孤儿键永久堆积；
    - 新出现（含恢复/导入）的卡片恢复 180 天长 TTL；
    - Redis 不可用或执行失败仅记日志，绝不影响布局保存/重置主流程。
    """
    removed = old_widget_ids - new_widget_ids
    restored = new_widget_ids - old_widget_ids
    if not removed and not restored:
        return
    try:
        redis = await get_redis()
        if redis is None:
            return
        if removed:
            await mark_personal_widgets_expiring(redis, user_id, removed)
        if restored:
            await restore_personal_widgets_ttl(redis, user_id, restored)
    except Exception as exc:
        logger.warning(
            "同步工作台个人卡片 Redis TTL 失败（不影响布局主流程）user_id=%s: %s",
            user_id,
            exc,
        )


def _stored_layout_is_valid(row: Any) -> bool:
    layout_json = getattr(row, "layout_json", None)
    if not isinstance(layout_json, dict):
        return False
    views = layout_json.get("views")
    if not isinstance(views, list) or not views:
        return False
    try:
        normalize_and_validate_layout(
            views=views,
            active_view_id=getattr(row, "active_view_id", None),
            enforce_size_limit=False,
        )
    except WorkbenchLayoutValidationError:
        return False
    return True


class WorkbenchLayoutService:
    """个人工作台自定义布局与数据卡片聚合服务。"""

    @staticmethod
    async def get_layout(db: AsyncSession, *, user_id: int) -> Dict[str, Any]:
        try:
            # PostgreSQL 下一条语句失败会让整个事务进入 aborted 状态；
            # 用 SAVEPOINT 隔离缺表探测，避免外层会话后续 commit 变成静默回滚。
            async with db.begin_nested():
                result = await db.execute(
                    select(PortalWorkbenchLayout).where(PortalWorkbenchLayout.user_id == user_id)
                )
                row = result.scalar_one_or_none()
        except (OperationalError, ProgrammingError) as exc:
            if _is_layout_column_missing_error(exc):
                raise WorkbenchLayoutStorageUnavailableError(
                    "工作台布局表结构与当前版本不匹配，请按顺序执行数据库迁移脚本（V245 / V143 至 V248 / V146）"
                ) from exc
            if _is_table_missing_error(exc):
                logger.warning("portal_workbench_layouts 表尚未迁移，回落默认布局: %s", exc)
                views = build_default_views()
                return {
                    "customized": False,
                    "storage_ready": False,
                    "active_view_id": views[0]["id"],
                    "default_view_id": None,
                    "views": views,
                    "schema_version": SCHEMA_VERSION,
                    "revision": 0,
                    "updated_at": None,
                }
            raise

        if row is None:
            views = build_default_views()
            return {
                "customized": False,
                "storage_ready": True,
                "active_view_id": views[0]["id"],
                "default_view_id": None,
                "views": views,
                "schema_version": SCHEMA_VERSION,
                "revision": 0,
                "updated_at": None,
            }

        row_revision = _layout_revision(row)
        layout_json = row.layout_json if isinstance(row.layout_json, dict) else None
        raw_views = layout_json.get("views") if layout_json is not None else None
        if not isinstance(raw_views, list) or len(raw_views) == 0:
            logger.warning(
                "portal_workbench_layouts.user_id=%s 的布局结构无法解析，标记为待恢复，阻止自动覆盖",
                user_id,
            )
            views = build_default_views()
            return {
                "customized": False,
                "storage_ready": True,
                "layout_invalid": True,
                "active_view_id": views[0]["id"],
                "default_view_id": None,
                "views": views,
                "schema_version": SCHEMA_VERSION,
                "revision": row_revision,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            }

        try:
            normalized = normalize_and_validate_layout(
                views=raw_views,
                active_view_id=row.active_view_id,
                default_view_id=getattr(row, "default_view_id", None),
                # 读取老数据不因本轮新增的总量上限被判成损坏；总量只在保存时兜底。
                enforce_size_limit=False,
            )
        except WorkbenchLayoutValidationError:
            logger.warning(
                "portal_workbench_layouts.user_id=%s 的布局数据无法解析，标记为待恢复，阻止自动覆盖",
                user_id,
            )
            views = build_default_views()
            return {
                "customized": False,
                "storage_ready": True,
                "layout_invalid": True,
                "active_view_id": views[0]["id"],
                "default_view_id": None,
                "views": views,
                "schema_version": SCHEMA_VERSION,
                "revision": row_revision,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            }

        return {
            "customized": True,
            "storage_ready": True,
            "active_view_id": normalized["active_view_id"],
            "default_view_id": normalized["default_view_id"],
            "views": normalized["views"],
            "schema_version": int(row.schema_version or SCHEMA_VERSION),
            "revision": row_revision,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }

    @staticmethod
    async def save_layout(
        db: AsyncSession,
        *,
        user_id: int,
        views: Sequence[Dict[str, Any]],
        active_view_id: Optional[str] = None,
        default_view_id: Optional[str] = None,
        expected_revision: int = 0,
    ) -> Dict[str, Any]:
        normalized = normalize_and_validate_layout(
            views=views,
            active_view_id=active_view_id,
            default_view_id=default_view_id,
        )
        view_ids = {view["id"] for view in normalized["views"]}
        resolved_default = normalized["default_view_id"]
        now = datetime.now()
        requested_revision = int(expected_revision)
        inserted = False
        old_personal_widget_ids: Set[str] = set()
        try:
            result = await db.execute(
                select(PortalWorkbenchLayout)
                .where(PortalWorkbenchLayout.user_id == user_id)
                .with_for_update()
            )
            row = result.scalar_one_or_none()
            if row is not None and not _stored_layout_is_valid(row):
                raise WorkbenchLayoutValidationError(
                    "工作台布局数据异常，请先恢复默认布局后再保存"
                )
            if row is not None and isinstance(row.layout_json, dict):
                old_personal_widget_ids = _extract_personal_widget_ids(
                    row.layout_json.get("views")
                )
            if row is None:
                if requested_revision != 0:
                    raise WorkbenchLayoutConflictError(
                        "工作台布局已被其他窗口或设备更新，请刷新页面获取最新布局后再试"
                    )
                try:
                    async with db.begin_nested():
                        row = PortalWorkbenchLayout(
                            user_id=user_id,
                            active_view_id=normalized["active_view_id"],
                            default_view_id=resolved_default,
                            layout_json={"views": normalized["views"]},
                            schema_version=SCHEMA_VERSION,
                            revision=1,
                            created_at=now,
                            updated_at=now,
                        )
                        db.add(row)
                        await db.flush()
                        inserted = True
                except IntegrityError:
                    # 同一用户并发首次保存时撞唯一索引：用当前读（FOR UPDATE）拿到
                    # 对方刚插入的行。它已经是 revision=1，而本请求基于 0，必然冲突；
                    # 旧实现会在这种情况下改成覆盖，正好会把别人刚建好的视图删掉。
                    retry_res = await db.execute(
                        select(PortalWorkbenchLayout)
                        .where(PortalWorkbenchLayout.user_id == user_id)
                        .with_for_update()
                    )
                    row = retry_res.scalar_one_or_none()
                    if row is None:
                        raise WorkbenchLayoutConflictError(
                            "工作台布局已被其他窗口或设备更新，请刷新页面获取最新布局后再试"
                        ) from None
                    if not _stored_layout_is_valid(row):
                        raise WorkbenchLayoutValidationError(
                            "工作台布局数据异常，请先恢复默认布局后再保存"
                        )

            if not inserted:
                current_revision = _layout_revision(row)
                if current_revision != requested_revision:
                    raise WorkbenchLayoutConflictError(
                        "工作台布局已被其他窗口或设备更新，请刷新页面获取最新布局后再试"
                    )
                row.active_view_id = normalized["active_view_id"]
                if default_view_id is not None:
                    # 显式传空字符串表示解除固定；否则保存指定视图。
                    row.default_view_id = resolved_default
                else:
                    existing_default = getattr(row, "default_view_id", None)
                    resolved_default = existing_default if existing_default in view_ids else None
                    row.default_view_id = resolved_default
                row.layout_json = {"views": normalized["views"]}
                row.schema_version = SCHEMA_VERSION
                row.revision = current_revision + 1
                row.updated_at = now
                await db.flush()
        except (OperationalError, ProgrammingError) as exc:
            if _is_layout_column_missing_error(exc):
                raise WorkbenchLayoutStorageUnavailableError(
                    "工作台布局表结构与当前版本不匹配，请按顺序执行数据库迁移脚本（V245 / V143 至 V248 / V146）"
                ) from exc
            if _is_table_missing_error(exc):
                raise WorkbenchLayoutStorageUnavailableError(
                    "工作台自定义布局表尚未初始化，请先执行数据库迁移脚本"
                    "（V245 / V143 至 V248 / V146）"
                ) from exc
            if isinstance(exc, OperationalError) and _is_lock_conflict_error(exc):
                raise WorkbenchLayoutConflictError(
                    "工作台布局保存遇到并发锁冲突，请稍后重试"
                ) from exc
            raise

        await _sync_personal_widget_ttls(
            user_id,
            old_widget_ids=old_personal_widget_ids,
            new_widget_ids=_extract_personal_widget_ids(normalized["views"]),
        )

        return {
            "customized": True,
            "storage_ready": True,
            "active_view_id": normalized["active_view_id"],
            "default_view_id": resolved_default,
            "views": normalized["views"],
            "schema_version": SCHEMA_VERSION,
            "revision": int(row.revision or 1),
            "updated_at": now.isoformat(),
        }

    @staticmethod
    async def reset_layout(
        db: AsyncSession,
        *,
        user_id: int,
        expected_revision: int = 0,
    ) -> Dict[str, Any]:
        old_personal_widget_ids: Set[str] = set()
        try:
            async with db.begin_nested():
                result = await db.execute(
                    select(PortalWorkbenchLayout)
                    .where(PortalWorkbenchLayout.user_id == user_id)
                    .with_for_update()
                )
                row = result.scalar_one_or_none()
                if row is None and int(expected_revision) != 0:
                    raise WorkbenchLayoutConflictError(
                        "工作台布局已被其他窗口或设备更新，请刷新页面获取最新布局后再试"
                    )
                if row is not None:
                    if _layout_revision(row) != int(expected_revision):
                        raise WorkbenchLayoutConflictError(
                            "工作台布局已被其他窗口或设备更新，请刷新页面获取最新布局后再试"
                        )
                    if isinstance(row.layout_json, dict):
                        old_personal_widget_ids = _extract_personal_widget_ids(
                            row.layout_json.get("views")
                        )
                    await db.delete(row)
                    await db.flush()
        except (OperationalError, ProgrammingError) as exc:
            if _is_layout_column_missing_error(exc):
                raise WorkbenchLayoutStorageUnavailableError(
                    "工作台布局表结构与当前版本不匹配，请按顺序执行数据库迁移脚本（V245 / V143 至 V248 / V146）"
                ) from exc
            if not _is_table_missing_error(exc):
                if isinstance(exc, OperationalError) and _is_lock_conflict_error(exc):
                    raise WorkbenchLayoutConflictError(
                        "工作台布局保存遇到并发锁冲突，请稍后重试"
                    ) from exc
                raise
            views = build_default_views()
            return {
                "customized": False,
                "storage_ready": False,
                "active_view_id": views[0]["id"],
                "default_view_id": None,
                "views": views,
                "schema_version": SCHEMA_VERSION,
                "revision": 0,
                "updated_at": None,
            }

        views = build_default_views()
        await _sync_personal_widget_ttls(
            user_id,
            old_widget_ids=old_personal_widget_ids,
            new_widget_ids=_extract_personal_widget_ids(views),
        )
        return {
            "customized": False,
            "storage_ready": True,
            "active_view_id": views[0]["id"],
            "default_view_id": None,
            "views": views,
            "schema_version": SCHEMA_VERSION,
            "revision": 0,
            "updated_at": None,
        }

    @staticmethod
    async def fetch_report_metrics(
        db: AsyncSession,
        *,
        user_id: int,
        role_ids: Sequence[int],
        report_ids: Sequence[str],
    ) -> Dict[str, Dict[str, Any]]:
        """批量读取工作台数据卡绑定的固化报表最新成功运行快照（带逐卡鉴权与优雅降级）。"""
        unique_ids: List[str] = []
        seen: Set[str] = set()
        for raw in report_ids:
            rid = _clean_text(raw, 64)
            if rid and rid not in seen:
                seen.add(rid)
                unique_ids.append(rid)
            if len(unique_ids) >= MAX_REPORT_METRICS_BATCH:
                break

        if not unique_ids:
            return {}

        role_set = {int(r) for r in role_ids}
        result = await db.execute(
            select(PortalSavedReport).where(PortalSavedReport.id.in_(unique_ids))
        )
        reports_by_id = {row.id: row for row in result.scalars().all()}

        output: Dict[str, Dict[str, Any]] = {}
        owner_rids: List[str] = []
        shared_rids: List[str] = []
        authorized_reports: Dict[str, PortalSavedReport] = {}

        for rid in unique_ids:
            report = reports_by_id.get(rid)
            if report is None or report.status != "active":
                output[rid] = {
                    "report_id": rid,
                    "status": "not_found",
                    "message": "关联的固化报表不存在或已停用",
                }
                continue

            is_owner = report.owner_user_id is not None and int(report.owner_user_id) == user_id
            is_shared = any(
                (share.target_type == "user" and int(share.target_id) == user_id)
                or (share.target_type == "role" and int(share.target_id) in role_set)
                for share in (report.shares or [])
            )
            if not (is_owner or is_shared):
                output[rid] = {
                    "report_id": rid,
                    "status": "forbidden",
                    "message": "你当前没有该固化报表的访问权限",
                }
                continue

            authorized_reports[rid] = report
            if is_owner:
                owner_rids.append(rid)
            else:
                shared_rids.append(rid)

        async def _load_latest_runs(
            target_rids: Sequence[str], *, restrict_user_id: Optional[int]
        ) -> Dict[str, PortalSavedReportRun]:
            if not target_rids:
                return {}
            # 利用窗口函数按 report_id 批量取最新成功运行记录（MySQL 8+ / PG 均支持），
            # 消除大批量请求（最多 200 报表）下的 N+1 串行查询。
            ranked_stmt = select(
                PortalSavedReportRun.id.label("run_id"),
                func.row_number()
                .over(
                    partition_by=PortalSavedReportRun.report_id,
                    order_by=(
                        desc(PortalSavedReportRun.started_at),
                        desc(PortalSavedReportRun.id),
                    ),
                )
                .label("rn"),
            ).where(
                PortalSavedReportRun.report_id.in_(list(target_rids)),
                PortalSavedReportRun.status == "success",
            )
            if restrict_user_id is not None:
                ranked_stmt = ranked_stmt.where(PortalSavedReportRun.user_id == restrict_user_id)
            ranked_subq = ranked_stmt.subquery()
            runs_res = await db.execute(
                select(PortalSavedReportRun)
                .join(ranked_subq, PortalSavedReportRun.id == ranked_subq.c.run_id)
                .where(ranked_subq.c.rn == 1)
            )
            return {
                str(run.report_id): run
                for run in runs_res.scalars().all()
                if getattr(run, "report_id", None)
            }

        # 与 saved_reports.py 保持同一条数据边界：非所有者只读本人的运行快照，
        # 避免共享报表的行级权限数据在用户之间串读。
        latest_runs: Dict[str, PortalSavedReportRun] = {}
        latest_runs.update(await _load_latest_runs(owner_rids, restrict_user_id=None))
        latest_runs.update(await _load_latest_runs(shared_rids, restrict_user_id=user_id))

        for rid, report in authorized_reports.items():
            latest_run = latest_runs.get(rid)

            if latest_run is None or not isinstance(latest_run.result_snapshot, dict):
                output[rid] = {
                    "report_id": rid,
                    "title": report.title,
                    "data_source": report.data_source,
                    "status": "no_run",
                    "message": "该报表暂无成功执行记录，请先在数据门户执行一次",
                }
                continue

            snapshot = latest_run.result_snapshot
            raw_columns = snapshot.get("columns") if isinstance(snapshot.get("columns"), list) else []
            raw_rows = snapshot.get("rows") if isinstance(snapshot.get("rows"), list) else []
            column_labels = (
                snapshot.get("column_labels")
                if isinstance(snapshot.get("column_labels"), dict)
                else {}
            )

            normalized_rows: List[Dict[str, Any]] = []
            for item in raw_rows[:30]:
                if isinstance(item, dict):
                    normalized_rows.append(item)

            col_keys: List[str] = []
            for col in raw_columns:
                if isinstance(col, str) and col:
                    col_keys.append(col)
                elif isinstance(col, dict) and col.get("name"):
                    col_keys.append(str(col["name"]))
            if not col_keys and normalized_rows:
                col_keys = list(normalized_rows[0].keys())

            columns_meta: List[Dict[str, Any]] = []
            for key in col_keys:
                numeric_hits = sum(
                    1 for row in normalized_rows[:15] if _to_number(row.get(key)) is not None
                )
                columns_meta.append(
                    {
                        "key": key,
                        "label": str(column_labels.get(key) or key),
                        "numeric": numeric_hits > 0,
                    }
                )

            output[rid] = {
                "report_id": rid,
                "title": report.title,
                "data_source": latest_run.data_source or report.data_source,
                "dataset_name": latest_run.dataset_name or "",
                "status": "ok",
                "run_id": int(latest_run.id),
                "row_count": int(latest_run.row_count or len(normalized_rows)),
                "finished_at": (
                    latest_run.finished_at.isoformat()
                    if latest_run.finished_at
                    else (latest_run.started_at.isoformat() if latest_run.started_at else None)
                ),
                "columns": columns_meta,
                "rows": normalized_rows,
            }

        return output
