from __future__ import annotations

import os
from datetime import datetime

import pytest

from app.services import workbench_team_recent_service as service


pytestmark = pytest.mark.no_infrastructure


def _touch(path, mtime: float) -> None:
    path.write_text("内容", encoding="utf-8")
    os.utime(path, (mtime, mtime))


def test_scan_only_returns_recent_permitted_team_files(tmp_path, monkeypatch):
    now = 1_800_000_000.0
    (tmp_path / "brand" / "年度规划").mkdir(parents=True)
    (tmp_path / "brand" / "secret").mkdir(parents=True)
    _touch(tmp_path / "brand" / "今天更新.html", now - 60)
    _touch(tmp_path / "brand" / "年度规划" / "年度复盘.html", now - 3600)
    _touch(tmp_path / "brand" / "过期文件.html", now - 8 * 86400)
    _touch(tmp_path / "brand" / ".hidden.html", now - 120)
    _touch(tmp_path / "brand" / "denied.txt", now - 120)
    _touch(tmp_path / "brand" / "bad\\name.html", now - 120)
    _touch(tmp_path / "brand" / "secret" / "不可见.html", now - 120)

    monkeypatch.setattr(service, "get_team_root", lambda: str(tmp_path))
    monkeypatch.setattr(
        service,
        "is_team_path_allowed",
        lambda path, _user: "secret" not in path,
    )
    monkeypatch.setattr(
        service,
        "team_path_permission",
        lambda path, _user: None if path.endswith("denied.txt") else "read",
    )

    items, counts, truncated, matched_total = service.collect_recent_team_files(
        [{"id": "sp-brand", "name": "品牌内容中心", "slug": "brand"}],
        user_info={"user_id": 7},
        now=now,
        days=7,
        limit=20,
    )

    assert [item["name"] for item in items] == ["今天更新.html", "年度复盘.html"]
    assert truncated is False
    assert matched_total == 2
    assert counts == {"sp-brand": 2}
    assert all("\\" not in item["ref"] for item in items)
    assert items[0]["space_id"] == "sp-brand"
    assert items[0]["space_name"] == "品牌内容中心"
    assert items[0]["rel_path"] == "今天更新.html"
    assert items[0]["ref"] == "team/sp-brand/今天更新.html"
    assert items[1]["rel_path"] == "年度规划/年度复盘.html"
    assert datetime.fromisoformat(items[0]["modified_at"]).timestamp() == pytest.approx(now - 60)


def test_scan_reports_counts_before_limit_and_stops_at_node_budget(tmp_path, monkeypatch):
    now = 1_800_000_000.0
    (tmp_path / "data").mkdir()
    for idx in range(5):
        _touch(tmp_path / "data" / f"文件{idx}.md", now - idx)

    monkeypatch.setattr(service, "get_team_root", lambda: str(tmp_path))
    monkeypatch.setattr(service, "is_team_path_allowed", lambda *_args: True)
    monkeypatch.setattr(service, "team_path_permission", lambda *_args: "read")

    items, counts, truncated, matched_total = service.collect_recent_team_files(
        [
            {"id": "sp-data", "name": "数据中台", "slug": "data"},
            {"id": "sp-empty", "name": "空空间", "slug": "missing-dir"},
        ],
        user_info={"user_id": 7},
        now=now,
        days=7,
        limit=2,
    )
    assert len(items) == 2
    assert [item["name"] for item in items] == ["文件0.md", "文件1.md"]
    assert counts == {"sp-data": 5, "sp-empty": 0}
    assert truncated is False
    assert matched_total == 5

    limited_items, limited_counts, truncated, _ = service.collect_recent_team_files(
        [{"id": "sp-data", "name": "数据中台", "slug": "data"}],
        user_info={"user_id": 7},
        now=now,
        days=7,
        limit=20,
        max_nodes=2,
    )
    assert len(limited_items) <= 2
    assert sum(limited_counts.values()) <= 2
    assert truncated is True


def test_scan_skips_disabled_spaces(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    _touch(tmp_path / "data" / "a.md", 1_800_000_000.0)
    monkeypatch.setattr(service, "get_team_root", lambda: str(tmp_path))
    monkeypatch.setattr(service, "is_team_path_allowed", lambda *_args: True)
    monkeypatch.setattr(service, "team_path_permission", lambda *_args: "read")

    items, counts, truncated, _ = service.collect_recent_team_files(
        [{"id": "sp-data", "name": "数据中台", "slug": "data", "status": 0}],
        user_info={"user_id": 7},
        now=1_800_000_000.0,
        days=7,
        limit=20,
    )
    assert items == []
    assert counts == {"sp-data": 0}
    assert truncated is False


def test_scan_keyword_narrows_counts_but_space_filter_does_not(tmp_path, monkeypatch):
    now = 1_800_000_000.0
    (tmp_path / "brand").mkdir()
    (tmp_path / "product").mkdir()
    _touch(tmp_path / "brand" / "年度复盘.html", now - 60)
    _touch(tmp_path / "brand" / "活动计划.html", now - 120)
    _touch(tmp_path / "product" / "产品复盘.html", now - 180)

    monkeypatch.setattr(service, "get_team_root", lambda: str(tmp_path))
    monkeypatch.setattr(service, "is_team_path_allowed", lambda *_args: True)
    monkeypatch.setattr(service, "team_path_permission", lambda *_args: "read")
    spaces = [
        {"id": "sp-brand", "name": "品牌内容中心", "slug": "brand"},
        {"id": "sp-product", "name": "产品空间", "slug": "product"},
    ]

    items, counts, truncated, matched_total = service.collect_recent_team_files(
        spaces,
        user_info={"user_id": 7},
        now=now,
        days=7,
        limit=20,
        space_id="sp-brand",
        keyword="复盘",
    )

    assert [item["name"] for item in items] == ["年度复盘.html"]
    assert matched_total == 1
    assert truncated is False
    # 关键词会影响各空间 chip 的计数；选中某个空间不应把其他空间的计数清零。
    assert counts == {"sp-brand": 1, "sp-product": 1}


def test_scan_marks_depth_limit_as_truncated(tmp_path, monkeypatch):
    now = 1_800_000_000.0
    deep = tmp_path / "data" / "一级" / "二级" / "三级" / "四级"
    deep.mkdir(parents=True)
    _touch(deep / "深层文件.md", now - 60)
    monkeypatch.setattr(service, "get_team_root", lambda: str(tmp_path))
    monkeypatch.setattr(service, "is_team_path_allowed", lambda *_args: True)
    monkeypatch.setattr(service, "team_path_permission", lambda *_args: "read")

    items, _counts, truncated, _matched = service.collect_recent_team_files(
        [{"id": "sp-data", "name": "数据中台", "slug": "data"}],
        user_info={"user_id": 7},
        now=now,
        days=7,
        limit=20,
        max_depth=2,
    )

    assert items == []
    assert truncated is True


def test_scan_uses_real_team_acl_and_rejects_symlink_space(tmp_path, monkeypatch):
    from app.utils import fs_access

    now = 1_800_000_000.0
    team_root = tmp_path / "team"
    (team_root / "brand" / "docs").mkdir(parents=True)
    (team_root / "brand" / "other").mkdir()
    _touch(team_root / "brand" / "docs" / "可读文件.md", now - 60)
    _touch(team_root / "brand" / "other" / "不该出现.md", now - 60)
    outside = tmp_path / "outside"
    outside.mkdir()
    _touch(outside / "外部文件.md", now - 60)
    (team_root / "linked").symlink_to(outside, target_is_directory=True)

    monkeypatch.setattr(service, "get_team_root", lambda: str(team_root))
    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda: str(tmp_path))
    monkeypatch.setattr(fs_access, "get_team_root", lambda: str(team_root))
    user_info = {
        "user_id": 7,
        "role": "user",
        "fs_acl": {
            "spaces": {
                "sp-brand": {
                    "slug": "brand",
                    "name": "品牌内容中心",
                    "owner": False,
                    "prefixes": {"docs": "read"},
                }
            }
        },
    }

    items, counts, _truncated, _matched = service.collect_recent_team_files(
        [
            {"id": "sp-brand", "name": "品牌内容中心", "slug": "brand"},
            {"id": "sp-linked", "name": "软链空间", "slug": "linked"},
        ],
        user_info=user_info,
        now=now,
        days=7,
        limit=20,
    )

    assert [item["name"] for item in items] == ["可读文件.md"]
    assert counts == {"sp-brand": 1, "sp-linked": 0}


def test_admin_scan_does_not_follow_symlinked_space_root(tmp_path, monkeypatch):
    """管理员对 team_path_permission 是全放行，更必须在进入目录前挡住软链空间根。"""
    from app.utils import fs_access

    now = 1_800_000_000.0
    team_root = tmp_path / "team"
    team_root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    _touch(outside / "外部文件.md", now - 60)
    (team_root / "linked").symlink_to(outside, target_is_directory=True)

    monkeypatch.setattr(service, "get_team_root", lambda: str(team_root))
    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda: str(tmp_path))
    monkeypatch.setattr(fs_access, "get_team_root", lambda: str(team_root))

    items, counts, _truncated, _matched = service.collect_recent_team_files(
        [{"id": "sp-linked", "name": "软链空间", "slug": "linked"}],
        user_info={"user_id": 1, "role": "admin"},
        now=now,
        days=7,
        limit=20,
    )

    assert items == []
    assert counts == {"sp-linked": 0}


def test_scan_shares_node_budget_across_spaces_and_prioritizes_selected_space(
    tmp_path, monkeypatch
):
    now = 1_800_000_000.0
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    for idx in range(5):
        _touch(tmp_path / "a" / f"a{idx}.md", now - idx)
    _touch(tmp_path / "b" / "b.md", now - 10)

    monkeypatch.setattr(service, "get_team_root", lambda: str(tmp_path))
    monkeypatch.setattr(service, "is_team_path_allowed", lambda *_args: True)
    monkeypatch.setattr(service, "team_path_permission", lambda *_args: "read")
    spaces = [
        {"id": "sp-a", "name": "A 空间", "slug": "a"},
        {"id": "sp-b", "name": "B 空间", "slug": "b"},
    ]

    _items, counts, truncated, _total = service.collect_recent_team_files(
        spaces,
        user_info={"user_id": 7},
        now=now,
        days=7,
        limit=20,
        max_nodes=4,
    )
    assert counts["sp-a"] > 0 and counts["sp-b"] > 0
    assert truncated is True

    selected_items, selected_counts, _selected_truncated, selected_total = service.collect_recent_team_files(
        spaces,
        user_info={"user_id": 7},
        now=now,
        days=7,
        limit=20,
        max_nodes=4,
        space_id="sp-b",
    )
    assert [item["name"] for item in selected_items] == ["b.md"]
    assert selected_total == 1
    # 选中 B 只是优先扫描 B；A 的 chip 计数仍来自同一关键词下已扫描的 A。
    assert selected_counts["sp-a"] > 0


def test_utf8_safe_rejects_surrogate_escape_filename():
    assert service._utf8_safe("正常文件.md")
    assert not service._utf8_safe("broken-\udcff.html")


def test_disabled_spaces_do_not_dilute_budget_and_unused_budget_flows_to_later_spaces(
    tmp_path, monkeypatch
):
    now = 1_800_000_000.0
    (tmp_path / "small").mkdir()
    (tmp_path / "big").mkdir()
    _touch(tmp_path / "small" / "s1.md", now - 10)
    for idx in range(5):
        _touch(tmp_path / "big" / f"b{idx}.md", now - 20 - idx)

    monkeypatch.setattr(service, "get_team_root", lambda: str(tmp_path))
    monkeypatch.setattr(service, "is_team_path_allowed", lambda *_args: True)
    monkeypatch.setattr(service, "team_path_permission", lambda *_args: "read")

    # 2 个有效空间 + 4 个停用/无效空间，max_nodes=6：
    # 停用空间不摊薄预算，且 small 只用 1 个节点，剩余 5 个预算自动回流给 big，全部 6 文件无截断。
    items, counts, truncated, matched_total = service.collect_recent_team_files(
        [
            {"id": "sp-disabled-1", "name": "停用1", "slug": "d1", "status": 0},
            {"id": "sp-disabled-2", "name": "停用2", "slug": "d2", "status": 0},
            {"id": "sp-missing", "name": "缺目录", "slug": "not-on-disk", "status": 1},
            {"id": "sp-small", "name": "小空间", "slug": "small", "status": 1},
            {"id": "sp-big", "name": "大空间", "slug": "big", "status": 1},
        ],
        user_info={"user_id": 7},
        now=now,
        days=7,
        limit=20,
        max_nodes=6,
    )

    assert len(items) == 6
    assert matched_total == 6
    assert truncated is False
    assert counts["sp-small"] == 1
    assert counts["sp-big"] == 5
    assert counts["sp-disabled-1"] == 0
    assert counts["sp-missing"] == 0


def test_scan_uses_bfs_so_shallow_files_are_visited_before_deep_subtree(
    tmp_path, monkeypatch
):
    now = 1_800_000_000.0
    deep = tmp_path / "space" / "a_deep" / "lvl2" / "lvl3"
    deep.mkdir(parents=True)
    for idx in range(4):
        _touch(deep / f"deep_{idx}.md", now - 10 - idx)
    (tmp_path / "space" / "b_shallow").mkdir()
    _touch(tmp_path / "space" / "b_shallow" / "shallow.md", now - 5)

    monkeypatch.setattr(service, "get_team_root", lambda: str(tmp_path))
    monkeypatch.setattr(service, "is_team_path_allowed", lambda *_args: True)
    monkeypatch.setattr(service, "team_path_permission", lambda *_args: "read")

    # 根目录有 2 个子目录 (2 nodes)；BFS 先展开 a_deep (1 subdir = 3 nodes) 与 b_shallow (1 file = 4 nodes)，
    # 在 max_nodes=4 下一定能扫到 1 层的 b_shallow/shallow.md，而不会被 a_deep 的深层子树饿死。
    items, _counts, truncated, _matched = service.collect_recent_team_files(
        [{"id": "sp-1", "name": "空间", "slug": "space"}],
        user_info={"user_id": 7},
        now=now,
        days=7,
        limit=20,
        max_nodes=4,
    )

    assert [item["name"] for item in items] == ["shallow.md"]
    assert truncated is True


def test_scan_skips_permission_check_for_expired_files(tmp_path, monkeypatch):
    now = 1_800_000_000.0
    (tmp_path / "brand").mkdir()
    _touch(tmp_path / "brand" / "fresh.md", now - 60)
    _touch(tmp_path / "brand" / "old1.md", now - 10 * 86400)
    _touch(tmp_path / "brand" / "old2.md", now - 30 * 86400)

    checked_paths: list[str] = []
    monkeypatch.setattr(service, "get_team_root", lambda: str(tmp_path))
    monkeypatch.setattr(service, "is_team_path_allowed", lambda *_args: True)

    def _recording_permission(path, _user):
        checked_paths.append(os.path.basename(path))
        return "read"

    monkeypatch.setattr(service, "team_path_permission", _recording_permission)

    items, counts, truncated, _matched = service.collect_recent_team_files(
        [{"id": "sp-brand", "name": "品牌", "slug": "brand"}],
        user_info={"user_id": 7},
        now=now,
        days=7,
        limit=20,
    )

    assert [item["name"] for item in items] == ["fresh.md"]
    assert checked_paths == ["fresh.md"]
    assert counts == {"sp-brand": 1}
    assert truncated is False


def test_selected_space_truncated_flag_is_isolated_from_other_large_spaces(
    tmp_path, monkeypatch
):
    now = 1_800_000_000.0
    (tmp_path / "small").mkdir()
    (tmp_path / "huge").mkdir()
    _touch(tmp_path / "small" / "only.md", now - 10)
    for idx in range(10):
        _touch(tmp_path / "huge" / f"h{idx}.md", now - 20 - idx)

    monkeypatch.setattr(service, "get_team_root", lambda: str(tmp_path))
    monkeypatch.setattr(service, "is_team_path_allowed", lambda *_args: True)
    monkeypatch.setattr(service, "team_path_permission", lambda *_args: "read")

    spaces = [
        {"id": "sp-huge", "name": "大空间", "slug": "huge"},
        {"id": "sp-small", "name": "小空间", "slug": "small"},
    ]

    # 指定小空间：大空间会因 max_nodes=4 截断，但小空间完整扫完，truncated 应为 False
    small_items, _small_counts, small_truncated, small_total = service.collect_recent_team_files(
        spaces,
        user_info={"user_id": 7},
        now=now,
        days=7,
        limit=20,
        space_id="sp-small",
        max_nodes=4,
    )
    assert [item["name"] for item in small_items] == ["only.md"]
    assert small_total == 1
    assert small_truncated is False

    # 指定大空间：大空间自己被预算截断，truncated 应为 True
    _huge_items, _huge_counts, huge_truncated, _huge_total = service.collect_recent_team_files(
        spaces,
        user_info={"user_id": 7},
        now=now,
        days=7,
        limit=20,
        space_id="sp-huge",
        max_nodes=4,
    )
    assert huge_truncated is True


def test_selected_space_reclaims_unused_budget_from_empty_and_small_spaces(
    tmp_path, monkeypatch
):
    now = 1_800_000_000.0
    # 场景 A：目标大空间根目录 10 个文件，另一空间完全为空，max_nodes=10
    (tmp_path / "huge_flat").mkdir()
    (tmp_path / "empty_other").mkdir()
    for idx in range(10):
        _touch(tmp_path / "huge_flat" / f"f{idx}.md", now - idx)

    monkeypatch.setattr(service, "get_team_root", lambda: str(tmp_path))
    monkeypatch.setattr(service, "is_team_path_allowed", lambda *_args: True)
    monkeypatch.setattr(service, "team_path_permission", lambda *_args: "read")

    flat_items, flat_counts, flat_truncated, flat_total = service.collect_recent_team_files(
        [
            {"id": "sp-empty", "name": "空空间", "slug": "empty_other"},
            {"id": "sp-huge", "name": "平铺大空间", "slug": "huge_flat"},
        ],
        user_info={"user_id": 7},
        now=now,
        days=7,
        limit=20,
        space_id="sp-huge",
        max_nodes=10,
    )
    assert len(flat_items) == 10
    assert len({item["name"] for item in flat_items}) == 10
    assert flat_total == 10
    assert flat_counts == {"sp-empty": 0, "sp-huge": 10}
    assert flat_truncated is False

    # 场景 B：目标大空间含多个子目录队列（2 目录 + 6 文件 = 8 节点），另一小空间 1 文件，max_nodes=10
    (tmp_path / "huge_tree" / "d1").mkdir(parents=True)
    (tmp_path / "huge_tree" / "d2").mkdir(parents=True)
    for idx in range(3):
        _touch(tmp_path / "huge_tree" / "d1" / f"a{idx}.md", now - idx)
        _touch(tmp_path / "huge_tree" / "d2" / f"b{idx}.md", now - 10 - idx)
    (tmp_path / "small_other").mkdir()
    _touch(tmp_path / "small_other" / "s1.md", now - 5)

    tree_items, tree_counts, tree_truncated, tree_total = service.collect_recent_team_files(
        [
            {"id": "sp-small", "name": "小空间", "slug": "small_other"},
            {"id": "sp-tree", "name": "树状大空间", "slug": "huge_tree"},
        ],
        user_info={"user_id": 7},
        now=now,
        days=7,
        limit=20,
        space_id="sp-tree",
        max_nodes=10,
    )
    assert len(tree_items) == 6
    assert tree_total == 6
    assert tree_counts == {"sp-small": 1, "sp-tree": 6}
    assert tree_truncated is False

    # 场景 C：目标大空间 15 文件 + 另一小空间 1 文件，max_nodes=10：
    # 目标空间应吃满回流的 9 个预算（而非被首轮平分卡死在 5 个），且仍标记 truncated=True。
    (tmp_path / "huge_overflow").mkdir()
    for idx in range(15):
        _touch(tmp_path / "huge_overflow" / f"o{idx}.md", now - idx)

    over_items, over_counts, over_truncated, over_total = service.collect_recent_team_files(
        [
            {"id": "sp-small", "name": "小空间", "slug": "small_other"},
            {"id": "sp-over", "name": "超大空间", "slug": "huge_overflow"},
        ],
        user_info={"user_id": 7},
        now=now,
        days=7,
        limit=20,
        space_id="sp-over",
        max_nodes=10,
    )
    assert len(over_items) == 9
    assert over_total == 9
    assert over_counts == {"sp-small": 1, "sp-over": 9}
    assert over_truncated is True


def test_selected_space_reclaim_preserves_depth_truncated_flag(tmp_path, monkeypatch):
    now = 1_800_000_000.0
    (tmp_path / "target" / "d1" / "d2" / "d3").mkdir(parents=True)
    _touch(tmp_path / "target" / "d1" / "d2" / "d3" / "deep.md", now - 10)
    (tmp_path / "target" / "sibling").mkdir()
    for idx in range(4):
        _touch(tmp_path / "target" / "sibling" / f"s{idx}.md", now - idx)
    (tmp_path / "empty_sp").mkdir()

    monkeypatch.setattr(service, "get_team_root", lambda: str(tmp_path))
    monkeypatch.setattr(service, "is_team_path_allowed", lambda *_args: True)
    monkeypatch.setattr(service, "team_path_permission", lambda *_args: "read")

    # 首轮预算 5 在扫完浅层前触发暂停，且存在超过 max_depth=1 的子目录；
    # 二轮回补把全部浅层节点扫完后，truncated 仍必须因深度超限保持为 True。
    items, counts, truncated, matched_total = service.collect_recent_team_files(
        [
            {"id": "sp-empty", "name": "空空间", "slug": "empty_sp"},
            {"id": "sp-target", "name": "目标空间", "slug": "target"},
        ],
        user_info={"user_id": 7},
        now=now,
        days=7,
        limit=20,
        space_id="sp-target",
        max_nodes=10,
        max_depth=1,
    )
    assert len(items) == 4
    assert matched_total == 4
    assert counts == {"sp-empty": 0, "sp-target": 4}
    assert truncated is True


def test_unused_budget_is_reclaimed_for_non_target_spaces_too(tmp_path, monkeypatch):
    now = 1_800_000_000.0
    (tmp_path / "big").mkdir()
    (tmp_path / "small").mkdir()
    for index in range(8):
        _touch(tmp_path / "big" / f"big-{index}.md", now - 10 - index)
    _touch(tmp_path / "small" / "small.md", now - 5)

    monkeypatch.setattr(service, "get_team_root", lambda: str(tmp_path))
    monkeypatch.setattr(service, "is_team_path_allowed", lambda *_args: True)
    monkeypatch.setattr(service, "team_path_permission", lambda *_args: "read")

    items, counts, truncated, matched_total = service.collect_recent_team_files(
        [
            {"id": "sp-big", "name": "大空间", "slug": "big"},
            {"id": "sp-small", "name": "小空间", "slug": "small"},
        ],
        user_info={"user_id": 7},
        now=now,
        days=7,
        limit=20,
        max_nodes=12,
    )

    # big 首轮只拿到平分预算 6，但 small 只用了 1 个节点；剩余的预算必须回补
    # 给同样被暂停的非选中空间，否则会误报 truncated 并漏掉可扫描文件。
    assert len(items) == 9
    assert matched_total == 9
    assert truncated is False
    assert counts == {"sp-big": 8, "sp-small": 1}
