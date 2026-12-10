"""插件管理：运行配置与调用流水 ORM。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, Column, DateTime, JSON, String, Text

from app.core.orm import Base


class AIPluginSetting(Base):
    __tablename__ = "ai_plugin_settings"

    plugin_key = Column(String(64), primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False)
    base_url = Column(String(512), nullable=True)
    app_key = Column(String(256), nullable=True)
    corpid = Column(String(128), nullable=True)
    app_secret_encrypted = Column(Text, nullable=True)
    last_probe_at = Column(DateTime, nullable=True)
    last_probe_ok = Column(Boolean, nullable=True)
    last_probe_message = Column(String(512), nullable=True)
    #: NULL = 用注册表默认；list = 用户定制（可为空）
    capabilities_json = Column(JSON, nullable=True)
    #: NULL = 用注册表默认开放权限；list = 用户定制（可为空）
    open_permissions_json = Column(JSON, nullable=True)
    #: 默认 E10 操作人 userid（picc 集成访问门 / E10 取数缺省操作人）
    default_userid = Column(String(128), nullable=True)
    updated_by = Column(String(128), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class AIPluginCallLog(Base):
    __tablename__ = "ai_plugin_call_logs"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    plugin_key = Column(String(64), nullable=False)
    sys_module = Column(String(64), nullable=False)
    request_body = Column(Text, nullable=True)
    response_body = Column(Text, nullable=True)
    operator_name = Column(String(128), nullable=False, default="系统")
    status = Column(String(16), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
