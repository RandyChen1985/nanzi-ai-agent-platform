"""切换技能集合后，旧 sandbox/skills-<令牌> 中的禁用技能副本必须被回收。

布局令牌会随技能集合变化；旧目录不会自动消失，而 Docker 工作区整体可读，
模型仍能读到已禁用技能的 SKILL.md。清理必须只删平台可再生的副本，不能误删
agent 在同一目录里自建的技能，也不能删其他用户/活跃沙箱还在引用的布局。
"""

import os
from pathlib import Path

import pytest

from app.services.ai.runtime.agentscope import workspace as ws

pytestmark = pytest.mark.no_infrastructure


def _seed(host_workdir: Path, layout: str, skill_id: str, *, in_partition: bool = False) -> Path:
    root = Path(ws._sandbox_skills_dir(str(host_workdir), layout))
    base = root / (f"agent-{skill_id}" if in_partition else ws.SANDBOX_SKILL_SEED_DIR_NAME) / skill_id
    base.mkdir(parents=True, exist_ok=True)
    (base / "SKILL.md").write_text(f"---\nname: {skill_id}\n---\n", encoding="utf-8")
    return base


def _host(tmp_path: Path) -> Path:
    host = tmp_path / "workspaces" / "user-1"
    host.mkdir(parents=True)
    return host


def test_cleanup_removes_disposable_stale_layout_without_live_cache(tmp_path, monkeypatch):
    host = _host(tmp_path)
    old_dir = Path(ws._sandbox_skills_dir(str(host), "old-layout"))
    _seed(host, "old-layout", "alpha")
    monkeypatch.setattr(ws, "_docker_workspace_cache", {})
    monkeypatch.setattr(ws, "_k8s_workspace_cache", {})

    removed = ws._cleanup_stale_sandbox_skill_layouts(
        str(host), current_layout="new-layout", allowed_skill_ids={"beta"}
    )

    assert removed == 1
    assert not old_dir.exists()
    # 当前布局目录不归清理函数管（还没创建也不应被误动）
    assert not Path(ws._sandbox_skills_dir(str(host), "new-layout")).exists()


def test_cleanup_skips_layout_still_used_by_same_user(tmp_path, monkeypatch):
    host = _host(tmp_path)
    _seed(host, "old-layout", "alpha")
    cache_key = f"{tmp_path}::user-1::old-layout::workspace"
    monkeypatch.setattr(ws, "_docker_workspace_cache", {cache_key: object()})
    monkeypatch.setattr(ws, "_k8s_workspace_cache", {})

    removed = ws._cleanup_stale_sandbox_skill_layouts(
        str(host), current_layout="new-layout", allowed_skill_ids=set()
    )

    assert removed == 0
    assert (Path(ws._sandbox_skills_dir(str(host), "old-layout")) / ".seed" / "alpha").is_dir()


def test_cleanup_does_not_confuse_other_user_live_layout(tmp_path, monkeypatch):
    """技能令牌相同不代表同一个用户：其他用户的活跃缓存不能挡住本用户回收。"""
    host = _host(tmp_path)
    cache_key = f"{tmp_path}::user-2::old-layout::workspace"
    monkeypatch.setattr(ws, "_docker_workspace_cache", {cache_key: object()})
    monkeypatch.setattr(ws, "_k8s_workspace_cache", {})

    removed = ws._cleanup_stale_sandbox_skill_layouts(
        str(host), current_layout="new-layout", allowed_skill_ids=set()
    )

    assert removed == 0  # 没有该用户的旧目录，不会被别的用户数据误导
    _seed(host, "old-layout", "alpha")
    removed = ws._cleanup_stale_sandbox_skill_layouts(
        str(host), current_layout="new-layout", allowed_skill_ids=set()
    )
    assert removed == 1
    assert not Path(ws._sandbox_skills_dir(str(host), "old-layout")).exists()


def test_cleanup_preserves_self_created_skill_and_only_drops_stale_seed(tmp_path, monkeypatch):
    host = _host(tmp_path)
    _seed(host, "old-layout", "alpha")
    partition_alpha = _seed(host, "old-layout", "alpha", in_partition=True)
    mine = _seed(host, "old-layout", "mine", in_partition=True)
    ws._write_sandbox_skill_manifest(str(host), ["alpha"], layout="old-layout")
    monkeypatch.setattr(ws, "_docker_workspace_cache", {})
    monkeypatch.setattr(ws, "_k8s_workspace_cache", {})

    removed = ws._cleanup_stale_sandbox_skill_layouts(
        str(host), current_layout="new-layout", allowed_skill_ids=set()
    )

    old_dir = Path(ws._sandbox_skills_dir(str(host), "old-layout"))
    assert old_dir.is_dir()  # 有 agent 自建技能，不能整目录删除
    assert not (old_dir / ".seed" / "alpha").exists()
    assert not partition_alpha.exists()
    assert removed == 2  # seed 一份 + 分区中账本确认由平台铺的一份
    assert mine.is_dir()  # 无账本记录的自建技能必须原样保留
    assert (mine / "SKILL.md").is_file()


def test_cleanup_partial_removes_deleted_public_skill_and_invalidates_fingerprint(
    tmp_path, monkeypatch
):
    """公共技能被删除/改名后不再出现在当前目录列表，旧 seed 里的副本仍要清掉。"""
    host = _host(tmp_path)
    _seed(host, "old-layout", "deleted-public")
    mine = _seed(host, "old-layout", "mine", in_partition=True)
    ws._write_sandbox_skill_manifest(str(host), ["deleted-public"], layout="old-layout")
    ws._write_sandbox_skills_fingerprint(str(host), "old-fingerprint", "old-layout")
    monkeypatch.setattr(ws, "_docker_workspace_cache", {})
    monkeypatch.setattr(ws, "_k8s_workspace_cache", {})

    removed = ws._cleanup_stale_sandbox_skill_layouts(
        str(host),
        current_layout="new-layout",
        allowed_skill_ids={"mine"},  # 个人技能仍在，不该被当公共残留删掉
    )

    old_dir = Path(ws._sandbox_skills_dir(str(host), "old-layout"))
    assert removed == 1
    assert not (old_dir / ".seed" / "deleted-public").exists()
    assert mine.is_dir()
    assert not os.path.exists(
        ws._sandbox_skills_fingerprint_path(str(host), "old-layout")
    )


def test_cleanup_skips_active_layout_with_team_suffix(tmp_path, monkeypatch):
    """活跃缓存键带团队后缀 `-t<sig>` 时，同样视为本用户正在使用，不可误删。"""
    host = _host(tmp_path)
    _seed(host, "old-layout", "alpha")
    # 团队挂载签名是 12 位十六进制（见 team_mount_signature）；这里曾误写成 8 位，
    # 导致 _strip_team_suffix 根本认不出后缀，用例在 HEAD 即为失败。
    cache_key = f"{tmp_path}::user-1::old-layout-tdeadbeefcafe::workspace"
    monkeypatch.setattr(ws, "_docker_workspace_cache", {cache_key: object()})
    monkeypatch.setattr(ws, "_k8s_workspace_cache", {})

    removed = ws._cleanup_stale_sandbox_skill_layouts(
        str(host), current_layout="new-layout", allowed_skill_ids=set()
    )

    assert removed == 0
    assert (Path(ws._sandbox_skills_dir(str(host), "old-layout")) / ".seed" / "alpha").is_dir()


def test_cleanup_skips_symlink_old_layout_and_preserves_current_layout(tmp_path, monkeypatch):
    """指向外部目录的软链布局必须跳过，当前布局目录必须原样保留。"""
    host = _host(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("safe", encoding="utf-8")
    current_seed = _seed(host, "new-layout", "beta")
    symlink_dir = Path(ws._sandbox_skills_dir(str(host), "linked-layout"))
    symlink_dir.symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(ws, "_docker_workspace_cache", {})
    monkeypatch.setattr(ws, "_k8s_workspace_cache", {})

    removed = ws._cleanup_stale_sandbox_skill_layouts(
        str(host), current_layout="new-layout", allowed_skill_ids={"beta"}
    )

    assert removed == 0
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "safe"
    assert (current_seed / "SKILL.md").is_file()


def test_cleanup_partial_cleans_legacy_single_sandbox_skills_dir(tmp_path, monkeypatch):
    """历史单份 `sandbox/skills` 目录在存在分片布局时只清已禁用平台副本，保留自建技能。"""
    host = _host(tmp_path)
    _seed(host, "", "forbidden-pub")
    mine = _seed(host, "", "self-built", in_partition=True)
    ws._write_sandbox_skill_manifest(str(host), ["forbidden-pub"], layout="")
    monkeypatch.setattr(ws, "_docker_workspace_cache", {})
    monkeypatch.setattr(ws, "_k8s_workspace_cache", {})

    removed = ws._cleanup_stale_sandbox_skill_layouts(
        str(host), current_layout="new-layout", allowed_skill_ids=set()
    )

    legacy_dir = Path(ws._sandbox_skills_dir(str(host), ""))
    assert removed >= 1
    assert legacy_dir.is_dir()
    assert not (legacy_dir / ".seed" / "forbidden-pub").exists()
    assert (mine / "SKILL.md").is_file()
