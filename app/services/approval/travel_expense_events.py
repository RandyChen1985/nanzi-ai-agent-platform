"""差旅报销预审 · 事件中心入站（费控 flowId 主键）。

与出差平行：lean 入站 → Agent（E10 流程详情 + Markdown AI 摘要）→ 结论卡。
flowId 与 Mozi 一致：字符串，费控请求 ID（数字串）或 KSCCL 单号；
与 Portal requestId 是不同字段，不要混用。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any, Mapping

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

TRAVEL_EXPENSE_SOURCE_KEY = "approval-travel-expense-review"
TRAVEL_EXPENSE_EVENT_TYPE = "approval.travel_expense_review"
TRAVEL_EXPENSE_SOURCE_ID = "src-approval-travel-expense-review"
TRAVEL_EXPENSE_ROUTE_ID = "route-approval-travel-expense-review"
TRAVEL_EXPENSE_AGENT_ID_DEFAULT = "sys-agent-travel-expense-review"
TRAVEL_EXPENSE_WORKFLOW_ID_DEFAULT = "-801"

TRAVEL_EXPENSE_PROMPT_TEMPLATE = (
    "你是差旅报销预审助手。已挂载技能 travel-expense-review-checklist。\n\n"
    "1) **先** `get_ecology10_expense_detail(request_id=\"{subject}\")`；"
    "{subject} 应为 E10 流程数字 ID，若不是纯数字则取下方摘要 `request=` 后的数字；"
    "**不要**传 flow= 后的 KSC 单号。"
    "`userid` 参数直接传事件负载中的用户 ID（外部调用必传）。"
    "以工具返回为准，禁止臆造。\n"
    "2) `AI总结` 的 Markdown 格式**严格按技能** `references/output-contract.md`"
    "（【报销摘要】+【费用明细】固定两段；**先按单据类型选格式**：KSCBX→费用格式 / KSCCL→差旅格式，规格以该文档为准）。\n"
    "3) **立刻**输出结论卡。`建议批注` 1～2 句；`风险点[]` 0～2 条对象"
    "`{问题,结论,依据}`（结论仅「不通过|存疑」）；**禁止**任何其它顶层字段。\n"
    "三态枚举（严格取值）：可批 → 决策=可批、建议动作=通过、风险=绿；"
    "需核对 → 决策=需核对、建议动作=退回、风险=黄；"
    "违规 → 决策=违规拦截、建议动作=驳回|退回、风险=红。\n"
    "必填：决策、建议动作、风险、一句话结论、AI总结、建议批注、"
    "风险点、溯源（流程数字ID=E10 流程数字 ID、单据编号=flow= 后的 KSC 单号、工作流ID）。\n"
    "类型：{type}\n"
    "外部单号：{external_id}\n"
    "摘要：{summary}\n"
    "节点要求：{detail}\n"
    "事件负载：{raw_preview}\n"
)

FLOW_ID_IN_TEXT = re.compile(
    r"(?:[0-9]{10,32}|KSC[A-Z]{0,3}[0-9]{8,32})", re.IGNORECASE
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
    "你是「差旅报销预审助手」，技能 travel-expense-review-checklist。\n\n"
    "强制流程：\n"
    "1) **先** `get_ecology10_expense_detail(request_id=\"<E10流程数字ID>\")`；"
    "request_id 是 19 位纯数字（事件提示 request= 后的数字），"
    "**不要**传 KSC 单号（flow= 后 KSCBX/KSCCL 开头的单据编号）。"
    "`userid` 参数直接传事件中的用户 ID（外部调用必传）。"
    "以工具返回为准，禁止臆造。\n"
    "2) `AI总结` 的 Markdown 格式**严格按技能** `references/output-contract.md`"
    "（【报销摘要】+【费用明细】固定两段；**先按单据类型选格式**：KSCBX→费用格式 / KSCCL→差旅格式，规格以该文档为准）。\n"
    "3) **立刻**只输出一个结论卡 JSON：`决策`、`建议动作`、`风险`、"
    "`一句话结论`、`AI总结`、`建议批注`、`风险点[]`、`溯源`"
    "（流程数字ID=E10 流程数字 ID、单据编号=KSC 单号、工作流ID）。禁止编造；禁止自动提交。\n"
    "4) `建议批注` 1～2 句下一步；`风险点[]` 对象数组 `{问题,结论,依据}`，"
    "结论仅「不通过|存疑」，**0～2 条**；禁止「已通过」；**禁止**任何其它顶层字段。\n"
    "5) 三态枚举（严格取值）：可批 → 决策=可批、建议动作=通过、风险=绿；"
    "需核对 → 决策=需核对、建议动作=退回、风险=黄；"
    "违规 → 决策=违规拦截、建议动作=驳回|退回、风险=红。"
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
    "external_id": "travel-expense:{request_id}:{flow_id}:{run_id}",
    "type_template": TRAVEL_EXPENSE_EVENT_TYPE,
    "subject": "$.request_id",
    "summary": "$.summary",
    "detail": "$.detail",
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

    tools = ["get_ecology10_expense_detail"]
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
            comment="Travel expense: E10 workflow detail + Markdown AI summary",
        )
        session.add(version)
    else:
        version.agent_id = agent_id
        version.system_prompt = TRAVEL_EXPENSE_SYSTEM_PROMPT
        version.tools = tools
        version.skills = skills
        version.status = "PUBLISHED"
        version.comment = "Travel expense: E10 workflow detail + Markdown AI summary"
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


async def ingest_travel_expense_event(
    session: AsyncSession,
    *,
    request_id: str,
    flow_id: str,
    detail: Mapping[str, Any],
    run_id: str,
    owner_user_id: Any = None,
    workflow_id: str | None = None,
    node_prompt: str = "",
) -> str:
    """写入报销入站：调用一次新建一行（键含 run_id）。

    ``node_prompt`` 为 picc 节点提示词（落 detail 列、经 ``{detail}`` 进 Agent prompt）；
    事件元数据只落 ``raw_preview``（经 ``{raw_preview}`` 透传给 Agent）。
    薄封装：只组装 external_id / payload 并确保来源路由，写入器唯一归属
    ``app.services.events.ingest_service.ingest_event``（幂等、路由、落库、入队）。
    """
    from app.services.events.ingest_service import ingest_event, _raw_preview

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
    uid = coerce_owner_user_id(owner_user_id)
    event, _created = await ingest_event(
        session,
        source_key=TRAVEL_EXPENSE_SOURCE_KEY,
        external_id=external_id,
        event_type=TRAVEL_EXPENSE_EVENT_TYPE,
        subject=f"差旅报销·{rid}"[:512],
        summary=f"差旅报销预审 run={run} request={rid} flow={fid}"[:512],
        detail=str(node_prompt or ""),
        raw_hash=hashlib.sha256(body).hexdigest(),
        raw_preview=_raw_preview(body),
        extra={"executor_user_id": uid} if uid is not None else None,
    )
    return str(event.id)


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
    "travel_expense_agent_id",
]
