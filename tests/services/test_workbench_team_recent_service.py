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
