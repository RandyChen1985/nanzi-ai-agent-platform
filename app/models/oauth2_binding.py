"""OAuth2 身份绑定表 ORM 模型。

对应迁移 db-prod/V249 与 db-prod-pg/V147。绑定以「授权端点指纹 + IdP subject」
为唯一键，独立于用户扩展字段，避免更换 IdP 后误用旧绑定。
"""

from datetime import datetime

from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, String, UniqueConstraint

from app.core.orm import Base


class OAuth2Binding(Base):
    __tablename__ = "ai_agent_oauth2_bindings"

    id = Column(BigInteger, primary_key=True, index=True, autoincrement=True)
    # 与 WechatBinding 相同：数据库里的 ai_agent_users.id 是 BIGINT。
    user_id = Column(
        BigInteger,
        ForeignKey("ai_agent_users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    # provider 是规范化授权端点的 SHA-256 前 32 位十六进制字符串。
    provider = Column(String(64), nullable=False)
    # OAuth2/OIDC 的 subject 按规范区分大小写，MySQL 侧迁移用 utf8mb4_bin。
    subject = Column(String(255), nullable=False)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    last_login_at = Column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "provider", "subject", name="ux_oauth2_binding_provider_subject"
        ),
    )
