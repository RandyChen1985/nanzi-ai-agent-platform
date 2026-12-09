"""登录日志表。

为什么独立建表而不是复用 ai_agent_access_logs：
  1. 访问日志的 request_params 会做脱敏，失败原因（目录不可达 / 口令错 / 未开通）
     落不进去，事后无法回答「那半小时为什么所有人都登不进来」；
  2. 访问日志每天几十万条，按登录维度筛要全表扫；登录事件量级差两个数量级以上；
  3. 登录日志要长期保留（默认 180 天）并按结果/原因聚合，独立表才能加对的索引。

写入是旁路：见 app/services/login_log_service.py。日志永远不能变成登录的主链路。
"""

from datetime import datetime

from sqlalchemy import BigInteger, Column, DateTime, Integer, SmallInteger, String

from app.core.orm import Base


class LoginLog(Base):
    __tablename__ = "ai_agent_login_logs"

    id = Column(BigInteger, primary_key=True, index=True, autoincrement=True)
    user_id = Column(Integer, nullable=True, comment="认证通过且匹配到本地账号时才有值")
    user_name = Column(String(64), nullable=False, index=True, comment="登录名（小写归一）")
    auth_method = Column(
        String(16), nullable=False, index=True, comment="local/sso/ldap/apikey"
    )
    login_type = Column(String(16), nullable=True, comment="子方式: ad/local/ldap")
    success = Column(SmallInteger, nullable=False, index=True, comment="1成功 0失败")
    reason = Column(String(48), nullable=True, comment="失败原因码，成功为 NULL")
    client_ip = Column(String(50), nullable=True)
    user_agent = Column(String(255), nullable=True, comment="截断到 255 字节，不存完整指纹")
    detail = Column(String(500), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now, index=True)
