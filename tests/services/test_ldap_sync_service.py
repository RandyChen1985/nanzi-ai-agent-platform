"""同步服务测试。

重点守两条：
  - refresh 绝不改角色/密码/状态/部门（否则一次同步能把管理员权限改没）
  - 保护账号与目录里不存在的账号不被「归位」动手
"""

import pytest
from sqlalchemy import delete, func, select

from app.core.orm import AsyncSessionLocal
from app.models.user import User
from app.services.auth_service import AuthService
from app.services.ldap_config import LdapConfig
from app.services.ldap_service import LdapUser
from app.services.ldap_sync_service import LdapSyncService

PREFIX = "ldaptest_sync_"


async def _cleanup():
    async with AsyncSessionLocal() as s:
        await s.execute(delete(User).where(User.user_name.like(f"{PREFIX}%")))
        await s.commit()


def _cfg(**kw):
    base = dict(
        enabled=True,
        server_url="ldaps://h:636",
        base_dn="OU=晋景新能,DC=x,DC=cn",
        bind_dn="CN=s,DC=x,DC=cn",
        bind_password="p",
    )
    base.update(kw)
    return LdapConfig(**base)


def _u(name, real=None, mail=None, dept=None):
    attrs = {"sAMAccountName": [name], "displayName": [real or name.upper()]}
    if mail:
        attrs["mail"] = [mail]
    if dept:
        attrs["department"] = [dept]
    return LdapUser(
        dn=f"CN={name},OU=研发部,OU=技术中心,OU=晋景新能,DC=x,DC=cn", attributes=attrs
    )


@pytest.fixture
def patch_env(monkeypatch):
    def _apply(users, cfg=None, *, truncated=False):
        resolved_cfg = cfg or _cfg()

        async def fake_load():
            return resolved_cfg

        async def fake_list(_cfg, limit=5000):
            return users, truncated

        monkeypatch.setattr("app.services.ldap_config.load_ldap_config", fake_load)
        monkeypatch.setattr(
            "app.services.ldap_sync_service.load_ldap_config", fake_load
        )
        monkeypatch.setattr(
            "app.services.ldap_sync_service.LdapService.list_users", fake_list
        )

    return _apply


@pytest.mark.asyncio
async def test_create_skips_protected_account(patch_env):
    await _cleanup()
    patch_env([_u("admin"), _u(f"{PREFIX}a")])

    result = await LdapSyncService.sync(create_names=["admin", f"{PREFIX}a"])
    assert result["created"] == 1
    assert any(
        item["user_name"] == "admin" and item["reason"] == "protected"
        for item in result["skipped"]
    )
    await _cleanup()


@pytest.mark.asyncio
async def test_refresh_does_not_touch_role_or_password(patch_env):
    await _cleanup()
    name = f"{PREFIX}b"
    await AuthService.generate_api_key(
        user_name=name, role="admin", status=1, auth_source="ldap",
        real_name="旧名字", password="pw-123456",
    )
    patch_env([_u(name, real="新名字")])

    result = await LdapSyncService.sync(refresh_names=[name])
    assert result["updated"] == 1

    async with AsyncSessionLocal() as s:
        user = (
            await s.execute(select(User).where(User.user_name == name))
        ).scalar_one()

    assert user.real_name == "新名字"
    assert user.role == "admin"            # 角色不动
    assert user.password_hash              # 密码不动
    assert user.status == 1                # 状态不动
    assert user.dept_code is None          # 部门挂靠不动
    await _cleanup()


@pytest.mark.asyncio
async def test_refresh_skips_when_no_change(patch_env):
    await _cleanup()
    name = f"{PREFIX}c"
    await AuthService.generate_api_key(
        user_name=name, role="user", status=1, auth_source="ldap",
        real_name="同名", email=f"{name}@example.invalid",
    )
    patch_env([_u(name, real="同名", mail=f"{name}@example.invalid")])

    # 第一次刷新会补上备注里的 OU 文本（建号时 remark 为空），所以算有变更
    first = await LdapSyncService.sync(refresh_names=[name])
    assert first["updated"] == 1

    # 第二次再同步必须完全幂等 —— 否则每天跑一遍就天天"更新 N 人"
    second = await LdapSyncService.sync(refresh_names=[name])
    assert second["updated"] == 0
    assert any(item["reason"] == "no_change" for item in second["skipped"])
    await _cleanup()


@pytest.mark.asyncio
async def test_retag_dry_run_does_not_write(patch_env):
    await _cleanup()
    name = f"{PREFIX}d"
    await AuthService.generate_api_key(
        user_name=name, role="user", status=1, auth_source="local"
    )
    patch_env([_u(name)])

    result = await LdapSyncService.retag_legacy(dry_run=True)
    assert name in result["would_tag"]
    assert result["tagged"] == 0

    async with AsyncSessionLocal() as s:
        user = (
            await s.execute(select(User).where(User.user_name == name))
        ).scalar_one()
    assert user.auth_source == "local"
    await _cleanup()


@pytest.mark.asyncio
async def test_retag_skips_protected_and_absent(patch_env):
    await _cleanup()
    inside = f"{PREFIX}e"
    outside = f"{PREFIX}external"
    await AuthService.generate_api_key(
        user_name=inside, role="user", status=1, auth_source="local"
    )
    await AuthService.generate_api_key(
        user_name=outside, role="user", status=1, auth_source="local"
    )
    patch_env([_u(inside)])

    result = await LdapSyncService.retag_legacy(dry_run=True)
    # skipped 只逐条列保护账号；「不在目录里」的人只计数（214 人时逐条会把响应撑到上千条）
    reasons = {item["user_name"]: item["reason"] for item in result["skipped"]}
    assert reasons.get("admin") == "protected"
    assert result["not_in_directory"] >= 1
    assert outside not in result["would_tag"]
    assert "admin" not in result["would_tag"]
    await _cleanup()


@pytest.mark.asyncio
async def test_retag_applies_when_not_dry_run(patch_env):
    await _cleanup()
    name = f"{PREFIX}f"
    await AuthService.generate_api_key(
        user_name=name, role="user", status=1, auth_source="local"
    )
    patch_env([_u(name)])

    result = await LdapSyncService.retag_legacy(dry_run=False)
    assert result["tagged"] >= 1

    async with AsyncSessionLocal() as s:
        user = (
            await s.execute(select(User).where(User.user_name == name))
        ).scalar_one()
    assert user.auth_source == "ldap"
    assert user.password_hash is None      # 本来就没有
    await _cleanup()


@pytest.mark.asyncio
async def test_create_names_none_means_full_directory(patch_env):
    """None = 该侧全量。定时任务 scope=both 传的就是 None。

    曾经的 bug：条件写成 `is not None or == []`，None 反而被跳过，
    定时同步永远不建新人；而 [] 又被 `or None` 翻成全量，方向正好反了。
    """
    await _cleanup()
    patch_env([_u(f"{PREFIX}g1"), _u(f"{PREFIX}g2")])

    result = await LdapSyncService.sync(create_names=None, refresh_names=[])
    assert result["created"] == 2
    await _cleanup()


@pytest.mark.asyncio
async def test_empty_create_names_processes_nothing(patch_env):
    """[] = 该侧不处理。refresh_only 的定时任务就是 create_names=[]。"""
    await _cleanup()
    patch_env([_u(f"{PREFIX}h1")])

    result = await LdapSyncService.sync(create_names=[], refresh_names=None)
    assert result["created"] == 0
    async with AsyncSessionLocal() as s:
        row = (await s.execute(select(User).where(User.user_name == f"{PREFIX}h1"))).scalar_one_or_none()
    assert row is None
    await _cleanup()


@pytest.mark.asyncio
async def test_create_side_only_does_not_touch_other_side(patch_env):
    """只给 create_names 时，refresh 侧必须是「不处理」，不能变成全量。

    手动同步（/ldap-sync mode=create）只勾 1 个人时，端点若省略 refresh_names
    （= None = 该侧全量），整个目录都会被拉进 targets 并建号 ——
    勾 1 个人建出全公司账号。
    """
    await _cleanup()
    patch_env([_u(f"{PREFIX}one"), _u(f"{PREFIX}two"), _u(f"{PREFIX}three")])

    result = await LdapSyncService.sync(create_names=[f"{PREFIX}one"], refresh_names=[])
    assert result["created"] == 1

    async with AsyncSessionLocal() as s:
        rows = (
            await s.execute(
                select(User.user_name).where(User.user_name.like(f"{PREFIX}%"))
            )
        ).scalars().all()
    assert rows == [f"{PREFIX}one"], f"只应建 1 个账号，实际建了 {rows}"
    await _cleanup()


@pytest.mark.asyncio
async def test_refresh_side_only_never_creates(patch_env):
    """只给 refresh_names 时，create 侧必须是「不处理」—— 仅更新资料绝不建号。"""
    await _cleanup()
    patch_env([_u(f"{PREFIX}r1"), _u(f"{PREFIX}r2")])

    result = await LdapSyncService.sync(create_names=[], refresh_names=[f"{PREFIX}r1"])
    assert result["created"] == 0

    async with AsyncSessionLocal() as s:
        count = (
            await s.execute(
                select(func.count()).select_from(User).where(User.user_name.like(f"{PREFIX}%"))
            )
        ).scalar()
    assert count == 0
    await _cleanup()


@pytest.mark.asyncio
async def test_empty_targets_reports_unmappable_user_name(patch_env):
    """目录里有人、但一个都没映射出登录名 → 必须显式说明原因。

    曾经的现象：界面上字段映射选了 uid（还没保存），库里还是 sAMAccountName，
    同步跑的是旧配置 → 所有 user_name 都是空 → targets 为空 →
    返回「created=0, updated=0, skipped=[], failed=[]」，看起来像「同步成功、没人需要同步」。
    """
    await _cleanup()
    # 目录条目只有 uid（OpenLDAP 常见），而默认映射找的是 sAMAccountName
    openldap_user = LdapUser(
        dn=f"uid={PREFIX}nomap,ou=users,dc=x,dc=cn",
        attributes={"uid": [f"{PREFIX}nomap"], "displayName": ["NO MAP"], "mail": ["n@x.cn"]},
    )
    patch_env([openldap_user])

    result = await LdapSyncService.sync(create_names=[f"{PREFIX}nomap"], refresh_names=[])

    codes = [w["code"] for w in result.get("warnings", [])]
    assert "no_mappable_user_name" in codes, result
    await _cleanup()


@pytest.mark.asyncio
async def test_refresh_keeps_manual_remark(patch_env):
    """管理员手写的备注不能被同步冲掉。

    remark 默认映射到 DN 解析出的 OU 路径（`LDAP Sync: ...`）。无条件覆盖会把
    「外包人员，2026-12 到期」这种手工备注冲掉；完全不覆盖又会让 OU 变更同步不过来。
    策略：本地备注为空、或以 `LDAP Sync` 开头时才写。
    """
    await _cleanup()
    name = f"{PREFIX}manual"
    await AuthService.generate_api_key(
        user_name=name, role="user", status=1, auth_source="ldap",
        remark="外包人员，2026-12 到期",
    )
    patch_env([_u(name)])

    await LdapSyncService.sync(create_names=[], refresh_names=[name])

    async with AsyncSessionLocal() as s:
        user = (
            await s.execute(select(User).where(User.user_name == name))
        ).scalar_one()
    assert user.remark == "外包人员，2026-12 到期"
    await _cleanup()


@pytest.mark.asyncio
async def test_refresh_updates_sync_written_remark(patch_env):
    """同步自己写的备注要能跟着 OU 变化更新。"""
    await _cleanup()
    name = f"{PREFIX}syncrm"
    await AuthService.generate_api_key(
        user_name=name, role="user", status=1, auth_source="ldap",
        remark="LDAP Sync: 旧部门",
    )
    patch_env([_u(name)])

    await LdapSyncService.sync(create_names=[], refresh_names=[name])

    async with AsyncSessionLocal() as s:
        user = (
            await s.execute(select(User).where(User.user_name == name))
        ).scalar_one()
    assert user.remark.startswith("LDAP Sync:")
    assert user.remark != "LDAP Sync: 旧部门"
    await _cleanup()


@pytest.mark.asyncio
async def test_named_sync_reports_truncated_when_directory_hits_limit(patch_env):
    """按名单同步时目录拉取达上限也必须标 truncated。

    之前只有「两侧全量」分支检查 5000 上限；手动勾选名单走的是另一条分支，
    目录超过上限时名单里排在 5000 之后的人会被静默漏掉。
    """
    await _cleanup()
    patch_env([_u(f"{PREFIX}bulk0")], truncated=True)

    result = await LdapSyncService.sync(
        create_names=[f"{PREFIX}not_in_first_page"], refresh_names=[]
    )

    assert result["truncated"] is True
    await _cleanup()


@pytest.mark.asyncio
async def test_named_sync_not_truncated_when_directory_complete(patch_env):
    """目录未被截断时不能误报：truncated 取决于目录返回是否还有下一页。"""
    await _cleanup()
    patch_env([_u(f"{PREFIX}bulk0")], truncated=False)

    result = await LdapSyncService.sync(
        create_names=[f"{PREFIX}not_in_first_page"], refresh_names=[]
    )

    assert result["truncated"] is False
    await _cleanup()


@pytest.mark.asyncio
async def test_retag_reports_truncated_when_directory_hits_limit(patch_env):
    """存量归位同样依赖目录列表，超上限要显式报 truncated。"""
    await _cleanup()
    patch_env([_u(f"{PREFIX}bulk0")], truncated=True)

    result = await LdapSyncService.retag_legacy(dry_run=True)

    assert result["truncated"] is True
    await _cleanup()


@pytest.mark.asyncio
async def test_retag_not_truncated_when_directory_complete(patch_env):
    await _cleanup()
    patch_env([_u(f"{PREFIX}bulk0")], truncated=False)

    result = await LdapSyncService.retag_legacy(dry_run=True)

    assert result["truncated"] is False
    await _cleanup()


def test_sync_detail_keeps_truncated_flag():
    """截断标记要落进同步日志明细，否则定时同步没有任何可观测出口。"""
    from app.services.ldap_sync_service import _sync_detail_of

    detail = _sync_detail_of(
        {"truncated": True, "failed": [], "skipped": [], "warnings": []}
    )
    assert detail is not None
    assert detail["truncated"] is True

    assert _sync_detail_of(
        {"truncated": False, "failed": [], "skipped": [], "warnings": []}
    ) is None


@pytest.mark.asyncio
async def test_truncated_sync_records_detail_in_sync_log(patch_env, monkeypatch):
    """同步截断时 SyncLogService.record 的 detail 必须带 truncated=True。"""
    captured: dict = {}

    async def fake_record(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(
        "app.services.ldap_sync_service.SyncLogService.record", fake_record
    )
    patch_env([_u(f"{PREFIX}bulk0")], truncated=True)

    await LdapSyncService.sync(
        create_names=[f"{PREFIX}not_in_first_page"], refresh_names=[]
    )

    assert captured.get("detail") is not None
    assert captured["detail"]["truncated"] is True
