"""团队空间只读挂载计划（team_mounts）与沙箱身份令牌接线的单元测试。

覆盖规格 ``docs/superpowers/specs/2026-12-10-team-space-readonly-sandbox-mount-design.md``
里的几条不变量：

1. 挂载集合只来自「可读前缀」，被更宽前缀覆盖的深层前缀会合并掉，不安全 slug 跳过；
2. 签名由实际集合派生：顺序无关、内容变化不变、集合变化必变、空集合为空串；
3. 身份令牌 ``<skills>[-t<hash>]``：零团队挂载时与改造前逐字节一致（上线不引发全平台
   重建），有挂载时带后缀；技能分片 layout 不受后缀影响；
4. 容器名 / 缓存键 / workspace_id 的解析链路容忍后缀（终端反查不能因此失联）；
5. 文件工具路径映射逐前缀生成，且排在 ``/workspace`` 之前。

这些用例全部是纯函数级，不建容器、不连数据库。
"""

from __future__ import annotations

import pytest

from app.services.ai.runtime.agentscope import team_mounts as tm
from app.services.ai.runtime.agentscope import workspace as ws


def _snapshot(*spaces: tuple[str, str, dict[str, str]]) -> dict:
    return {
        "spaces": {
            space_id: {"slug": slug, "name": slug, "prefixes": prefixes}
            for space_id, slug, prefixes in spaces
        }
    }


def test_build_entries_whole_space_and_deep_prefixes():
    snapshot = _snapshot(
        ("sp-1", "alpha", {"": "write"}),
        ("sp-2", "beta", {"docs": "read", "data/2026": "write"}),
    )
    entries = tm.build_team_mount_entries(snapshot)
    assert [(e.space_id, e.rel_prefix) for e in entries] == [
        ("sp-1", ""),
        ("sp-2", "data/2026"),
        ("sp-2", "docs"),
    ]
    assert entries[0].container_path == "/workspace/.team/sp-1"
    assert entries[1].container_path == "/workspace/.team/sp-2/data/2026"


def test_build_entries_merges_prefix_covered_by_wider_readable_prefix():
    """根上 write + 深层 read 是合法配置（归档后只许看）；整空间可读时不必重复挂深层。"""
    snapshot = _snapshot(("sp-1", "alpha", {"": "write", "archive": "read"}))
    entries = tm.build_team_mount_entries(snapshot)
    assert [(e.space_id, e.rel_prefix) for e in entries] == [("sp-1", "")]


def test_build_entries_skips_unsafe_slug_and_unreadable_only_spaces():
    snapshot = _snapshot(
        ("sp-bad", "../escape", {"": "write"}),
        ("sp-recycle", "~d123", {"": "write"}),
        ("sp-hidden", ".secret", {"": "write"}),
    )
    assert tm.build_team_mount_entries(snapshot) == []


def test_build_entries_truncates_over_limit():
    snapshot = _snapshot(
        *[(f"sp-{index}", f"space-{index}", {f"d{index}": "read"}) for index in range(10)]
    )
    entries = tm.build_team_mount_entries(snapshot, max_entries=3)
    assert len(entries) == 3


def test_signature_is_stable_order_independent_and_sensitive():
    a = tm.TeamMountEntry("sp-1", "alpha", "")
    b = tm.TeamMountEntry("sp-2", "beta", "docs")
    signature_ab = tm.team_mount_signature([a, b])
    assert signature_ab == tm.team_mount_signature([b, a])
    assert len(signature_ab) == 12
    assert tm.team_mount_signature([]) == ""
    # 同一个空间换个前缀就是另一套挂载集合
    c = tm.TeamMountEntry("sp-2", "beta", "data")
    assert tm.team_mount_signature([a, c]) != signature_ab


def test_plan_binds_signature_to_entries():
    plan = tm.TeamMountPlan.from_entries([tm.TeamMountEntry("sp-1", "alpha", "")])
    assert plan.signature == tm.team_mount_signature(plan.entries)
    assert not plan.is_empty
    assert tm.EMPTY_TEAM_MOUNT_PLAN.signature == ""


def test_identity_token_keeps_legacy_value_when_no_team_mounts():
    """零团队挂载时容器名/缓存键必须与改造前完全一致，否则上线会全平台重建一遍。"""
    skill_paths = ["/opt/skills/alpha"]
    legacy = ws._skill_paths_cache_token(skill_paths)
    assert ws._sandbox_identity_token(skill_paths, None) == legacy
    assert ws._sandbox_identity_token(skill_paths, "") == legacy
    assert ws._docker_workspace_cache_key("/data", "alice", skill_paths, None) == (
        f"/data::alice::{legacy}::docker"
    )


def test_identity_token_appends_team_signature_and_stays_parsable():
    skill_paths = ["/opt/skills/alpha"]
    legacy = ws._skill_paths_cache_token(skill_paths)
    token = ws._sandbox_identity_token(skill_paths, "0123456789ab")
    assert token == f"{legacy}-t0123456789ab"
    assert ws._split_identity_token(token) == (legacy, "0123456789ab")
    # 技能分片名只认技能部分：团队授权变化不该复制技能目录
    assert ws._strip_team_suffix(token) == legacy


def test_workspace_id_and_pattern_tolerate_team_suffix():
    skill_paths = ["/opt/skills/alpha"]
    wid = ws._sandbox_workspace_id("alice", skill_paths, "0123456789ab")
    assert wid.endswith("-t0123456789ab")
    pattern = ws._sandbox_workspace_id_pattern("alice")
    import re

    assert re.fullmatch(pattern, wid), pattern
    assert re.fullmatch(pattern, ws._sandbox_workspace_id("alice", skill_paths, None))


def test_extract_layout_token_handles_team_suffix():
    skill_paths = ["/opt/skills/alpha"]
    legacy = ws._skill_paths_cache_token(skill_paths)
    wid = ws._sandbox_workspace_id("alice", skill_paths, "0123456789ab")
    assert ws._extract_layout_token_from_workspace_id(wid, "alice") == legacy
    assert ws._extract_layout_token_from_workspace_id(
        ws._docker_container_name(wid), "alice"
    ) == legacy


def test_workspace_id_parts_splits_team_suffix_before_token():
    """`_workspace_id_parts` 必须先剥 `-t<hash>`，否则会把签名当成技能令牌去回收目录。"""
    skill_paths = ["/opt/skills/alpha"]
    legacy = ws._skill_paths_cache_token(skill_paths)
    wid = ws._sandbox_workspace_id("alice", skill_paths, "0123456789ab")
    assert ws._workspace_id_parts(wid) == ("alice", legacy)


def test_cache_key_round_trip_keeps_team_signature_out_of_layout():
    skill_paths = ["/opt/skills/alpha"]
    cache_key = ws._docker_workspace_cache_key("/data", "alice", skill_paths, "abc123abc123")
    parsed = ws._parse_sandbox_cache_key(cache_key)
    assert parsed is not None
    root, user_key, layout, policy = parsed
    assert (root, user_key, policy) == ("/data", "alice", "docker")
    assert ws._strip_team_suffix(layout) == ws._skill_paths_cache_token(skill_paths)


def test_file_tool_mappings_include_team_entries_before_workspace_root(tmp_path, monkeypatch):
    from app.utils import fs_access

    team_root = tmp_path / "team"
    (team_root / "alpha" / "docs").mkdir(parents=True)
    monkeypatch.setattr(fs_access, "get_team_root", lambda base=None: str(team_root))

    plan = tm.TeamMountPlan.from_entries(
        [tm.TeamMountEntry("sp-1", "alpha", "docs")]
    )
    mappings = ws._build_sandbox_file_tool_mount_mappings(
        str(tmp_path / "workspace"),
        public_docs_mounted=False,
        team_mounts=plan,
    )
    team_mapping = [
        item for item in mappings if item[0].startswith("/workspace/.team/")
    ]
    assert team_mapping == [
        ("/workspace/.team/sp-1/docs", str(team_root / "alpha" / "docs"), "ro")
    ]
    # 子挂载必须排在父挂载 /workspace 之前，否则路径翻译会被父项吃掉
    logical_index = [item[0] for item in mappings].index("/workspace")
    team_index = [item[0] for item in mappings].index("/workspace/.team/sp-1/docs")
    assert team_index < logical_index


@pytest.mark.asyncio
async def test_resolve_plan_skips_missing_directories(tmp_path, monkeypatch):
    from app.utils import fs_access

    team_root = tmp_path / "team"
    (team_root / "present").mkdir(parents=True)
    monkeypatch.setattr(fs_access, "get_team_root", lambda base=None: str(team_root))

    snapshot = _snapshot(
        ("sp-present", "present", {"": "read"}),
        ("sp-missing", "missing", {"": "read"}),
    )

    async def _fake_prime(_user_info):
        return snapshot

    import app.services.fs_share_access as fs_share_access

    monkeypatch.setattr(fs_share_access, "prime_acl_snapshot", _fake_prime)
    tm.reset_team_mount_plan_cache()

    plan = await tm.resolve_team_mount_plan({"user_id": 4242})
    assert [entry.space_id for entry in plan.entries] == ["sp-present"]
    # 签名必须按「实际挂上的集合」算，否则容器名与实际挂载会长期 disagree
    assert plan.signature == tm.team_mount_signature(plan.entries)


@pytest.mark.asyncio
async def test_resolve_plan_falls_back_to_cached_plan_on_failure(monkeypatch):
    snapshot = _snapshot(("sp-1", "alpha", {"": "read"}))
    calls = {"count": 0}

    async def _prime(_user_info):
        calls["count"] += 1
        if calls["count"] == 1:
            return snapshot
        raise RuntimeError("redis down")

    import app.services.fs_share_access as fs_share_access

    monkeypatch.setattr(fs_share_access, "prime_acl_snapshot", _prime)
    tm.reset_team_mount_plan_cache()

    user_info = {"user_id": 777}
    first = await tm.resolve_team_mount_plan(user_info, require_existing=False)
    second = await tm.resolve_team_mount_plan(user_info, require_existing=False)
    assert first.signature == second.signature != ""
    assert [entry.space_id for entry in second.entries] == ["sp-1"]


@pytest.mark.asyncio
async def test_snapshot_check_detects_team_mount_change():
    """授权变化必须让「同一台容器」被判过期；调用方拿不到集合时不误杀。"""
    skill_paths = ["/opt/skills/alpha"]
    cache_key = ws._docker_workspace_cache_key(
        "/data", "alice", skill_paths, "aaaaaaaaaaaa"
    )
    assert await ws._sandbox_skills_snapshot_is_current(
        cache_key, skill_paths=skill_paths, team_signature="aaaaaaaaaaaa"
    )
    assert not await ws._sandbox_skills_snapshot_is_current(
        cache_key, skill_paths=skill_paths, team_signature="bbbbbbbbbbbb"
    )
    # 后台清理 / 反查链路拿不到当前集合时只比技能，不能因此误杀正在用的沙箱
    assert await ws._sandbox_skills_snapshot_is_current(
        cache_key, skill_paths=skill_paths
    )


@pytest.mark.asyncio
async def test_snapshot_check_rejects_container_without_team_mounts_when_grants_appeared():
    """先建的无团队容器在用户获得授权后必须判过期（否则新授权永远不生效）。"""
    skill_paths = ["/opt/skills/alpha"]
    legacy_key = ws._docker_workspace_cache_key("/data", "alice", skill_paths, None)
    assert not await ws._sandbox_skills_snapshot_is_current(
        legacy_key, skill_paths=skill_paths, team_signature="cccccccccccc"
    )


def test_filter_existing_entries_rejects_symlink_escape(tmp_path):
    """软链指向团队根之外时不能挂：Docker 会解析软链，等于把系统目录只读暴露进沙箱。"""
    import os as _os

    team_root = tmp_path / "team"
    (team_root / "good").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    _os.symlink(outside, team_root / "evil")

    entries = [
        tm.TeamMountEntry("sp-good", "good", ""),
        tm.TeamMountEntry("sp-evil", "evil", ""),
    ]
    kept = tm.filter_existing_entries(entries, team_root=str(team_root))
    assert [entry.space_id for entry in kept] == ["sp-good"]


@pytest.mark.asyncio
async def test_sync_and_async_plan_agree_when_directory_missing(tmp_path, monkeypatch):
    """两处计划推导必须同口径：否则会话缓存核对每轮判过期 → 每轮重建容器。"""
    from app.utils import fs_access

    team_root = tmp_path / "team"
    (team_root / "present").mkdir(parents=True)
    monkeypatch.setattr(fs_access, "get_team_root", lambda base=None: str(team_root))
    snapshot = _snapshot(
        ("sp-present", "present", {"": "read"}),
        ("sp-missing", "missing", {"": "read"}),
    )

    async def _prime(_user_info):
        return snapshot

    import app.services.fs_share_access as fs_share_access

    monkeypatch.setattr(fs_share_access, "prime_acl_snapshot", _prime)
    tm.reset_team_mount_plan_cache()

    sync_plan = tm.plan_from_user_snapshot({"user_id": 991, "fs_acl": snapshot})
    async_plan = await tm.resolve_team_mount_plan({"user_id": 991})
    assert sync_plan is not None
    assert [entry.space_id for entry in sync_plan.entries] == ["sp-present"]
    assert sync_plan.signature == async_plan.signature


def test_specs_return_service_side_paths_and_host_translation_is_separate(
    tmp_path, monkeypatch
):
    """specs 用服务侧路径（存在性判断/映射需要它），下发 Docker 前必须翻成宿主路径。"""
    from pathlib import Path

    from app.utils import fs_access

    team_root = tmp_path / "team"
    (team_root / "alpha").mkdir(parents=True)
    monkeypatch.setattr(fs_access, "get_team_root", lambda base=None: str(team_root))

    plan = tm.TeamMountPlan.from_entries([tm.TeamMountEntry("sp-1", "alpha", "")])
    specs, tmpfs = ws._resolve_team_readonly_specs(plan)
    assert specs == [(str(Path(team_root / "alpha")), "/workspace/.team/sp-1")]
    assert tmpfs == {}

    seen: list[str] = []

    def _fake_host_path(service_path: str) -> str:
        seen.append(service_path)
        return f"/host-mapped{service_path}"

    monkeypatch.setattr(ws, "_resolve_docker_host_data_path", _fake_host_path)
    binds = ws._team_specs_to_bind_mounts(specs)
    assert binds == [
        (f"/host-mapped{Path(team_root / 'alpha')}", "/workspace/.team/sp-1", "ro")
    ]
    assert seen == [str(Path(team_root / "alpha"))]


def test_masked_entry_excludes_dot_dirs(tmp_path, monkeypatch):
    """成员整空间授权必须遮罩空间根、只挂非点开头子目录：`.trash`/`.versions` 不能进容器。"""
    from app.utils import fs_access

    team_root = tmp_path / "team"
    space = team_root / "alpha"
    (space / "docs").mkdir(parents=True)
    (space / "2026").mkdir()
    (space / ".trash").mkdir()
    (space / ".versions").mkdir()
    (space / "README.md").write_text("hi", encoding="utf-8")
    monkeypatch.setattr(fs_access, "get_team_root", lambda base=None: str(team_root))

    plan = tm.TeamMountPlan.from_entries(
        [tm.TeamMountEntry("sp-1", "alpha", "", mask_dot_dirs=True)]
    )
    specs, tmpfs = ws._resolve_team_readonly_specs(plan)

    assert tmpfs == {"/workspace/.team/sp-1": ws.DOCKER_SANDBOX_TEAM_TMPFS_OPTIONS}
    mount_paths = sorted(container for _source, container in specs)
    # 只挂一级**子目录**；点开头目录（含 .trash/.versions）与根级散文件都不进容器
    assert mount_paths == ["/workspace/.team/sp-1/2026", "/workspace/.team/sp-1/docs"]


def test_owner_and_member_whole_space_have_different_signature():
    """同一条授权前缀，owner（整根）与成员（遮罩）形态不同，签名必须不同。"""
    owner_plan = tm.TeamMountPlan.from_entries(
        [tm.TeamMountEntry("sp-1", "alpha", "", mask_dot_dirs=False)]
    )
    member_plan = tm.TeamMountPlan.from_entries(
        [tm.TeamMountEntry("sp-1", "alpha", "", mask_dot_dirs=True)]
    )
    assert owner_plan.signature != member_plan.signature


def test_masked_children_symlink_escape_is_skipped(tmp_path, monkeypatch):
    """遮罩展开的每个子目录也要做 containment：子目录软链指向团队外时不能挂。"""
    import os as _os

    from app.utils import fs_access

    team_root = tmp_path / "team"
    space = team_root / "alpha"
    (space / "docs").mkdir(parents=True)
    outside = tmp_path / "outside"
    (outside / "secret").mkdir(parents=True)
    _os.symlink(outside, space / "leak")
    monkeypatch.setattr(fs_access, "get_team_root", lambda base=None: str(team_root))

    plan = tm.TeamMountPlan.from_entries(
        [tm.TeamMountEntry("sp-1", "alpha", "", mask_dot_dirs=True)]
    )
    specs, _tmpfs = ws._resolve_team_readonly_specs(plan)
    assert sorted(container for _src, container in specs) == [
        "/workspace/.team/sp-1/docs"
    ]
