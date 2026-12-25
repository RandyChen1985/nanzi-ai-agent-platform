"""统一的邮件发送服务。

三件事：
1. 从系统配置加载全局 SMTP，或从用户通知配置加载自定义 SMTP；
2. 按调用方要求的分层（global / user）解析出最终 SMTP 设置；
3. 发信，并把底层错误整理成可直接展示给管理员的文本（绝不带密码）。

为什么要有这个模块：邮件发送原先只存在于 notification_service 的用户通知路径里，
而「审核结果通知」是系统发给用户的，必须走全局配置——不能因为用户把自己的 SMTP
关掉或填错就发不出去，那恰恰是他能否登录的前提。
"""
from __future__ import annotations

import json
import logging
import mimetypes
import re
import smtplib
from dataclasses import dataclass
from datetime import datetime
from email import encoders
from email.header import Header
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

from markdown_it import MarkdownIt
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.app_public_url_service import normalize_public_url
from app.services.platform_timezone import format_platform_datetime

logger = logging.getLogger(__name__)

SmtpScope = Literal["user", "global"]

DEFAULT_TIMEOUT = 10

# 单文件上限，与 app/services/ai/tools/document_paths.py 的 MAX_DOCUMENT_BYTES 同口径
# （20MB 原始字节）。两处数值必须一致，否则工具层放过的文件会在这里才失败。
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
# 整封邮件的附件合计上限。工具层也会拦，这里再兜一次：build_message/send_mail 是
# 公开入口，绕过工具直接调用不该能塞进 5×20MB。
MAX_ATTACHMENT_TOTAL_BYTES = MAX_ATTACHMENT_BYTES
# 单封邮件 To + Cc 的总地址上限。外部配置/模型输入可反复追加而不去重，
# 不在报文构造这个公共入口兜住就会把无限多个信封收件人交给 SMTP。
MAX_EMAIL_RECIPIENTS = 100
# 带附件时的 socket 超时下限。10 秒撑不住 20MB 原文 → 约 26.7MB base64 的 sendall，
# 慢速上行或拥塞网关下会被判成超时，用户只看到一句 timeout、误以为是配置错。
ATTACHMENT_TIMEOUT = 60

# 少量 mimetypes 在 slim 镜像里没有 /etc/mime.types 就推不出来（.md 是典型），
# 退成 octet-stream 会让客户端无法预览。
_MIMETYPE_OVERRIDES = {".md": "text/markdown"}

# 收件人地址不接受控制字符（特别是 CR/LF：会被 MIME 序列化成额外的报文头），
# 也不接受空白、括号、引号或分隔符拼进一个地址。国际化域名/本地部分仍放行。
_RECIPIENT_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_RECIPIENT_SPLIT_RE = re.compile(r"[,;，；]")
_EMAIL_ADDRESS_RE = re.compile(r"^[^@\s<>()\[\]\\,;:\"]+@[^@\s<>()\[\]\\,;:\"]+$")


def _dedupe_recipients(addresses: Sequence[str]) -> List[str]:
    """大小写不敏感去重（保留首次出现的大小写与顺序）。"""
    seen: set[str] = set()
    result: List[str] = []
    for address in addresses:
        folded = address.casefold()
        if folded in seen:
            continue
        seen.add(folded)
        result.append(address)
    return result


class SmtpDeliveryError(RuntimeError):
    """传输层发送失败（连接/超时/认证等），意味着「可以重试」。

    单独定义类型是为了让需要退避重试的调用方（notification_service）能靠异常区分
    瞬时故障与业务性失败——业务性失败用返回值表达，不抛异常。
    异常的 message 已做口令清洗，可直接进日志。
    """


class AttachmentPreparationError(RuntimeError):
    """附件无法装进报文：文件读不到、超出体量上限。

    与 SmtpDeliveryError 刻意分开：这是**业务性失败**，重试没有意义。
    将来若有调用方按异常类型决定重试，不会把永久失败当成瞬时故障。
    文案只用文件名、不带服务器绝对路径（不向终端用户暴露容器目录结构）。
    """


@dataclass
class SmtpSettings:
    host: str
    port: int
    user: str
    password: str
    security: str          # ssl | starttls | none
    from_address: str
    sender_name: str
    timeout: int = DEFAULT_TIMEOUT

    def is_complete(self) -> bool:
        """host 是唯一必需项。

        免认证的内部中继（内网最常见的邮件出口）合法地没有账号密码，
        所以 user/password 必须允许同时为空；但只填其中一个属于半套凭据，
        几乎总是配置失误——早报错比默默用匿名发送好。
        """
        if not (self.host or "").strip():
            return False
        return bool((self.user or "").strip()) == bool((self.password or "").strip())

    def effective_from(self) -> str:
        return (self.from_address or "").strip() or (self.user or "").strip()


# ---------------- 正文渲染：Markdown → HTML ---------------- #

# 渲染器只构建一次复用：MarkdownIt 的构建要装载规则链，而发信是高频路径。
#
# 三项配置都是刻意的，删任一项都会出问题：
# - preset "gfm-like"：带表格、删除线等 GFM 扩展。平台自己生成的简报正文
#   （chatbi_brief_service / saved_report_digest_service）大量用表格，
#   CommonMark 基线不含表格，会原样吐出竖线；该 preset 还启用 linkify
#   （依赖 linkify-it-py，已在 requirements.txt 显式锁定）。
# - html=False：**正文里的原始 HTML 一律转义**。这段文本来自模型，最终进的是
#   用户邮箱，绝不能让模型（或提示词注入）往邮件里塞 <script>/<img onerror>。
#   实测确认 `<script>alert(1)</script>` 会渲染成纯文本转义串；markdown-it 默认的
#   validateLink 同时拒掉 javascript:/vbscript:/file: 等协议（链接保持字面文本）。
# - breaks=True：单个换行渲染成 <br>。通知类正文大量「一行一个字段」
#   （账号名：… / 邮箱：…），CommonMark 默认把段内换行并成空格，等于破坏排版。
_MAIL_MARKDOWN = MarkdownIt("gfm-like", {"html": False, "breaks": True})

# 邮件客户端对 <style> 标签的剥离程度不一致，样式必须内联到元素上才可靠。
# 取中性灰阶、不用品牌色：邮件正文不该绑定某一版前端主题。
_INLINE_STYLES: Tuple[Tuple[str, str], ...] = (
    ("table", "border-collapse:collapse;margin:10px 0;font-size:13px"),
    ("th", "border:1px solid #d0d7de;padding:6px 10px;text-align:left;background:#f6f8fa"),
    ("td", "border:1px solid #d0d7de;padding:6px 10px;text-align:left"),
    ("pre", "background:#f6f8fa;padding:10px;border-radius:6px;overflow-x:auto"),
    (
        "code",
        "background:#f6f8fa;padding:1px 4px;border-radius:4px;"
        "font-family:ui-monospace,Menlo,Consolas,monospace;font-size:13px",
    ),
    ("blockquote", "border-left:3px solid #d0d7de;margin:10px 0;padding:2px 12px;color:#57606a"),
    ("a", "color:#0969da"),
)

_BODY_WRAPPER_STYLE = (
    "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC','Microsoft YaHei',"
    "sans-serif;font-size:14px;line-height:1.65;color:#1f2328"
)


def _apply_inline_styles(html: str) -> str:
    """把样式内联进标签。必须在渲染**之后**做。

    渲染器此时已把正文里的 `<table>` 之类转义成 `&lt;table&gt;`，因此这些正则
    只会命中所属结构标签，不会误伤用户正文里的同名文字。
    """
    for tag, style in _INLINE_STYLES:
        # 渲染器产出的标签不带属性（code 例外，带 class="language-xxx"），
        # 因此统一插到标签名后面即可。`<th` 不会误匹配 `<thead`：紧随其后必须是空格或 >。
        html = re.sub(
            rf"<{tag}(\s|>)",
            lambda match, _tag=tag, _style=style: f'<{_tag} style="{_style}"{match.group(1)}',
            html,
        )
    return html


def render_markdown_to_html(body: str) -> str:
    """Markdown 正文 → 可内嵌进邮件的 HTML 片段。"""
    inner = _apply_inline_styles(_MAIL_MARKDOWN.render(body or ""))
    return f'<div style="{_BODY_WRAPPER_STYLE}">{inner}</div>'


class EmailDeliveryService:
    MASK = "***"

    # ---------------- 收件人 ---------------- #

    @staticmethod
    def parse_recipients(raw: Any, *, strict: bool = False) -> List[str]:
        """逗号/分号分隔或字符串数组 → 去空白 → 大小写不敏感去重（保持原顺序）。

        全角逗号/分号必须先归一化：中文输入法下 `a@x.com，b@y.com` 极其常见，
        不归一就会被当成**一个**收件人塞进 sendmail，导致整条通知发送失败。
        工具调用绕过 Pydantic 校验，模型常把 `to_email` / `cc` 写成字符串数组；
        必须递归展开，不能 `str(list)` 成 `"['a@x.com', ...]"` 再当作地址。

        ``strict=True`` 供模型传入参数使用：任何非空但非法的片段直接抛 ValueError，
        避免「部分地址静默丢掉」让用户误以为抄送成功。默认口径保持历史配置读取的
        容错行为（`not-an-email` 之类词条丢弃）。CR/LF/NUL 等控制字符在任何模式下
        都拒绝——它们是 MIME header injection 的入口。
        """

        if raw is None:
            return []

        def _flatten(value: Any):
            if value is None:
                return
            if isinstance(value, (bytes, bytearray)):
                value = value.decode("utf-8", errors="replace")
            if isinstance(value, str):
                for part in _RECIPIENT_SPLIT_RE.split(value):
                    yield part
                return
            if isinstance(value, (list, tuple, set, frozenset)):
                items = sorted(value, key=lambda item: str(item)) if isinstance(value, (set, frozenset)) else value
                for item in items:
                    yield from _flatten(item)
                return
            yield from _flatten(str(value))

        seen_keys: set[str] = set()
        seen: List[str] = []
        for part in _flatten(raw):
            if _RECIPIENT_CONTROL_RE.search(part):
                raise ValueError("收件人地址包含非法控制字符")
            addr = part.strip()
            if not addr:
                continue
            valid = bool(_EMAIL_ADDRESS_RE.fullmatch(addr))
            if not valid:
                if strict:
                    raise ValueError(f"无效的邮箱地址: {addr}")
                continue
            folded = addr.casefold()
            if folded in seen_keys:
                continue
            seen_keys.add(folded)
            seen.append(addr)
        return seen

    @classmethod
    def compose_recipients(
        cls, self_email: Optional[str], include_self: bool, extra: Any
    ) -> List[str]:
        """「默认抄送自己」的真正落地点。

        include_self 存的是布尔标志而不是邮箱快照：用户之后改了邮箱，
        收件人必须自动跟着变。写快照会导致通知一直发往已废弃的地址。
        去重是为了兼容存量用户——他们的 recipients 里可能已经写了自己。
        """
        result: List[str] = []
        seen: set[str] = set()
        if include_self and self_email:
            self_value = self_email.strip()
            result.append(self_value)
            seen.add(self_value.casefold())
        for addr in cls.parse_recipients(extra):
            folded = addr.casefold()
            if folded in seen:
                continue
            seen.add(folded)
            result.append(addr)
        return result

    @classmethod
    async def resolve_self_email(
        cls, user_id: Optional[int], db: Optional[AsyncSession]
    ) -> Optional[str]:
        """取用户本人邮箱——「抄送自己」的唯一取数入口。

        必须每次现查库，不能用 require_api_key 注入的 user dict：那份缓存在 Redis 里
        （TTL 1 小时），用户改完邮箱后通知会一直发往旧地址。
        收敛到一处也让调用方（尤其是连通性测试）能以替换该入口的方式测试，
        不必去改共享库里真实用户的邮箱。
        """
        if user_id is None or db is None:
            return None
        from app.models.user import User

        value = (await db.execute(select(User.email).where(User.id == user_id))).scalar()
        text = str(value).strip() if value is not None else ""
        return text or None

    # ---------------- 分层 ---------------- #

    @staticmethod
    def resolve_smtp_source(config: Dict[str, Any]) -> str:
        """返回 'global' 或 'custom'。

        存量兼容零迁移：老的 config_json 里没有 smtp_source，此时按 smtp_host
        是否已填自适应——填了就当自定义（行为与升级前完全一致），没填就用全局。
        自适应、可逆、不需要改历史数据。
        """
        source = str(config.get("smtp_source") or "").strip().lower()
        if source in ("global", "custom"):
            return source
        return "custom" if str(config.get("smtp_host") or "").strip() else "global"

    # ---------------- 加密方式 ---------------- #

    ALLOWED_SECURITY = ("ssl", "starttls", "none")

    @classmethod
    def infer_security(cls, config: Dict[str, Any], port: int) -> str:
        """加密方式：显式配置优先，缺失时按端口推断。

        这里必须按端口推断，不能硬兜底成 'ssl'。历史实现是按端口自适应的
        （465 → SMTP_SSL，其余 → SMTP + starttls），而**个人中心的自定义 SMTP
        表单没有加密方式字段**，配置里就不存在 security/smtp_security 键。
        硬兜底成 'ssl' 会让所有 587（STARTTLS，企业邮箱最常见）/ 25 端口的存量
        用户从「可用」变成「必然失败」——那是把原有功能改坏，不是新增功能没做好。
        显式值（全局配置的 email_smtp_security，可填 starttls/none）始终优先。
        """
        explicit = str(
            config.get("security") or config.get("smtp_security") or ""
        ).strip().lower()
        if explicit:
            return explicit
        return "ssl" if int(port) == 465 else "starttls"

    @classmethod
    def build_custom_settings(cls, config: Dict[str, Any]) -> SmtpSettings:
        """从用户表单/配置构造自定义 SMTP —— **唯一入口**。

        之前 `load_user_smtp_settings` 与 `_test_email` 各写一份同样的构造代码，
        正是本特性要消除的「实现漂移」形态；收敛到一处后，加密方式的推断规则
        不可能再出现两处不一致。

        非法值一律抛 ValueError，由调用方转成给用户看的错误。**绝不静默降级**：
        未知的 security 值若落到「明文发送」就是安全事故（决策 12）。
        """
        raw_port = config.get("smtp_port")
        try:
            port = int(raw_port or 465)
        except (TypeError, ValueError) as exc:
            raise ValueError("SMTP 端口格式错误") from exc
        if not (1 <= port <= 65535):
            raise ValueError("SMTP 端口必须在 1-65535 之间")

        security = cls.infer_security(config, port)
        if security not in cls.ALLOWED_SECURITY:
            raise ValueError(
                f"不支持的加密方式：{security}（仅允许 {'/'.join(cls.ALLOWED_SECURITY)}）"
            )

        return SmtpSettings(
            host=str(config.get("smtp_host") or "").strip(),
            port=port,
            user=str(config.get("smtp_user") or "").strip(),
            password=str(config.get("smtp_password") or ""),
            security=security,
            from_address=str(config.get("from_address") or "").strip(),
            sender_name=str(config.get("sender_name") or "AI Agent").strip(),
        )

    @staticmethod
    def _from_global_row(row: Dict[str, Any]) -> SmtpSettings:
        from app.services.branding_settings_service import BrandingSettingsService

        def _int(v, default):
            try:
                return int(str(v).strip())
            except (TypeError, ValueError):
                return default

        port = _int(row.get("email_smtp_port"), 465)

        return SmtpSettings(
            host=str(row.get("email_smtp_host") or "").strip(),
            port=port,
            user=str(row.get("email_smtp_user") or "").strip(),
            password=str(row.get("email_smtp_password") or ""),
            # 与自定义路径同一套推断：显式值优先，缺失时按端口判断
            security=EmailDeliveryService.infer_security(
                {"security": row.get("email_smtp_security")}, port
            ),
            from_address=str(row.get("email_from_address") or "").strip(),
            sender_name=str(row.get("email_sender_name") or "").strip()
            or BrandingSettingsService.get_prompt_brand_name(),
        )

    @classmethod
    async def load_global_smtp_settings(cls) -> Optional[SmtpSettings]:
        """全局 SMTP；开关关闭或配置不完整返回 None。"""
        from app.services.config_service import ConfigService

        try:
            configs = await ConfigService.get_all_from_db()
        except Exception as exc:
            logger.warning("读取邮件服务配置失败: %s", exc)
            return None

        if str(configs.get("email_service_enabled", {}).get("value", "false")).strip().lower() not in (
            "true", "1", "yes", "on"
        ):
            return None

        row = {k: v.get("value") for k, v in configs.items() if k.startswith("email_")}
        settings = cls._from_global_row(row)
        if not settings.is_complete():
            return None
        return settings

    @classmethod
    async def load_user_smtp_settings(
        cls, user_id: int, db: Optional[AsyncSession] = None
    ) -> Tuple[Optional[SmtpSettings], str]:
        """返回 (设置, 实际来源)。设置可能为 None（配置不完整或未启用）。"""
        from app.services.notification_service import NotificationService

        own_session = db is None
        session = db
        if own_session:
            from app.core.orm import AsyncSessionLocal
            session = AsyncSessionLocal()
        try:
            record = await NotificationService.get_config_by_type_raw(session, user_id, "email")
            config: Dict[str, Any] = {}
            if record and record.config_json:
                try:
                    config = json.loads(record.config_json)
                except Exception:
                    config = {}

            source = cls.resolve_smtp_source(config)
            if source == "global":
                return await cls.load_global_smtp_settings(), "global"

            try:
                settings = cls.build_custom_settings(config)
            except ValueError as exc:
                logger.warning(
                    "用户自定义 SMTP 配置非法，已按不可用处理: user_id=%s err=%s",
                    user_id, exc,
                )
                return None, "custom"
            return (settings if settings.is_complete() else None), "custom"
        finally:
            if own_session and session is not None:
                await session.close()

    @classmethod
    async def resolve_admin_recipients(cls, db: AsyncSession) -> List[str]:
        """取全部可收信的管理员邮箱（已去重）。

        为什么必须同时判 NULL 与 TRIM<>''：邮箱列可空、且可能残留历史空串。只判
        IS NOT NULL 会让空串混进收件人列表；SMTP 只要拒绝其中**一个**地址，整封邮件
        都发不出去 —— 等于把「一个管理员没填好」升级成「所有人都收不到」。
        """
        from app.models.user import User

        rows = (
            await db.execute(
                select(User.email).where(
                    User.role == "admin",
                    User.email.isnot(None),
                    func.trim(User.email) != "",
                )
            )
        ).scalars().all()
        return dedupe_recipient_emails(rows)

    @classmethod
    async def notify_admins_of_pending_registration(
        cls, user_id: int, db: Optional[AsyncSession] = None
    ) -> Tuple[bool, Optional[str]]:
        """向所有填了邮箱的管理员发一封「有待审核的账号申请」。返回 (sent, error)。

        **尽力而为**：任何异常都只记日志。调用方是注册接口的后台任务 —— 它既不该、
        也无法把失败回传给注册者，因为「是否发出通知」属于平台内部信息。

        session 生命周期：**绝不能**把请求作用域的 session 传进后台任务。响应返回后
        它已关闭，会抛「session 已关闭」；若恰好落在另一个事件循环上还会报
        `attached to a different loop`（本仓库已踩过一次同类问题）。因此沿用本模块
        既有范式（见 load_user_smtp_settings）：没给 session 就自建一个并自行关闭。

        端点传 None → 自建 session → 能读到刚提交的注册记录，因此待审核计数天然包含
        这条新申请。按 user_id 重查而不是传 ORM 对象，避免 detached instance。
        """
        from starlette.concurrency import run_in_threadpool

        from app.models.user import User
        from app.services.auth_service import AuthService

        own_session = db is None
        session = db
        if own_session:
            from app.core.orm import AsyncSessionLocal

            session = AsyncSessionLocal()
        try:
            settings = await cls.load_global_smtp_settings()
            if settings is None:
                logger.info("待审核通知未发送：全局邮件服务未启用 user_id=%s", user_id)
                return False, "平台邮件服务未启用或配置不完整"

            recipients = await cls.resolve_admin_recipients(session)
            if not recipients:
                # 邮箱是选填字段，存量管理员很可能都没填 —— 必须留下明确线索，
                # 否则本功能会静默失效而无人察觉
                logger.warning(
                    "待审核通知未发送：没有任何填了邮箱的管理员账号 user_id=%s", user_id
                )
                return False, "没有填了邮箱的管理员账号"

            row = (
                await session.execute(
                    select(
                        User.user_name,
                        User.real_name,
                        User.email,
                        User.remark,
                        User.created_at,
                    ).where(User.id == user_id)
                )
            ).first()
            if row is None:
                logger.warning("待审核通知未发送：用户不存在 user_id=%s", user_id)
                return False, "用户不存在"

            # 与 /users/pending-count 共用同一口径，避免邮件里的数和页面角标各算各的
            pending_count = await AuthService.count_pending_registrations(db=session)
            subject, body = build_admin_review_notice(
                user_name=row.user_name,
                real_name=row.real_name or "",
                email=row.email or "",
                remark=row.remark,
                registered_at=row.created_at,
                pending_count=pending_count,
                sender_name=settings.sender_name,
            )
            # send_mail 是同步阻塞的（smtplib），丢线程池，避免卡住事件循环
            ok, message = await run_in_threadpool(
                cls.send_mail, settings, recipients, subject, body
            )
            if not ok:
                logger.warning(
                    "待审核通知发送失败 user_id=%s 收件人数=%s reason=%s",
                    user_id, len(recipients), message,
                )
            return ok, (None if ok else message)
        except Exception as exc:  # noqa: BLE001
            # 后台任务的异常不会被响应吃掉，但也无人接收，冒泡只会污染日志
            logger.warning("待审核通知发送异常 user_id=%s err=%s", user_id, exc)
            return False, str(exc)
        finally:
            if own_session and session is not None:
                await session.close()

    @classmethod
    async def resolve_smtp_settings(
        cls, user_id: Optional[int], scope: SmtpScope = "user", db: Optional[AsyncSession] = None
    ) -> Optional[SmtpSettings]:
        """scope='global' 时**强制**用全局配置，忽略用户个人设置。

        审核结果通知走 global：那是系统发给用户的，不能因为用户把个人 SMTP
        关掉或填错就发不出去。
        """
        if scope == "global" or user_id is None:
            return await cls.load_global_smtp_settings()
        settings, _ = await cls.load_user_smtp_settings(user_id, db=db)
        return settings

    # ---------------- 发送 ---------------- #

    @staticmethod
    def sanitize_error_text(text: str, password: str) -> str:
        """错误文本要回传给管理员，因此必须先抹掉密码。

        SMTP 的认证失败信息里可能带上尝试使用的口令，直接透传等于在界面上泄露凭据。
        """
        cleaned = str(text or "")
        if password:
            cleaned = cleaned.replace(password, EmailDeliveryService.MASK)
        return cleaned

    @classmethod
    def build_message(
        cls,
        *,
        settings: SmtpSettings,
        to: List[str],
        subject: str,
        body: str,
        render_markdown: bool = False,
        attachments: Sequence[Path] = (),
        cc: Sequence[str] = (),
    ) -> Any:
        """构造邮件报文（不含发送），便于单测直接检查 MIME 结构。

        render_markdown=True 时用 multipart/alternative 同时挂两个版本：纯文本版
        **保留 Markdown 原文**（纯文本客户端、以及 HTML 被过滤时仍可读），HTML 版是
        渲染结果。两部分的顺序绝不能反——RFC 2046 规定客户端取「最后一个能显示的
        版本」，HTML 放前面会让纯文本客户端什么都看不到。

        渲染异常时降级为纯文本单部分：邮件承载的是通知本身，不能因为排版渲染出问题
        就把这条通知丢掉（发信失败与字体难看之间，后者可以忍）。

        附件只影响**最外层容器**：有附件时根节点是 multipart/mixed，正文部分原样
        （单部分 plain 或 alternative）挂在第一位。这样已有的「纯文本在前」约束不会
        因为附件而改变，也不必为附件另写一套正文构造逻辑。

        cc 非空时追加 Cc 报文头；投递时还要把抄送地址并入 SMTP 信封收件人。
        """
        # 地址最终会进 MIME 头；在序列化之前拒绝控制字符/畸形片段。若等到
        # sendmail() 内 message.as_string() 才报错，会被误归为传输层故障而重试。
        normalized_to: List[str] = []
        normalized_cc: List[str] = []
        for address in to:
            raw_address = str(address or "")
            if _RECIPIENT_CONTROL_RE.search(raw_address):
                raise ValueError("收件人地址包含非法控制字符")
            text = raw_address.strip()
            if not text or not _EMAIL_ADDRESS_RE.fullmatch(text):
                raise ValueError(f"无效的邮箱地址: {text or '（空）'}")
            normalized_to.append(text)
        for address in cc:
            raw_address = str(address or "")
            if _RECIPIENT_CONTROL_RE.search(raw_address):
                raise ValueError("收件人地址包含非法控制字符")
            text = raw_address.strip()
            if not text or not _EMAIL_ADDRESS_RE.fullmatch(text):
                raise ValueError(f"无效的邮箱地址: {text or '（空）'}")
            normalized_cc.append(text)

        normalized_to = _dedupe_recipients(normalized_to)
        seen = {address.casefold() for address in normalized_to}
        normalized_cc = _dedupe_recipients(
            [address for address in normalized_cc if address.casefold() not in seen]
        )
        if len(normalized_to) + len(normalized_cc) > MAX_EMAIL_RECIPIENTS:
            raise ValueError(f"收件人总数超过上限（{MAX_EMAIL_RECIPIENTS}）")

        html: Optional[str] = None
        if render_markdown:
            try:
                html = render_markdown_to_html(body)
            except Exception as exc:  # noqa: BLE001
                logger.warning("邮件 Markdown 渲染失败，降级为纯文本发送: %s", exc)

        if not html:
            body_part: Any = MIMEText(body, "plain", "utf-8")
        else:
            body_part = MIMEMultipart("alternative")
            body_part.attach(MIMEText(body, "plain", "utf-8"))
            body_part.attach(MIMEText(html, "html", "utf-8"))

        if attachments:
            message: Any = MIMEMultipart("mixed")
            message.attach(body_part)
            total_bytes = 0
            for path in attachments:
                part, size = cls._build_attachment_part(path)
                total_bytes += size
                if total_bytes > MAX_ATTACHMENT_TOTAL_BYTES:
                    raise AttachmentPreparationError(
                        f"附件合计大小超限：最多 "
                        f"{MAX_ATTACHMENT_TOTAL_BYTES // (1024 * 1024)}MB，"
                        f"当前 {total_bytes / (1024 * 1024):.1f}MB"
                    )
                message.attach(part)
        else:
            message = body_part

        message["Subject"] = Header(subject, "utf-8")
        sender = settings.effective_from()
        if _RECIPIENT_CONTROL_RE.search(str(settings.sender_name or "")):
            raise ValueError("发件人显示名称包含非法控制字符")
        if _RECIPIENT_CONTROL_RE.search(sender) or not _EMAIL_ADDRESS_RE.fullmatch(sender):
            raise ValueError("发件人地址无效或包含非法控制字符")
        message["From"] = formataddr(
            (str(Header(settings.sender_name, "utf-8")), sender)
        )
        message["To"] = ", ".join(normalized_to)
        if normalized_cc:
            message["Cc"] = ", ".join(normalized_cc)
        # 带附件的邮件更容易被判定为垃圾邮件：补 Date / Message-ID 是成本最低的改善。
        message["Date"] = formatdate(localtime=True)
        message["Message-ID"] = make_msgid()
        return message

    @classmethod
    def _build_attachment_part(cls, path: Path) -> Tuple[MIMEBase, int]:
        """把一个文件变成 base64 附件部分，同时返回原始字节数（供合计复核）。

        先读盘、再按**实际读到的字节**复核大小：工具层的校验与这里之间隔着数据库查询
        和线程池调度，文件可能已被替换或截断。宁可发信失败，也不要把超出服务商上限的
        报文推过去（那会得到一句语焉不详的 552，用户根本不知道是哪个附件惹的祸）。
        """
        path = Path(path)
        try:
            data = path.read_bytes()
        except OSError as exc:
            # 不把绝对路径写进错误文案：它会原样返回给终端用户。
            raise AttachmentPreparationError(
                f"附件 {path.name} 不可用：读取失败（{type(exc).__name__}）"
            ) from None

        size = len(data)
        if size > MAX_ATTACHMENT_BYTES:
            raise AttachmentPreparationError(
                f"附件 {path.name} 大小 {size / (1024 * 1024):.1f}MB，"
                f"超过 {MAX_ATTACHMENT_BYTES // (1024 * 1024)}MB 上限"
            )

        # 文件名是用户上传时定的，可能带换行/控制字符。标准库会做编码、不会因此多造
        # 一个头，但客户端拿到的文件名带 \r\n 会显示错乱；这里先清洗。
        filename = re.sub(r"[\x00-\x1f\x7f]+", "_", path.name)

        suffix = Path(filename).suffix.lower()
        content_type = _MIMETYPE_OVERRIDES.get(suffix)
        if not content_type:
            guessed, encoding = mimetypes.guess_type(filename)
            # 未知类型或带内容编码（.gz 等）：按二进制流发，避免声明成可解析类型。
            content_type = guessed if guessed and not encoding else "application/octet-stream"
        maintype, _, subtype = content_type.partition("/")

        part = MIMEBase(maintype, subtype or "octet-stream")
        part.set_payload(data)
        encoders.encode_base64(part)
        # ASCII 名用普通参数（老 Outlook/企业网关只认 filename="x.pdf"）；
        # 非 ASCII 才用 (charset, language, value) 交给标准库做 RFC 2231 编码。
        if filename.isascii():
            part.add_header("Content-Disposition", "attachment", filename=filename)
        else:
            part.add_header(
                "Content-Disposition", "attachment", filename=("utf-8", "", filename)
            )
        return part, size

    @classmethod
    def send_mail(
        cls,
        settings: SmtpSettings,
        to: List[str],
        subject: str,
        body: str,
        *,
        raise_on_transport_error: bool = False,
        render_markdown: bool = False,
        attachments: Sequence[Path] = (),
        cc: Sequence[str] = (),
    ) -> Tuple[bool, str]:
        """同步发送。返回 (ok, message)。

        默认**不抛异常**：配置不完整、连不上、认证失败都通过返回值表达。调用方主要
        是「一次性把结果告知用户/管理员」的场景（测试发送按钮、审核结果通知），它们
        要把失败原因展示出来，而不是让请求变成 500。

        raise_on_transport_error=True 时，**传输层**异常原样抛出，只有业务性失败
        （配置不完整 / 无收件人 / 无发件人）仍走返回值。这是给需要重试的调用方用的：
        `notification_service._send_with_retries` 的契约是「抛异常 = 瞬时故障，退避重试；
        返回 (False, err) = 业务失败，立即返回」。若把连接超时也吞成 (False, err)，
        邮件渠道的重试就静默失效了（钉钉/企微路径仍抛异常，所以只有邮件会退化）。

        render_markdown=True 时正文以 multipart/alternative 发出：纯文本原文 + 渲染后的
        HTML。**默认关闭**，且刻意只给「模型产出正文」的两条路径开——工具 send_email 与
        定时通知邮件。审核、密码重置、测试邮件这些人工编写的文案里成对的标记符号
        （`*重要*`、`__init__`）会被 Markdown 误解析成斜体/粗体，那些路径继续走纯文本。

        attachments 为已通过授权校验的绝对路径列表，默认空（现有调用方行为不变）。
        附件构造失败（文件被删、超限、读盘失败）属于业务性失败，走返回值；
        **报文构造阶段的任何异常都不冒泡**（含编程错误）——发信失败只该让调用方拿到
        一句可展示的原因，而不是把请求变成 500。真正需要重试的传输层异常仍是
        raise_on_transport_error 控制的抛异常路径。

        cc 为可选抄送地址：既写入 Cc 报文头，也要并入 SMTP 信封收件人——只加报文头
        服务器不会投递给只出现在 Cc 的地址。与 to 重复的地址不重复投递。
        """
        if not settings.is_complete():
            return False, "邮件服务配置不完整（至少需要填写 SMTP 服务器地址）"
        try:
            if isinstance(to, str):
                to_list = cls.parse_recipients(to, strict=True)
            else:
                to_list = [str(addr).strip() for addr in (to or ()) if str(addr).strip()]
            to_list = _dedupe_recipients(to_list)
        except ValueError as exc:
            return False, str(exc)
        if not to_list:
            return False, "未配置收件人"

        try:
            if isinstance(cc, str):
                cc_values = cls.parse_recipients(cc, strict=True)
            else:
                cc_values = [str(addr).strip() for addr in (cc or ()) if str(addr).strip()]
        except ValueError as exc:
            return False, str(exc)
        seen_recipients = {addr.casefold() for addr in to_list}
        cc_list: List[str] = []
        for addr in cc_values:
            folded = addr.casefold()
            if folded in seen_recipients:
                continue
            seen_recipients.add(folded)
            cc_list.append(addr)

        sender = settings.effective_from()
        if not sender:
            return False, "未配置发件人地址（发件人地址与 SMTP 登录账号都为空）"

        # 未知的加密方式必须在这里拦住。下面的分支是「非 ssl 即明文连接」，
        # 若放过去，手改数据库或经 API 直传的脏值（如 'tls'）会**加密被静默跳过、
        # 口令以明文发出**——违反决策 12「绝不静默降级」。属配置错误而非瞬时故障，
        # 因此走返回值而不是抛异常。
        if settings.security not in cls.ALLOWED_SECURITY:
            return False, (
                f"不支持的加密方式：{settings.security}"
                f"（仅允许 {'/'.join(cls.ALLOWED_SECURITY)}）"
            )

        try:
            message = cls.build_message(
                settings=settings,
                to=to_list,
                subject=subject,
                body=body,
                render_markdown=render_markdown,
                attachments=attachments,
                cc=cc_list,
            )
            # 报文序列化也是「报文构造」的一部分：放在 SMTP 连接 try 之前，
            # 否则坏 Header 会被当成传输异常（可能触发整封邮件重试）。
            serialized_message = message.as_string()
        except AttachmentPreparationError as exc:
            # 预期内的业务失败（文件没了 / 太大）：warning，不打全栈污染日志。
            logger.warning("邮件附件不可用: %s", exc)
            return False, str(exc)
        except Exception as exc:  # noqa: BLE001
            logger.error("构造邮件报文失败: %s", exc, exc_info=True)
            return False, cls.sanitize_error_text(
                f"{type(exc).__name__}: {exc}", settings.password
            )

        # 有附件时放大 socket 超时：26.7MB 的 base64 在慢上行下 10 秒发不完，
        # 否则用户看到的是一句 timeout，容易误判成 SMTP 配置错误。
        timeout = max(settings.timeout, ATTACHMENT_TIMEOUT) if attachments else settings.timeout

        try:
            if settings.security == "ssl":
                server = smtplib.SMTP_SSL(settings.host, settings.port, timeout=timeout)
            else:
                server = smtplib.SMTP(settings.host, settings.port, timeout=timeout)

            with server:
                server.ehlo()
                if settings.security == "starttls":
                    # 绝不静默降级：既有实现把 starttls 失败吞掉，导致 587 端口可能
                    # 明文发送凭据。这里失败就报错，让管理员看到真实原因。
                    server.starttls()
                    server.ehlo()
                if settings.user:
                    server.login(settings.user, settings.password)
                # 没传 cc 时原样沿用调用方的 to，不改动既有发信路径。
                envelope_to = (
                    list(dict.fromkeys([*to_list, *cc_list])) if cc_list else to_list
                )
                server.sendmail(sender, envelope_to, serialized_message)
            return True, "发送成功"
        except Exception as exc:
            sanitized = cls.sanitize_error_text(f"{type(exc).__name__}: {exc}", settings.password)
            if raise_on_transport_error:
                # 抛出自定义类型而不是裸抛原异常：异常文本会一路冒到日志与
                # _send_with_retries 的 last_err 里，必须先抹掉口令。
                raise SmtpDeliveryError(sanitized) from None
            return False, sanitized


# ---------------- 审核结果文案 ---------------- #

def build_review_mail(user_name: str, approved: bool, sender_name: str) -> Tuple[str, str]:
    """审核结果邮件文案。

    刻意的取舍：
    - 不写登录地址：平台没有「站点基础地址」配置项，硬编码会写死部署形态。
    - **入参不含任何凭据**。注册密码是用户自己设的，平台无法也不该声称能告知；
      把签名限制成「账号名 + 审核结果 + 发件人名称」，就从来源上保证了这封邮件
      不可能泄露口令——比在正文里回避某个词可靠得多（后者会连
      「如忘记密码请联系管理员」这种正当提示一起禁掉）。
    """
    if approved:
        subject = f"【{sender_name}】您的账号已启用"
        body = (
            f"您好，{user_name}：\n\n"
            f"您的账号申请已通过审核，现在可以登录平台了。\n\n"
            f"请使用注册时设置的账号名与密码登录。如忘记密码，请联系管理员重置。\n\n"
            f"（本邮件由系统自动发送，请勿直接回复）\n"
        )
    else:
        subject = f"【{sender_name}】您的账号申请未通过"
        body = (
            f"您好，{user_name}：\n\n"
            f"很抱歉，您的账号申请未通过审核，当前无法登录平台。\n\n"
            f"如有疑问，请联系平台管理员了解具体原因。\n\n"
            f"（本邮件由系统自动发送，请勿直接回复）\n"
        )
    return subject, body


def build_account_created_mail(
    user_name: str,
    password: str,
    sender_name: str,
    platform_url: str = "",
) -> Tuple[str, str]:
    """批量导入开户的「平台地址 + 账号 + 初始密码」通知。返回 (主题, 正文)。

    与 `build_review_mail` 刻意相反：这封邮件的**目的**就是把管理员指定或系统
    生成的初始密码送达用户邮箱，所以函数入参必须包含密码。约束放在调用侧：
    只有管理员在导入确认页显式打开「发送密码到用户邮箱」时才会调用；明文密码
    只出现在邮件正文与一次性响应里，不写日志、不落库。

    ``platform_url`` 由调用方传入统一解析出来的对外地址（系统配置 app_public_url
    → 环境变量 APP_PUBLIC_URL）。这里刻意不自己读配置：纯函数更好测，也避免一封
    邮件一个来源。未配置时不渲染「平台地址」行 —— 相对地址在邮件里点不开，写出来
    只会让收件人以为链接坏了。
    """
    subject = f"【{sender_name}】您的平台账号已创建"

    cleaned_url = normalize_public_url(platform_url)
    lines = [
        f"您好，{user_name}：",
        "",
        "平台已为您创建账号，登录信息如下：",
        "",
    ]
    if cleaned_url:
        lines.append(f"平台地址：{cleaned_url}")
    lines += [
        f"账号：{user_name}",
        f"初始密码：{password}",
        "",
        "为了账号安全，请在首次登录后立即修改密码。",
        "如果这不是您预期的操作，请联系平台管理员核实。",
        "",
        "（本邮件包含初始密码，请勿转发；本邮件由系统自动发送，请勿直接回复）",
    ]
    return subject, "\n".join(lines) + "\n"


def build_password_reset_mail(
    user_name: str,
    password: str,
    sender_name: str,
    platform_url: str = "",
) -> Tuple[str, str]:
    """管理员批量重置密码后，把系统生成的临时密码送达用户邮箱。

    与 `build_review_mail` 刻意相反（那封从入参上就杜绝了凭据），与
    `build_account_created_mail` 同侧：这封信的目的就是把密码交到用户手里，
    所以入参必须含明文密码。约束在调用侧——明文只出现在邮件正文里，不写日志、
    不落库、也不回给管理员（管理员界面只看得到「已发送」）。

    "如非本人预期操作请立即联系管理员"不是客套：随机密码重置会把用户踢下线，
    收件人需要知道这是管理员操作、不是自己被入侵。
    """
    subject = f"【{sender_name}】您的登录密码已重置"

    cleaned_url = normalize_public_url(platform_url)
    lines = [
        f"您好，{user_name}：",
        "",
        "管理员已为您重置登录密码，临时密码如下：",
        "",
    ]
    if cleaned_url:
        lines.append(f"平台地址：{cleaned_url}")
    lines += [
        f"账号：{user_name}",
        f"临时密码：{password}",
        "",
        "为了账号安全，请在首次登录后立即修改密码。",
        "如果这不是您预期的操作，请立即联系平台管理员核实。",
        "",
        "（本邮件包含临时密码，请勿转发；本邮件由系统自动发送，请勿直接回复）",
    ]
    return subject, "\n".join(lines) + "\n"


def build_admin_review_notice(
    *,
    user_name: str,
    real_name: str,
    email: str,
    remark: Optional[str],
    registered_at: Optional[datetime],
    pending_count: int,
    sender_name: str,
) -> Tuple[str, str]:
    """待审核通知邮件文案（发给管理员）。返回 (主题, 正文)。

    刻意的取舍（与 build_review_mail 同口径）：

    - **不放链接**：待审核页无法用 URL 直达 —— 前端 Users.vue 的 activeView 是纯本地
      ref、不接受 URL 参数，/users?view=review 会落在默认列表页；放个落到列表页的
      链接反而误导。用户已明确否决「改前端加 query 支持」，故只给文字指引。
      附带好处：本函数不依赖 app_public_url，也就不存在「前缀没配就发不出去」。
    - **入参不含任何凭据**：签名只接受展示用字段，从来源上保证这封邮件不可能泄露
      口令或 API Key —— 比在正文里逐个回避敏感词可靠（后者会连正当提示一起禁掉）。
    """
    subject = f"【{sender_name}】有待审核的账号申请"

    lines = [
        "您好，管理员：",
        "",
        "平台有一条新的账号注册申请，需要审核：",
        "",
        f"账号名：{user_name}",
        f"用户姓名：{real_name}",
        # 邮箱是选填字段：留空行会让管理员分不清「注册者没填」和「系统取值失败」
        f"邮箱：{email.strip() or '未填写'}",
    ]

    cleaned_remark = (remark or "").strip()
    if cleaned_remark:
        # 备注同为选填：为空时整行不渲染，避免出现空的「备注：」。
        # 上限 255 与 User.remark 列宽、RegisterRequest 的约定一致。
        lines.append(f"备注：{cleaned_remark[:255]}")

    lines += [
        f"申请时间：{format_platform_datetime(registered_at)}",
        f"当前待审核：{pending_count} 条",
        "",
        "请到「用户管理 → 待审核」处理。",
        "",
        "（本邮件由系统自动发送，请勿直接回复）",
    ]
    return subject, "\n".join(lines) + "\n"


def dedupe_recipient_emails(rows: Any) -> List[str]:
    """邮箱收件人去重：大小写不敏感，丢弃 None/空串/纯空白。

    为什么不交给数据库唯一索引（实测结论，见规范 §5）：MySQL 的唯一索引落在 _ci
    collation 上确实大小写不敏感，但 **PostgreSQL 的唯一索引是大小写敏感的**，且手工
    SQL 或第三方同步可以绕过应用层的 normalize_email 归一化 —— 那种数据在 PG 上可以
    并存。这与 AuthService.is_user_email_taken 坚持显式 lower() 比对完全同构
    （auth_service.py:631：「写入时已归一化，但手工 SQL 或第三方同步可能绕过应用层，
    且两个库的 collation 行为不同」）。

    保留首次出现的原始写法：大小写不影响投递，但保留原样便于与库中数据对账。
    """
    seen = set()
    recipients: List[str] = []
    for raw in rows or ():
        addr = (raw or "").strip()
        if not addr:
            continue
        key = addr.lower()
        if key in seen:
            continue
        seen.add(key)
        recipients.append(addr)
    return recipients


def build_self_test_mail(user_name: str, sender_name: str) -> Tuple[str, str]:
    """个人中心「测试发信」的邮件文案。返回 (主题, 正文)。

    不写死站点地址（与 build_review_mail 同口径：平台没有「站点基础地址」配置项，
    硬编码会写死部署形态）。入参不含任何凭据，从来源上保证这封邮件不可能泄露口令。
    """
    subject = f"【{sender_name}】邮箱可用性测试"
    body = (
        f"您好，{user_name}：\n\n"
        "这封测试邮件发送到了您在个人中心设置的邮箱。\n"
        "收到它说明平台邮件服务与您的邮箱均可正常收信。\n\n"
        "（本邮件由系统自动发送，请勿直接回复）\n"
    )
    return subject, body
