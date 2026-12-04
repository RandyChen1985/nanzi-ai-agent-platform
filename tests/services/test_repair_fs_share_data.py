"""团队空间维护脚本（scripts/repair_fs_share_data.py）的纯逻辑。

脚本本身要连库，但「路径算得对不对」「哪些能自动修、哪些必须人工决策」是纯逻辑，
必须能脱离数据库验证——弄错分类会直接改坏组织树的物化路径。
"""
import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "repair_fs_share_data.py"


def _script():
    spec = importlib.util.spec_from_file_location("repair_fs_share_data", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


repo = _script()


def test_expected_paths_follow_parent_chain():
    rows = [(1, None), (2, 1), (5, 2)]
    expected, warnings = repo._expected_dept_paths(rows)
    assert expected == {1: "/1/", 2: "/1/2/", 5: "/1/2/5/"}
    assert warnings == []


def test_expected_paths_treat_orphan_parent_as_root():
    """parent 不存在（悬挂）时按根重算，并给出告警——不能静默丢掉这个部门。"""
    rows = [(1, None), (7, 999)]
    expected, warnings = repo._expected_dept_paths(rows)
    assert expected[7] == "/7/"
    assert any("999" in w for w in warnings)


def test_expected_paths_survive_cycle():
    """parent 链成环时不能死循环。"""
    rows = [(1, 2), (2, 1)]
    expected, warnings = repo._expected_dept_paths(rows)
    assert set(expected) == {1, 2}
    assert any("环" in w for w in warnings)


def test_format_issue_is_auto_fixable():
    """只差尾斜杠属于格式问题：可以自动修。"""
    expected = {7: "/1/7/"}
    format_issues, conflicts = repo.classify_dept_issues({7: "/1/7"}, expected)
    assert format_issues == [(7, "/1/7", "/1/7/")]
    assert conflicts == []


def test_structural_conflict_is_not_auto_fixable():
    """根部门的 path 被写成别人的路径 → 结构冲突，必须人工决策。

    真实案例（开发库）：部门 6184 是根部门，但 path 写成 `/1/7/`（人事部）。
    按 parent 链应得 `/6184/`；但若它本意是人事部的子部门，正确修法是改 parent_id。
    两种修法对组织树与授权范围的影响完全不同，脚本不能猜。
    """
    expected = {6184: "/6184/"}
    format_issues, conflicts = repo.classify_dept_issues({6184: "/1/7/"}, expected)
    assert format_issues == []
    assert conflicts == [(6184, "/1/7/", "/6184/")]


def test_duplicate_paths_are_reported():
    """两个部门共用同一 path：按前缀匹配的部门授权会互相命中。"""
    duplicated = repo.find_duplicate_dept_paths({7: "/1/7/", 6184: "/1/7", 2: "/1/2/"})
    assert duplicated == {"/1/7/": [7, 6184]}


def test_normalize_matches_policy_module():
    """脚本的规范化口径必须与判定层完全一致，否则体检结论与线上行为对不上。"""
    from app.services.fs_share_policy import normalize_dept_path

    for raw in ("/1/7/", "/1/7", "", "/", "/1//7/", "  /1/7  "):
        assert repo._normalize_dept_path(raw) == normalize_dept_path(raw), raw
