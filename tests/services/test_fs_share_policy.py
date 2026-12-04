"""团队空间目录级授权的表结构契约与纯解析器行为用例。

本文件最初（Task 2）只断言两张表的表名、列名与唯一约束名，确保模型与
`db-prod/V226-create-fs-share-spaces.sql` / `db-prod-pg/V126-create-fs-share-spaces.sql`
逐字对齐；行为用例已加入（Task 3：路径前缀语义、三路匹配、同前缀取最宽、深层覆盖浅层、
rel_path 长度上限）。
"""

import pytest

from app.models.fs_share import FsShareGrant, FsShareSpace
from app.services.fs_share_policy import (
    effective_permission,
    expand_grants,
    normalize_rel_path,
    rel_path_covers,
)


def test_tables_and_columns_match_migration():
    assert FsShareSpace.__tablename__ == "ai_fs_share_spaces"
    assert FsShareGrant.__tablename__ == "ai_fs_share_grants"
    grant_cols = {c.name for c in FsShareGrant.__table__.columns}
    assert grant_cols == {
        "id", "space_id", "rel_path", "target_type", "target_id",
        "include_children", "permission", "created_by", "created_at", "updated_at",
    }
    unique_names = {c.name for c in FsShareGrant.__table__.constraints if c.name}
    assert "ux_fs_share_grants_target" in unique_names


def _grant(rel_path, target_type, target_id, permission="read", include_children=False):
    return {
        "rel_path": rel_path,
        "target_type": target_type,
        "target_id": target_id,
        "include_children": include_children,
        "permission": permission,
    }


def test_normalize_rel_path():
    assert normalize_rel_path(None) == ""
    assert normalize_rel_path("/财务/2026预算/") == "财务/2026预算"
    assert normalize_rel_path("财务//.//2026预算") == "财务/2026预算"
    with pytest.raises(ValueError):
        normalize_rel_path("财务/../../etc")


def test_prefix_must_respect_separator():
    """`财务` 绝不能命中 `财务部`——这是最容易写错的一条。"""
    assert rel_path_covers("财务", "财务/2026预算") is True
    assert rel_path_covers("财务", "财务") is True
    assert rel_path_covers("财务", "财务部") is False
    assert rel_path_covers("", "任何/路径") is True


def test_expand_grants_three_way_match_and_widest_wins():
    grants = [
        _grant("", "dept", 7, "read", include_children=True),
        _grant("2026预算", "user", 42, "write"),
        _grant("2026预算", "role", 3, "read"),
    ]
    expanded = expand_grants(
        grants,
        user_id=42,
        dept_paths=["/1/7/23/"],
        dept_path_by_id={7: "/1/7/"},
        role_ids={3},
    )
    assert expanded == {"": "read", "2026预算": "write"}


def test_dept_without_children_does_not_match_sub_dept():
    grants = [_grant("", "dept", 7, "write", include_children=False)]
    expanded = expand_grants(
        grants, user_id=1, dept_paths=["/1/7/23/"], dept_path_by_id={7: "/1/7/"}, role_ids=set()
    )
    assert expanded == {}


def test_deep_permission_overrides_shallow():
    expanded = {"": "read", "2026预算": "write", "2026预算/历史版本": "read"}
    assert effective_permission(expanded, "2026预算/Q4.xlsx") == "write"
    assert effective_permission(expanded, "2026预算/历史版本/2025.xlsx") == "read"
    assert effective_permission({"财务": "read"}, "财务部/x") is None


def test_rel_path_length_capped_at_512():
    assert normalize_rel_path("a" * 512) == "a" * 512
    with pytest.raises(ValueError):
        normalize_rel_path("a" * 513)
