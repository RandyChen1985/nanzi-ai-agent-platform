"""平台技能管理权限（``element:skills:admin``）的同步判定契约。

## 为什么需要这一层

「安装/创建到平台全局技能库」的调用点分散在三处：

* ``create_skills(scope="global")``（模型逐字写 SKILL.md）
* ``import_skill_from_sandbox(scope="global")``（整目录收录第三方技能包）
* ``GET /skills/gallery``（决定要不要下发 ``install_prompt_global``）

前两处是 **同步工具函数**，没法 ``await PermissionService.check_permission``；而三处
必须用**同一个口径**：页面入口按 ``element:skills:admin`` 判定，工具里却只认
``role == "admin"``，会造成「按钮看得见、执行被拒」或者说反过来的漏权。

这里提供进程内、带 TTL 的同步读缓存：会话启动时异步预热一次，工具侧同步读。
**未命中按无权限处理（fail-closed）**——与「禁用公共技能」那份缓存恰好相反，
因为这条判定对应的是写平台库，宁可少放行也不能多放行。
"""
from __future__ import annotations

import pytest

from app.services.ai.skills import platform_admin

pytestmark = pytest.mark.no_infrastructure

ADMIN_USER = {"id": 1, "role": "admin"}
# 现成 session 的替身：避免单测真的去建 AsyncSessionLocal 连库
_DB = object()
REGULAR_USER = {"id": 2, "role": "user"}


@pytest.fixture(autouse=True)
def _clean_cache():
    platform_admin.clear_platform_skill_admin_cache()
    yield
    platform_admin.clear_platform_skill_admin_cache()


# --- 同步判定 ---------------------------------------------------------------


def test_admin_role_is_allowed_without_any_cache():
    assert platform_admin.can_manage_platform_skills(ADMIN_USER) is True


def test_regular_user_is_denied_when_cache_is_cold():
    """fail-closed：没预热就等于没授权，绝不因「查不到」而放行。"""
    assert platform_admin.can_manage_platform_skills(REGULAR_USER) is False


def test_cached_grant_allows_non_admin_user():
    platform_admin.remember_platform_skill_admin(2, True)

    assert platform_admin.can_manage_platform_skills(REGULAR_USER) is True


def test_cached_revoke_denies_even_before_expiry():
    platform_admin.remember_platform_skill_admin(2, False)

    assert platform_admin.can_manage_platform_skills(REGULAR_USER) is False


def test_missing_identity_is_denied():
    assert platform_admin.can_manage_platform_skills(None) is False
    assert platform_admin.can_manage_platform_skills({}) is False


def test_cached_snapshot_distinguishes_cold_and_denied():
    """热路径只想在缓存缺失时预热；冷缓存、明确的 False、明确的 True 必须可区分。"""
    assert platform_admin.get_platform_skill_admin_cached(REGULAR_USER) is None

    platform_admin.remember_platform_skill_admin(2, False)
    assert platform_admin.get_platform_skill_admin_cached(REGULAR_USER) is False

    platform_admin.remember_platform_skill_admin(2, True)
    assert platform_admin.get_platform_skill_admin_cached(REGULAR_USER) is True
    assert platform_admin.get_platform_skill_admin_cached(ADMIN_USER) is True


def test_cache_entries_expire(monkeypatch):
    """缓存只是「最近一次异步查询结果」的副本，过期后必须回落到 fail-closed。"""
    platform_admin.remember_platform_skill_admin(2, True)
    assert platform_admin.can_manage_platform_skills(REGULAR_USER) is True

    # 把写入时刻往前推，超过 TTL
    monkeypatch.setattr(
        platform_admin,
        "_now",
        lambda: platform_admin.time.monotonic() + platform_admin.CACHE_TTL_SECONDS + 1,
    )
    assert platform_admin.can_manage_platform_skills(REGULAR_USER) is False


# --- 异步预热 ---------------------------------------------------------------


class _FakePermissionService:
    """替身：只记录入参并返回预设结果，不碰数据库。"""

    def __init__(self, db=None):
        self.db = db

    async def check_permission(self, user_id, resource_type, resource_id):  # noqa: D401
        _FakePermissionService.calls.append((user_id, resource_type, resource_id))
        return _FakePermissionService.granted


@pytest.fixture
def fake_permission_service(monkeypatch):
    _FakePermissionService.calls = []
    _FakePermissionService.granted = False
    monkeypatch.setattr(
        "app.services.permission_service.PermissionService", _FakePermissionService
    )
    return _FakePermissionService


@pytest.mark.asyncio
async def test_prime_records_grant_from_permission_service(fake_permission_service):
    fake_permission_service.granted = True

    allowed = await platform_admin.prime_platform_skill_admin(REGULAR_USER, db=_DB)

    assert allowed is True
    assert fake_permission_service.calls == [(2, "element", "element:skills:admin")]
    assert platform_admin.can_manage_platform_skills(REGULAR_USER) is True


@pytest.mark.asyncio
async def test_prime_records_denial(fake_permission_service):
    allowed = await platform_admin.prime_platform_skill_admin(REGULAR_USER, db=_DB)

    assert allowed is False
    assert platform_admin.can_manage_platform_skills(REGULAR_USER) is False


@pytest.mark.asyncio
async def test_prime_short_circuits_for_admin(fake_permission_service):
    """管理员不需要查库：与 require_permission 的 bypass 保持同一语义。"""
    allowed = await platform_admin.prime_platform_skill_admin(ADMIN_USER, db=_DB)

    assert allowed is True
    assert fake_permission_service.calls == []


@pytest.mark.asyncio
async def test_prime_failure_keeps_denying(monkeypatch):
    class _Boom:
        def __init__(self, db=None):
            pass

        async def check_permission(self, *args, **kwargs):
            raise RuntimeError("db down")

    monkeypatch.setattr("app.services.permission_service.PermissionService", _Boom)

    allowed = await platform_admin.prime_platform_skill_admin(REGULAR_USER, db=_DB)

    assert allowed is False
    assert platform_admin.can_manage_platform_skills(REGULAR_USER) is False


@pytest.mark.asyncio
async def test_clear_during_prime_discards_stale_grant(monkeypatch):
    """查库与撤权并发时，撤权后的旧 True 结果不能重新写回 60 秒缓存。"""
    import asyncio

    started = asyncio.Event()
    release = asyncio.Event()

    class _SlowPermissionService:
        def __init__(self, db=None):
            pass

        async def check_permission(self, *args, **kwargs):
            started.set()
            await release.wait()
            return True

    monkeypatch.setattr(
        "app.services.permission_service.PermissionService", _SlowPermissionService
    )

    task = asyncio.create_task(platform_admin.prime_platform_skill_admin(REGULAR_USER, db=_DB))
    await started.wait()
    platform_admin.clear_platform_skill_admin_cache()
    release.set()
    await task

    assert platform_admin.can_manage_platform_skills(REGULAR_USER) is False


@pytest.mark.asyncio
async def test_prime_without_identity_does_not_query(fake_permission_service):
    allowed = await platform_admin.prime_platform_skill_admin({}, db=_DB)

    assert allowed is False
    assert fake_permission_service.calls == []


@pytest.mark.asyncio
async def test_role_substring_admin_does_not_bypass_permission_check(fake_permission_service):
    """dept_admin / readonly_admin 等含 admin 子串的角色不能绕过权限校验。"""
    dept_admin = {"user_id": 88, "role": "dept_admin"}

    assert platform_admin.can_manage_platform_skills(dept_admin) is False
    allowed = await platform_admin.prime_platform_skill_admin(dept_admin, db=_DB)
    assert allowed is False
    assert fake_permission_service.calls == [(88, "element", "element:skills:admin")]


@pytest.mark.asyncio
async def test_cross_worker_version_bump_invalidates_platform_skill_admin_cache(fake_permission_service):
    from app.services.ai.skills import policy as skill_policy

    class _FakeRedis:
        def __init__(self):
            self.ver = 1

        async def get(self, key):
            return str(self.ver)

        async def incr(self, key):
            self.ver += 1
            return self.ver

    fake_redis = _FakeRedis()
    fake_permission_service.granted = True
    await skill_policy.sync_skill_access_cache_version(redis=fake_redis)
    await platform_admin.prime_platform_skill_admin(REGULAR_USER, db=_DB)
    assert platform_admin.can_manage_platform_skills(REGULAR_USER) is True

    # 模拟其他 Worker 撤权并递增 Redis 版本号
    fake_redis.ver = 2
    await skill_policy.sync_skill_access_cache_version(redis=fake_redis)
    assert platform_admin.get_platform_skill_admin_cached(REGULAR_USER) is None


@pytest.mark.asyncio
async def test_cold_start_version_bump_from_missing_key_invalidates_cached_admin(
    fake_permission_service, monkeypatch
):
    """Redis 初始无版本键（None -> "0"），冷启动写入缓存后首次见到版本 "1" 也必须清空。"""
    from app.services.ai.skills import policy as skill_policy

    monkeypatch.setattr(skill_policy, "_seen_skill_access_cache_version", None)

    class _FakeRedis:
        def __init__(self):
            self.ver = None

        async def get(self, key):
            return self.ver

    fake_redis = _FakeRedis()
    fake_permission_service.granted = True
    await skill_policy.sync_skill_access_cache_version(redis=fake_redis)
    await platform_admin.prime_platform_skill_admin(REGULAR_USER, db=_DB)
    assert platform_admin.can_manage_platform_skills(REGULAR_USER) is True

    # 另一 Worker 首次撤权，Redis 键从 None 变为 "1"
    fake_redis.ver = "1"
    await skill_policy.sync_skill_access_cache_version(redis=fake_redis)
    assert platform_admin.get_platform_skill_admin_cached(REGULAR_USER) is None
