"""企业事件入站：来源 / 标准事件 / 路由三张表。

对应迁移 ``db-prod/V221-create-event-ingress.sql`` 与
``db-prod-pg/V121-create-event-ingress.sql``。

刻意不建外键：来源停用或删除后，历史事件与路由记录仍须可读；跨环境导出导入
也不被父表存在顺序绑死（与凭据中心等业务表一致）。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)

from app.core.orm import Base


class EventSource(Base):
    """外部系统事件来源登记。"""

    __tablename__ = "ai_event_sources"

    id = Column(String(36), primary_key=True)
    source_key = Column(String(64), nullable=False, unique=True)
    name = Column(String(128), nullable=False)
    description = Column(Text, nullable=True)
    enabled = Column(Boolean, nullable=False, default=True, server_default="1")
    #: 验签请求头名，如 ``x-signature`` / ``x-hub-signature-256``
    verify_header = Column(String(64), nullable=False, default="x-signature")
    #: HMAC 头值前缀，如 ``sha256=``；空/NULL 表示无前缀（裸 hex）
    verify_prefix = Column(String(32), nullable=True)
    #: 指向 enc:v1: / 凭据中心或其它密钥引用；明文不进本表（V230 加宽至 512）
    secret_ref = Column(String(512), nullable=True)
    #: 已发布的确定性映射（运行时唯一真相）
    mapping_spec = Column(JSON, nullable=True)
    #: 编辑中草稿（含 AI 助手未发布稿）
    mapping_draft = Column(JSON, nullable=True)
    #: 来源所有者；异步派发 Agent 时作为会话用户身份（对齐定时任务 owner）
    owner_user_id = Column(Integer, nullable=True)
    #: 有序 IP 策略 [{pattern,action}]；空/NULL=未配置拒绝
    ip_policy_json = Column(JSON, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(
        DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    __table_args__ = (
        Index("idx_event_sources_enabled", "enabled"),
    )


class InboundEvent(Base):
    """入站标准事件信封（幂等键 = source_key + external_id）。"""

    __tablename__ = "ai_inbound_events"

    id = Column(String(36), primary_key=True)
    source_key = Column(String(64), nullable=False)
    external_id = Column(String(255), nullable=False)
    type = Column(String(128), nullable=False)
    subject = Column(String(512), nullable=True)
    summary = Column(String(512), nullable=True)
    detail = Column(Text, nullable=True)
    link = Column(String(1024), nullable=True)
    #: received / duplicate / routed / queued / dispatched / failed / unmatched
    status = Column(String(32), nullable=False, default="received")
    route_hits = Column(JSON, nullable=True)
    dispatch = Column(JSON, nullable=True)
    raw_hash = Column(String(64), nullable=True)
    #: 脱敏摘要；不全文永久明文堆日志
    raw_preview = Column(Text, nullable=True)
    #: 集成 Key 解析出的用户
    producer_user_id = Column(BigInteger, nullable=True)
    #: 校验后的任务主体
    executor_user_id = Column(BigInteger, nullable=True)
    #: picc 任务 UUID
    task_uuid = Column(String(36), nullable=True)
    #: 派发幂等键，64 位小写 hex
    request_key = Column(String(64), nullable=True)
    #: 源关系键
    source_task_key = Column(String(64), nullable=True)
    #: 规范业务参数 SHA-256
    request_payload_hash = Column(String(64), nullable=True)
    #: 预审轮次
    review_generation = Column(Integer, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(
        DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    __table_args__ = (
        UniqueConstraint(
            "source_key",
            "external_id",
            name="uk_inbound_event_source_external",
        ),
        UniqueConstraint(
            "producer_user_id",
            "request_key",
            name="uk_inbound_event_producer_request",
        ),
        Index("idx_inbound_events_source_created", "source_key", "created_at"),
        Index("idx_inbound_events_status_created", "status", "created_at"),
        Index("idx_inbound_events_type", "type"),
    )


class EventRoute(Base):
    """事件 → Agent 路由规则。"""

    __tablename__ = "ai_event_routes"

    id = Column(String(36), primary_key=True)
    #: NULL = 通配任意来源
    source_key = Column(String(64), nullable=True)
    #: 精确 type 或尾缀通配，如 ``order.*``
    type_pattern = Column(String(128), nullable=False)
    #: ``direct``（指定智能体执行）| ``orchestrated``（编排协作）
    dispatch_mode = Column(
        String(16),
        nullable=False,
        default="direct",
        server_default="direct",
    )
    target_agent_id = Column(String(64), nullable=False)
    #: 数值越小越优先
    priority = Column(Integer, nullable=False, default=100, server_default="100")
    enabled = Column(Boolean, nullable=False, default=True, server_default="1")
    prompt_template = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(
        DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    __table_args__ = (
        Index(
            "idx_event_routes_match",
            "enabled",
            "source_key",
            "priority",
        ),
        Index("idx_event_routes_target", "target_agent_id"),
    )


class EventOutcomeQueryLog(Base):
    """事件结局查询访问审计（Bearer 鉴权后、非 401）。"""

    __tablename__ = "ai_event_outcome_query_logs"

    id = Column(String(36), primary_key=True)
    event_id = Column(String(36), nullable=True)
    source_key = Column(String(64), nullable=True)
    http_status = Column(Integer, nullable=False)
    deny_reason = Column(String(32), nullable=True)
    matched_rule = Column(String(128), nullable=True)
    event_status = Column(String(32), nullable=True)
    client_ip = Column(String(64), nullable=True)
    user_agent = Column(String(512), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        Index("idx_outcome_query_event_created", "event_id", "created_at"),
        Index("idx_outcome_query_source_created", "source_key", "created_at"),
        Index("idx_outcome_query_created", "created_at"),
    )
