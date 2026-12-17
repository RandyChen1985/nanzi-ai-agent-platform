"""Async worker: dequeue inbound events and start the target Agent.

Route selection (documented choice)
-----------------------------------
Dispatch **once** using the highest-priority matching route among the
event's ``route_hits``: load those ``EventRoute`` rows that are still
``enabled``, then pick the lowest ``priority`` number (ties broken by
``id`` ascending). Ingest already stores hits in priority order, but the
worker re-resolves against live route rows so a disabled route is skipped.
P0 does **not** fan-out to every hit.

Agent entrypoint (chosen path)
------------------------------
Production calls ``agent_service.chat_completion`` — the same non-streaming
entry used by ``scheduler_service.run_task`` /
``_scheduled_task_wrapper``. Tests monkeypatch ``run_event_agent`` so no
real LLM is required.

``direct`` vs ``orchestrated`` (spec §3.4)
-----------------------------------------
Both modes call the same entrypoint with the route's ``target_agent_id``
as-is. The worker **never** rewrites the target to ``sys-agent-chat``.
``orchestrated`` only records ``dispatch_mode=orchestrated``; any
delegation is agent config, not worker-side routing.

§10 identity / claim / terminal status
--------------------------------------
- 带 ``executor_user_id`` 的内部预审只用该执行人；其余仍用 ``EventSource.owner_user_id``。无效则拒绝派发。
- Atomic claim: ``queued`` → ``dispatching`` before Agent runs.
- Agent ``error`` / ``awaiting_*`` never map to ``dispatched``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Sequence, Set

from sqlalchemy import select, update

from app.core.orm import AsyncSessionLocal
from app.models.event_ingress import EventRoute, EventSource, InboundEvent
from app.core import redis as redis_mod
from app.services.events.agent_output import persist_agent_output_text
from app.services.events.dispatch_concurrency import compute_target_concurrency
from app.services.events.dispatch_queue import dequeue_event_dispatch, dispatch_queue_length

logger = logging.getLogger(__name__)

#: 跨节点「正在派发」租约前缀。多实例 reclaim 只看本进程 in-flight 会误杀他节点长任务；
#: 持有此 key 表示任一节点仍在跑，禁止回收。与队列 key 同属 ``nanzi:events:*``。
DISPATCH_INFLIGHT_KEY_PREFIX = "nanzi:events:inflight:"

# 同一次领取内：Agent 抛异常或返回 error 均计一次失败，自动再跑；满额停在 failed，可手动重放。
# 路由缺失 / 身份无效等预检失败不进此循环（一次即 failed）。
MAX_DISPATCH_ATTEMPTS = 5
DEQUEUE_TIMEOUT_SEC = 5
_internal_precheck_dispatch: ContextVar[bool] = ContextVar(
    "internal_precheck_dispatch", default=False
)

_SUCCESS_AGENT_STATUSES = frozenset({"success", "ok", "done", "completed"})
# 事件中心无人值守：工具确认没有人点，不能标成「等待中」装作还会继续
_UNATTENDED_FAIL_AGENT_STATUSES = frozenset({"awaiting_permission"})
_AWAITING_AGENT_STATUSES = frozenset(
    {
        "awaiting_user",
        "awaiting_external_execution",
        "pending",
    }
)


class EventDispatchIdentityError(ValueError):
    """Raised when event dispatch has no valid source owner identity."""


async def load_active_executor_user_id(session: Any, executor_user_id: int) -> int:
    """Return ``executor_user_id`` when the user exists and ``status == 1``.

    非法/越界/停用一律抛 ``EventDispatchIdentityError``（调用方转 failed）：
    外部传入的执行人可能是外部系统大数字 ID（如 E10 userid 上亿亿级），超出
    平台 ``ai_agent_users.id`` 的 INTEGER 范围，直接查库会报
    ``NumericValueOutOfRange`` 把 session 事务搞坏——先按 int4 范围预检拒掉，
    不发查询。
    """
    from app.models.user import USER_STATUS_ENABLED, User

    try:
        uid = int(executor_user_id)
    except (TypeError, ValueError):
        uid = 0
    # ai_agent_users.id 为 INTEGER（int4）；越界不发查询，避免坏事务
    if uid <= 0 or uid > 2147483647:
        raise EventDispatchIdentityError(
            f"事件执行人无效或已停用 (executor_user_id={executor_user_id})"
        )
    result = await session.execute(
        select(User.id).where(
            User.id == uid,
            User.status == USER_STATUS_ENABLED,
        )
    )
    row_uid = result.scalar_one_or_none()
    if row_uid is None:
        raise EventDispatchIdentityError(
            f"事件执行人无效或已停用 (executor_user_id={executor_user_id})"
        )
    return int(row_uid)


def resolve_event_dispatch_user_info(
    owner_user_id: Optional[int],
    *,
    user_name: Optional[str] = None,
    real_name: Optional[str] = None,
    email: Optional[str] = None,
    role: Optional[str] = None,
    dept_code: Optional[str] = None,
) -> dict[str, Any]:
    """Build the user_info passed into ``agent_service.chat_completion``.

    Documented choice (§10)
    -----------------------
    Mirror scheduled tasks: use the **EventSource.owner_user_id** as the
    execution identity so agent ACL and credential grants apply. Never fall
    back to ``user_id=0`` (that path skips ACL). Missing / invalid / ``0``
    owners must refuse dispatch.
    """
    try:
        uid = int(owner_user_id) if owner_user_id is not None else 0
    except (TypeError, ValueError):
        uid = 0
    if uid <= 0:
        raise EventDispatchIdentityError(
            f"event source owner_user_id is missing or invalid ({owner_user_id!r}); "
            "refuse dispatch to avoid ACL bypass"
        )
    return {
        "user_id": uid,
        "user_name": user_name or "event-dispatch",
        "real_name": real_name or "Event Dispatch",
        "email": email,
        "role": role or "user",
        "dept_code": dept_code,
        "source": "event_dispatch",
        "is_event_dispatch": True,
    }


def classify_agent_run_status(run_result: Optional[dict[str, Any]]) -> str:
    """Map agent result status → success | awaiting | error.

    Missing status defaults to success (legacy mocks / older agents).
    ``awaiting_permission`` → error：事件派发无人值守，不能落成可恢复的等待态。
    """
    raw = str((run_result or {}).get("status") or "success").strip().lower()
    if raw in _SUCCESS_AGENT_STATUSES:
        return "success"
    if raw in _UNATTENDED_FAIL_AGENT_STATUSES:
        return "error"
    if raw in _AWAITING_AGENT_STATUSES or raw.startswith("awaiting"):
        return "awaiting"
    if raw in {"error", "failed", "cancelled", "canceled"}:
        return "error"
    # Unknown non-success → treat as error so we never fake completion.
    return "error"


def _is_empty_agent_output(run_result: Optional[dict[str, Any]]) -> bool:
    """success 但正文不可用 → 执行未完成：空壳（空串 / 纯 markdown 围栏），
    或 JSON 拦腰截断（开头像 JSON 却解析失败，如撞 max_tokens 上限）。

    只判**执行完整性**（输出有没有完整正文），不判输出内容的业务合法性
    （内容对错是消费方的事，事件中心零业务加工）。不完整按未完成重试，
    重试仍不完整则落 failed，避免「success 但结果不可用」的假完成。
    """
    raw = (run_result or {}).get("content")
    stripped = ("" if raw is None else str(raw)).strip()
    if not stripped:
        return True
    m = re.match(r"^```[a-zA-Z]*\s*([\s\S]*?)\s*```$", stripped)
    if m:
        stripped = m.group(1).strip()
    if not stripped or not stripped.strip("`").strip():
        # 空正文，或只剩残围栏（如模型只吐了 ```）
        return True
    # 开头像 JSON 却解析不了 → 多为生成被 max_tokens 切断（截断检测）；
    # 非 JSON 形态的输出不适用此判定（其它业务可能合法输出纯文本）
    if stripped.startswith("{"):
        try:
            json.loads(stripped)
        except (json.JSONDecodeError, ValueError):
            return True
    return False


_worker_task: Optional[asyncio.Task[None]] = None
_stop_event = asyncio.Event()
_in_flight: Set[asyncio.Task[None]] = set()
#: 本进程正在跑的 inbound event id；主动调用靠它区分「真在跑」vs「库里僵死的 dispatching」。
_in_flight_event_ids: Set[str] = set()
_STOP_IN_FLIGHT_TIMEOUT_SEC = 5.0
_LOOP_IDLE_SLEEP_SEC = 0.05


def is_event_dispatch_in_flight(event_id: str) -> bool:
    """本进程 worker 是否正在执行该事件（热重载后集合为空，僵死 dispatching 视为孤儿）。"""
    return str(event_id or "") in _in_flight_event_ids


def _dispatch_inflight_key(event_id: str) -> str:
    return f"{DISPATCH_INFLIGHT_KEY_PREFIX}{event_id}"


async def mark_event_dispatch_inflight(
    event_id: str, *, ttl_s: int | None = None
) -> None:
    """写入/续期跨节点 inflight 租约（Redis SET EX）。无 Redis 时静默跳过。"""
    eid = str(event_id or "").strip()
    if not eid:
        return
    client = redis_mod.redis_client
    if client is None:
        return
    ttl = int(ttl_s) if ttl_s is not None else _dispatch_stale_after_s()
    ttl = max(60, ttl)
    token = (
        os.environ.get("NODE_ID")
        or os.environ.get("INSTANCE_NAME")
        or "1"
    ).strip() or "1"
    try:
        await client.set(_dispatch_inflight_key(eid), token, ex=ttl)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "event dispatch: mark inflight lease failed for %s: %s", eid, exc
        )


async def clear_event_dispatch_inflight(event_id: str) -> None:
    """清除跨节点 inflight 租约。"""
    eid = str(event_id or "").strip()
    if not eid:
        return
    client = redis_mod.redis_client
    if client is None:
        return
    try:
        await client.delete(_dispatch_inflight_key(eid))
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "event dispatch: clear inflight lease failed for %s: %s", eid, exc
        )


async def is_event_dispatch_inflight_anywhere(event_id: str) -> bool:
    """本进程 in-flight **或** Redis 租约存在 → 任一节点仍在跑，不可回收。"""
    eid = str(event_id or "").strip()
    if not eid:
        return False
    if is_event_dispatch_in_flight(eid):
        return True
    client = redis_mod.redis_client
    if client is None:
        return False
    try:
        return bool(await client.exists(_dispatch_inflight_key(eid)))
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "event dispatch: inflight lease probe failed for %s: %s", eid, exc
        )
        # 探测失败时偏保守：当作仍在飞，避免误回收导致双跑
        return True

_EVENT_PROMPT_FIELDS = (
    "id",
    "source_key",
    "external_id",
    "type",
    "subject",
    "summary",
    "detail",
    "link",
    "raw_preview",
)


def is_event_dispatch_worker_enabled() -> bool:
    """Return False when ``EVENT_DISPATCH_WORKER`` is 0/false/off (tests/local)."""
    raw = os.environ.get("EVENT_DISPATCH_WORKER", "1").strip().lower()
    return raw not in {"0", "false", "off", "no"}


_EMPTY_LABEL_LINE_RE = re.compile(r"^[^：:\n]{1,24}[：:]\s*$")


def _strip_empty_label_lines(text: str) -> str:
    """剔除占位替换后只剩「标签：」的空尾巴行（如节点提示词未配置时），并压缩多余空行。"""
    kept = [
        line
        for line in text.splitlines()
        if not _EMPTY_LABEL_LINE_RE.match(line)
    ]
    out = "\n".join(kept)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def event_field_map(event: InboundEvent) -> dict[str, str]:
    """Standard event fields available to the event-context prompt."""
    return {
        key: "" if getattr(event, key, None) is None else str(getattr(event, key))
        for key in _EVENT_PROMPT_FIELDS
    }


#: 事件上下文固定骨架（路由不再携带提示词模板；任务说明在 agent 系统提示词）。
_EVENT_CONTEXT_HEADER = "事件上下文："
_EVENT_CONTEXT_TEMPLATE = (
    "类型：{type}\n"
    "外部单号：{external_id}\n"
    "摘要：{summary}\n"
    "节点要求：{detail}\n"
    "事件负载：{raw_preview}\n"
)


def build_event_prompt(event: InboundEvent) -> str:
    """固定组装事件上下文，**不**再渲染路由提示词模板（该字段已废弃）。

    prompt = agent 系统提示词（任务说明）+ 技能 + 本函数产出的事件上下文。
    picc 传入的节点提示词（``detail``）与事件负载（``raw_preview``）必达 prompt；
    空值的「标签：」行由 ``_strip_empty_label_lines`` 剔除。
    """
    fields = event_field_map(event)
    rendered = _EVENT_CONTEXT_TEMPLATE
    for key, value in fields.items():
        rendered = rendered.replace("{{" + key + "}}", value)
        rendered = rendered.replace("{" + key + "}", value)
    body = _strip_empty_label_lines(rendered)
    if body:
        return f"{_EVENT_CONTEXT_HEADER}\n{body}"
    return f"Inbound event {fields.get('type') or 'event'} (id={fields.get('id', '')})"


def select_primary_route(routes: Sequence[EventRoute]) -> Optional[EventRoute]:
    """Highest priority = lowest ``priority`` number; tie-break by ``id``."""
    if not routes:
        return None
    return sorted(routes, key=lambda r: (int(r.priority), str(r.id)))[0]


async def run_event_agent(
    agent_id: str,
    prompt: str,
    *,
    dispatch_mode: str,
    owner_user_id: int,
) -> dict[str, Any]:
    """Run one agent turn for an inbound event.

    **Chosen entrypoint:** ``agent_service.chat_completion``.
    Tests should monkeypatch this function; do not call the LLM in unit tests.

    调用方若先标记内部预审，取数不得回退到全局个人 OIDC。
    """
    from app.services.ai.agent_service import agent_service

    conversation_id = f"event_{uuid.uuid4().hex}"
    user_info = {
        **resolve_event_dispatch_user_info(owner_user_id),
        "dispatch_mode": dispatch_mode,
    }
    if _internal_precheck_dispatch.get():
        user_info["internal_precheck"] = True
    # 事件中心无人值守：对齐定时任务默认 allow，避免 Bash/exec_command 卡在 awaiting_permission
    result = await agent_service.chat_completion(
        messages=[{"role": "user", "content": prompt}],
        agent_id=agent_id,
        conversation_id=conversation_id,
        user_info=user_info,
        enable_multi_agent=True,
        permission_options={"approval_mode": "allow"},
    )
    out: dict[str, Any] = dict(result or {})
    out.setdefault("conversation_id", conversation_id)
    out.setdefault("agent_id", agent_id)
    return out


async def _load_event(session, event_id: str) -> Optional[InboundEvent]:
    result = await session.execute(
        select(InboundEvent).where(InboundEvent.id == event_id)
    )
    return result.scalar_one_or_none()


async def _load_event_source(session, source_key: str) -> Optional[EventSource]:
    result = await session.execute(
        select(EventSource).where(EventSource.source_key == source_key)
    )
    return result.scalar_one_or_none()


async def _claim_inbound_event(session, event_id: str) -> bool:
    """Atomically claim a queued event for dispatch.

    ``UPDATE ... WHERE id=? AND status='queued' SET status='dispatching'``.
    Returns True only when this worker won the claim (rowcount == 1).
    Replay must reset status to ``queued`` before re-enqueue so the same mutex
    applies.
    """
    stmt = (
        update(InboundEvent)
        .where(
            InboundEvent.id == event_id,
            InboundEvent.status == "queued",
        )
        .values(
            status="dispatching",
            updated_at=datetime.utcnow(),
        )
    )
    result = await session.execute(stmt)
    await session.commit()
    return int(getattr(result, "rowcount", 0) or 0) == 1


async def _load_enabled_routes_for_hits(
    session, route_hit_ids: Sequence[str]
) -> list[EventRoute]:
    if not route_hit_ids:
        return []
    result = await session.execute(
        select(EventRoute).where(
            EventRoute.id.in_(list(route_hit_ids)),
            EventRoute.enabled.is_(True),
        )
    )
    return list(result.scalars().all())


def _normalize_route_hits(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [str(x) for x in raw if x is not None and str(x)]


async def _persist_dispatch(
    session,
    event: InboundEvent,
    *,
    status: str,
    dispatch: dict[str, Any],
) -> bool:
    """Terminal (or fail-fast) write only while status is still ``dispatching``."""
    stmt = (
        update(InboundEvent)
        .where(
            InboundEvent.id == event.id,
            InboundEvent.status == "dispatching",
        )
        .values(
            status=status,
            dispatch=dispatch,
            updated_at=datetime.utcnow(),
        )
    )
    result = await session.execute(stmt)
    await session.commit()
    rowcount = int(getattr(result, "rowcount", 0) or 0)
    if rowcount == 0:
        logger.warning(
            "event dispatch: CAS persist lost for %s → %s (not dispatching)",
            event.id,
            status,
        )
        return False
    event.status = status
    event.dispatch = dispatch
    return True


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _duration_ms(started_at: str, finished_at: str) -> int:
    """ISO 起止时间差（毫秒）；解析失败则 0。"""
    try:
        start = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
        end = datetime.fromisoformat(finished_at.replace("Z", "+00:00"))
        return max(0, int((end - start).total_seconds() * 1000))
    except Exception:  # noqa: BLE001
        return 0


async def notify_event_dispatch_outcome(
    *,
    owner_user_id: int,
    event_id: str,
    status: str,
    dispatch: dict[str, Any],
    event_type: Optional[str] = None,
    summary: Optional[str] = None,
) -> Optional[int]:
    """出站 A：通知来源 owner，并把 notification 关联同一次 execution（ADR §8.2 D4）。

    ``resource_type=event_dispatch`` + ``resource_id=<run_id|event_id>``，
    metadata 含 event_id / run_id / trace_id / status，便于结局页关联。
    """
    if owner_user_id <= 0:
        return None
    run_id = str(
        dispatch.get("run_id")
        or dispatch.get("trace_id")
        or event_id
    )
    title_map = {
        "dispatched": "事件已处理",
        "awaiting": "事件等待中",
        "failed": "事件处理失败",
    }
    title = title_map.get(status, f"事件状态：{status}")
    body_bits = [
        f"事件 {event_id}",
        f"类型 {event_type or '-'}",
        f"执行 {run_id}",
        f"状态 {status}",
    ]
    if summary:
        body_bits.append(str(summary)[:200])
    content = " · ".join(body_bits)
    level = "error" if status == "failed" else ("warning" if status == "awaiting" else "info")
    try:
        from app.core.orm import AsyncSessionLocal as _Session
        from app.services.portal_notification_service import PortalNotificationService

        async with _Session() as session:
            row = await PortalNotificationService.create(
                session,
                user_id=int(owner_user_id),
                title=title,
                content=content,
                level=level,
                category="event_dispatch",
                resource_type="event_dispatch",
                resource_id=run_id,
                metadata={
                    "event_id": event_id,
                    "run_id": run_id,
                    "trace_id": dispatch.get("trace_id"),
                    "status": status,
                    "agent_status": dispatch.get("agent_status"),
                    "target_agent_id": dispatch.get("target_agent_id"),
                },
            )
            await session.commit()
            return int(getattr(row, "id", 0) or 0) or None
    except Exception as exc:  # noqa: BLE001 - notify must not fail dispatch
        logger.warning(
            "event dispatch: notify owner %s for %s failed: %s",
            owner_user_id,
            event_id,
            exc,
            exc_info=True,
        )
        return None


async def process_inbound_event(event_id: str) -> Optional[str]:
    """Dequeue handler: claim → load route/source → run agent with retries.

    Returns the terminal status (``dispatched`` / ``failed`` / ``awaiting``)
    or ``None`` when the event is missing / claim lost / skipped.
    """
    async with AsyncSessionLocal() as session:
        claimed = await _claim_inbound_event(session, event_id)
        if not claimed:
            event = await _load_event(session, event_id)
            if event is None:
                logger.warning(
                    "event dispatch: inbound event %s not found; skip", event_id
                )
                return None
            if event.status == "dispatched":
                logger.info(
                    "event dispatch: %s already dispatched; skip", event_id
                )
                return "dispatched"
            logger.info(
                "event dispatch: %s claim lost (status=%s); skip",
                event_id,
                event.status,
            )
            return None

        event = await _load_event(session, event_id)
        if event is None:
            logger.warning("event dispatch: inbound event %s not found; skip", event_id)
            return None

        hit_ids = _normalize_route_hits(event.route_hits)
        routes = await _load_enabled_routes_for_hits(session, hit_ids)
        route = select_primary_route(routes)
        if route is None:
            dispatch = {
                "error": "no enabled route in route_hits",
                "route_hits": hit_ids,
                "attempts": 0,
            }
            await _persist_dispatch(
                session, event, status="failed", dispatch=dispatch
            )
            return "failed"

        executor_raw = getattr(event, "executor_user_id", None)
        request_key = str(getattr(event, "request_key", None) or "").strip()
        if executor_raw is not None or request_key:
            if executor_raw is None:
                dispatch = {
                    "error": "事件执行人无效或未指定",
                    "route_hits": hit_ids,
                    "attempts": 0,
                    "source_key": event.source_key,
                }
                await _persist_dispatch(
                    session, event, status="failed", dispatch=dispatch
                )
                return "failed"
            try:
                owner_user_id = await load_active_executor_user_id(
                    session, int(executor_raw)
                )
                resolve_event_dispatch_user_info(owner_user_id)
            except (TypeError, ValueError, EventDispatchIdentityError) as exc:
                dispatch = {
                    "error": str(exc) if isinstance(exc, EventDispatchIdentityError)
                    else f"事件执行人无效 ({executor_raw!r})",
                    "route_hits": hit_ids,
                    "attempts": 0,
                    "source_key": event.source_key,
                }
                await _persist_dispatch(
                    session, event, status="failed", dispatch=dispatch
                )
                return "failed"
        else:
            source = await _load_event_source(session, event.source_key)
            owner_raw = getattr(source, "owner_user_id", None) if source else None
            try:
                owner_user_id = int(owner_raw) if owner_raw is not None else 0
                resolve_event_dispatch_user_info(owner_user_id)
            except (TypeError, ValueError, EventDispatchIdentityError) as exc:
                dispatch = {
                    "error": str(exc) if isinstance(exc, EventDispatchIdentityError)
                    else (
                        f"event source owner_user_id is missing or invalid "
                        f"({owner_raw!r}); refuse dispatch to avoid ACL bypass"
                    ),
                    "route_hits": hit_ids,
                    "attempts": 0,
                    "source_key": event.source_key,
                }
                await _persist_dispatch(
                    session, event, status="failed", dispatch=dispatch
                )
                return "failed"

        target_agent_id = str(route.target_agent_id)
        dispatch_mode = str(route.dispatch_mode or "direct")
        prompt = build_event_prompt(event)
        # Snapshot scalars before long agent call (session may expire).
        event_id_snap = event.id
        route_id_snap = route.id
        owner_user_id_snap = owner_user_id
        internal_precheck_snap = bool(request_key) or executor_raw is not None
        event_type_snap = str(getattr(event, "type", "") or "")
        event_summary_snap = getattr(event, "summary", None)

    started_at = _utc_now_iso()
    last_error: Optional[str] = None
    run_result: Optional[dict[str, Any]] = None
    attempts = 0
    precheck_token = _internal_precheck_dispatch.set(internal_precheck_snap)
    try:
        for attempt in range(1, MAX_DISPATCH_ATTEMPTS + 1):
            attempts = attempt
            try:
                run_result = await run_event_agent(
                    target_agent_id,
                    prompt,
                    dispatch_mode=dispatch_mode,
                    owner_user_id=owner_user_id_snap,
                )
                # Guard: direct must keep the configured agent id.
                called_agent = str(
                    (run_result or {}).get("agent_id") or target_agent_id
                )
                if called_agent != target_agent_id:
                    raise RuntimeError(
                        f"agent id rewritten: expected {target_agent_id!r}, "
                        f"got {called_agent!r}"
                    )
                outcome = classify_agent_run_status(run_result)
                if outcome == "success" and _is_empty_agent_output(run_result):
                    # 空壳输出（如模型只吐了 ``` 围栏）不算完成，按未完成重试
                    last_error = "agent 输出为空壳（无正文），按未完成重试"
                    logger.warning(
                        "event dispatch: attempt %s/%s empty output for %s: retrying",
                        attempt,
                        MAX_DISPATCH_ATTEMPTS,
                        event_id_snap,
                    )
                elif outcome in {"success", "awaiting"}:
                    last_error = None
                    break
                else:
                    agent_status = str((run_result or {}).get("status") or "error")
                    if agent_status.lower() in _UNATTENDED_FAIL_AGENT_STATUSES:
                        last_error = (
                            "事件派发无人值守，工具需确认时无法继续"
                            f"（agent status={agent_status}）"
                        )
                    else:
                        last_error = f"agent status={agent_status}"
                    logger.warning(
                        "event dispatch: attempt %s/%s agent error for %s: %s",
                        attempt,
                        MAX_DISPATCH_ATTEMPTS,
                        event_id_snap,
                        last_error,
                    )
            except Exception as exc:  # noqa: BLE001 - retry then mark failed
                last_error = str(exc)
                run_result = None
                logger.warning(
                    "event dispatch: attempt %s/%s failed for %s: %s",
                    attempt,
                    MAX_DISPATCH_ATTEMPTS,
                    event_id_snap,
                    exc,
                    exc_info=True,
                )
            if last_error is None:
                break
            if attempt < MAX_DISPATCH_ATTEMPTS:
                await asyncio.sleep(0.05 * attempt)
    finally:
        _internal_precheck_dispatch.reset(precheck_token)

    async def _finish(terminal: str, dispatch: dict[str, Any]) -> str:
        async with AsyncSessionLocal() as session:
            event = await _load_event(session, event_id_snap)
            if event is None:
                logger.warning(
                    "event dispatch: event %s disappeared after run", event_id_snap
                )
                return terminal
            if str(getattr(event, "status", "") or "") == "cancelled":
                # 协作式停止：执行期间被手动取消 → 不覆盖终态，只留痕
                logger.info(
                    "event dispatch: event %s cancelled during run; outcome discarded",
                    event_id_snap,
                )
                return "cancelled"
            persisted = await _persist_dispatch(
                session, event, status=terminal, dispatch=dispatch
            )
            if not persisted:
                return terminal
        notif_id = await notify_event_dispatch_outcome(
            owner_user_id=owner_user_id_snap,
            event_id=event_id_snap,
            status=terminal,
            dispatch=dispatch,
            event_type=event_type_snap,
            summary=dispatch.get("output") or event_summary_snap,
        )
        if notif_id:
            dispatch["notification_id"] = notif_id
        return terminal

    finished_at = _utc_now_iso()
    base_dispatch = {
        "dispatch_mode": dispatch_mode,
        "target_agent_id": target_agent_id,
        "route_id": route_id_snap,
        "attempts": attempts,
        "owner_user_id": owner_user_id_snap,
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_ms": _duration_ms(started_at, finished_at),
    }

    if last_error is not None or run_result is None:
        dispatch = {
            **base_dispatch,
            "error": last_error or "unknown dispatch error",
        }
        if run_result is not None:
            raw_content = run_result.get("content")
            content_text = persist_agent_output_text(
                "" if raw_content is None else str(raw_content)
            )
            dispatch.update(
                {
                    "conversation_id": run_result.get("conversation_id"),
                    "trace_id": run_result.get("trace_id"),
                    "run_id": run_result.get("trace_id") or run_result.get("run_id"),
                    "agent_name": run_result.get("agent_name"),
                    "agent_status": str(run_result.get("status") or "error"),
                    "output": content_text,
                }
            )
        return await _finish("failed", dispatch)

    outcome = classify_agent_run_status(run_result)
    agent_status = str(run_result.get("status") or "success")
    raw_content = run_result.get("content")
    # 不截断；若是 JSON 对象（含 markdown 围栏）则落成纯 JSON，供 V1/门户直接解析
    content_text = persist_agent_output_text(
        "" if raw_content is None else str(raw_content)
    )
    if outcome == "success":
        dispatch = {
            **base_dispatch,
            "conversation_id": run_result.get("conversation_id"),
            "trace_id": run_result.get("trace_id"),
            "run_id": run_result.get("trace_id") or run_result.get("run_id"),
            "agent_name": run_result.get("agent_name"),
            "agent_status": agent_status,
            "output": content_text,
        }
        return await _finish("dispatched", dispatch)

    # awaiting：不计入自动重试预算；停在 awaiting，靠人工重放继续
    dispatch = {
        **base_dispatch,
        "conversation_id": run_result.get("conversation_id"),
        "trace_id": run_result.get("trace_id"),
        "run_id": run_result.get("trace_id") or run_result.get("run_id"),
        "agent_name": run_result.get("agent_name"),
        "agent_status": agent_status,
        "output": content_text,
        "error": f"agent status={agent_status}",
    }
    return await _finish("awaiting", dispatch)


def _discard_in_flight(task: asyncio.Task[None]) -> None:
    _in_flight.discard(task)


def _prune_in_flight() -> None:
    for task in list(_in_flight):
        if task.done():
            _in_flight.discard(task)


async def _run_one(event_id: str) -> None:
    eid = str(event_id)
    _in_flight_event_ids.add(eid)
    await mark_event_dispatch_inflight(eid)
    renew_stop = asyncio.Event()

    async def _renew_lease() -> None:
        # 长任务续期：TTL = stale 阈值，约每 1/3 TTL 续一次，避免他节点误回收
        interval = max(20.0, float(_dispatch_stale_after_s()) / 3.0)
        while not renew_stop.is_set():
            try:
                await asyncio.wait_for(renew_stop.wait(), timeout=interval)
                break
            except asyncio.TimeoutError:
                await mark_event_dispatch_inflight(eid)

    renew_task = asyncio.create_task(_renew_lease())
    try:
        await process_inbound_event(event_id)
    except asyncio.CancelledError:
        # 优雅停机中断（stop/热重载）：置回 queued 让重启后重跑，不落 failed
        try:
            async with AsyncSessionLocal() as session:
                event = await _load_event(session, event_id)
                if event is not None and event.status == "dispatching":
                    event.status = "queued"
                    event.dispatch = None
                    await session.commit()
        except Exception as persist_exc:  # noqa: BLE001
            logger.error(
                "event dispatch: failed to requeue on cancel for %s: %s",
                event_id,
                persist_exc,
            )
        raise
    except Exception as exc:  # noqa: BLE001 - keep slot / loop healthy
        logger.error(
            "event dispatch: unhandled error for %s: %s",
            event_id,
            exc,
            exc_info=True,
        )
        # 兜底落 failed：意外异常若不写终态，事件会悬空 dispatching 直到 stale 回收
        try:
            async with AsyncSessionLocal() as session:
                event = await _load_event(session, event_id)
                if event is not None and event.status == "dispatching":
                    await _persist_dispatch(
                        session,
                        event,
                        status="failed",
                        dispatch={"error": f"unhandled dispatch error: {exc}"},
                    )
        except Exception as persist_exc:  # noqa: BLE001
            logger.error(
                "event dispatch: failed to persist crash outcome for %s: %s",
                event_id,
                persist_exc,
            )
    finally:
        renew_stop.set()
        renew_task.cancel()
        try:
            await renew_task
        except asyncio.CancelledError:
            pass
        await clear_event_dispatch_inflight(eid)
        _in_flight_event_ids.discard(eid)


#: 唯一僵死阈值配置 ``EVENT_DISPATCH_STALE_S``：``dispatching`` 超过此时长才视为确认死亡可回收（秒）。
#: 默认 600：Agent 单次常 2–3 分钟、重试 3 次最坏约 9 分钟；回收前还会排除本进程
#: in-flight **以及** Redis 跨节点租约（真在跑的不回收），阈值只兜确认死亡的僵死行。
#: internal_precheck.public_status 的对外状态判定同读此配置，不再各自写死。
def _dispatch_stale_after_s() -> int:
    raw = str(os.environ.get("EVENT_DISPATCH_STALE_S") or "").strip()
    try:
        return max(60, int(raw)) if raw else 600
    except ValueError:
        return 600


async def reclaim_stale_dispatching(*, stale_after_s: int | None = None) -> int:
    """唯一回收器：回收「确认死亡」的 ``dispatching``，统一动作 = 置 ``queued`` +
    清 ``dispatch`` + enqueue 补队。``updated_at`` 早于阈值才回收；``request_key``
    占用行（内部预审）不回收；本进程 in-flight / Redis 跨节点租约持有中的不回收。
    启动与 worker 空闲时都调这一个入口，避免一次入站被误二次执行。
    """
    from app.services.events.dispatch_queue import enqueue_event_dispatch

    stale_s = int(stale_after_s) if stale_after_s is not None else _dispatch_stale_after_s()
    cutoff = datetime.utcnow() - timedelta(seconds=stale_s)
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(InboundEvent).where(InboundEvent.status == "dispatching")
        )
        rows = list(result.scalars().all())
        ids: list[str] = []
        now = datetime.utcnow()
        for event in rows:
            request_key = getattr(event, "request_key", None)
            if request_key is not None and str(request_key).strip():
                continue
            eid = str(event.id)
            if await is_event_dispatch_inflight_anywhere(eid):
                continue
            updated = getattr(event, "updated_at", None)
            # 无 updated_at 视为陈旧；有则必须早于 cutoff
            if updated is not None and updated > cutoff:
                continue
            event.status = "queued"
            event.dispatch = None
            event.updated_at = now
            ids.append(eid)
        if not ids:
            return 0
        await session.commit()

    enqueued = 0
    for eid in ids:
        try:
            await enqueue_event_dispatch(eid)
            enqueued += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "event dispatch: stale reclaim enqueue failed for %s: %s",
                eid,
                exc,
            )
    logger.warning(
        "event dispatch: reclaim stale dispatching→queued count=%s enqueued=%s stale_after_s=%s",
        len(ids),
        enqueued,
        stale_s,
    )
    return len(ids)


def _queued_stale_after_s() -> int:
    raw = str(os.environ.get("EVENT_QUEUED_STALE_S") or "").strip()
    try:
        return max(10, int(raw)) if raw else 60
    except ValueError:
        return 60


async def reclaim_stale_queued(
    *, stale_after_s: int | None = None, immediate: bool = False
) -> int:
    """唯一补队器：捞取 ``status='queued'`` 且又不在 Redis 队列里的孤儿事件重新入队。

    周期运行时按 ``stale_after_s``（``EVENT_QUEUED_STALE_S``，默认 60s）阈值过滤，
    避免和正常入队抢跑；``immediate=True``（启动恢复）忽略时间阈值——重启/
    队列丢失后所有孤儿立即补队，不留「已落库但没人处理」的空窗。
    """
    from app.services.events.dispatch_queue import (
        enqueue_event_dispatch,
        list_queued_event_ids,
    )

    queued_in_redis = await list_queued_event_ids()
    if queued_in_redis is None:
        return 0

    stale_s = int(stale_after_s) if stale_after_s is not None else _queued_stale_after_s()
    cutoff = datetime.utcnow() - timedelta(seconds=stale_s)
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(InboundEvent).where(InboundEvent.status == "queued")
        )
        rows = list(result.scalars().all())
        ids: list[str] = []
        now = datetime.utcnow()
        for event in rows:
            if not getattr(event, "route_hits", None):
                continue
            eid = str(event.id)
            if eid in _in_flight_event_ids or eid in queued_in_redis:
                continue
            updated = getattr(event, "updated_at", None)
            if not immediate and updated is not None and updated > cutoff:
                continue
            event.updated_at = now
            ids.append(eid)
        if not ids:
            return 0
        await session.commit()

    enqueued = 0
    for eid in ids:
        try:
            await enqueue_event_dispatch(eid)
            enqueued += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "event dispatch: queued orphan re-enqueue failed for %s: %s",
                eid,
                exc,
            )
    logger.warning(
        "event dispatch: reclaim stale queued count=%s enqueued=%s stale_after_s=%s",
        len(ids),
        enqueued,
        stale_s,
    )
    return enqueued


async def dispatch_worker_loop() -> None:
    """Elastic dispatcher: one loop, dynamic in-flight tasks up to ``target``."""
    logger.info("Event dispatch worker loop started")
    try:
        await reclaim_stale_dispatching()
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "event dispatch: startup stale reclaim failed: %s", exc, exc_info=True
        )
    try:
        await reclaim_stale_queued(immediate=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "event dispatch: startup queued reclaim failed: %s", exc, exc_info=True
        )
    target = 1
    idle_since: Optional[float] = None
    last_logged_target: Optional[int] = None
    last_stale_reclaim = 0.0
    stale_reclaim_every_s = 300.0
    last_queued_reclaim = 0.0
    queued_reclaim_every_s = 60.0

    while not _stop_event.is_set():
        now_mono = time.monotonic()
        if now_mono - last_stale_reclaim >= stale_reclaim_every_s:
            last_stale_reclaim = now_mono
            try:
                await reclaim_stale_dispatching()
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "event dispatch: periodic stale reclaim failed: %s",
                    exc,
                    exc_info=True,
                )
        if now_mono - last_queued_reclaim >= queued_reclaim_every_s:
            last_queued_reclaim = now_mono
            try:
                await reclaim_stale_queued()
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "event dispatch: periodic queued reclaim failed: %s",
                    exc,
                    exc_info=True,
                )
        try:
            queue_len = await dispatch_queue_length()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "event dispatch: queue length error: %s", exc, exc_info=True
            )
            queue_len = 0

        now = time.monotonic()
        if queue_len > 0:
            idle_since = None
            idle_seconds = 0.0
        elif idle_since is None:
            idle_since = now
            idle_seconds = 0.0
        else:
            idle_seconds = now - idle_since

        in_flight_n = len(_in_flight)
        target = compute_target_concurrency(
            queue_len,
            current_target=target,
            in_flight=in_flight_n,
            idle_seconds=idle_seconds,
        )
        if target != last_logged_target:
            logger.info(
                "event dispatch: target=%s in_flight=%s queue_len=%s",
                target,
                in_flight_n,
                queue_len,
            )
            last_logged_target = target

        _prune_in_flight()
        in_flight_n = len(_in_flight)

        if in_flight_n < target:
            try:
                event_id = await dequeue_event_dispatch(timeout=DEQUEUE_TIMEOUT_SEC)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "event dispatch: dequeue error: %s", exc, exc_info=True
                )
                await asyncio.sleep(1)
                continue

            if event_id is not None:
                task = asyncio.create_task(
                    _run_one(event_id), name=f"event-dispatch-{event_id[:12]}"
                )
                _in_flight.add(task)
                task.add_done_callback(_discard_in_flight)
        else:
            await asyncio.sleep(_LOOP_IDLE_SLEEP_SEC)

    logger.info("Event dispatch worker loop stopped")


def start_event_dispatch_worker() -> Optional[asyncio.Task[None]]:
    """Spawn the background loop when enabled; idempotent."""
    global _worker_task
    if not is_event_dispatch_worker_enabled():
        logger.info("EVENT_DISPATCH_WORKER disabled; not starting dispatch worker")
        return None
    if _worker_task is not None and not _worker_task.done():
        return _worker_task
    _stop_event.clear()
    _worker_task = asyncio.create_task(
        dispatch_worker_loop(), name="event-dispatch-worker"
    )
    logger.info("Event dispatch worker task created")
    return _worker_task


async def stop_event_dispatch_worker() -> None:
    """Signal the loop to exit, then drain in-flight dispatch tasks."""
    global _worker_task
    if _worker_task is None:
        return
    _stop_event.set()
    try:
        await asyncio.wait_for(_worker_task, timeout=_STOP_IN_FLIGHT_TIMEOUT_SEC)
    except asyncio.TimeoutError:
        _worker_task.cancel()
        try:
            await _worker_task
        except asyncio.CancelledError:
            pass
        logger.warning("Event dispatch worker loop stop timed out; cancelled")

    pending = [t for t in _in_flight if not t.done()]
    if pending:
        done, still_pending = await asyncio.wait(
            pending,
            timeout=_STOP_IN_FLIGHT_TIMEOUT_SEC,
        )
        for _ in done:
            pass
        for task in still_pending:
            task.cancel()
        if still_pending:
            await asyncio.gather(*still_pending, return_exceptions=True)
            logger.warning(
                "event dispatch: cancelled %s in-flight task(s) on stop",
                len(still_pending),
            )
    _in_flight.clear()
    _worker_task = None
    _stop_event.clear()
    logger.info("Event dispatch worker stopped")
