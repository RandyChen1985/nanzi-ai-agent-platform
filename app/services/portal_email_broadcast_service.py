"""管理员邮件群发：范围分拣 + 后台逐人投递。

与站内信群发（``portal_broadcast_service``）共用同一套范围解析，差异全在结果侧：

- **命中但没填邮箱的人被跳过（skipped），不计为失败**。这是本功能的核心口径：
  管理员勾的是「研发部」，部里有人没填邮箱属于正常情况，不该让整次群发失败，
  也不该在失败数里制造噪音。三个数（命中 / 跳过 / 实际发信）必须一直一起出现。
- **投递不在请求内完成**：站内信是一次批量 insert，邮件是逐人 SMTP（受服务商
  限速约束，几百封要跑十几分钟）。因此记录先落库（queued），由后台任务推进，
  前端轮询记录详情拿进度。
- **失败要留样本**：失败可能是「地址不存在」（永久，重试无意义）也可能是
  「网关临时拒绝」（瞬时，该重试）。逐封重试后仍失败的记入 failed_samples，
  最多 50 条 —— 全量落盘会把一行 JSON 撑到 MB 级，而管理页只需要看个大概。

**权限不在这里判断**：本模块假定调用方已通过 ``require_admin``，与站内信群发同一口径。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import and_, desc, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.orm import AsyncSessionLocal
from app.models.portal_broadcast import (
    ACTIVE_EMAIL_STATUSES,
    STALE_ACTIVE_SECONDS,
    CHANNEL_EMAIL,
    FAILED_SAMPLE_LIMIT,
    STATUS_ABORTED,
    STATUS_DONE,
    STATUS_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    PortalBroadcastRecord,
)
from app.models.user import User
from app.schemas.portal_broadcast import BroadcastAudience
from app.services import broadcast_test_guard
from app.services.config_service import ConfigService
from app.services.email_delivery_service import DEFAULT_TIMEOUT, EmailDeliveryService, SmtpSettings
from app.services.portal_broadcast_service import PortalBroadcastService

logger = logging.getLogger(__name__)

#: 发送节奏默认值。与 db-prod/V230 的 seed 一致；迁移未执行（键不存在）时按这两档工作，
#: 不让「忘了跑迁移」变成「群发直接报错」。
DEFAULT_INTERVAL_MS = 300
DEFAULT_MAX_RETRIES = 2
#: 单封失败后的退避基数（秒）：第 n 次失败等 n * 该值再试
RETRY_BACKOFF_SECONDS = 1.0
#: 每发多少封刷一次进度：每封都 update 会把 DB 打成热点，攒太多又让进度条看起来卡死
PROGRESS_FLUSH_EVERY = 3

#: 连续这么多封「同一个原因」失败，就认为出口整体不可用（SMTP 挂了 / 被服务商封禁 /
#: 端口被防火墙丢包），立刻停下整批。
#:
#: 为什么必须熔断：单封最坏要 6 次尝试（max_retries 上限 5）× 10s 超时 + 退避 ≈ 75s，
#: 300 封就是六个多小时，期间进度条几乎不动、管理员只能一封一封看着它撞墙。
#: 为什么要求「同一原因」：不同的 550（地址不存在）是收件人自身的问题，不该停；
#: 而连续十封返回一模一样的错误文本，几乎只可能是通道级故障。
CONSECUTIVE_FAILURE_LIMIT = 10

#: 单次投递尝试里可能出现几次 socket 往返（connect / ehlo / starttls / ehlo /
#: login / sendmail），每次都可能等满 socket 超时。用于推导「判死窗口」——
#: 把这里写成 1 会让窗口远小于一封邮件的真实最坏耗时，活着任务就会被判死。
SMTP_ATTEMPT_SOCKET_ROUNDS = 6
SMTP_SOCKET_TIMEOUT_SECONDS = DEFAULT_TIMEOUT

#: 固定页脚。收件人回复到 no-reply 只会制造运维噪音，所以显式提醒不要回复。
MAIL_FOOTER = "\n\n---\n本邮件由平台管理员发送，请勿直接回复。"

#: 这些失败属于**配置/参数类**，重试只是把同一个错误再撞一遍
_NON_RETRYABLE_HINTS = (
    "配置不完整",
    "未配置收件人",
    "未配置发件人",
    "不支持的加密方式",
    "附件合计大小超限",
    "附件不可用",
)


class EmailBroadcastBusy(Exception):
    """已有邮件群发任务在跑。

    为什么不允许并发：SMTP 出口带宽与速率限制是全局资源，两个群发同时打过去
    更容易触发服务商的封禁；而且进度条只有一个，并发时管理员根本分不清
    「哪个是刚才那次」。等前一个跑完再发，代价只有等待。
    """


class EmailBroadcastNotReady(Exception):
    """平台邮件服务没准备好（未启用 / 未填 SMTP / 凭据半套 / 无发件人）。"""


class EmailAudienceChanged(Exception):
    """重新解析出的人数与前端预览时不一致（同站内信群发的 confirm_total 闸门）。"""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class EmailBroadcastNothingToSend(Exception):
    """命中的人全都没填邮箱：一封都发不出去，直接拦在发送前。"""


class EmailBroadcastTestTargetMissing(Exception):
    """操作者本人没填邮箱，无法把试发邮件发给他自己。

    刻意不提供「随便填一个地址」的出路：那等于给管理员开了一个用平台 SMTP
    向任意外部地址发信的口子（现有「发送测试邮件」就是因此只发给自己）。
    """


class PortalEmailBroadcastService:
    #: **部署前提：后端单进程**（docker/README.md 明确不要 --workers）。
    #: 下述三处逻辑依赖这个前提：
    #: 1. ``_send_lock`` 是进程内锁：它只是**快速路径**（避免无谓的插入与回滚），
    #:    权威保护是 DB 唯一约束 ``uk_portal_broadcast_active_email``（V230 / PG V128）：
    #:    活跃行（queued/running）在唯一索引上只能有一条，第二个进程插入必然撞唯一键，
    #:    ``send`` 捕获 IntegrityError 后按「已有任务在跑」返回 409。**因此重复群发
    #:    已经被 DB 挡住**，不再依赖部署形态。
    #: 2. ``recover_stale_tasks`` 仍在启动时无条件回收 queued/running —— 单进程下这是
    #:    对的（跑它的进程已经没了，立刻放开护栏），但**多副本滚动发布会误杀**另一个
    #:    副本正在跑的任务。误杀后的兜底：那个任务下一次检查会读到 ``failed``
    #:    （``_is_aborted`` 把 failed 视为「不该再发」）而停批，重叠面最多一封。
    #:    若要真正支持多副本，把这里改成基于 ``progress_at`` 的回收即可（窗口用
    #:    ``stale_window_seconds()``）。
    #: 3. ``find_active_record`` 的判死窗口是按单进程「一封最坏耗时」推导的。
    #: 结论：重复群发已由 DB 约束兜底；多副本部署只需改第 2 点。

    #: 「查有没有在跑 → 建排队记录」这一段必须是原子的。
    #: 只靠 DB 查询不够：两个请求同时进来时，第二个可能在第一个 commit 之前就查到了空集，
    #: 于是两条记录同时排队、两个后台任务同时打 SMTP —— 正好绕过并发护栏。
    #: 部署约定是单进程（docker/README.md：不要加 --workers），进程内锁足够。
    _send_lock = asyncio.Lock()

    # ------------------------------------------------------------------ #
    # 范围解析：把「命中账号」分成「能发的」和「跳过的」
    # ------------------------------------------------------------------ #

    @classmethod
    async def resolve_targets(
        cls, db: AsyncSession, audience: BroadcastAudience
    ) -> Dict[str, Any]:
        """返回 ``{total, mailable, skipped}``。

        - ``mailable``：填了邮箱的账号，按 ID 升序（顺序稳定，便于测试与复现）
        - ``skipped``：没填邮箱的账号，**不计为失败**
        - ``total == len(mailable) + len(skipped)`` 恒成立
        """
        recipients = await PortalBroadcastService.resolve_recipients(db, audience)
        if not recipients:
            return {"total": 0, "mailable": [], "skipped": []}

        ids = [int(item["user_id"]) for item in recipients]
        rows = await db.execute(select(User.id, User.email).where(User.id.in_(ids)))
        email_map = {
            int(uid): str(email or "").strip() for uid, email in rows.all()
        }

        mailable: List[Dict[str, Any]] = []
        skipped: List[Dict[str, Any]] = []
        for item in recipients:
            email = email_map.get(int(item["user_id"]), "")
            target = {
                "user_id": int(item["user_id"]),
                "user_name": item.get("user_name", ""),
                "real_name": item.get("real_name"),
                "email": email,
            }
            if email:
                mailable.append(target)
            else:
                skipped.append(target)

        return {"total": len(recipients), "mailable": mailable, "skipped": skipped}

    @classmethod
    async def preview(
        cls, db: AsyncSession, audience: BroadcastAudience, limit: int = 20
    ) -> Dict[str, Any]:
        targets = await cls.resolve_targets(db, audience)
        return {
            "total": targets["total"],
            "mailable": len(targets["mailable"]),
            "skipped": len(targets["skipped"]),
            "sample": cls.build_sample(
                list(targets["mailable"]), list(targets["skipped"]), limit
            ),
        }

    @staticmethod
    def build_sample(
        mailable: List[Dict[str, Any]],
        skipped: List[Dict[str, Any]],
        limit: int,
    ) -> List[Dict[str, Any]]:
        """抽样名单：**保证「没邮箱被跳过」的人一定出现在样本里**。

        早先的写法是「mailable + skipped 按 ID 排序取前 N 条」——按 ID 升序取前 10 条时，
        前 10 个恰好都填了邮箱，样本里就一个红色「未填邮箱 · 跳过」都没有，
        而「谁会收不到」正是这个功能最容易被误解的地方。

        做法：两类各**保底**一半名额，剩余名额依次补 mailable → skipped（被跳过的人本来就
        更少，优先补齐「能收到的人」更接近管理员想核对的名单）；最后按 ID 升序合并展示
        （合并后顺序与 resolve_targets 的「按 ID 升序」口径一致，便于测试与复现）。
        """
        size = max(0, int(limit or 0))
        if size == 0:
            return []
        # 一类为空时，全部名额给另一类；两类都有时各占一半（奇数名额先给 mailable）
        if not skipped:
            picked = mailable[:size]
        elif not mailable:
            picked = skipped[:size]
        else:
            head = max(1, size // 2)
            # 先按 size 截断：limit=1 时两类各取 1 条会返回 2 条（调用方约定 <= limit）
            picked = (mailable[:head] + skipped[:head])[:size]
            if len(picked) < size:
                rest = mailable[head:] + skipped[head:]
                picked += rest[: size - len(picked)]
        picked.sort(key=lambda item: item["user_id"])
        return [{**item, "has_email": bool(item["email"])} for item in picked]

    # ------------------------------------------------------------------ #
    # SMTP 就绪与节奏配置
    # ------------------------------------------------------------------ #

    @staticmethod
    async def _load_config_value(key: str) -> str:
        try:
            return str(await ConfigService.get(key, "") or "")
        except Exception as exc:  # noqa: BLE001
            logger.warning("读取配置 %s 失败，按默认值处理: %s", key, exc)
            return ""

    @classmethod
    async def readiness(cls) -> Dict[str, Any]:
        """SMTP 是否可用，以及原因。

        刻意不直接复用 ``load_global_smtp_settings()`` 的 None 返回值：那个接口
        把「未启用 / 没填 host / 凭据半套」都压成一个 None，而管理页需要说清
        到底是哪一步没配好，否则管理员只能瞎猜。
        """
        try:
            configs = await ConfigService.get_all_from_db()
        except Exception as exc:  # noqa: BLE001
            return {"ready": False, "message": f"读取邮件服务配置失败：{exc}"}

        def _val(key: str) -> str:
            return str(configs.get(key, {}).get("value", "") or "").strip()

        enabled = _val("email_service_enabled").lower() in ("true", "1", "yes", "on")
        host = _val("email_smtp_host")
        user = _val("email_smtp_user")
        password = _val("email_smtp_password")
        from_address = _val("email_from_address")
        sender_name = _val("email_sender_name")

        base = {
            "host": host,
            "port": None,
            "security": _val("email_smtp_security"),
            "from_address": from_address,
            "sender_name": sender_name,
        }
        try:
            base["port"] = int(_val("email_smtp_port") or 465)
        except ValueError:
            base["port"] = 465

        if not enabled:
            return {
                **base,
                "ready": False,
                "message": "平台邮件服务未启用：请到「参数配置 → 邮件服务」打开总开关并保存",
            }
        if not host:
            return {
                **base,
                "ready": False,
                "message": "未填写 SMTP 服务器地址：请到「参数配置 → 邮件服务」补齐",
            }
        if bool(user) != bool(password):
            return {
                **base,
                "ready": False,
                "message": "SMTP 账号与授权码要么都填、要么都不填（当前只填了一个）",
            }
        if not (from_address or user):
            return {
                **base,
                "ready": False,
                "message": "未配置发件人地址：填写 email_from_address，或补上 SMTP 登录账号",
            }
        # 加密方式写错（如 'tls'）时 send_mail 会在**每一封**上返回「不支持的加密方式」，
        # 群发于是把几百封全记成失败才让人发现。这里提前说清，别让一次误配置
        # 变成一次「发了几百封全失败」的事故记录。
        # 空值不算错：save/读取两侧都会按端口推断默认值（见 infer_security）。
        security = base["security"].strip().lower()
        if security and security not in EmailDeliveryService.ALLOWED_SECURITY:
            return {
                **base,
                "ready": False,
                "message": (
                    f"SMTP 加密方式「{base['security']}」不受支持"
                    f"（仅允许 {'/'.join(EmailDeliveryService.ALLOWED_SECURITY)}）"
                ),
            }
        return {**base, "ready": True, "message": ""}

    @classmethod
    async def _send_pacing(cls) -> tuple[int, int]:
        """(每封间隔毫秒, 失败重试次数)。脏值一律回落到默认值，不让配置把群发搞挂。"""
        def _int(raw: str, default: int, low: int, high: int) -> int:
            try:
                value = int(str(raw).strip())
            except (TypeError, ValueError):
                return default
            return min(max(value, low), high)

        interval = _int(
            await cls._load_config_value("email_broadcast_interval_ms"),
            DEFAULT_INTERVAL_MS,
            0,
            60_000,
        )
        retries = _int(
            await cls._load_config_value("email_broadcast_max_retries"),
            DEFAULT_MAX_RETRIES,
            0,
            5,
        )
        return interval, retries

    # ------------------------------------------------------------------ #
    # 并发护栏
    # ------------------------------------------------------------------ #

    @classmethod
    async def stale_window_seconds(cls) -> int:
        """「多久没心跳就认为任务已死」的窗口。

        **必须随配置推导，不能写死常量**：单封邮件最坏要跑 ``max_retries + 1`` 次
        尝试，每次尝试里的 connect / ehlo / starttls / login / sendmail 各自都可能
        吃满 socket 超时（``DEFAULT_TIMEOUT = 10``），所以一封可能耗时好几分钟。
        窗口要是小于「一封的最坏耗时」，一条**活着**的任务就会被判死，护栏随即放行
        第二个群发 —— 两批人在人群上必然重叠，同一批人收到两封邮件。

        取 ``max(基准值, 单封最坏预算 × 2)``：基准值保住僵尸记录不至于长期占着护栏，
        倍数 2 留给 SMTP 抖动与心跳间隔。
        """
        _, retries = await cls._send_pacing()
        #: 单次尝试里可能出现多次 socket 往返（connect/ehlo/starttls/ehlo/login/sendmail），
        #: 每次都可能等满 DEFAULT_TIMEOUT，这里按 6 次往返估预算
        attempt_budget = SMTP_ATTEMPT_SOCKET_ROUNDS * SMTP_SOCKET_TIMEOUT_SECONDS
        worst_single_mail = (retries + 1) * attempt_budget + retries * RETRY_BACKOFF_SECONDS
        return max(STALE_ACTIVE_SECONDS, int(worst_single_mail * 2))

    @classmethod
    async def find_active_record(cls) -> Optional[int]:
        """当前是否已有「还活着」的邮件群发，返回它的记录 ID。

        三个细节都是被审查逼出来的：

        1. **必须用独立会话**。调用方（``send``）所在的请求 session 在 MySQL 默认的
           REPEATABLE READ 下，事务快照在第一条 SELECT 时就固定了。若沿用同一个
           session，这里看到的是「另一个请求 commit 之前」的旧视图 —— 两个并发请求
           会双双查空、各建一条 queued 记录、两个后台任务同时打 SMTP，
           也就是静默重复群发。独立会话 + 新快照才读得到真正的当前状态。
        2. **按心跳判活**，而不是只看 status。响应丢失、线程池卡死、后台任务被跳过的
           情况下没人会把状态写回终态，只认 status 会让一条僵尸记录永久锁死群发。
        3. **判死时顺手收尸**：过期的 queued/running 就地标成 failed。否则「护栏放行了
           但记录永远转圈」会成为常态（`send` 落库成功、`add_task` 之前发生任何异常都会
           留下这种孤儿），而唯一能收拾它的只有下次进程启动的 `recover_stale_tasks`。
        """
        cutoff = datetime.now() - timedelta(seconds=await cls.stale_window_seconds())
        # 心跳列可能为空（手工改库、将来多进程部署的早期数据、_mark_running 之前的历史行）：
        # 一律 coalesce 到 started_at / created_at。早先这里写成「progress_at IS NULL 就算活着」，
        # 一条没有心跳的 running 记录会**永远**被判为活着 —— 正是注释里说要避免的
        # 「僵尸记录永久锁死群发」，只是换了个触发条件。
        heartbeat = func.coalesce(
            PortalBroadcastRecord.progress_at,
            PortalBroadcastRecord.started_at,
            PortalBroadcastRecord.created_at,
        )
        alive = or_(
            # 排队中：按创建时间判，超过阈值说明任务根本没起来
            and_(
                PortalBroadcastRecord.status == STATUS_QUEUED,
                PortalBroadcastRecord.created_at > cutoff,
            ),
            # 运行中：按心跳判，没有心跳时退回开始/创建时间
            and_(
                PortalBroadcastRecord.status == STATUS_RUNNING,
                heartbeat > cutoff,
            ),
        )
        dead = and_(
            PortalBroadcastRecord.channel == CHANNEL_EMAIL,
            PortalBroadcastRecord.status.in_(list(ACTIVE_EMAIL_STATUSES)),
            ~alive,
        )
        async with AsyncSessionLocal() as session:
            reaped = await session.execute(
                update(PortalBroadcastRecord)
                .where(dead)
                .values(
                    status=STATUS_FAILED,
                    finished_at=datetime.now(),
                    failed_samples=[
                        {
                            "user_id": 0,
                            "user_name": "",
                            "email": "",
                            "reason": "任务长时间无进度（进程重启或已卡死），已自动标记为失败；如未发完请重新发起",
                        }
                    ],
                )
            )
            await session.commit()
            reaped_count = max(0, int(getattr(reaped, "rowcount", 0) or 0))
            if reaped_count:
                logger.warning("自动回收 %s 条无心跳的邮件群发记录（标记为失败）", reaped_count)
            row = (
                await session.execute(
                    select(PortalBroadcastRecord.id)
                    .where(
                        PortalBroadcastRecord.channel == CHANNEL_EMAIL,
                        alive,
                    )
                    .order_by(desc(PortalBroadcastRecord.id))
                    .limit(1)
                )
            ).scalar_one_or_none()
        return int(row) if row is not None else None

    # ------------------------------------------------------------------ #
    # 发送：落一条 queued 记录，真正的投递交给后台任务
    # ------------------------------------------------------------------ #

    @classmethod
    async def send(
        cls,
        db: AsyncSession,
        *,
        operator: Dict[str, Any],
        audience: BroadcastAudience,
        subject: str,
        content: str,
        confirm_mailable: Optional[int] = None,
        confirm_total: Optional[int] = None,
    ) -> Dict[str, Any]:
        """校验 → 建记录 → 返回实际要发的名单（供后台任务直接使用）。

        名单**随返回值交给后台任务**，任务不再重新解析：管理员确认的是「发给这 51 个人」，
        任务执行时再解析一次，万一期间有人补了邮箱，就会出现「确认 51 封、实际发了 52 封」
        这种说不清的结果。进程重启导致任务丢失时，记录会被启动清理标成 failed，
        而不是拿旧名单继续发。
        """
        targets = await cls.resolve_targets(db, audience)
        total = int(targets["total"])
        mailable = list(targets["mailable"])
        skipped = list(targets["skipped"])

        if total == 0:
            raise EmailBroadcastNothingToSend("命中 0 个启用账号，未发送")

        # 两道闸门：命中数变了、或「能发的封数」变了，都要求重新预览。
        # 只校验其中一个会漏掉这种漂移：有人被停用、同时另一个人补了邮箱，总数不变。
        if confirm_total is not None and int(confirm_total) != total:
            raise EmailAudienceChanged(
                f"命中人数已变化：预览时 {int(confirm_total)} 人，当前 {total} 人，请重新预览后再发送"
            )
        if confirm_mailable is not None and int(confirm_mailable) != len(mailable):
            raise EmailAudienceChanged(
                f"可发信封数已变化：预览时 {int(confirm_mailable)} 封，当前 {len(mailable)} 封，请重新预览后再发送"
            )

        if not mailable:
            raise EmailBroadcastNothingToSend(
                f"命中的 {total} 人全部未填写邮箱，没有可发送的收件人；"
                "如需通知到人，请改用站内信群发"
            )

        # 就绪检查放在锁外：它要读一次全量配置（可能命中 Redis/DB），没必要让
        # 第二个管理员的一系列请求都排在后面等。锁只保护「查活 → 建记录」这一段。
        ready = await cls.readiness()
        if not ready["ready"]:
            raise EmailBroadcastNotReady(ready["message"] or "邮件服务未就绪")

        async with cls._send_lock:
            active = await cls.find_active_record()
            if active is not None:
                raise EmailBroadcastBusy(
                    f"已有邮件群发任务在执行（记录 #{active}），请等待完成或中止后再发送"
                )

            record = PortalBroadcastRecord(
                sender_user_id=int(operator.get("user_id") or 0),
                sender_user_name=str(operator.get("user_name") or ""),
                sender_real_name=operator.get("real_name"),
                title=subject,
                content=content,
                level="info",
                audience_user_ids=list(audience.user_ids),
                audience_dept_ids=list(audience.dept_ids),
                audience_role_ids=list(audience.role_ids),
                recipient_count=total,
                channel=CHANNEL_EMAIL,
                status=STATUS_QUEUED,
                mailable_count=len(mailable),
                skipped_count=len(skipped),
                sent_count=0,
                failed_count=0,
                created_at=datetime.now(),
                # 排队时就把心跳写上：前端「进度多久没动」与护栏判活都以它为准，
                # 留 NULL 会让一条永远起不来的 queued 记录看起来「刚排队」。
                progress_at=datetime.now(),
            )
            try:
                db.add(record)
                await db.commit()
                await db.refresh(record)
            except IntegrityError as exc:
                # 唯一索引 uk_portal_broadcast_active_email 兜底：唯一的表现就是
                # 「另一个活跃邮件群发已经存在」。进程内锁只在单进程下管用，这条
                # 约束才是真正的保护 —— 撞上了就按「已有任务在跑」告诉管理员。
                await db.rollback()
                active = await cls.find_active_record()
                raise EmailBroadcastBusy(
                    f"已有邮件群发任务在执行（记录 #{active}），请等待完成或中止后再发送"
                    if active is not None
                    else "已有邮件群发任务在执行（数据库唯一约束拒绝），请稍后重试"
                ) from exc
            except Exception:
                await db.rollback()
                raise

        logger.info(
            "管理员群发邮件（排队）：sender=%s record=%s total=%s mailable=%s skipped=%s subject=%s",
            operator.get("user_name"),
            record.id,
            total,
            len(mailable),
            len(skipped),
            subject[:60],
        )
        return {
            "record_id": int(record.id),
            "total": total,
            "mailable": mailable,
            "skipped_count": len(skipped),
        }

    # ------------------------------------------------------------------ #
    # 后台任务：逐人投递
    # ------------------------------------------------------------------ #

    @classmethod
    async def dispatch(
        cls,
        *,
        record_id: int,
        targets: Sequence[Dict[str, Any]],
        subject: str,
        content: str,
    ) -> None:
        """后台投递入口。**不要在请求内直接 await 它**（几百封会跑到请求超时）。

        整体异常兜底到记录上：任何一个未预期异常都不该留下一条永远 ``running``
        的记录 —— 前端会一直转圈，管理员不知道到底发没发。
        """
        body = f"{content}{MAIL_FOOTER}"
        try:
            await cls._run(record_id=record_id, targets=targets, subject=subject, body=body)
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "邮件群发任务失败：record=%s error=%s", record_id, exc, exc_info=True
            )
            await cls._finish(
                record_id,
                status=STATUS_FAILED,
                error=f"{type(exc).__name__}: {exc}"[:500],
            )

    @classmethod
    async def _run(
        cls,
        *,
        record_id: int,
        targets: Sequence[Dict[str, Any]],
        subject: str,
        body: str,
    ) -> None:
        settings = await EmailDeliveryService.load_global_smtp_settings()
        if settings is None:
            await cls._finish(
                record_id,
                status=STATUS_FAILED,
                error="邮件服务未就绪（SMTP 配置不完整或未启用），本次未发送任何邮件",
            )
            return

        interval_ms, max_retries = await cls._send_pacing()
        total = len(targets)
        sent = 0
        failed = 0
        samples: List[Dict[str, Any]] = []

        # 带条件的更新，而不是无条件写 running：任务真正开始前若已被管理员点了中止
        # （send 返回后到线程池拿到调度之间的窗口），无条件覆盖会把 aborted 改回
        # running，随后的中止检查读到的就是 running —— 中止静默失效、邮件照发。
        if not await cls._mark_running(record_id):
            logger.info("邮件群发在开始前已被中止，跳过投递：record=%s", record_id)
            return

        aborted = False
        #: 熔断原因（非空表示「出口整体不可用」提前停下），与 aborted 互斥
        circuit_reason = ""
        #: 未预期异常（DB 抖动 / 编程错误）也要带着计数落终态
        interrupted_reason = ""
        #: {失败原因: 连续出现次数}。为什么按原因分桶而不是只记「上一次原因」：
        #: 网关经常在两种错误之间交替（421 Too many messages / 451 Try again later），
        #: 只比较相邻两次会让 streak 永远回到 1，300 封全失败也不熔断。
        failure_streaks: Dict[str, int] = {}

        def _push_sample(entry: Dict[str, Any]) -> None:
            """失败样本最多留 FAILED_SAMPLE_LIMIT 条。"""
            if len(samples) < FAILED_SAMPLE_LIMIT:
                samples.append(entry)

        try:
            for index, target in enumerate(targets, start=1):
                # 每封都刷一次心跳（只写 progress_at，不动计数）。这不是「省一次 DB
                # 往返」该省的地方：单封最坏要跑好几分钟（多次 socket 超时 + 重试退避），
                # 心跳gap 一旦超过判死窗口，一条**活着**的任务就会被当成僵尸，护栏
                # 随即放行第二个群发 —— 同一批人收到两封邮件。
                await cls._heartbeat(record_id)
                # 中止检查同样每封都做：一次主键 SELECT（~1ms）对比 300ms 的发送
                # 间隔不值一提，而「点了中止还要再等三封 SMTP 超时」会被当成按钮失灵。
                if await cls._is_aborted(record_id):
                    aborted = True
                    break

                ok, reason = await cls._deliver_one(
                    settings, target["email"], subject, body, max_retries
                )
                if ok:
                    sent += 1
                    failure_streaks.clear()
                else:
                    failed += 1
                    _push_sample(
                        {
                            "user_id": int(target["user_id"]),
                            "user_name": target.get("user_name") or "",
                            "email": target["email"],
                            "reason": reason[:300],
                        }
                    )
                    logger.warning(
                        "邮件群发单封失败：record=%s user=%s email=%s reason=%s",
                        record_id,
                        target.get("user_name"),
                        target["email"],
                        reason,
                    )
                    streak = failure_streaks.get(reason, 0) + 1
                    failure_streaks[reason] = streak
                    if streak >= CONSECUTIVE_FAILURE_LIMIT:
                        # 同一个错误连续出现 N 次 = 通道级故障（SMTP 挂了 / 被服务商
                        # 限速封禁 / 端口被丢包），继续撞下去只会把剩余几百封也记成
                        # 失败，还占着并发护栏不放。
                        circuit_reason = (
                            f"同一原因连续 {streak} 封投递失败（{reason[:120]}），"
                            f"判定邮件通道异常，已停止发送；剩余 {max(0, total - index)} 封未发送"
                        )
                        logger.error(
                            "邮件群发触发熔断：record=%s streak=%s reason=%s",
                            record_id,
                            streak,
                            reason,
                        )
                        break

                if index % PROGRESS_FLUSH_EVERY == 0:
                    await cls._flush_progress(
                        record_id, sent_count=sent, failed_count=failed
                    )

                if interval_ms > 0 and index < total:
                    await asyncio.sleep(interval_ms / 1000.0)
        except Exception as exc:  # noqa: BLE001
            # 不要把这个异常原样抛给 dispatch 的兜底：那里拿不到 sent/failed，
            # 收尾会写出一条「失败但计数全 0」的记录，等于把已经发出去的封数抹掉。
            interrupted_reason = f"{type(exc).__name__}: {exc}"[:300]
            logger.error(
                "邮件群发投递循环异常终止：record=%s error=%s",
                record_id,
                exc,
                exc_info=True,
            )

        # 收尾前再确认一次中止：中止请求可能发生在「最后一次检查点之后、还剩最后几封」
        # 的窗口里。不复查就会把用户已经点过的中止覆盖成 done —— 与之前那个
        # 「开跑前被中止却被改回 running」是同一类状态覆盖问题，只是发生在结尾。
        if not aborted and not circuit_reason and not interrupted_reason:
            if await cls._is_aborted(record_id):
                aborted = True

        stop_reason = interrupted_reason or circuit_reason
        if stop_reason:
            # 熔断/异常都是「发不下去了」，不是「发完了」：落 failed 才能让管理员看出
            # 这次没走完、剩余的需要重发。原因写在样本末尾（不挤掉已有的单封明细）。
            samples = samples[: FAILED_SAMPLE_LIMIT - 1] + [
                {
                    "user_id": 0,
                    "user_name": "",
                    "email": "",
                    "reason": stop_reason,
                }
            ]
            status = STATUS_FAILED
        else:
            status = STATUS_ABORTED if aborted else STATUS_DONE

        await cls._finish(
            record_id,
            status=status,
            sent_count=sent,
            failed_count=failed,
            failed_samples=samples or None,
        )
        logger.info(
            "邮件群发结束：record=%s status=%s sent=%s failed=%s total=%s%s",
            record_id,
            status,
            sent,
            failed,
            total,
            f"（提前停止：{stop_reason[:80]}）" if stop_reason else "",
        )

    @classmethod
    async def _deliver_one(
        cls,
        settings: SmtpSettings,
        email: str,
        subject: str,
        body: str,
        max_retries: int,
    ) -> tuple[bool, str]:
        """发一封，失败按 max_retries 重试。返回 (ok, 失败原因)。

        ``send_mail`` 是同步阻塞的（smtplib），必须丢线程池，否则一次 SMTP 超时
        会把整个事件循环卡住 —— 期间所有接口都无响应。
        """
        last_reason = ""
        for attempt in range(max_retries + 1):
            try:
                ok, reason = await asyncio.to_thread(
                    EmailDeliveryService.send_mail,
                    settings,
                    [email],
                    subject,
                    body,
                    render_markdown=True,
                )
            except Exception as exc:  # noqa: BLE001
                # 兜底：send_mail 默认不抛异常，但线程池调度/编码异常仍可能冒出来
                ok, reason = False, f"{type(exc).__name__}: {exc}"
            if ok:
                return True, ""

            last_reason = str(reason or "未知错误")
            if any(hint in last_reason for hint in _NON_RETRYABLE_HINTS):
                return False, last_reason
            if attempt < max_retries:
                await asyncio.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))
        return False, last_reason

    # ------------------------------------------------------------------ #
    # 进度落库与中止
    # ------------------------------------------------------------------ #

    @staticmethod
    async def _mark_running(record_id: int) -> bool:
        """把记录从「未结束」推进到 running，返回是否抢到。

        ``WHERE status IN (queued, running)`` 是关键：无条件写会让「刚被中止」的记录
        复活成 running，中止请求等于没发生。
        """
        async with AsyncSessionLocal() as session:
            result = await session.execute(
                update(PortalBroadcastRecord)
                .where(
                    PortalBroadcastRecord.id == int(record_id),
                    # 只抢 queued：允许「running 再抢一次」会让同一记录被推进两次，
                    # 把已经发出去的进度抹回 0 并重发
                    PortalBroadcastRecord.status == STATUS_QUEUED,
                )
                .values(
                    status=STATUS_RUNNING,
                    started_at=datetime.now(),
                    progress_at=datetime.now(),
                    sent_count=0,
                    failed_count=0,
                )
            )
            await session.commit()
            affected = getattr(result, "rowcount", None)

        if affected is None:
            # 个别 driver 不回报 rowcount：退回读一次状态，避免「明明抢到了却判为已中止」
            async with AsyncSessionLocal() as session:
                current = (
                    await session.execute(
                        select(PortalBroadcastRecord.status).where(
                            PortalBroadcastRecord.id == int(record_id)
                        )
                    )
                ).scalar_one_or_none()
            return str(current or "") == STATUS_RUNNING
        return int(affected) > 0

    @staticmethod
    async def _heartbeat(record_id: int) -> None:
        """只刷心跳。每封开头调一次。

        与 ``_flush_progress`` 分开是因为它写在**投递之前**：进度数字这时还没变，
        要的只是「这条任务还活着」这一个事实。心跳过于稀疏（比如只在每 3 封的
        进度刷新里写）会让一条正在跑的任务在判死窗口里被判成僵尸。
        """
        try:
            async with AsyncSessionLocal() as session:
                await session.execute(
                    update(PortalBroadcastRecord)
                    .where(PortalBroadcastRecord.id == int(record_id))
                    .values(progress_at=datetime.now())
                )
                await session.commit()
        except Exception as exc:  # noqa: BLE001
            # 心跳写失败不该中断群发：最坏结果是这条记录被判死窗口回收，比丢进度好
            logger.warning("刷新邮件群发心跳失败：record=%s error=%s", record_id, exc)

    @staticmethod
    async def _flush_progress(record_id: int, **fields: Any) -> None:
        """用一个独立短事务写进度。

        不复用请求的 session：后台任务的生命周期远超请求，请求结束后 session 已关闭；
        每批一次短事务也能保证「进度可见」不依赖任务最终是否成功。
        """
        # 每次进度都刷新心跳：并发护栏用「心跳是否过期」判断任务死活，
        # 没有心跳的话一个活着的长任务会被当成僵尸。
        fields.setdefault("progress_at", datetime.now())
        async with AsyncSessionLocal() as session:
            await session.execute(
                update(PortalBroadcastRecord)
                .where(PortalBroadcastRecord.id == int(record_id))
                .values(**fields)
            )
            await session.commit()

    @classmethod
    async def _finish(
        cls,
        record_id: int,
        *,
        status: str,
        sent_count: Optional[int] = None,
        failed_count: Optional[int] = None,
        failed_samples: Optional[List[Dict[str, Any]]] = None,
        error: str = "",
    ) -> None:
        counts: Dict[str, Any] = {}
        if sent_count is not None:
            counts["sent_count"] = int(sent_count)
        if failed_count is not None:
            counts["failed_count"] = int(failed_count)
        if failed_samples is not None:
            counts["failed_samples"] = failed_samples

        now = datetime.now()
        try:
            async with AsyncSessionLocal() as session:
                if counts:
                    # 计数允许在「已中止」之后补齐（中止时也要知道发了多少封），
                    # 但绝不覆盖状态。
                    await session.execute(
                        update(PortalBroadcastRecord)
                        .where(
                            PortalBroadcastRecord.id == int(record_id),
                            PortalBroadcastRecord.status.in_(
                                # failed 也允许补计数：记录可能已被「无心跳自动回收」
                                # 或重启清理标成失败，但任务其实跑完了 —— 这时把
                                # 真实计数写回去，比留一行「失败但 0/0」有用得多。
                                list(ACTIVE_EMAIL_STATUSES)
                                + [STATUS_ABORTED, STATUS_FAILED]
                            ),
                        )
                        .values(progress_at=now, **counts)
                    )
                if error:
                    # 整体失败的原因塞进样本位（不动 schema），但只写给**还在跑**的记录：
                    # 已中止记录的 failed_samples 里是逐封明细与熔断说明，被一句
                    # 「整体失败：xxx」覆盖掉，等于把逐封排查线索换成一句废话。
                    await session.execute(
                        update(PortalBroadcastRecord)
                        .where(
                            PortalBroadcastRecord.id == int(record_id),
                            PortalBroadcastRecord.status.in_(list(ACTIVE_EMAIL_STATUSES)),
                        )
                        .values(
                            progress_at=now,
                            failed_samples=[
                                {"user_id": 0, "user_name": "", "email": "", "reason": error}
                            ],
                        )
                    )
                # 终态只从「未结束」推进。已中止的记录若被整体失败分支（dispatch 的
                # 兜底、SMTP 突然不可用）无条件覆盖成 failed，界面会把「已发出 120 封、
                # 用户点了中止」显示成「失败」，管理员根本无法判断要不要重发。
                await session.execute(
                    update(PortalBroadcastRecord)
                    .where(
                        PortalBroadcastRecord.id == int(record_id),
                        PortalBroadcastRecord.status.in_(list(ACTIVE_EMAIL_STATUSES)),
                    )
                    .values(status=status, finished_at=now, progress_at=now)
                )
                await session.commit()
        except Exception as exc:  # noqa: BLE001
            # 收尾失败 = 记录永远停在 running：前端一直转圈、护栏一直拒绝新群发。
            # 一次瞬时抖动（锁等待、连接被回收）不值得变成这种状态，退避重试一次；
            # 仍然失败就只能靠下一次进程启动的 recover_stale_tasks 兜底。
            logger.warning(
                "写入邮件群发终态失败，1 秒后重试：record=%s error=%s", record_id, exc
            )
            await asyncio.sleep(1)
            try:
                async with AsyncSessionLocal() as session:
                    await session.execute(
                        update(PortalBroadcastRecord)
                        .where(
                            PortalBroadcastRecord.id == int(record_id),
                            PortalBroadcastRecord.status.in_(
                                list(ACTIVE_EMAIL_STATUSES)
                            ),
                        )
                        .values(status=status, finished_at=now, progress_at=now)
                    )
                    await session.commit()
                logger.warning("邮件群发终态重试成功：record=%s status=%s", record_id, status)
            except Exception as retry_exc:  # noqa: BLE001
                logger.error(
                    "写入邮件群发终态重试仍失败：record=%s error=%s",
                    record_id,
                    retry_exc,
                    exc_info=True,
                )

    @staticmethod
    async def _is_aborted(record_id: int) -> bool:
        """记录是否「不该再发」。**记录被删掉也算**。

        找不到记录时返回 True（而不是 False）：继续发下去已经没有任何地方能记下
        结果，还会一直占着 SMTP 出口；停批比「发完却查不到」更安全。
        """
        async with AsyncSessionLocal() as session:
            status = (
                await session.execute(
                    select(PortalBroadcastRecord.status).where(
                        PortalBroadcastRecord.id == int(record_id)
                    )
                )
            ).scalar_one_or_none()
        if status is None:
            return True
        return str(status) in (STATUS_ABORTED, STATUS_FAILED)

    @classmethod
    async def abort(cls, db: AsyncSession, record_id: int) -> Dict[str, Any]:
        """请求中止：把状态置为 aborted，后台任务在下一次检查点停下。

        已经发出的邮件无法撤回，这里只影响尚未投递的部分。状态先落库而不是等任务
        自己发现，是因为任务可能正卡在某封的 SMTP 超时上，前端需要立刻看到「已中止」。
        """
        record = (
            await db.execute(
                select(PortalBroadcastRecord.status).where(
                    PortalBroadcastRecord.id == int(record_id),
                    PortalBroadcastRecord.channel == CHANNEL_EMAIL,
                )
            )
        ).scalar_one_or_none()
        if record is None:
            return {"found": False, "aborted": False}

        # 条件更新，而不是「读出来再改属性」：读与写之间有若干次事件循环让出，
        # 后台任务可能刚好在这期间跑完并写了 done/failed —— 无条件 UPDATE 会把
        # 「已完成」改写成「已中止」，而中止在管理语义上意味着「没发完、要重发」。
        # 与 _mark_running / _finish 同一套写法。
        result = await db.execute(
            update(PortalBroadcastRecord)
            .where(
                PortalBroadcastRecord.id == int(record_id),
                PortalBroadcastRecord.channel == CHANNEL_EMAIL,
                PortalBroadcastRecord.status.in_(list(ACTIVE_EMAIL_STATUSES)),
            )
            .values(
                status=STATUS_ABORTED,
                finished_at=datetime.now(),
                progress_at=datetime.now(),
            )
        )
        await db.commit()
        affected = max(0, int(getattr(result, "rowcount", 0) or 0))
        if not affected:
            current = (
                await db.execute(
                    select(PortalBroadcastRecord.status).where(
                        PortalBroadcastRecord.id == int(record_id)
                    )
                )
            ).scalar_one_or_none()
            return {"found": True, "aborted": False, "status": str(current or "")}

        logger.info("邮件群发被中止：record=%s", record_id)
        return {"found": True, "aborted": True, "status": STATUS_ABORTED}

    # ------------------------------------------------------------------ #
    # 启动清理
    # ------------------------------------------------------------------ #

    @staticmethod
    async def recover_stale_tasks() -> int:
        """把「进程被杀 / 热重载」留下的未完成记录标成失败，返回条数。

        后台任务是进程内的，服务重启就没了。不清理的话这些记录会永远 queued/running：
        前端一直转圈、并发护栏还会一直拒绝新的群发（因为「已有任务在跑」）。
        """
        async with AsyncSessionLocal() as session:
            result = await session.execute(
                update(PortalBroadcastRecord)
                .where(
                    PortalBroadcastRecord.channel == CHANNEL_EMAIL,
                    PortalBroadcastRecord.status.in_(list(ACTIVE_EMAIL_STATUSES)),
                )
                .values(
                    status=STATUS_FAILED,
                    finished_at=datetime.now(),
                    failed_samples=[
                        {
                            "user_id": 0,
                            "user_name": "",
                            "email": "",
                            "reason": "服务重启或热更新导致发送任务中断，请重新发起群发",
                        }
                    ],
                )
            )
            await session.commit()
            # rowcount 在个别 driver 下可能是 -1（UPDDATE 语义不同），日志里出现
            # 「已把 -1 条标记为失败」会误导排查
            count = max(0, int(result.rowcount or 0))
        if count:
            logger.warning("已把 %s 条中断的邮件群发记录标记为失败", count)
        return count

    # ------------------------------------------------------------------ #
    # 试发（只发给自己）
    # ------------------------------------------------------------------ #

    @classmethod
    async def send_test(
        cls,
        db: AsyncSession,
        *,
        operator: Dict[str, Any],
        subject: str,
        content: str,
    ) -> Dict[str, Any]:
        """把这一封只发给操作者自己的注册邮箱。

        收件人取 ``resolve_self_email``（每次现查库，不吃 request 缓存）：管理员刚补的
        邮箱必须立刻生效，否则试发会一直发往旧地址。
        """
        user_id = int(operator.get("user_id") or 0)
        if user_id <= 0:
            raise ValueError("无法确定当前操作者，无法试发")

        email = await EmailDeliveryService.resolve_self_email(user_id, db)
        if not email:
            raise EmailBroadcastTestTargetMissing(
                "你还没有填写邮箱：请到「个人中心 → 资料」补充后再试发"
            )

        settings = await EmailDeliveryService.load_global_smtp_settings()
        if settings is None:
            raise EmailBroadcastNotReady(
                "邮件服务未就绪：请到「参数配置 → 邮件服务」检查 SMTP 配置是否完整且已启用"
            )

        # 冷却位放在前置校验**之后**：没填邮箱 / SMTP 没配好属于「还没到发送那一步」，
        # 此时就占掉 60 秒，会让用户补完邮箱回来还要干等。真正要保护的连点，
        # 是「已经能发、点了还在发」的那几次。
        broadcast_test_guard.check_and_mark(user_id)

        body = f"{content}{MAIL_FOOTER}"
        try:
            ok, message = await asyncio.to_thread(
                EmailDeliveryService.send_mail,
                settings,
                [email],
                subject,
                body,
                render_markdown=True,
            )
        except Exception as exc:  # noqa: BLE001
            ok, message = False, f"{type(exc).__name__}: {exc}"

        logger.info(
            "管理员试发邮件：sender=%s to=%s ok=%s subject=%s",
            operator.get("user_name"),
            email,
            ok,
            subject[:60],
        )
        return {
            "channel": "email",
            "sent": bool(ok),
            "target": email,
            "message": "" if ok else str(message or "发送失败")[:500],
        }

    # ------------------------------------------------------------------ #
    # 进度轮询（轻量）
    # ------------------------------------------------------------------ #

    @staticmethod
    async def get_progress(db: AsyncSession, record_id: int) -> Optional[Dict[str, Any]]:
        """只取进度字段，不返回正文与失败明细。

        前端在任务运行期间每 1~2 秒轮询一次，带上 10KB 正文会让每次轮询都多传一份
        全文；进度条只需要四个计数与状态。

        ``progress_at`` 是后台任务的心跳，前端用它判断「进度很久没动了」——
        只有 status 的话，一条卡死的 queued/running 记录在前端看起来和正在发的
        一模一样，界面上没有任何提示能让管理员区分。
        """
        row = (
            await db.execute(
                select(
                    PortalBroadcastRecord.id,
                    PortalBroadcastRecord.channel,
                    PortalBroadcastRecord.status,
                    PortalBroadcastRecord.recipient_count,
                    PortalBroadcastRecord.mailable_count,
                    PortalBroadcastRecord.skipped_count,
                    PortalBroadcastRecord.sent_count,
                    PortalBroadcastRecord.failed_count,
                    PortalBroadcastRecord.started_at,
                    PortalBroadcastRecord.finished_at,
                    PortalBroadcastRecord.progress_at,
                ).where(
                    PortalBroadcastRecord.id == int(record_id),
                    # 与 abort 同口径：站内信记录没有进度语义，按 404 处理，
                    # 免得前端把一条 portal 记录当成「邮件任务」去轮询
                    PortalBroadcastRecord.channel == CHANNEL_EMAIL,
                )
            )
        ).first()
        if row is None:
            return None
        heartbeat_at = row[10]
        now = datetime.now()
        # 心跳「距今多少秒」由服务端算，而不是把 naive 时间戳交给前端：
        # 容器 TZ（常见 UTC）与浏览器时区（+08:00）不一致时，前端按本地解析
        # 那个无时区字符串会差 8 小时，「进度很久没动」会一进来就误报。
        heartbeat_age = (
            max(0, int((now - heartbeat_at).total_seconds()))
            if heartbeat_at is not None
            else None
        )
        return {
            "record_id": int(row[0]),
            "channel": str(row[1] or ""),
            "status": str(row[2] or ""),
            "total": int(row[3] or 0),
            "mailable": int(row[4] or 0),
            "skipped": int(row[5] or 0),
            "sent": int(row[6] or 0),
            "failed": int(row[7] or 0),
            "started_at": row[8].isoformat() if row[8] else None,
            "finished_at": row[9].isoformat() if row[9] else None,
            "progress_at": heartbeat_at.isoformat() if heartbeat_at else None,
            "heartbeat_age_seconds": heartbeat_age,
        }
