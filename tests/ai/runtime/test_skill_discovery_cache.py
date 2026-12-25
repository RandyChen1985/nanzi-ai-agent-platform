"""技能发现的进程内缓存契约。

背景：``discover_platform_skill_paths`` 每次 ``get_local_workspace`` 都会执行（缓存
命中也要执行，因为要拿 ``skill_paths`` 核对沙箱技能快照），而它要 scandir 技能库 +
逐个 SKILL.md 读 8KB。慢盘上实测 7 秒级，且每轮对话走两次（preflight 预热 + 构建段）。

这里锁住四件事：

1. **第二次调用必须命中**，否则加缓存等于没加；
2. **缓存不能串**：白名单/禁用集/个人技能目录都参与键，不同智能体不能拿到别人的集合；
3. **写操作立刻失效**：启停技能后下一次发现必须重扫（权限口径不能等 TTL）；
4. **增删目录也失效**：目录 mtime 进缓存键，不必依赖每个写入口都记得清缓存。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import app.core.config as config_module
from app.services.ai.runtime.agentscope import workspace as ws

pytestmark = pytest.mark.no_infrastructure


def _make_skill(root, skill_id: str, *, enabled: bool = True) -> None:
    skill_dir = root / skill_id
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {skill_id}\ndescription: 测试技能\nenabled: {str(enabled).lower()}\n---\n\n正文\n",
        encoding="utf-8",
    )


@pytest.fixture
def skills_root(tmp_path, monkeypatch):
    root = tmp_path / "skills"
    root.mkdir()
    _make_skill(root, "alpha")
    _make_skill(root, "beta")
    # SKILLS_DIR 是 pydantic property（无 setter），直接换掉模块级 settings 对象：
    # discover 内部是 "from app.core.config import settings"，每次都从模块取。
    monkeypatch.setattr(
        config_module, "settings", SimpleNamespace(SKILLS_DIR=str(root))
    )
    ws.invalidate_skill_discovery_cache(reason="test setup")
    return root


def test_second_call_hits_cache(skills_root):
    first = ws.discover_platform_skill_paths()
    before = ws.skill_discovery_cache_stats()

    second = ws.discover_platform_skill_paths()
    after = ws.skill_discovery_cache_stats()

    assert [p.rsplit("/", 1)[-1] for p in first] == ["alpha", "beta"]
    assert second == first
    assert after["hits"] == before["hits"] + 1, "第二次必须命中缓存"
    assert after["misses"] == before["misses"]


def test_dot_prefixed_directories_are_never_skills(skills_root):
    """以 ``.`` 开头的目录不算技能：与 platform_skill_id_set / validate_skill_id 同口径。

    这些目录只可能来自「手工拷进技能库的隐藏目录」或「发布流程的临时/备份目录」
    （``materialize_snapshot`` 用 ``mkdtemp(prefix=".<id>-")`` 直接建在 SKILLS_DIR 下）。
    若被扫进技能集合，技能列表会冒出幽灵项、令牌抖动还会连带触发沙箱重建。
    """
    _make_skill(skills_root, ".alpha-backup-abc123")
    _make_skill(skills_root, ".tmp-staged")
    ws.invalidate_skill_discovery_cache(reason="test dot dirs")

    names = [p.rsplit("/", 1)[-1] for p in ws.discover_platform_skill_paths()]

    assert names == ["alpha", "beta"], f"隐藏目录不得进入技能集合，实际: {names}"
    # 与另一处判"公共技能 ID 集合"的口径必须一致，否则 .seed 副本识别会分叉
    from app.services.ai import skill_resolver

    assert skill_resolver.platform_skill_id_set() == {"alpha", "beta"}


def test_dot_dir_appearing_mid_publish_does_not_leak_into_token(skills_root):
    """发布过程中临时目录闪现（复制快照到 staged）不得改变技能集合令牌。"""
    baseline_token = ws._skill_paths_cache_token(
        ws.discover_platform_skill_paths()
    )
    # 模拟 materialize_snapshot 的 staged 目录：带完整 SKILL.md，但随时会被 rename 走
    _make_skill(skills_root, ".alpha-9f8e7d")
    ws.invalidate_skill_discovery_cache(reason="test mid publish")

    assert (
        ws._skill_paths_cache_token(ws.discover_platform_skill_paths()) == baseline_token
    ), "临时目录不能让令牌抖动，否则会引发无谓的沙箱重建"


def test_cached_list_is_copied(skills_root):
    """调用方可能就地改列表（快照核对会排序/过滤），不能改到缓存里那份。"""
    first = ws.discover_platform_skill_paths()
    first.clear()

    second = ws.discover_platform_skill_paths()
    assert len(second) == 2


def test_allowlist_is_part_of_the_key(skills_root):
    """不同智能体的技能白名单不同，缓存不能串。"""
    everything = ws.discover_platform_skill_paths()
    only_alpha = ws.discover_platform_skill_paths(
        skills_custom=True, allowed_global_skills=["alpha"]
    )

    assert len(everything) == 2
    assert [p.rsplit("/", 1)[-1] for p in only_alpha] == ["alpha"]


def test_forbidden_set_is_part_of_the_key(skills_root):
    """权限禁用集变化后必须重算，否则禁用技能还能进沙箱。"""
    everything = ws.discover_platform_skill_paths()
    without_beta = ws.discover_platform_skill_paths(forbidden_skill_ids=["beta"])

    assert len(everything) == 2
    assert [p.rsplit("/", 1)[-1] for p in without_beta] == ["alpha"]


def test_adding_skill_directory_invalidates_via_mtime(skills_root):
    """新增技能目录会改父目录 mtime：即使没人调 invalidate，也必须重新扫到。"""
    ws.discover_platform_skill_paths()
    _make_skill(skills_root, "gamma")

    again = ws.discover_platform_skill_paths()
    assert [p.rsplit("/", 1)[-1] for p in again] == ["alpha", "beta", "gamma"]


def test_ttl_expiry_rescans(skills_root, monkeypatch):
    """内容修改（不动目录 mtime）由 TTL 兜底。"""
    clock = SimpleNamespace(t=1000.0)
    monkeypatch.setattr(ws, "time", SimpleNamespace(monotonic=lambda: clock.t))

    ws.discover_platform_skill_paths()
    # 改内容但不碰目录 mtime：enabled 关掉
    _make_skill(skills_root, "beta", enabled=False)

    clock.t += ws._SKILL_DISCOVERY_TTL_SECONDS / 2
    assert [p.rsplit("/", 1)[-1] for p in ws.discover_platform_skill_paths()] == [
        "alpha",
        "beta",
    ], "半个 TTL 内应继续用缓存"

    clock.t += ws._SKILL_DISCOVERY_TTL_SECONDS
    assert [p.rsplit("/", 1)[-1] for p in ws.discover_platform_skill_paths()] == [
        "alpha"
    ], "TTL 过后必须重扫到 disabled 变化"


def test_direct_file_edit_within_ttl_is_a_documented_tradeoff(skills_root, monkeypatch):
    """绕过平台写入口直接改 SKILL.md，TTL 内仍是旧集合——这是刻意的取舍，钉住它。

    正规路径（`toggle_skill_enabled_in_file`、管理端启停接口）会清缓存立即生效；
    只有「外部直接改文件」才落到 TTL 兜底。写这条是为了防止以后有人把 TTL 放大
    却不知道权限窗口会跟着变大。
    """
    clock = SimpleNamespace(t=2000.0)
    monkeypatch.setattr(ws, "time", SimpleNamespace(monotonic=lambda: clock.t))

    ws.discover_platform_skill_paths()
    (skills_root / "beta" / "SKILL.md").write_text(
        "---\nname: beta\nenabled: false\n---\n\n", encoding="utf-8"
    )

    # 目录 mtime 没变、也没人调 invalidate：TTL 内仍是旧集合
    assert len(ws.discover_platform_skill_paths()) == 2

    # 显式失效后立刻正确（这就是写入口调用的那个函数）
    ws.invalidate_skill_discovery_cache(reason="direct edit")
    assert [p.rsplit("/", 1)[-1] for p in ws.discover_platform_skill_paths()] == ["alpha"]


def test_explicit_invalidate_drops_entries(skills_root):
    ws.discover_platform_skill_paths()
    assert ws.skill_discovery_cache_stats()["entries"] >= 1

    ws.invalidate_skill_discovery_cache(reason="test")

    assert ws.skill_discovery_cache_stats()["entries"] == 0


def test_toggle_enabled_invalidates_cache(skills_root):
    """启停技能走写入口时要主动清缓存：权限改动不能等 TTL。"""
    from app.utils.skill_metadata import toggle_skill_enabled_in_file

    ws.discover_platform_skill_paths()
    skill_md = skills_root / "beta" / "SKILL.md"

    assert toggle_skill_enabled_in_file(str(skill_md), False) is True
    assert ws.skill_discovery_cache_stats()["entries"] == 0

    # 禁用后立刻不可见，不必等 TTL
    assert [p.rsplit("/", 1)[-1] for p in ws.discover_platform_skill_paths()] == ["alpha"]


def test_skill_md_edit_endpoints_invalidate_cache():
    """编辑 SKILL.md 的两个端点必须清缓存：TTL 放大到 60 秒后，它们就是权限时效的闸门。

    技能集合的三条变化路径：增删目录（mtime 自动失效）、启停（toggle 主动清）、
    编辑 SKILL.md（平台 / 个人两个端点主动清）。少了最后一条，管理员在网页编辑器里
    把 enabled 改成 false，沙箱最长还能跑 60 秒旧集合。
    """
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    for rel in (
        "app/api/portal/endpoints/skills.py",
        "app/api/portal/endpoints/personal_skills.py",
    ):
        source = (root / rel).read_text(encoding="utf-8")
        assert "invalidate_skill_discovery_cache" in source, rel
        assert 'reason="edit_skill_md"' in source, rel


@pytest.mark.asyncio
async def test_cross_worker_access_version_change_drops_discovery_cache(skills_root, monkeypatch):
    """权限版本号前进时，不只是禁用集合缓存，技能发现缓存也要立刻失效。"""
    from app.services.ai.skills import policy

    ws.discover_platform_skill_paths()
    assert ws.skill_discovery_cache_stats()["entries"] > 0

    class _Redis:
        async def get(self, _key):
            return b"42"

    monkeypatch.setattr(policy, "_seen_skill_access_cache_version", "41")
    await policy.sync_skill_access_cache_version(redis=_Redis())

    assert policy._seen_skill_access_cache_version == "42"
    assert ws.skill_discovery_cache_stats()["entries"] == 0


@pytest.mark.asyncio
async def test_access_version_rollback_still_invalidates_cached_permissions(monkeypatch):
    """Redis 版本键丢失后重新从 1 递增，不能因为数值比旧版本小就忽略权限变更。"""
    from app.services.ai.skills import policy

    policy.remember_forbidden_skill_ids(1, {"secret"})
    assert policy._forbidden_skill_cache

    class _Redis:
        async def get(self, _key):
            return b"1"

    monkeypatch.setattr(policy, "_seen_skill_access_cache_version", "41")
    await policy.sync_skill_access_cache_version(redis=_Redis())

    assert policy._seen_skill_access_cache_version == "1"
    assert not policy._forbidden_skill_cache


@pytest.mark.asyncio
async def test_bump_clears_local_skill_caches_even_with_unseen_remote_version(
    skills_root, monkeypatch
):
    """本 Worker 没看见别的 Worker 的 bump 时，自己的内容写 bump 不能把那次失效吞掉。"""
    from app.services.ai.skills import policy

    ws.discover_platform_skill_paths()
    policy.remember_forbidden_skill_ids(1, {"secret"})
    assert ws.skill_discovery_cache_stats()["entries"] > 0
    assert policy._forbidden_skill_cache

    class _Redis:
        async def incr(self, _key):
            return 43

    monkeypatch.setattr(policy, "_seen_skill_access_cache_version", "1")
    await policy.bump_skill_access_cache_version(redis=_Redis())

    assert policy._seen_skill_access_cache_version == "43"
    assert ws.skill_discovery_cache_stats()["entries"] == 0
    assert not policy._forbidden_skill_cache


@pytest.mark.asyncio
async def test_stable_forbidden_lookup_syncs_access_version(monkeypatch):
    """沙箱 ensure 的 stable 路径不能漏掉跨 Worker 版本同步。"""
    from unittest.mock import AsyncMock
    from app.services.ai.skills import policy

    sync = AsyncMock()
    monkeypatch.setattr(policy, "sync_skill_access_cache_version", sync)
    monkeypatch.setattr(policy, "get_forbidden_skill_ids", AsyncMock(return_value=set()))

    await policy.get_forbidden_skill_ids_stable(1)

    sync.assert_awaited_once()
