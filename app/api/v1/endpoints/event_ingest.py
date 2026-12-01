"""企业事件公开接口：HMAC 入站 Webhook，以及 Bearer 查结局（均不使用平台 API Key）。"""

from __future__ import annotations

import logging
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Request, status
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.orm import get_db_session
from app.models.event_ingress import InboundEvent
from app.schemas.event_ingress import EventOutcomeOut, IngestResult
from app.services.auth_service import AuthService
from app.services.events.event_outcome import (
    build_event_outcome,
    find_sources_for_bearer,
)
from app.services.events.ingest_service import (
    EventSourceNotFound,
    ingest_webhook,
)
from app.services.events.ip_policy import IpPolicyError, evaluate_ip_policy
from app.services.events.outcome_query_log import record_outcome_query
from app.services.events.verify import EventVerifyError

logger = logging.getLogger(__name__)

router = APIRouter()

#: OpenAPI / 接口调试台：HMAC 验签头（实际头名以来源配置为准，默认 x-signature）
_hmac_signature_header = APIKeyHeader(
    name="x-signature",
    auto_error=False,
    scheme_name="EventSourceHMAC",
    description=(
        "HMAC-SHA256 签名（hex）。对**原始请求体字节**用来源密钥计算；"
        "若来源配置了前缀（如 `sha256=`），头值需带此前缀。"
        "头名可在事件来源里改（默认 `x-signature`）。"
    ),
)

#: OpenAPI / 接口调试台：查结局 Bearer = 来源密钥（与轮换密钥同一把）
_event_source_bearer = HTTPBearer(
    auto_error=False,
    scheme_name="EventSourceBearer",
    description=(
        "来源密钥。门户「事件来源 → 轮换密钥」一次性下发的明文；"
        "填 `Authorization: Bearer <密钥>`。不是平台 X-API-Key。"
    ),
)

_INGEST_DESCRIPTION = """
外部业务系统把事实推进平台。

**流程：** IP 策略 → 验签 → 确定性映射成标准事件 → 幂等落库 → 匹配路由 → 异步入队。  
**不**在同步路径调用智能体 / 大模型；办完后用「查结局」接口轮询。

### 鉴权
- **不要**带平台 `X-API-Key`
- 请求头带 HMAC（默认名 `x-signature`，以来源配置为准）
- 签名材料 = 来源密钥 + **原始 body 字节**（HMAC-SHA256 hex；可配置 `sha256=` 前缀）
- 客户端 IP 须在来源 IP 策略允许范围内（空策略拒绝；`0.0.0.0` 放行全部 IPv4）

### 对接步骤
1. 门户登记来源，配置 IP 策略，复制入站地址，轮换并保存密钥  
2. `POST` 本接口，应答里记下 `event`（兼容字段 `event_id`）  
3. 隔一段时间 `GET /api/v1/events/{event}` + `Authorization: Bearer <同一把密钥>` 查结局  

平台**不提供**主动回调对方 URL。完整 curl / 字段说明见事件中心「帮助 → 给对方看的对接说明」。
"""

_OUTCOME_DESCRIPTION = """
来源侧查询「自己发出的那条事件」后来怎么样了（应答形状对齐常见的 eventOutcome 约定）。

### 鉴权
- `Authorization: Bearer <来源密钥>`（与入站 HMAC 用的同一把）
- **不要**带平台 `X-API-Key`
- 客户端 IP 同样受来源 IP 策略约束

### 状态口径（`runs[].state`）
| state | 含义 |
| --- | --- |
| `queued` | 已入队或派发中，智能体尚未跑完 |
| `paused` | 执行中途暂停（如 awaiting_*）；看 `error` |
| `done` | 成功终态；看 `summary`（常为完整 JSON 字符串） |
| `cancelled` | 失败终态；看 `error` |

### 错误
| HTTP | 何时 |
| --- | --- |
| 401 | 无 Bearer / 密钥不对 |
| 403 | Bearer 有效但来源 IP 不在允许范围内 |
| 404 | 没有这条事件，或事件不属于该密钥对应来源（与「不存在」同形，避免枚举） |
"""


@router.post(
    "/in/{source_key}",
    response_model=IngestResult,
    summary="企业事件 Webhook 入站",
    description=_INGEST_DESCRIPTION,
    response_description="入站受理结果；请保存 `event` 供查结局",
    responses={
        200: {
            "description": "验签通过并完成映射/落库（或幂等命中）",
            "content": {
                "application/json": {
                    "example": {
                        "event": "35a98788-5a78-41a1-80b8-0981a32236f0",
                        "event_id": "35a98788-5a78-41a1-80b8-0981a32236f0",
                        "duplicate": False,
                        "routed": ["6e292dc5-0d6d-4084-a5f5-a3e05ed78331"],
                        "queued": True,
                        "ignored": False,
                    }
                }
            },
        },
        400: {"description": "body 非 JSON / 映射失败 / 缺 external_id 等"},
        401: {"description": "HMAC 验签失败"},
        403: {"description": "客户端 IP 不在来源 IP 策略允许范围内"},
        404: {"description": "来源不存在或已停用"},
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "description": "任意 JSON 对象；字段路径由来源已发布的 mapping_spec 决定",
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "additionalProperties": True,
                        "example": {
                            "id": "apv-1001",
                            "status": "approved",
                            "title": "差旅报销",
                        },
                    },
                    "examples": {
                        "oa_approved": {
                            "summary": "OA 审批通过（demo-oa-approval 映射）",
                            "value": {
                                "id": "apv-1001",
                                "status": "approved",
                                "title": "差旅报销",
                            },
                        },
                        "ping": {
                            "summary": "Ping（映射 ping_when 命中则 ignored）",
                            "value": {"id": "ping-1", "status": "ping"},
                        },
                    },
                }
            },
        }
    },
)
async def ingest_event_webhook(
    source_key: Annotated[
        str,
        Path(
            description="来源标识 source_key（门户登记，如 demo-oa-approval）",
            examples=["demo-oa-approval"],
        ),
    ],
    request: Request,
    db: AsyncSession = Depends(get_db_session),
    _signature: Annotated[
        Optional[str], Depends(_hmac_signature_header)
    ] = None,
) -> IngestResult:
    """验签 → 确定性映射 → 幂等落库 → 匹配路由 → 入队（同步路径不调智能体 / 大模型）。"""
    del _signature  # OpenAPI 文档用；实际验签读 request.headers
    body = await request.body()
    headers = {k: v for k, v in request.headers.items()}
    client_ip = AuthService.resolve_client_ip(request)
    try:
        return await ingest_webhook(
            db, source_key, body, headers, client_ip=client_ip
        )
    except EventSourceNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="event source not found",
        ) from None
    except EventVerifyError as exc:
        logger.info("event ingest verify failed source_key=%s: %s", source_key, exc)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid signature",
        ) from None
    except IpPolicyError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=exc.message,
        ) from None
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from None


def _bearer_token(
    credentials: Optional[HTTPAuthorizationCredentials],
    authorization: Optional[str],
) -> Optional[str]:
    if credentials is not None and credentials.credentials:
        return credentials.credentials.strip() or None
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip() or None


@router.get(
    "/{event_id}",
    response_model=EventOutcomeOut,
    summary="来源查询入站事件结局",
    description=_OUTCOME_DESCRIPTION,
    response_description="事件结局：含 routed 与 runs（state / summary / error 等）",
    responses={
        200: {
            "description": "本源事件结局",
            "content": {
                "application/json": {
                    "example": {
                        "event": "35a98788-5a78-41a1-80b8-0981a32236f0",
                        "routed": ["6e292dc5-0d6d-4084-a5f5-a3e05ed78331"],
                        "paused": [],
                        "runs": [
                            {
                                "run": "ebb66a17-53dd-41ed-bb7e-23ff03a3f6c6",
                                "rule": "6e292dc5-0d6d-4084-a5f5-a3e05ed78331",
                                "state": "done",
                                "attempts": 1,
                                "error": None,
                                "finishedAt": "2026-11-19T07:08:49.863092Z",
                                "summary": "已处理该 OA 审批事件……",
                                "events": [],
                            }
                        ],
                    }
                }
            },
        },
        401: {"description": "无 Bearer 或密钥无效"},
        403: {"description": "Bearer 有效但来源 IP 不在允许范围内"},
        404: {"description": "没有这条事件（含非本源）"},
    },
)
async def get_event_outcome(
    event_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db_session),
    credentials: Annotated[
        Optional[HTTPAuthorizationCredentials], Depends(_event_source_bearer)
    ] = None,
    authorization: Annotated[
        Optional[str],
        Header(
            description="兼容手工调试时可填完整 `Bearer <密钥>`；优先使用上方「EventSourceBearer」鉴权项"
        ),
    ] = None,
):
    """鉴权：Bearer 填来源密钥。无密钥或密钥错误返回 401；事件不存在或不属于该来源返回 404。"""
    token = _bearer_token(credentials, authorization)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="unauthorized",
        )
    sources = await find_sources_for_bearer(db, token)
    if not sources:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="unauthorized",
        )

    client_ip = AuthService.resolve_client_ip(request)
    user_agent = (request.headers.get("user-agent") or "")[:512]

    allowed_sources: list[tuple] = []
    last_deny: tuple | None = None
    for source in sources:
        ok, rule = evaluate_ip_policy(client_ip, source.ip_policy_json)
        if ok:
            allowed_sources.append((source, rule))
        elif last_deny is None:
            last_deny = (source, rule)

    if not allowed_sources:
        deny_source, deny_rule = last_deny or (sources[0], "unconfigured")
        await record_outcome_query(
            db,
            event_id=event_id,
            source_key=deny_source.source_key,
            http_status=403,
            deny_reason="ip_denied",
            matched_rule=deny_rule,
            client_ip=client_ip,
            user_agent=user_agent,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="来源 IP 未在允许范围内",
        )

    allowed_keys = {s.source_key for s, _ in allowed_sources}
    event = (
        await db.execute(select(InboundEvent).where(InboundEvent.id == event_id))
    ).scalar_one_or_none()
    if event is None or event.source_key not in allowed_keys:
        log_source_key = (
            event.source_key
            if event is not None
            else allowed_sources[0][0].source_key
        )
        await record_outcome_query(
            db,
            event_id=event_id,
            source_key=log_source_key,
            http_status=404,
            event_status=getattr(event, "status", None),
            client_ip=client_ip,
            user_agent=user_agent,
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="没有这条事件",
        )

    # 差旅等无人值守：查结局时顺便 kick/回收 dispatching 孤儿，避免 V1 长期伪装 queued
    status_now = str(getattr(event, "status", "") or "")
    if status_now in {"queued", "dispatching", "awaiting"}:
        try:
            from app.services.approval import travel_events as te

            if (
                str(event.source_key or "") == te.TRAVEL_REVIEW_SOURCE_KEY
                or str(event.type or "") == te.TRAVEL_REVIEW_EVENT_TYPE
            ):
                await te.kick_travel_review_dispatch(event.id)
                await db.refresh(event)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "event outcome: travel kick/reclaim failed for %s: %s",
                event_id,
                exc,
            )

    await record_outcome_query(
        db,
        event_id=event_id,
        source_key=event.source_key,
        http_status=200,
        event_status=event.status,
        client_ip=client_ip,
        user_agent=user_agent,
    )
    return build_event_outcome(event)
