"""差旅报销预审 · 事件中心入站（费控 flowId 主键）。

与出差平行：lean 入站 → Agent（命名 SQL + 规则技能）→ 完整结论卡。
flowId 与 Mozi 一致：字符串，费控请求 ID（数字串）或 KSCCL 单号；
与 Portal requestId 是不同字段，不要混用。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import uuid
from typing import Any, Mapping, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.approval.travel_events import (
    coerce_owner_user_id,
    resolve_card_from_dispatch,
)
from app.services.approval.travel_review import (
    TravelReviewParseError,
    agent_travel_review_card_is_complete,
    parse_agent_review_json,
)
from app.services.ai.sql_query_packages import SqlPackageError, validate_flow_id

logger = logging.getLogger(__name__)

TRAVEL_EXPENSE_SOURCE_KEY = "approval-travel-expense-review"
TRAVEL_EXPENSE_EVENT_TYPE = "approval.travel_expense_review"
TRAVEL_EXPENSE_SOURCE_ID = "src-approval-travel-expense-review"
TRAVEL_EXPENSE_ROUTE_ID = "route-approval-travel-expense-review"
TRAVEL_EXPENSE_AGENT_ID_DEFAULT = "sys-agent-travel-expense-review"
TRAVEL_EXPENSE_WORKFLOW_ID_DEFAULT = "-801"

TRAVEL_EXPENSE_PROMPT_TEMPLATE = (
    "你是差旅报销预审助手。已挂载技能 travel-expense-review-checklist（对齐 Mozi "
    "kingcloud-travel-review：**脚本优先**）。\n\n"
    "1) **先** `run_named_sql_query(package=\"kingcloud-travel-expense\", "
    "query=\"travel_claim\", params=…)`；flow_id 见摘要 flow= / 外部单号费控段"
    "（字符串：费控请求 ID 或 KSCCL，勿与 Portal requestId 混用）。"
    "取数工具只对接数据；完整 JSON 在 `meta.script_input_path`。\n"
    "2) **再** Bash/`exec_command` **只执行一行短命令**（规则只在脚本里跑）："
    "`python scripts/run_travel_expense_rule_checks.py <meta.script_input_path>`。"
    "禁止把 JSON/脚本源码粘进命令；禁止反复试错 Bash；不要手写规则。\n"
    "3) 结论卡 `checks[]` **必须用**脚本 `display_checks`，逐项对应、不得增删"
    "（取数完整/行程日期/住宿费/飞机/火车票/金额与发票/境外餐标/其他类型/出差事由）；"
    "**禁止**把 `rule_checks` 平铺进卡。"
    "`rule_checks` 仅保留明细、禁止改写。展示名用 `item_label`。\n"
    "4) 只改写已有的出差事由一行（`llm_check_ids` 默认 purpose_quality）。"
    "没有可核数据的项已经是通过，依据含「默认通过」，原样保留。\n"
    "5) 整单结论优先用 `summary.verdict`；输出完整结论卡 JSON（与出差同构）。\n"
    "必填：decision、suggested_action、risk、confidence、headline、suggested_comment、"
    "checks、reasons、source。\n"
    "类型：{type}\n"
    "外部单号：{external_id}\n"
    "摘要：{summary}\n"
)

FLOW_ID_IN_TEXT = re.compile(
    r"(?:[0-9]{10,32}|KSCCL[0-9]{8,32})", re.IGNORECASE
)


def travel_expense_agent_id() -> str:
    raw = str(os.environ.get("TRAVEL_EXPENSE_REVIEW_AGENT_ID") or "").strip()
    return raw or TRAVEL_EXPENSE_AGENT_ID_DEFAULT


def is_expense_trial_item(item: Mapping[str, Any]) -> bool:
    """报销试跑分流：只认 agent / workflow，不用「有 flow_id」误伤出差。

    picc 契约：``agent_id=sys-agent-travel-expense-review`` 或 ``workflow_id=-801``。
    仅带 flow_id 不够（避免以后出差 items 扩展字段时串线）。
    """
    agent = str(item.get("agent_id") or item.get("agentId") or "").strip()
    wid = str(item.get("workflow_id") or item.get("workflowId") or "").strip()
    if agent == travel_expense_agent_id():
        return True
    if wid == TRAVEL_EXPENSE_WORKFLOW_ID_DEFAULT:
        return True
    return False


TRAVEL_EXPENSE_AGENT_VERSION_ID = "v1-travel-expense-review"
TRAVEL_EXPENSE_SYSTEM_PROMPT = (
    "你是「差旅报销预审助手」，技能 travel-expense-review-checklist"
    "（对齐 Mozi kingcloud-travel-review：**脚本优先，模型只补语义**）。\n\n"
    "分工：工具只取数；规则只在技能 scripts 执行；模型只补 `llm_check_ids`。\n\n"
    "强制流程：\n"
    "1) **先** `run_named_sql_query(package=\"kingcloud-travel-expense\", "
    "query=\"travel_claim\", params='{\"flow_id\":\"<费控flowId或KSCCL>\"}')`；"
    "flowId 为字符串（费控请求 ID / KSCCL），勿与 Portal requestId 混用。"
    "完整 JSON 在返回的 `meta.script_input_path`。\n"
    "2) **再** Bash/`exec_command` **只跑一行短命令**："
    "`python scripts/run_travel_expense_rule_checks.py <meta.script_input_path>`。"
    "禁止把 JSON/脚本源码粘进命令；禁止反复试错 Bash；不要手写规则。\n"
    "3) 只采信脚本 JSON。结论卡 `checks[]` 与 **`display_checks` 逐项对应，不得增删**；"
    "**禁止**平铺 `rule_checks`。"
    "`rule_checks` 禁止改写；展示名用中文 `item_label`；`ok=false` 可 degraded 但 checks 非空。\n"
    "4) 只改写已有的出差事由一行（`result=pending`，`llm_check_ids` 默认 `purpose_quality`）；"
    "不要再发明 invoice_title_semantic 覆盖 B05。"
    "没有可核数据的项 `result=pass` 且依据含「默认通过」，原样保留。\n"
    "5) 汇总优先 `summary.verdict`；否则任一 rule fail → 预审不通过 / red；"
    "无 fail 有 warn → 需关注 / yellow；全 pass → 通过 / green。"
    "没有住宿票等无数据项已经是通过，不得改成需关注或不通过，也不得删项。"
    "整单 `预审未完成` 表示取数或行程倒置，不是预审不通过。\n"
    "6) 输出**完整**结论卡 JSON（与出差同构）。\n\n"
    "只输出一个 JSON 对象，须含：`decision`、`suggested_action`、`risk`、`confidence`、"
    "`headline`、`suggested_comment`、`checks[]`、`reasons[]`、`source`"
    "（含 request_id、flow_id、workflow_id）。\n"
    "三态：通过→green/approve；需关注→yellow/return；不通过→red/reject|return。"
    "禁止编造单据事实。"
)


def normalize_expense_flow_id(raw: Any) -> str:
    """校验并规范化费控 flowId（字符串格式）；非法 → SqlPackageError。"""
    return validate_flow_id(raw)


def extract_flow_id_candidate(*blobs: Any) -> str:
    for blob in blobs:
        if blob is None:
            continue
        if isinstance(blob, Mapping):
            for key in ("flow_id", "flowId", "FLOW_ID"):
                val = blob.get(key)
                if val is not None and str(val).strip():
                    return str(val).strip()
            continue
        text = str(blob).strip()
        if not text:
            continue
        if text.startswith("-"):
            continue
        m = FLOW_ID_IN_TEXT.search(text)
        if m:
            return m.group(0)
    return ""


def travel_expense_external_id(
    *, request_id: str, flow_id: str, run_id: str | None = None
) -> str:
    """调用一次记录一次：键含 run_id；无 run_id 仅兼容旧行/读最新。"""
    rid = str(request_id or "").strip()
    fid = str(flow_id or "").strip()
    base = f"travel-expense:{rid}:{fid}"
    rid_run = str(run_id or "").strip()
    return f"{base}:{rid_run}" if rid_run else base


def build_travel_expense_ingest_body(
    *,
    request_id: str,
    flow_id: str,
    run_id: str,
    workflow_id: str | None = None,
) -> bytes:
    wid = str(workflow_id or TRAVEL_EXPENSE_WORKFLOW_ID_DEFAULT).strip() or (
        TRAVEL_EXPENSE_WORKFLOW_ID_DEFAULT
    )
    payload = {
        "request_id": request_id,
        "flow_id": flow_id,
        "run_id": run_id,
        "workflow_id": wid,
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def lean_expense_ingest_detail(
    *,
    request_id: str,
    flow_id: str,
    workflow_id: str | None = None,
) -> dict[str, Any]:
    wid = str(workflow_id or TRAVEL_EXPENSE_WORKFLOW_ID_DEFAULT).strip() or (
        TRAVEL_EXPENSE_WORKFLOW_ID_DEFAULT
    )
    return {
        "request_id": request_id,
        "requestid": request_id,
        "flow_id": flow_id,
        "flowId": flow_id,
        "workflow_id": wid,
        "workflowId": wid,
    }


TRAVEL_EXPENSE_MAPPING_SPEC: dict[str, Any] = {
    "external_id": "$.flow_id",
    "type_template": TRAVEL_EXPENSE_EVENT_TYPE,
    "subject": "$.request_id",
    "summary": "$.summary",
}


async def _select_first(session: AsyncSession, stmt: Any) -> Any:
    result = await session.execute(stmt)
    return result.scalars().first()


async def ensure_travel_expense_agent(session: AsyncSession) -> tuple[Any, Any]:
    """幂等确保报销 Agent + PUBLISHED 版本存在，并以代码常量对齐 tools/skills/prompt。

    迁移仍建议跑；缺迁移时试跑也能自愈，避免「库空了就全挂」。
    """
    from app.models.agent import AIAgent, AIAgentVersion

    agent_id = travel_expense_agent_id()
    agent = await _select_first(
        session, select(AIAgent).where(AIAgent.id == agent_id)
    )
    if agent is None:
        agent = AIAgent(
            id=agent_id,
            name="travel-expense-review",
            display_name="差旅报销预审助手",
            description=(
                "智能审批中心：差旅报销（费控 flowId / workflowId=-801）产出与出差申请"
                "同构的预审结论卡；只建议，不自动提交。"
            ),
            capabilities=["approval", "travel_expense_review", "expense_review"],
            agent_type="GENERAL",
            is_system=True,
            is_enabled=True,
            sort_order=86,
        )
        session.add(agent)
    else:
        agent.is_enabled = True
        agent.is_system = True
        agent.display_name = "差旅报销预审助手"

    version = await _select_first(
        session,
        select(AIAgentVersion).where(AIAgentVersion.id == TRAVEL_EXPENSE_AGENT_VERSION_ID),
    )
    # 模型名：跟已发布出差 Agent，否则跟 chat
    model_name = "DeepSeek-V3.2"
    for aid in ("sys-agent-travel-review", "sys-agent-chat"):
        peer = await _select_first(
            session,
            select(AIAgentVersion)
            .where(
                AIAgentVersion.agent_id == aid,
                AIAgentVersion.status == "PUBLISHED",
            )
            .order_by(AIAgentVersion.version_number.desc()),
        )
        if peer is not None and str(getattr(peer, "model_name", "") or "").strip():
            model_name = str(peer.model_name).strip()
            break

    tools = ["run_named_sql_query", "exec_command"]
    skills = ["travel-expense-review-checklist"]
    if version is None:
        version = AIAgentVersion(
            id=TRAVEL_EXPENSE_AGENT_VERSION_ID,
            agent_id=agent_id,
            version_number=1,
            model_name=model_name,
            temperature=0.1,
            system_prompt=TRAVEL_EXPENSE_SYSTEM_PROMPT,
            tools=tools,
            skills_custom=False,
            skills=skills,
            status="PUBLISHED",
            comment="Travel expense: named SQL fetch + skill scripts",
        )
        session.add(version)
    else:
        version.agent_id = agent_id
        version.system_prompt = TRAVEL_EXPENSE_SYSTEM_PROMPT
        version.tools = tools
        version.skills = skills
        version.status = "PUBLISHED"
        if not str(getattr(version, "model_name", "") or "").strip():
            version.model_name = model_name

    # 同 Agent 其它 PUBLISHED 退 DRAFT，保证唯一发布版
    others = (
        await session.execute(
            select(AIAgentVersion).where(
                AIAgentVersion.agent_id == agent_id,
                AIAgentVersion.id != TRAVEL_EXPENSE_AGENT_VERSION_ID,
                AIAgentVersion.status == "PUBLISHED",
            )
        )
    ).scalars().all()
    for row in others:
        row.status = "DRAFT"

    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        agent = await _select_first(
            session, select(AIAgent).where(AIAgent.id == agent_id)
        )
        version = await _select_first(
            session,
            select(AIAgentVersion).where(
                AIAgentVersion.id == TRAVEL_EXPENSE_AGENT_VERSION_ID
            ),
        )
        if agent is None or version is None:
            raise
        await session.flush()
    return agent, version


async def ensure_travel_expense_source_and_route(
    session: AsyncSession,
    *,
    owner_user_id: Any = None,
) -> tuple[Any, Any]:
    from app.models.event_ingress import EventRoute, EventSource

    await ensure_travel_expense_agent(session)

    uid = coerce_owner_user_id(owner_user_id)
    agent_id = travel_expense_agent_id()
    source = await _select_first(
        session,
        select(EventSource).where(EventSource.source_key == TRAVEL_EXPENSE_SOURCE_KEY),
    )
    route = await _select_first(
        session,
        select(EventRoute).where(EventRoute.id == TRAVEL_EXPENSE_ROUTE_ID),
    )
    if route is None:
        route = await _select_first(
            session,
            select(EventRoute).where(
                EventRoute.source_key == TRAVEL_EXPENSE_SOURCE_KEY,
                EventRoute.type_pattern == TRAVEL_EXPENSE_EVENT_TYPE,
            ),
        )

    # 联调默认放行全部 IPv4；上线前按环境收紧（见 bearer handoff 文档）
    default_ip_policy = [{"action": "allow", "pattern": "0.0.0.0"}]

    if source is None:
        source = EventSource(
            id=TRAVEL_EXPENSE_SOURCE_ID,
            source_key=TRAVEL_EXPENSE_SOURCE_KEY,
            name="差旅报销预审",
            description=(
                "智能审批中心内部入站：差旅报销预审（费控 flowId）。"
                "不走外部 HMAC；派发身份在试跑时写入 owner_user_id。"
            ),
            enabled=True,
            verify_header="x-signature",
            verify_prefix=None,
            secret_ref=None,
            mapping_spec=dict(TRAVEL_EXPENSE_MAPPING_SPEC),
            mapping_draft=dict(TRAVEL_EXPENSE_MAPPING_SPEC),
            owner_user_id=uid,
            ip_policy_json=list(default_ip_policy),
        )
        session.add(source)
    else:
        source.enabled = True
        if uid is not None and not getattr(source, "owner_user_id", None):
            source.owner_user_id = uid
        if not getattr(source, "mapping_spec", None):
            source.mapping_spec = dict(TRAVEL_EXPENSE_MAPPING_SPEC)
            source.mapping_draft = dict(TRAVEL_EXPENSE_MAPPING_SPEC)
        if getattr(source, "ip_policy_json", None) in (None, [], {}):
            source.ip_policy_json = list(default_ip_policy)

    if route is None:
        route = EventRoute(
            id=TRAVEL_EXPENSE_ROUTE_ID,
            source_key=TRAVEL_EXPENSE_SOURCE_KEY,
            type_pattern=TRAVEL_EXPENSE_EVENT_TYPE,
            dispatch_mode="direct",
            target_agent_id=agent_id,
            priority=10,
            enabled=True,
            prompt_template=TRAVEL_EXPENSE_PROMPT_TEMPLATE,
        )
        session.add(route)
    else:
        route.enabled = True
        route.prompt_template = TRAVEL_EXPENSE_PROMPT_TEMPLATE
        if str(getattr(route, "id", "") or "") == TRAVEL_EXPENSE_ROUTE_ID or not str(
            getattr(route, "target_agent_id", None) or ""
        ).strip():
            route.target_agent_id = agent_id

    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        source = await _select_first(
            session,
            select(EventSource).where(
                EventSource.source_key == TRAVEL_EXPENSE_SOURCE_KEY
            ),
        )
        route = await _select_first(
            session,
            select(EventRoute).where(EventRoute.id == TRAVEL_EXPENSE_ROUTE_ID),
        )
        if source is None or route is None:
            raise
        await session.flush()
    return source, route


async def find_existing_travel_expense_event(
    session: AsyncSession,
    *,
    request_id: str,
    flow_id: str,
    run_id: str | None = None,
) -> Any:
    """按精确键查找；``run_id`` 缺省时兼容旧无 run 行（读最新场景慎用）。"""
    from app.services.events.ingest_service import _load_existing_event

    external_id = travel_expense_external_id(
        request_id=request_id, flow_id=flow_id, run_id=run_id
    )
    return await _load_existing_event(
        session,
        source_key=TRAVEL_EXPENSE_SOURCE_KEY,
        external_id=external_id,
    )


async def _reenqueue_if_pending(event: Any, *, enqueue: bool) -> None:
    """仅排队态补 LPUSH（不改 status）。主动再跑走 reset 路径。"""
    if not enqueue:
        return
    hits = event.route_hits if isinstance(event.route_hits, list) else []
    if not hits or str(event.status or "") not in {"queued", "received"}:
        return
    from app.services.events.dispatch_queue import enqueue_event_dispatch

    try:
        await enqueue_event_dispatch(str(event.id))
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "travel expense ingest: enqueue failed for %s: %s", event.id, exc
        )


async def ingest_travel_expense_event(
    session: AsyncSession,
    *,
    request_id: str,
    flow_id: str,
    detail: Mapping[str, Any],
    run_id: str,
    owner_user_id: Any = None,
    enqueue: bool = True,
    force: bool = False,
    workflow_id: str | None = None,
) -> str:
    """写入报销入站：调用一次新建一行（键含 run_id）。"""
    _ = force  # 历史参数：按次建行后不再复用重置
    from app.models.event_ingress import InboundEvent
    from app.services.events.dispatch_queue import enqueue_event_dispatch
    from app.services.events.ingest_service import (
        _match_routes,
        _raw_preview,
    )

    rid = str(request_id or "").strip()
    if not rid:
        raise SqlPackageError("request_id 不能为空")
    fid = normalize_expense_flow_id(flow_id)
    run = str(run_id or "").strip()
    if not run:
        raise SqlPackageError("run_id 不能为空")
    wid = str(
        workflow_id
        or (detail.get("workflow_id") if isinstance(detail, Mapping) else None)
        or (detail.get("workflowId") if isinstance(detail, Mapping) else None)
        or TRAVEL_EXPENSE_WORKFLOW_ID_DEFAULT
    ).strip() or TRAVEL_EXPENSE_WORKFLOW_ID_DEFAULT

    await ensure_travel_expense_source_and_route(
        session, owner_user_id=owner_user_id
    )

    external_id = travel_expense_external_id(
        request_id=rid, flow_id=fid, run_id=run
    )
    body = build_travel_expense_ingest_body(
        request_id=rid, flow_id=fid, run_id=run, workflow_id=wid
    )
    routes = await _match_routes(
        session,
        source_key=TRAVEL_EXPENSE_SOURCE_KEY,
        event_type=TRAVEL_EXPENSE_EVENT_TYPE,
    )
    routed = [r.id for r in routes]
    event_id = str(uuid.uuid4())
    inbound = InboundEvent(
        id=event_id,
        source_key=TRAVEL_EXPENSE_SOURCE_KEY,
        external_id=external_id,
        type=TRAVEL_EXPENSE_EVENT_TYPE,
        subject=f"差旅报销·{rid}"[:512],
        summary=f"差旅报销预审 run={run} request={rid} flow={fid}"[:512],
        detail=body.decode("utf-8"),
        link=None,
        status="queued" if routed else "unmatched",
        route_hits=routed or None,
        dispatch=None,
        raw_hash=hashlib.sha256(body).hexdigest(),
        raw_preview=_raw_preview(body),
    )
    session.add(inbound)
    try:
        await session.commit()
    except IntegrityError:
        # 同 run_id 竞态：返回该次记录，排队态补入队
        await session.rollback()
        existing = await find_existing_travel_expense_event(
            session, request_id=rid, flow_id=fid, run_id=run
        )
        if existing is None:
            raise
        await _reenqueue_if_pending(existing, enqueue=enqueue)
        return str(existing.id)

    if enqueue and routed:
        try:
            await enqueue_event_dispatch(event_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "travel expense ingest: enqueue failed for %s: %s", event_id, exc
            )
    return event_id


async def process_travel_expense_event(event_id: str) -> Optional[str]:
    from app.services.events.dispatch_worker import process_inbound_event

    return await process_inbound_event(event_id)


async def kick_travel_expense_dispatch(event_id: str, *, cooldown_s: int = 30) -> bool:
    from app.services.approval.travel_events import kick_travel_review_dispatch

    return await kick_travel_review_dispatch(event_id, cooldown_s=cooldown_s)


# 复用出差卡解析（同构）
__all__ = [
    "TRAVEL_EXPENSE_SOURCE_KEY",
    "TRAVEL_EXPENSE_EVENT_TYPE",
    "TRAVEL_EXPENSE_AGENT_ID_DEFAULT",
    "TRAVEL_EXPENSE_WORKFLOW_ID_DEFAULT",
    "TRAVEL_EXPENSE_PROMPT_TEMPLATE",
    "TravelReviewParseError",
    "agent_travel_review_card_is_complete",
    "parse_agent_review_json",
    "resolve_card_from_dispatch",
    "normalize_expense_flow_id",
    "extract_flow_id_candidate",
    "lean_expense_ingest_detail",
    "ingest_travel_expense_event",
    "kick_travel_expense_dispatch",
    "process_travel_expense_event",
    "travel_expense_agent_id",
]
