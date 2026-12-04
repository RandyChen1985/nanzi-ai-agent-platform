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


# --------------------------------------------------------------------------- #
# 部门物化路径脏数据：判定不能依赖「写入口保证带尾斜杠」
# --------------------------------------------------------------------------- #


def test_dept_path_covers_is_independent_of_trailing_slash():
    """`/1/7` 与 `/1/7/` 必须等价；`/1/7` 不得覆盖 `/1/70/`。"""
    from app.services.fs_share_policy import dept_path_covers, normalize_dept_path

    # 规范化：有无尾斜杠都归成同一串
    assert normalize_dept_path("/1/7") == "/1/7/"
    assert normalize_dept_path("/1/7/") == "/1/7/"
    assert normalize_dept_path("") == "/"
    assert normalize_dept_path("/") == "/"
    assert normalize_dept_path("/1//7/") == "/1/7/"

    # 覆盖关系：自身与下级都算，兄弟不算
    assert dept_path_covers("/1/7/", "/1/7/")
    assert dept_path_covers("/1/7/", "/1/7/23/")
    assert not dept_path_covers("/1/7/", "/1/70/")
    # 脏数据形态（缺尾斜杠）结论完全一致
    assert dept_path_covers("/1/7", "/1/7/23")
    assert not dept_path_covers("/1/7", "/1/70")


def test_root_level_dept_path_grants_nobody():
    """列默认值 `/` 不能变成「全平台授权」。

    `include_children` 的旧实现是 `path.startswith(target_path)`：target 为 `/` 时
    所有部门都 startswith("/")，一条脏数据就等于把空间开给全公司。
    """
    grants = [_grant("", "dept", 7, "write", include_children=True)]
    expanded = expand_grants(
        grants,
        user_id=1,
        dept_paths=["/1/7/", "/1/8/"],
        dept_path_by_id={7: "/"},  # 脏数据：根默认值
        role_ids=set(),
    )
    assert expanded == {}, "根级部门路径必须不匹配任何人"


def test_missing_trailing_slash_does_not_leak_to_sibling_dept():
    """target 缺尾斜杠时不得命中形近的兄弟部门（`/1/7` vs `/1/70/`）。"""
    grants = [_grant("", "dept", 7, "read", include_children=True)]

    hit = expand_grants(
        grants,
        user_id=1,
        dept_paths=["/1/70/"],  # 兄弟部门成员
        dept_path_by_id={7: "/1/7"},  # 脏数据：缺尾斜杠
        role_ids=set(),
    )
    assert hit == {}, f"兄弟部门被误授权：{hit}"

    own = expand_grants(
        grants,
        user_id=1,
        dept_paths=["/1/7/23/"],  # 真正下级
        dept_path_by_id={7: "/1/7"},
        role_ids=set(),
    )
    assert own == {"": "read"}, own


def test_dept_exact_match_normalizes_both_sides():
    """不含下级时同样两边规范化：`/1/7` 与 `/1/7/` 是同一个部门。"""
    grants = [_grant("", "dept", 7, "write", include_children=False)]

    assert expand_grants(
        grants, user_id=1, dept_paths=["/1/7/"], dept_path_by_id={7: "/1/7"}, role_ids=set()
    ) == {"": "write"}
    assert expand_grants(
        grants, user_id=1, dept_paths=["/1/7/23/"], dept_path_by_id={7: "/1/7"}, role_ids=set()
    ) == {}
