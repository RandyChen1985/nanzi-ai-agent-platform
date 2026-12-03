"""改图配置迁移：MySQL V225 与 PostgreSQL V125 必须同文案同语义，且说明不超列宽。

真实的翻车场景：首版两条 description 里那条 266 字的改图协议说明撞在
``system_configs.description VARCHAR(255)`` 上——PostgreSQL 直接报
``value too long for type character varying(255)`` 把整个文件回滚，MySQL 的
``INSERT IGNORE`` 则只回一条 warning、把说明从中间截断（"与生图的 image_api_f
| ormat 相互独立。"）就存进去了，导入看着还是成功的。

所以这里同时锁三件事：
1. 两个方言的 INSERT 行逐字段一致（键、默认值、说明、分类、是否密钥）；
2. 说明长度不超过建表语句里写死的 VARCHAR(255)（列宽从建表文件里取，不写"约定俗成"）；
3. 全仓所有 system_configs 迁移都不越线——同一类问题不该只在下次发版时被发现。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[1]
MYSQL_MIGRATION = ROOT / "db-prod" / "V225-add-image-edit-configs.sql"
PG_MIGRATION = ROOT / "db-prod-pg" / "V125-add-image-edit-configs.sql"
MYSQL_SCHEMA = ROOT / "db-prod" / "V1-create_system_configs.sql"
PG_BASELINE = ROOT / "db-prod-pg" / "V0-baseline.sql"
MIGRATION_DIRS = (ROOT / "db-prod", ROOT / "db-prod-pg")

DESCRIPTION_MAX_LEN = 255

# 一条 (key, value, description, category, is_secret) 的 INSERT 元组。
# 本仓配置文案里没有半角引号与半角括号，够用；真加了引号应当改写本正则而不是放宽断言。
CONFIG_ROW_RE = re.compile(
    r"\(\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*(TRUE|FALSE|0|1)\s*\)",
    re.IGNORECASE,
)


def _parse_rows(sql_text: str) -> list[dict]:
    return [
        {
            "key": key,
            "value": value,
            "description": description,
            "category": category,
            "is_secret": is_secret.lower() in {"true", "1"},
        }
        for key, value, description, category, is_secret in CONFIG_ROW_RE.findall(sql_text)
    ]


def _migration_rows(path: Path) -> list[dict]:
    rows = _parse_rows(path.read_text(encoding="utf-8"))
    assert rows, f"{path.name} 里没解析到 system_configs 的 INSERT 行"
    return rows


def _system_config_insert_segments(sql_text: str) -> list[str]:
    """只保留 ``INSERT ... system_configs`` 那几段，避免把别的表的 5 字段元组算进来。"""
    segments = re.split(r"\bINSERT\b", sql_text, flags=re.IGNORECASE)[1:]
    return [segment for segment in segments if "system_configs" in segment[:300]]


def test_both_dialect_migrations_exist():
    assert MYSQL_MIGRATION.is_file(), "缺少 MySQL 迁移 V225"
    assert PG_MIGRATION.is_file(), "缺少 PostgreSQL 迁移 V125"


def test_description_fits_varchar_255_column():
    """说明超过列宽时 PG 直接失败、MySQL 静默截断——两侧都必须守住建表写死的 255。"""
    mysql_schema = MYSQL_SCHEMA.read_text(encoding="utf-8")
    assert f"`description` VARCHAR({DESCRIPTION_MAX_LEN})" in mysql_schema
    pg_baseline = PG_BASELINE.read_text(encoding="utf-8")
    assert f'"description" VARCHAR({DESCRIPTION_MAX_LEN})' in pg_baseline

    for path in (MYSQL_MIGRATION, PG_MIGRATION):
        for row in _migration_rows(path):
            assert len(row["description"]) <= DESCRIPTION_MAX_LEN, (
                f"{path.name} 的 {row['key']} 说明 {len(row['description'])} 字，"
                f"超过 description VARCHAR({DESCRIPTION_MAX_LEN})："
                "PG 会整文件回滚，MySQL 会静默截断"
            )


def test_both_dialects_seed_identical_rows():
    """两个方言必须同结构同语义，否则同一套部署换库后「？」弹层里的说明就不一样了。"""
    assert _migration_rows(MYSQL_MIGRATION) == _migration_rows(PG_MIGRATION)


def test_defaults_preserve_previous_behaviour():
    """升级后不改任何配置，改图行为必须与升级前一致：协议走聊天接口、模型跟随生图。"""
    rows = {row["key"]: row for row in _migration_rows(PG_MIGRATION)}
    assert set(rows) == {"image_api_format_edit", "image_model_edit"}
    assert rows["image_api_format_edit"]["value"] == "openai_chat"
    assert rows["image_model_edit"]["value"] == ""
    for row in rows.values():
        assert row["category"] == "image"
        assert row["is_secret"] is False


def test_idempotent_conflict_clause_present():
    """重复执行（apply-sql-native.sh --all / --last 会重跑）不能覆盖管理员已保存的值。"""
    pg_sql = PG_MIGRATION.read_text(encoding="utf-8")
    assert "ON CONFLICT" in pg_sql and "DO NOTHING" in pg_sql
    assert "INSERT IGNORE" in MYSQL_MIGRATION.read_text(encoding="utf-8")


def test_all_system_config_migrations_respect_description_width():
    """全仓扫一遍：任何写入 system_configs 的说明都不许超列宽（V125/V225 就是这么翻的）。"""
    offenders: list[str] = []
    for directory in MIGRATION_DIRS:
        for path in sorted(directory.glob("V*.sql")):
            text = path.read_text(encoding="utf-8")
            for segment in _system_config_insert_segments(text):
                for row in _parse_rows(segment):
                    if len(row["description"]) > DESCRIPTION_MAX_LEN:
                        offenders.append(
                            f"{path.name}:{row['key']}={len(row['description'])}"
                        )
    assert not offenders, (
        "以下 system_configs 说明超过 VARCHAR(255)，PG 会报 "
        f"value too long / MySQL 会静默截断：{offenders}"
    )
