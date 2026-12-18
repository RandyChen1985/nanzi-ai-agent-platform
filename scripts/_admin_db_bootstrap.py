"""管理员维护脚本的数据库连接前置校验。

``db-prod/`` 与 ``db-prod-pg/`` 下的 wrapper 在执行前会强制导出 ``DATABASE_TYPE``
（MySQL / PostgreSQL），连接参数仍取项目根 ``.env`` 或环境变量（``MYSQL_*`` /
``POSTGRES_*``）。

这里在导入 ``app.core.orm``（导入即创建 engine）之前校验必填项，缺失时给中文
指引——否则用户只会看到驱动层报错 ``pymysql.err.OperationalError (2003,
"Can't connect to MySQL server on 'localhost'")``，很难意识到是连接配置缺失 /
数据库类型选错。
"""

from __future__ import annotations

import sys
from typing import Any

#: 各数据库类型必须显式提供的连接参数（Host / Port 有默认值，不强制）。
REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "mysql": ("MYSQL_HOST", "MYSQL_DB", "MYSQL_USER", "MYSQL_PASSWORD"),
    "postgresql": ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"),
}

#: 目标摘要（host / port / db）对应的 settings 字段。
TARGET_FIELDS: dict[str, tuple[str, str, str]] = {
    "mysql": ("MYSQL_HOST", "MYSQL_PORT", "MYSQL_DB"),
    "postgresql": ("POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DB"),
}

TYPE_LABELS: dict[str, str] = {"mysql": "MySQL", "postgresql": "PostgreSQL"}


def missing_connection_fields(db_type: str, values: Any) -> list[str]:
    """返回缺失的必填连接项名称列表（空值 / 纯空白都算缺失）。"""
    required = REQUIRED_FIELDS.get(db_type, ())
    missing: list[str] = []
    for name in required:
        value = values.get(name) if isinstance(values, dict) else getattr(values, name, None)
        if not str(value or "").strip():
            missing.append(name)
    return missing


def ensure_database_config(settings_obj: Any = None) -> str:
    """校验当前生效数据库类型对应的连接参数是否齐全。

    返回归一后的数据库类型（``mysql`` / ``postgresql``）。缺项或不支持的
    ``DATABASE_TYPE`` 会打印中文提示并以退出码 1 结束进程。

    ``settings_obj`` 仅供测试注入；生产路径使用 ``app.core.config.settings``。
    """
    if settings_obj is None:
        from app.core.config import settings as settings_obj

    try:
        db_type = settings_obj.normalized_database_type
    except ValueError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        print(
            "💡 请在项目根 .env 中把 DATABASE_TYPE 设置为 mysql 或 postgresql 后重试。",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc

    label = TYPE_LABELS.get(db_type, db_type)
    missing = missing_connection_fields(db_type, settings_obj)
    if missing:
        env_prefix = "POSTGRES_*" if db_type == "postgresql" else "MYSQL_*"
        script_dir = "db-prod-pg/" if db_type == "postgresql" else "db-prod/"
        print(
            f"❌ 无法连接 {label}：当前 DATABASE_TYPE={getattr(settings_obj, 'DATABASE_TYPE', db_type)}，"
            f"但项目根 .env / 环境变量缺少必填连接项：{'、'.join(missing)}",
            file=sys.stderr,
        )
        print(
            f"💡 请在项目根 .env 中补齐 {env_prefix}（Host / Port / DB / User / Password）后重试；"
            f"{script_dir} 下的管理员脚本固定按 {label} 连接。",
            file=sys.stderr,
        )
        raise SystemExit(1)

    host_field, port_field, db_field = TARGET_FIELDS[db_type]
    print(
        f"ℹ️ 管理员脚本使用 {label}："
        f"{getattr(settings_obj, host_field, None)}:"
        f"{getattr(settings_obj, port_field, None)}/"
        f"{getattr(settings_obj, db_field, None)}"
    )
    return db_type
