"""管理员群发接口（仅 admin 角色）：站内信 + 邮件两种通道。

为什么挂在独立 router 而不是塞进 ``inbox``：``/inbox`` 是「我自己的收件箱」，
里面每个端点都只操作 ``user_info["user_id"]`` 这一个信箱，只有 ``require_api_key``。
群发是管理动作、写入的是别人的信箱 / 别人的邮箱，权限口径完全不同，混在一个 router
里迟早有人照着邻居复制出越权端点。

两个通道的差异只体现在「投递方式」上，收件人解析与防误发闸门是同一套：
- 站内信：请求内批量 insert，直接返回写入条数；
- 邮件：先落一条 queued 记录后立刻返回，由后台任务逐人 SMTP，前端轮询进度。
"""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_admin
from app.core.orm import get_db_session
from app.schemas.portal_broadcast import (
    BroadcastPreviewData,
    BroadcastPreviewRequest,
    BroadcastRecordDetail,
    BroadcastRecordListData,
    BroadcastSendData,
    BroadcastSendRequest,
    BroadcastTestEmailRequest,
    BroadcastTestMessageRequest,
    BroadcastTestSendData,
    EmailBroadcastPreviewData,
    EmailBroadcastReadyData,
    EmailBroadcastSendData,
    EmailBroadcastSendRequest,
)
from app.services.portal_broadcast_service import (
    BroadcastAudienceChanged,
    PortalBroadcastService,
)
from app.services.broadcast_test_guard import TestSendRateLimited
from app.services.portal_email_broadcast_service import (
    EmailAudienceChanged,
    EmailBroadcastBusy,
    EmailBroadcastNotReady,
    EmailBroadcastNothingToSend,
    EmailBroadcastTestTargetMissing,
    PortalEmailBroadcastService,
)

router = APIRouter()


#: 各驱动「列不存在」的报错标记。MySQL 是 1054 / Unknown column，
#: PostgreSQL 是 UndefinedColumn / column ... does not exist。
_MISSING_COLUMN_MARKERS = (
    "1054",
    "Unknown column",
    "UndefinedColumn",
    "does not exist",
)


def _raise_if_schema_incomplete(exc: Exception) -> None:
    """把「数据库缺列」翻译成可操作的 503。

    为什么值得单独处理：这类错误只有一种成因 —— 迁移没执行。但原始异常到前端只剩
    一句「历史记录加载失败」，运维得翻后端日志才知道是 1054，排查成本远高于直接
    告诉他「去跑迁移」。本次就真踩过：progress_at 被误加进已执行过的 V230，
    打开群发历史直接 500。
    """
    raw = getattr(exc, "orig", exc)
    text = str(raw)
    if any(marker in text for marker in _MISSING_COLUMN_MARKERS):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "群发记录的数据库结构未升级（缺少列），历史列表无法读取。"
                "请执行迁移：MySQL db-prod/V230；PostgreSQL db-prod-pg/V128。"
            ),
        ) from exc


def _require_audience(payload_audience) -> None:
    if payload_audience.is_empty():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请至少选择一种收件人范围（指定用户 / 部门 / 角色）",
        )


# --------------------------------------------------------------------------- #
# 站内信群发
# --------------------------------------------------------------------------- #


@router.post("/preview", dependencies=[Depends(require_admin)])
async def preview_broadcast(
    payload: BroadcastPreviewRequest,
    db: AsyncSession = Depends(get_db_session),
):
    """只解析命中人数与抽样名单，不落库。"""
    _require_audience(payload.audience)
    data = await PortalBroadcastService.preview(db, payload.audience, limit=payload.limit)
    return {"data": BroadcastPreviewData(**data).model_dump()}


@router.post("/send")
async def send_broadcast(
    payload: BroadcastSendRequest,
    admin: dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """把站内信写入命中用户的消息中心，返回实际写入条数。"""
    _require_audience(payload.audience)

    try:
        sent = await PortalBroadcastService.send(
            db,
            operator=admin,
            audience=payload.audience,
            title=payload.title,
            content=payload.content,
            level=payload.level,
            confirm_total=payload.confirm_total,
        )
    except BroadcastAudienceChanged as exc:
        # 409 而不是 400：请求本身没问题，是「预览之后数据变了」，前端应重新预览
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    if sent == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="命中 0 个启用账号，未发送",
        )
    return {"data": BroadcastSendData(sent=sent).model_dump()}


# --------------------------------------------------------------------------- #
# 邮件群发
# --------------------------------------------------------------------------- #


@router.get("/email/ready", dependencies=[Depends(require_admin)])
async def get_email_ready():
    """SMTP 是否可用。管理页进入时先问一次，别等填完正文才在最后一步失败。"""
    data = await PortalEmailBroadcastService.readiness()
    return {"data": EmailBroadcastReadyData(**data).model_dump()}


@router.post("/email/preview", dependencies=[Depends(require_admin)])
async def preview_email_broadcast(
    payload: BroadcastPreviewRequest,
    db: AsyncSession = Depends(get_db_session),
):
    """解析「命中 / 跳过（无邮箱）/ 实际发信」三个数 + 抽样名单，不落库。"""
    _require_audience(payload.audience)
    data = await PortalEmailBroadcastService.preview(
        db, payload.audience, limit=payload.limit
    )
    return {"data": EmailBroadcastPreviewData(**data).model_dump()}


@router.post("/email/send")
async def send_email_broadcast(
    payload: EmailBroadcastSendRequest,
    background_tasks: BackgroundTasks,
    admin: dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """落一条 queued 记录后立刻返回，真正的逐人投递交给后台任务。

    刻意**不**在请求内 await 发送：几百封邮件按 SMTP 限速要跑十几分钟，
    同步等待只会得到网关超时，而记录已经写进去了 —— 管理员以为失败了，
    其实邮件还在陆续发出去，这是最糟糕的体验。
    """
    _require_audience(payload.audience)

    try:
        result = await PortalEmailBroadcastService.send(
            db,
            operator=admin,
            audience=payload.audience,
            subject=payload.subject,
            content=payload.content,
            confirm_mailable=payload.confirm_mailable,
            confirm_total=payload.confirm_total,
        )
    except EmailAudienceChanged as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except EmailBroadcastBusy as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except EmailBroadcastNotReady as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except EmailBroadcastNothingToSend as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except SQLAlchemyError as exc:
        # 迁移没执行时这里会撞 1054（Unknown column），原样抛只会在前端显示一句
        # 「发送失败」；和列表接口同一口径翻译成「去跑迁移」
        _raise_if_schema_incomplete(exc)
        raise

    # 名单随任务传入：管理员确认的是「发给这 N 个人」，任务执行时不再重新解析，
    # 避免出现「确认 51 封、实际发了 52 封」这种对不上的结果。
    background_tasks.add_task(
        PortalEmailBroadcastService.dispatch,
        record_id=result["record_id"],
        targets=result["mailable"],
        subject=payload.subject,
        content=payload.content,
    )

    return {
        "data": EmailBroadcastSendData(
            record_id=result["record_id"],
            total=result["total"],
            mailable=len(result["mailable"]),
            skipped=result["skipped_count"],
        ).model_dump()
    }


# --------------------------------------------------------------------------- #
# 试发（只发给自己）
# --------------------------------------------------------------------------- #
#
# 两个端点的收件人都由服务端定为当前操作者，请求体里**没有收件人字段**。
# 这不是省事，而是安全边界：一旦允许传地址，就等于给了管理员一个用平台 SMTP
# 向任意外部地址发信的口子。
#
# 注意口径的边界：这里只约束**本文两个端点**。既有的
# ``POST /api/portal/system/configs/email/test``（参数配置页的「发送测试邮件」）
# 仍接受任意 ``to``，且没有频率限制 —— 它属于既有能力，本轮没有改动它。
# 也就是说这套 60s 闸门挡的是这里的连点，不是全平台的对外发信面。


@router.post("/test/portal")
async def test_send_portal(
    payload: BroadcastTestMessageRequest,
    admin: dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """把这条消息只写进自己的消息中心（铃铛），不写群发历史。"""
    try:
        result = await PortalBroadcastService.send_test(
            db,
            operator=admin,
            title=payload.title,
            content=payload.content,
            level=payload.level,
        )
    except TestSendRateLimited as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)
        ) from exc
    except ValueError as exc:
        # operator 来自 require_api_key 注入的用户字典（Redis 缓存），字段缺失或类型不对
        # 时不该变成 500：这属于「拿不到操作者」，400 才是准确语义。
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return {"data": BroadcastTestSendData(**result).model_dump()}


@router.post("/test/email")
async def test_send_email(
    payload: BroadcastTestEmailRequest,
    admin: dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """把这一封只发到自己的注册邮箱，不写群发历史。"""
    try:
        result = await PortalEmailBroadcastService.send_test(
            db, operator=admin, subject=payload.subject, content=payload.content
        )
    except TestSendRateLimited as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)
        ) from exc
    except EmailBroadcastTestTargetMissing as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except EmailBroadcastNotReady as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    # 投递失败（SMTP 拒绝 / 超时）仍返回 200 + sent=false：前端要把具体原因展示出来，
    # 而不是笼统地「试发失败，请重试」
    return {"data": BroadcastTestSendData(**result).model_dump()}


# --------------------------------------------------------------------------- #
# 历史记录（两种通道共用）
# --------------------------------------------------------------------------- #


@router.get("/records", dependencies=[Depends(require_admin)])
async def list_broadcast_records(
    # page 上限 500：深偏移（page=100000）会让数据库做一次大扫描，
    # 而管理页根本不需要翻到第 10 万页
    page: int = Query(1, ge=1, le=500),
    size: int = Query(10, ge=1, le=50),
    channel: str = Query(
        "",
        description="按通道过滤：portal / email；留空返回全部",
    ),
    search: str = Query("", max_length=64, description="按标题 / 发送人模糊搜索"),
    db: AsyncSession = Depends(get_db_session),
):
    """历史群发记录（时间倒序）。正文只给截断预览，全文走详情接口。"""
    normalized = str(channel or "").strip().lower()
    if normalized and normalized not in ("portal", "email"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="channel 仅允许 portal 或 email",
        )
    try:
        items, total = await PortalBroadcastService.list_records(
            db,
            limit=size,
            offset=(page - 1) * size,
            channel=normalized or None,
            search=search,
        )
    except SQLAlchemyError as exc:
        _raise_if_schema_incomplete(exc)
        raise
    return {"data": BroadcastRecordListData(total=total, items=items).model_dump()}


@router.get("/records/{record_id}", dependencies=[Depends(require_admin)])
async def get_broadcast_record(
    record_id: int,
    db: AsyncSession = Depends(get_db_session),
):
    """单条群发记录详情（含正文原文，供前端回填重发）。"""
    record = await PortalBroadcastService.get_record(db, record_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="群发记录不存在")
    return {"data": BroadcastRecordDetail(**record).model_dump()}


@router.get("/records/{record_id}/progress", dependencies=[Depends(require_admin)])
async def get_email_broadcast_progress(
    record_id: int,
    db: AsyncSession = Depends(get_db_session),
):
    """邮件群发的轻量进度（轮询用，不带正文）。"""
    try:
        data = await PortalEmailBroadcastService.get_progress(db, record_id)
    except SQLAlchemyError as exc:
        _raise_if_schema_incomplete(exc)
        raise
    if data is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="群发记录不存在")
    return {"data": data}


@router.post("/records/{record_id}/abort")
async def abort_email_broadcast(
    record_id: int,
    admin: dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """中止尚未发完的邮件群发。已发出的邮件无法撤回。"""
    try:
        result = await PortalEmailBroadcastService.abort(db, record_id)
    except SQLAlchemyError as exc:
        _raise_if_schema_incomplete(exc)
        raise
    if not result.get("found"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="邮件群发记录不存在"
        )
    if not result.get("aborted"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"该记录已结束（status={result.get('status')}），无需中止",
        )
    return {"data": result}
