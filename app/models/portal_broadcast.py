"""管理员群发的发送记录（站内信 + 邮件共用）。

为什么需要这张表（而不是只靠请求日志）：群发是「一次写入成百上千条、发出去收不回」
的广播动作，请求日志（``ai_agent_access_logs``）的 ``request_params`` 会被截断到 10KB，
也无法按「哪一次群发」聚合。本表只记输入与结果，用于管理页的历史列表与回填重发。

**只存范围，不存最终收件人名单**：名单可由范围重新解析；存快照会在人员变动后与事实
不符，重发时重新预览并把人数差异摆出来比"照旧名单再发一次"安全。

两种通道共用一张表（V230 起）：输入完全同构（范围 + 标题 + 正文快照 + 发送者），
差异只在结果侧，用 ``channel`` 区分。站内信是请求内完成的批量落库，进度列恒为默认值；
邮件是后台逐人 SMTP，需要 ``status`` / ``sent_count`` / ``failed_count`` 等进度列。
"""

from datetime import datetime

from sqlalchemy import BigInteger, Column, DateTime, Integer, JSON, String, Text

from app.core.orm import Base

#: 投递通道。前端按此渲染历史列表，改动需同步 EmailBroadcastPanel.vue
CHANNEL_PORTAL = "portal"
CHANNEL_EMAIL = "email"

#: 邮件群发状态机：queued -> running -> done / aborted / failed
#: 站内信记录恒为 ``sent``（同步完成，没有中间态）。
STATUS_SENT = "sent"
STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_ABORTED = "aborted"
STATUS_FAILED = "failed"

#: 未结束的邮件任务：同一时刻只允许一个，也用于启动时清理「进程被杀后卡住」的记录
ACTIVE_EMAIL_STATUSES = (STATUS_QUEUED, STATUS_RUNNING)

#: 心跳超过这个时长就认为任务已死（护栏不再挡新群发）。
#: 取 15 分钟：正常一群几百封按 300ms 间隔 + 握手也就十几分钟，但每批都会心跳，
#: 所以真正「活着」的任务不会 15 分钟一次心跳都没有。
STALE_ACTIVE_SECONDS = 15 * 60

#: 失败明细只留样本：一次群发可能几百封失败，全量落盘会把一行 JSON 撑到几 MB，
#: 而管理页真正需要的是「大概什么原因、前几条是谁」。
FAILED_SAMPLE_LIMIT = 50


class PortalBroadcastRecord(Base):
    __tablename__ = "portal_broadcast_records"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    # 发送者快照：不建外键 —— 账号可能被停用或删除，历史记录仍需可读可查
    sender_user_id = Column(BigInteger, nullable=False)
    sender_user_name = Column(String(64), nullable=False, default="")
    sender_real_name = Column(String(64), nullable=True)
    # 与 portal_notifications.title VARCHAR(200) 同上限
    title = Column(String(200), nullable=False)
    # 正文原文快照（Markdown），重发时原样回填到表单
    content = Column(Text, nullable=False)
    level = Column(String(16), nullable=False, default="info")
    # 三个范围维度：与群发请求体同构，重发时可直接回填
    audience_user_ids = Column(JSON, nullable=True)
    audience_dept_ids = Column(JSON, nullable=True)
    audience_role_ids = Column(JSON, nullable=True)
    recipient_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    # ---- 以下列自 V230 起引入，服务「邮件群发」；站内信记录保持默认值 ----

    #: portal = 站内信（同步批量落库）/ email = 邮件（后台逐人 SMTP）
    channel = Column(
        String(16), nullable=False, default=CHANNEL_PORTAL, server_default=CHANNEL_PORTAL
    )
    #: 站内信恒为 sent；邮件走 queued -> running -> done / aborted / failed
    status = Column(
        String(16), nullable=False, default=STATUS_SENT, server_default=STATUS_SENT
    )
    #: 邮件：命中账号里填写了邮箱的部分，也就是实际要发的封数。
    #: 恒满足 recipient_count == mailable_count + skipped_count。
    mailable_count = Column(Integer, nullable=False, default=0, server_default="0")
    #: 邮件：因未填写邮箱被跳过的人数。**不计为失败**，也不进 failed_count。
    skipped_count = Column(Integer, nullable=False, default=0, server_default="0")
    #: 邮件：已成功投递封数（进度轮询读它）
    sent_count = Column(Integer, nullable=False, default=0, server_default="0")
    #: 邮件：投递失败封数
    failed_count = Column(Integer, nullable=False, default=0, server_default="0")
    #: 邮件：失败明细样本，最多 FAILED_SAMPLE_LIMIT 条 {user_id, email, reason}
    failed_samples = Column(JSON, nullable=True)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    #: 邮件：最近一次进度心跳。后台任务每批进度都会刷新它；并发护栏用「心跳是否
    #: 过期」判断任务是否还活着 —— 只看 status 会让一条僵尸 queued/running 记录
    #: 永久锁死群发（响应丢失、线程池卡死都不会有人把状态写回终态）。
    progress_at = Column(DateTime, nullable=True)
