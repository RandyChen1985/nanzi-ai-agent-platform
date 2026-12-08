"""群发记录表：MySQL 与 PostgreSQL 的建表/加列迁移必须成对存在，并与 ORM 列集合一致。

这两套迁移是「不可混用」的平行实现，历史上最容易出的问题是：
只在 MySQL 加了表、PostgreSQL 环境启动后 500；或者迁移与 ORM 漂移
（列名/类型不一致），全新库靠迁移建表、老库靠 ORM 读，两边对不上。

建表在 V218 / PG V118，邮件群发引入的进度列在 V230 / PG V128。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.models.portal_broadcast import PortalBroadcastRecord

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[1]
MYSQL_MIGRATION = ROOT / "db-prod" / "V218-create-portal-broadcast-records.sql"
PG_MIGRATION = ROOT / "db-prod-pg" / "V118-create-portal-broadcast-records.sql"
#: 邮件群发引入的增量迁移（加列 + 节奏配置键同属一个功能，合在同一个文件里）：
#: ORM 的新列只在这里出现，校验列集合必须把两份拼起来看
MYSQL_ALTER_MIGRATION = ROOT / "db-prod" / "V230-add-portal-email-broadcast.sql"
PG_ALTER_MIGRATION = ROOT / "db-prod-pg" / "V128-add-portal-email-broadcast.sql"
TABLE = "portal_broadcast_records"
INDEX = "idx_portal_broadcast_records_created"
CHANNEL_INDEX = "idx_portal_broadcast_records_channel_created"

#: 邮件群发引入、只出现在加列迁移里的列
EMAIL_PROGRESS_COLUMNS = (
    "channel",
    "status",
    "mailable_count",
    "skipped_count",
    "sent_count",
    "failed_count",
    "failed_samples",
    "started_at",
    "finished_at",
    "progress_at",
)


@pytest.fixture(scope="module")
def mysql_sql() -> str:
    """建表 + 加列两份迁移拼起来，等价于全新库执行完的最终表结构。"""
    return (
        MYSQL_MIGRATION.read_text(encoding="utf-8")
        + "\n"
        + MYSQL_ALTER_MIGRATION.read_text(encoding="utf-8")
    )


@pytest.fixture(scope="module")
def pg_sql() -> str:
    return (
        PG_MIGRATION.read_text(encoding="utf-8")
        + "\n"
        + PG_ALTER_MIGRATION.read_text(encoding="utf-8")
    )


def test_both_dialect_migrations_exist() -> None:
    assert MYSQL_MIGRATION.is_file(), "缺少 MySQL 迁移 V218"
    assert PG_MIGRATION.is_file(), "缺少 PostgreSQL 迁移 V118"


def test_orm_table_name_matches_migrations(mysql_sql: str, pg_sql: str) -> None:
    assert PortalBroadcastRecord.__tablename__ == TABLE
    assert f"CREATE TABLE IF NOT EXISTS {TABLE}" in mysql_sql
    assert f"CREATE TABLE IF NOT EXISTS {TABLE}" in pg_sql


def test_every_orm_column_exists_in_both_migrations(
    mysql_sql: str, pg_sql: str
) -> None:
    """ORM 的每个属性/列名都要在两边出现，防止「代码要写一列、迁移没建」。"""
    for column in PortalBroadcastRecord.__table__.columns:
        names = {column.name, column.key}
        assert any(name in mysql_sql for name in names), f"MySQL 迁移缺少列 {column.name}"
        assert any(name in pg_sql for name in names), f"PostgreSQL 迁移缺少列 {column.name}"


def test_postgres_uses_jsonb_and_mysql_uses_json(mysql_sql: str, pg_sql: str) -> None:
    """两套方言的 JSON 类型不同名：MySQL 是 JSON，PostgreSQL 惯用 JSONB。"""
    for column in ("audience_user_ids", "audience_dept_ids", "audience_role_ids"):
        assert re.search(rf"{column}\s+JSON\b", mysql_sql), f"MySQL {column} 应为 JSON"
        assert re.search(rf"{column}\s+JSONB\b", pg_sql), f"PostgreSQL {column} 应为 JSONB"


def test_created_at_index_is_declared_on_both_sides(
    mysql_sql: str, pg_sql: str
) -> None:
    """历史列表按 created_at 倒序分页，两套都要有索引。"""
    assert INDEX in mysql_sql
    assert f"CREATE INDEX IF NOT EXISTS {INDEX}" in pg_sql
    assert "ON portal_broadcast_records (created_at)" in pg_sql


def test_migrations_are_rerunnable(mysql_sql: str, pg_sql: str) -> None:
    """线上迁移脚本会被重复执行（断点续跑），两条语句都必须幂等。"""
    assert "CREATE TABLE IF NOT EXISTS" in mysql_sql
    assert "CREATE TABLE IF NOT EXISTS" in pg_sql
    assert "CREATE INDEX IF NOT EXISTS" in pg_sql


def test_no_foreign_key_on_sender(mysql_sql: str, pg_sql: str) -> None:
    """发送者账号可能被删除，历史记录仍要可读 —— 刻意不建外键。"""
    assert "FOREIGN KEY" not in mysql_sql.upper()
    assert "REFERENCES" not in pg_sql.upper()


# --------------------------------------------------------------------------- #
# 邮件群发：加列与节奏配置同在 V230 / PG V128
# --------------------------------------------------------------------------- #


def test_alter_migrations_exist_on_both_sides() -> None:
    assert MYSQL_ALTER_MIGRATION.is_file(), "缺少 MySQL 加列迁移 V230"
    assert PG_ALTER_MIGRATION.is_file(), "缺少 PostgreSQL 加列迁移 V128"


def test_email_progress_columns_exist_in_both_alter_migrations(
    mysql_sql: str, pg_sql: str
) -> None:
    """每个进度列都要两边都加：只加一边会让另一套方言的部署在轮询进度时 500。"""
    for column in EMAIL_PROGRESS_COLUMNS:
        assert column in mysql_sql, f"MySQL 加列迁移缺少 {column}"
        assert column in pg_sql, f"PostgreSQL 加列迁移缺少 {column}"


def test_channel_defaults_to_portal_for_existing_rows(
    mysql_sql: str, pg_sql: str
) -> None:
    """存量记录都是站内信：默认值必须是 portal，且 NOT NULL（否则老代码读到时是 NULL）。"""
    # MySQL 侧列名带反引号，PostgreSQL 侧不带；两种写法都要能匹配上
    pattern = r"`?channel`?\s+VARCHAR\(16\)\s+NOT NULL DEFAULT 'portal'"
    assert re.search(pattern, mysql_sql), "MySQL channel 应为 NOT NULL DEFAULT 'portal'"
    assert re.search(pattern, pg_sql), "PostgreSQL channel 应为 NOT NULL DEFAULT 'portal'"


def test_status_defaults_to_sent_for_existing_rows(
    mysql_sql: str, pg_sql: str
) -> None:
    """站内信是同步完成的，存量行必须直接是终态 sent，而不是 queued（永远不会有人推进它）。"""
    pattern = r"`?status`?\s+VARCHAR\(16\)\s+NOT NULL DEFAULT 'sent'"
    assert re.search(pattern, mysql_sql)
    assert re.search(pattern, pg_sql)


def test_failed_samples_uses_dialect_native_json(mysql_sql: str, pg_sql: str) -> None:
    """失败明细是 JSON 数组：MySQL 用 JSON，PostgreSQL 用 JSONB（与既有三列同口径）。"""
    assert re.search(r"`?failed_samples`?\s+JSON\b", mysql_sql), (
        "MySQL failed_samples 应为 JSON"
    )
    assert re.search(r"`?failed_samples`?\s+JSONB\b", pg_sql), (
        "PostgreSQL failed_samples 应为 JSONB"
    )


def test_channel_created_index_is_declared_on_both_sides(
    mysql_sql: str, pg_sql: str
) -> None:
    """历史列表按通道过滤 + 时间倒序，复合索引两边都要建。"""
    assert CHANNEL_INDEX in mysql_sql
    assert f"CREATE INDEX IF NOT EXISTS {CHANNEL_INDEX}" in pg_sql
    assert "ON portal_broadcast_records (channel, created_at)" in pg_sql


def test_pacing_config_keys_ship_with_the_alter_migration(
    mysql_sql: str, pg_sql: str
) -> None:
    """节奏配置键与加列是同一个功能，必须落在同一个迁移里，且默认值一致（300ms / 2 次）。

    曾经拆成两个迁移会多出一种状态：加列执行了、配置键没执行 —— 群发能跑，
    但参数配置页里看不到那两个可调项，管理员以为功能残缺。同功能同迁移，
    不存在只做一半的部署形态。
    """
    for sql in (mysql_sql, pg_sql):
        assert "email_broadcast_interval_ms" in sql
        assert "email_broadcast_max_retries" in sql
        assert "'300'" in sql
        assert "'2'" in sql
        # 与既有邮件配置同分组：参数配置页按 category 分组展示
        assert "'email'" in sql
    # 两套方言的 INSERT 都必须幂等，迁移才能重跑
    assert "INSERT IGNORE" in mysql_sql
    assert "ON CONFLICT" in pg_sql


def test_progress_at_ships_with_the_alter_migration(
    mysql_sql: str, pg_sql: str
) -> None:
    """心跳列必须和其它进度列一起出现在**同一个**迁移里。

    本需求尚未发布，迁移按「首次部署一次到位」整理：10 个新列 + 频道索引 +
    两个节奏配置键都在 V230 / V128，运维只需执行两个文件（两套方言各一个）。
    开发过程中它曾单独拆成 V231/V129，合并回来后这条用例防止又被拆散 ——
    「执行了主迁移却没执行增量」会退化成「群发能跑、历史打不开」的半成品部署。
    """
    for sql in (mysql_sql, pg_sql):
        assert "progress_at" in sql

    # 不允许再出现只加这一列的零散迁移文件
    stray = [
        path.name
        for pattern in ("db-prod/V231*progress*", "db-prod-pg/V129*progress*")
        for path in ROOT.glob(pattern)
    ]
    assert stray == [], f"心跳列应并回主迁移，不应再有独立迁移：{stray}"

    # 两套方言的类型口径：MySQL DATETIME / PostgreSQL TIMESTAMP
    assert re.search(r"`?progress_at`?\s+DATETIME\b", mysql_sql)
    assert re.search(r"`?progress_at`?\s+TIMESTAMP\b", pg_sql)


def test_mysql_alter_is_split_per_column() -> None:
    """MySQL 侧必须「一列一条 ALTER」。

    一条 ALTER 塞 10 个 ADD COLUMN 时，只要有一列已存在（手工补过 / 将来在同一个
    ALTER 里加第 11 列而某些环境执行过旧版），整条语句会因 1060 被 apply_sql 整条
    跳过 —— 其余列与索引静默缺失，而运维照着「请执行 V230」重跑也永远补不齐。
    拆成一条一句，1060/1061 才会逐列/逐索引独立跳过。
    """
    sql = MYSQL_ALTER_MIGRATION.read_text(encoding="utf-8")
    body = "\n".join(
        line for line in sql.splitlines() if not line.strip().startswith("--")
    )
    # 进度列 10 个 + 唯一约束用的生成列（active_email_lock）1 个
    assert body.count("ADD COLUMN") == len(EMAIL_PROGRESS_COLUMNS) + 1
    assert body.count("ALTER TABLE") == body.count("ADD COLUMN"), "每列一条 ALTER"
    # 索引单独一句（MySQL 的 CREATE INDEX 没有 IF NOT EXISTS，重跑靠 1061 跳过）
    assert "CREATE INDEX" in body

def test_unique_active_broadcast_constraint_on_both_sides(
    mysql_sql: str, pg_sql: str
) -> None:
    """同一时刻只允许一条「活跃」邮件群发，必须由数据库保证。

    进程内 asyncio.Lock 只在单进程下成立；多进程/多副本时两个进程会各自查到
    「没有活跃任务」并各建一条记录，两份名单重叠 → 同一批人收到两封邮件。
    因此两边都要有唯一约束：
      • MySQL 没有部分索引，用「生成列 + 唯一索引」（活跃行为 email，其余为 NULL）；
      • PostgreSQL 用部分唯一索引，条件直接写进索引谓词。
    """
    assert "uk_portal_broadcast_active_email" in mysql_sql
    assert "active_email_lock" in mysql_sql
    assert "UNIQUE INDEX `uk_portal_broadcast_active_email`" in mysql_sql
    # 生成列必须只在活跃行非空，否则唯一索引会连历史记录一起挡掉
    assert "IN ('queued', 'running')" in mysql_sql

    assert "uk_portal_broadcast_active_email" in pg_sql
    assert "CREATE UNIQUE INDEX IF NOT EXISTS uk_portal_broadcast_active_email" in pg_sql
    assert "WHERE channel = 'email' AND status IN ('queued', 'running')" in pg_sql
