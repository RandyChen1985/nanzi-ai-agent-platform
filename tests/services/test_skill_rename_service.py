"""技能重命名的行为测试。

重命名 = 目录改名 + **三处引用同步**。只改目录会得到「技能还在，但智能体挂不上、
会话里的 chip 指向不存在的 ID、发布记录变成源已不存在的孤儿」这种静默断链，
所以这里既验证拒绝条件，也验证同步编排与报告内容。
"""
from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

import app.models.user  # noqa: F401 - 独立离线跑时补齐 Role->User ORM mapper 注册
from app.services import skill_rename_service as svc
from app.services.conversation_resource_service import ConversationResourceService

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture
def skill_tree(tmp_path):
    root = tmp_path / "skills"
    (root / "old-skill").mkdir(parents=True)
    (root / "old-skill" / "SKILL.md").write_text("# 旧技能\n", encoding="utf-8")
    (root / "old-skill" / "run.py").write_text("print(1)\n", encoding="utf-8")
    (root / "taken").mkdir()
    (root / "taken" / "SKILL.md").write_text("# 已存在\n", encoding="utf-8")
    return root


# ---------------------------------------------------------------------------
# ID 校验
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("bad", ["", "   ", "中文技能", "with space", "a/b", "a.b", "a" * 129])
def test_rejects_invalid_new_id(bad):
    with pytest.raises(svc.SkillRenameError):
        svc.validate_new_skill_id(bad)


@pytest.mark.parametrize("reserved", sorted(svc.RESERVED_SKILL_IDS))
def test_rejects_reserved_new_id(reserved):
    """保留字会被 /skills 下更早注册的字面路由遮蔽。"""
    with pytest.raises(svc.SkillRenameError):
        svc.validate_new_skill_id(reserved)


def test_accepts_valid_new_id():
    assert svc.validate_new_skill_id("  new-skill_2  ") == "new-skill_2"


# ---------------------------------------------------------------------------
# 目录改名
# ---------------------------------------------------------------------------
def test_rename_directory_moves_content(skill_tree):
    new_dir = svc.rename_skill_directory(
        str(skill_tree / "old-skill"), new_skill_id="new-skill"
    )
    assert new_dir == str(skill_tree / "new-skill")
    assert (skill_tree / "new-skill" / "SKILL.md").read_text(encoding="utf-8") == "# 旧技能\n"
    assert (skill_tree / "new-skill" / "run.py").is_file()
    assert not (skill_tree / "old-skill").exists()


def test_rename_directory_refuses_existing_target(skill_tree):
    with pytest.raises(svc.SkillRenameError, match="已被占用"):
        svc.rename_skill_directory(str(skill_tree / "old-skill"), new_skill_id="taken")
    # 两个技能都必须原样保留
    assert (skill_tree / "old-skill" / "SKILL.md").is_file()
    assert (skill_tree / "taken" / "SKILL.md").read_text(encoding="utf-8") == "# 已存在\n"


def test_rename_directory_refuses_same_id(skill_tree):
    with pytest.raises(svc.SkillRenameError, match="相同"):
        svc.rename_skill_directory(str(skill_tree / "old-skill"), new_skill_id="old-skill")


def test_rename_directory_refuses_non_skill_dir(skill_tree):
    (skill_tree / "not-a-skill").mkdir()
    with pytest.raises(svc.SkillRenameError, match="SKILL.md"):
        svc.rename_skill_directory(str(skill_tree / "not-a-skill"), new_skill_id="moved")


def test_rename_directory_refuses_missing_source(tmp_path):
    with pytest.raises(svc.SkillRenameError, match="不存在"):
        svc.rename_skill_directory(str(tmp_path / "nope"), new_skill_id="anything")


# ---------------------------------------------------------------------------
# 引用同步
# ---------------------------------------------------------------------------
class _FakeRedis:
    """最小 Redis 替身：支持 scan/get/set，并记录每次写入的 TTL。"""

    def __init__(self, store):
        self.store = store
        self.ttls = []

    async def scan(self, cursor=0, match=None, count=200):
        return 0, list(self.store.keys())

    async def get(self, key):
        return self.store.get(key)

    async def set(self, key, value, ex=None):
        self.store[key] = value
        self.ttls.append(ex)


@pytest.mark.asyncio
async def test_sync_conversation_mounts_rewrites_skill_ids(monkeypatch):
    """会话挂载列表里的技能 ID 必须被改写，其它字段保持不变。"""
    store = {
        "conversation:1:c1:resource_scope_v1": json.dumps(
            {
                "project_name": "p",
                "skills": [
                    {"id": "old-skill", "name": "旧", "scope": "global"},
                    {"id": "other", "name": "别的", "scope": "global"},
                ],
            }
        ),
        "conversation:1:c2:resource_scope_v1": json.dumps({"skills": [{"id": "other"}]}),
    }
    fake = _FakeRedis(store)
    monkeypatch.setattr(
        "app.services.conversation_resource_service.get_redis", AsyncMock(return_value=fake)
    )

    updated = await svc.sync_conversation_mounts(old_skill_id="old-skill", new_skill_id="new-skill")

    assert updated == 1
    c1 = json.loads(store["conversation:1:c1:resource_scope_v1"])
    assert [item["id"] for item in c1["skills"]] == ["new-skill", "other"]
    assert c1["project_name"] == "p", "改写技能列表不能顺手丢掉范围里的其它字段"
    # 不相关的会话不应被改写
    assert json.loads(store["conversation:1:c2:resource_scope_v1"]) == {
        "skills": [{"id": "other"}]
    }


@pytest.mark.asyncio
async def test_sync_conversation_mounts_keeps_thirty_day_ttl(monkeypatch):
    """写回会话范围必须带 30 天 TTL。

    真实缺陷：重命名链路自己写了一份 `redis.set(key, value)` 不带 `ex`，把
    ConversationResourceService.replace 写入的 30 天有效期抹成了**永不过期**——键再也
    不会被回收，而且产品语义（会话范围的存活时间）被悄悄改掉。
    """
    store = {
        "conversation:1:c1:resource_scope_v1": json.dumps(
            {"skills": [{"id": "old-skill", "scope": "global"}]}
        )
    }
    fake = _FakeRedis(store)
    monkeypatch.setattr(
        "app.services.conversation_resource_service.get_redis", AsyncMock(return_value=fake)
    )

    await svc.sync_conversation_mounts(old_skill_id="old-skill", new_skill_id="new-skill")

    assert fake.ttls == [ConversationResourceService.TTL_SECONDS]
    assert ConversationResourceService.TTL_SECONDS == 2592000


@pytest.mark.asyncio
async def test_remove_conversation_mounts_drops_skill_and_keeps_ttl(monkeypatch):
    """删除/下架路径：挂载项被移除（而不是改名），写回同样带 TTL。"""
    store = {
        "conversation:1:c1:resource_scope_v1": json.dumps(
            {
                "skills": [
                    {"id": "gone-skill", "scope": "global"},
                    {"id": "keep", "scope": "global"},
                ]
            }
        )
    }
    fake = _FakeRedis(store)
    monkeypatch.setattr(
        "app.services.conversation_resource_service.get_redis", AsyncMock(return_value=fake)
    )

    updated = await svc.remove_conversation_mounts(skill_id="gone-skill", scope="global")

    assert updated == 1
    assert [item["id"] for item in json.loads(store["conversation:1:c1:resource_scope_v1"])["skills"]] == ["keep"]
    assert fake.ttls == [ConversationResourceService.TTL_SECONDS]


@pytest.mark.asyncio
async def test_mount_rewrite_respects_scope(monkeypatch):
    """同名个人技能与公共技能并存时，只动指定 scope 的那一条。

    个人技能重命名若顺手改掉公共技能的同名挂载，用户会在会话里拿到一个
    「名字对、内容不对」的技能。
    """
    store = {
        "conversation:1:c1:resource_scope_v1": json.dumps(
            {
                "skills": [
                    {"id": "same", "scope": "personal"},
                    {"id": "same", "scope": "global"},
                ]
            }
        )
    }
    fake = _FakeRedis(store)
    monkeypatch.setattr(
        "app.services.conversation_resource_service.get_redis", AsyncMock(return_value=fake)
    )

    await svc.sync_conversation_mounts(
        old_skill_id="same", new_skill_id="renamed", scope="personal"
    )

    items = json.loads(store["conversation:1:c1:resource_scope_v1"])["skills"]
    assert [(item["id"], item["scope"]) for item in items] == [
        ("renamed", "personal"),
        ("same", "global"),
    ]


@pytest.mark.asyncio
async def test_sync_conversation_mounts_survives_redis_failure(monkeypatch):
    """Redis 不可用不能让重命名失败：目录已经改好了。"""
    monkeypatch.setattr(
        "app.services.conversation_resource_service.get_redis",
        AsyncMock(side_effect=RuntimeError("redis down")),
    )
    assert await svc.sync_conversation_mounts(old_skill_id="a", new_skill_id="b") == 0


# ---------------------------------------------------------------------------
# 智能体白名单同步（ai_agent_versions.skills）
# ---------------------------------------------------------------------------
class _FakeScalars:
    def __init__(self, rows):
        self._rows = list(rows)

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None


class _FakeResult:
    def __init__(self, rows):
        self._rows = list(rows)

    def scalars(self):
        return _FakeScalars(self._rows)

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None


class _FakeDbSession:
    """只支持本项目用到的 execute/commit 的最小会话替身（不连真库）。"""

    def __init__(self, *results):
        self._results = list(results)
        self.commits = 0

    async def execute(self, *_args, **_kwargs):
        return self._results.pop(0) if self._results else _FakeResult([])

    async def commit(self):
        self.commits += 1


class _SyncSessionAdapter:
    """把同步 SQLAlchemy Session 包成仅含 execute/commit 的异步会话（SQLite 行为测试用）。"""

    def __init__(self, sync_session):
        self._session = sync_session

    async def execute(self, *args, **kwargs):
        return self._session.execute(*args, **kwargs)

    async def commit(self):
        self._session.commit()


def _agent_version(agent_id: str, skills, status: str = "DRAFT"):
    from app.models.agent import AIAgentVersion

    return AIAgentVersion(
        id=f"version-{agent_id}",
        agent_id=agent_id,
        version_number=1,
        system_prompt="p",
        skills=skills,
        status=status,
    )


@pytest.mark.asyncio
async def test_sync_agent_bindings_rewrites_json_whitelist():
    """白名单在 ai_agent_versions.skills（不是 ai_agents），并且必须整体赋值。"""
    version = _agent_version("agent-1", ["old-skill", "other"])
    session = _FakeDbSession(_FakeResult([version]))

    changed = await svc.sync_agent_bindings(
        session, old_skill_id="old-skill", new_skill_id="new-skill"
    )

    assert changed == ["agent-1"]
    assert version.skills == ["new-skill", "other"]


@pytest.mark.asyncio
async def test_remove_agent_skill_bindings_drops_deleted_skill():
    """删除/下架公共技能时，白名单里的该技能必须被移除。"""
    hit = _agent_version("agent-1", ["gone", "keep"])
    miss = _agent_version("agent-2", ["keep"])
    session = _FakeDbSession(_FakeResult([hit, miss]))

    changed = await svc.remove_agent_skill_bindings(session, skill_id="gone")

    assert changed == ["agent-1"]
    assert hit.skills == ["keep"]
    assert miss.skills == ["keep"]


# ---------------------------------------------------------------------------
# 编排与报告
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_rename_skill_syncs_personal_publications(skill_tree, monkeypatch):
    lineage = AsyncMock(return_value=3)
    mounts = AsyncMock(return_value=5)
    monkeypatch.setattr(svc, "sync_publication_lineage", lineage)
    monkeypatch.setattr(svc, "sync_conversation_mounts", mounts)
    monkeypatch.setattr(
        "app.services.skill_env_binding_service.rename_skill_secret_bindings",
        AsyncMock(return_value=0),
    )

    report = await svc.rename_skill(
        AsyncMock(),
        current_dir=str(skill_tree / "old-skill"),
        old_skill_id="old-skill",
        new_skill_id="new-skill",
        scope="personal",
        actor={"user_id": 7},
    )

    assert report["skill_id"] == "new-skill"
    assert report["previous_skill_id"] == "old-skill"
    assert report["synced"]["publications"] == 3
    assert report["synced"]["conversations"] == 5
    assert report["warnings"] == []
    assert (skill_tree / "new-skill" / "SKILL.md").is_file()
    lineage.assert_awaited_once()
    # 个人技能只改自己的发布谱系：作者边界必须一路传到 SQL 层
    assert lineage.await_args.kwargs["owner_id"] == 7
    # 个人技能不该去动智能体白名单（个人技能不参与公共技能白名单）
    assert "agents" not in report["synced"]


@pytest.mark.asyncio
async def test_rename_skill_syncs_agent_bindings_for_global(skill_tree, monkeypatch):
    bindings = AsyncMock(return_value=["agent-1"])
    lineage = AsyncMock(return_value=1)
    mounts = AsyncMock(return_value=0)
    monkeypatch.setattr(svc, "sync_agent_bindings", bindings)
    monkeypatch.setattr(svc, "sync_publication_lineage", lineage)
    monkeypatch.setattr(svc, "sync_forbidden_skill_permissions", AsyncMock(return_value=0))
    monkeypatch.setattr(svc, "sync_conversation_mounts", mounts)
    monkeypatch.setattr(
        "app.services.skill_env_binding_service.rename_skill_secret_bindings",
        AsyncMock(return_value=0),
    )

    report = await svc.rename_skill(
        AsyncMock(),
        current_dir=str(skill_tree / "old-skill"),
        old_skill_id="old-skill",
        new_skill_id="new-skill",
        scope="global",
    )

    assert report["synced"]["agents"] == ["agent-1"]
    bindings.assert_awaited_once()
    # 平台技能改名同样要重映射发布谱系里的 platform_skill_id
    assert report["synced"]["publications"] == 1
    assert lineage.await_args.kwargs["scope"] == "global"


@pytest.mark.asyncio
async def test_rename_skill_reports_warning_when_sync_fails(skill_tree, monkeypatch):
    """引用同步失败不回滚目录改名，但必须如实警告，不能假装成功了。"""
    monkeypatch.setattr(
        svc, "sync_publication_lineage", AsyncMock(side_effect=RuntimeError("db down"))
    )
    monkeypatch.setattr(svc, "sync_conversation_mounts", AsyncMock(return_value=0))
    monkeypatch.setattr(
        "app.services.skill_env_binding_service.rename_skill_secret_bindings",
        AsyncMock(return_value=0),
    )

    report = await svc.rename_skill(
        AsyncMock(),
        current_dir=str(skill_tree / "old-skill"),
        old_skill_id="old-skill",
        new_skill_id="new-skill",
        scope="personal",
    )

    assert report["warnings"], "同步失败必须出现在 warnings 里"
    # 目录改名依然生效
    assert (skill_tree / "new-skill" / "SKILL.md").is_file()
    assert not (skill_tree / "old-skill").exists()


@pytest.mark.asyncio
async def test_rename_skill_rejects_taken_id_before_touching_disk(skill_tree):
    with pytest.raises(svc.SkillRenameError):
        await svc.rename_skill(
            AsyncMock(),
            current_dir=str(skill_tree / "old-skill"),
            old_skill_id="old-skill",
            new_skill_id="taken",
            scope="personal",
        )
    assert (skill_tree / "old-skill" / "SKILL.md").is_file()


# ---------------------------------------------------------------------------
# 发布谱系：两个 scope 各自要改的字段
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_sync_publication_lineage_remaps_platform_skill_id_for_global():
    """平台技能改名必须把 platform_skill_id（+ 已物化目录记录）一起改。

    不改的话老发布记录指向一个不存在的技能：审核端「已发布」的技能点不开，下架/删除还会
    拿着旧 ID 去删一个不存在的目录（真目录反而留下来）。
    """
    from app.models.skill_publication import SkillPublication, SkillPublicationVersion

    publication = SkillPublication(
        id="publication-1",
        platform_skill_id="old-skill",
        source_user_id=7,
        source_personal_skill_id="demo",
        name="demo",
        status="PUBLISHED",
    )
    version = SkillPublicationVersion(
        id="version-1",
        publication_id="publication-1",
        version_number=1,
        status="APPROVED",
        snapshot_path="/snapshots/publication-1/v1",
        content_sha256="0" * 64,
        submitted_by=7,
        materialized_path="/skills/old-skill",
    )
    session = _FakeDbSession(_FakeResult([publication]), _FakeResult([version]))

    count = await svc.sync_publication_lineage(
        session, old_skill_id="old-skill", new_skill_id="new-skill", scope="global"
    )

    assert count == 1
    assert publication.platform_skill_id == "new-skill"
    assert publication.source_personal_skill_id == "demo", "平台技能改名不该动来源个人技能 ID"
    assert version.materialized_path == "/skills/new-skill"
    assert session.commits == 1


@pytest.mark.asyncio
async def test_sync_publication_lineage_only_touches_source_for_personal():
    """个人技能改名只改来源个人技能 ID，不能误改平台技能 ID。"""
    from app.models.skill_publication import SkillPublication

    publication = SkillPublication(
        id="publication-1",
        platform_skill_id="public-demo-12345678",
        source_user_id=7,
        source_personal_skill_id="old-skill",
        name="demo",
        status="PUBLISHED",
    )
    session = _FakeDbSession(_FakeResult([publication]))

    count = await svc.sync_publication_lineage(
        session,
        old_skill_id="old-skill",
        new_skill_id="new-skill",
        scope="personal",
        owner_id=7,
    )

    assert count == 1
    assert publication.source_personal_skill_id == "new-skill"
    assert publication.platform_skill_id == "public-demo-12345678"


class _StatementCaptureSession(_FakeDbSession):
    """记录 execute 收到的语句，用来断言 SQL 里真的带了作者边界。"""

    def __init__(self, *results):
        super().__init__(*results)
        self.statements = []

    async def execute(self, statement, *args, **kwargs):
        self.statements.append(statement)
        return await super().execute(statement, *args, **kwargs)


@pytest.mark.asyncio
async def test_sync_publication_lineage_scopes_personal_query_to_owner():
    """★ 个人技能谱系同步必须带 ``source_user_id`` 边界。

    个人技能 ID 只是用户自己的命名空间：用户 A 与 B 都可能有 ``demo``。只按
    ``source_personal_skill_id`` 全表改名时，A 重命名自己的技能会把 B 的发布记录
    改成 A 的新 ID（B 的技能实际还叫旧名），B 的谱系随之中断。
    """
    from app.models.skill_publication import SkillPublication

    publication = SkillPublication(
        id="publication-1",
        platform_skill_id="public-demo-12345678",
        source_user_id=7,
        source_personal_skill_id="old-skill",
        name="demo",
        status="PUBLISHED",
    )
    session = _StatementCaptureSession(_FakeResult([publication]))

    count = await svc.sync_publication_lineage(
        session,
        old_skill_id="old-skill",
        new_skill_id="new-skill",
        scope="personal",
        owner_id="7",
    )

    assert count == 1
    sql = str(session.statements[0].compile(compile_kwargs={"literal_binds": True}))
    assert "source_personal_skill_id" in sql
    assert "source_user_id" in sql, f"个人谱系查询缺少作者边界：{sql}"
    assert "= 7" in sql


@pytest.mark.asyncio
async def test_sync_publication_lineage_without_owner_touches_nothing():
    """拿不到作者时宁可不改：全表改名是跨用户数据污染，比一处未同步严重得多。"""
    session = _StatementCaptureSession(_FakeResult([]))

    count = await svc.sync_publication_lineage(
        session, old_skill_id="old-skill", new_skill_id="new-skill", scope="personal"
    )

    assert count == 0
    assert session.statements == [], "没有作者边界就不能发查询"
    assert session.commits == 0


# ---------------------------------------------------------------------------
# 删除/下架后的引用清理
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_remove_skill_references_cleans_all_three_places(monkeypatch):
    """删除公共技能：白名单 + 会话挂载 + 发布血缘三处都要动，并如实回报。"""
    bindings = AsyncMock(return_value=["agent-1"])
    mounts = AsyncMock(return_value=2)
    revoked = AsyncMock(return_value=1)
    monkeypatch.setattr(svc, "remove_agent_skill_bindings", bindings)
    monkeypatch.setattr(svc, "remove_conversation_mounts", mounts)
    monkeypatch.setattr(
        "app.services.skill_publication_service.mark_platform_skill_publications_revoked", revoked
    )

    report = await svc.remove_skill_references(
        _FakeDbSession(), skill_id="public-demo-12345678", scope="global", actor={"user_id": 1}
    )

    assert report["synced"] == {
        "agents": ["agent-1"],
        "publications": 1,
        "secret_bindings": 0,
        "conversations": 2,
    }
    assert report["warnings"] == []
    # 平台技能必须扫全库，因此**不能**带用户边界（owner_id=None）
    mounts.assert_awaited_once_with(
        skill_id="public-demo-12345678", scope="global", owner_id=None
    )


@pytest.mark.asyncio
async def test_remove_skill_references_never_silently_succeeds(monkeypatch):
    """同步失败必须进 warnings；没有数据库会话时也不能假装同步成功。"""
    monkeypatch.setattr(
        svc, "remove_agent_skill_bindings", AsyncMock(side_effect=RuntimeError("db down"))
    )
    monkeypatch.setattr(
        "app.services.skill_publication_service.mark_platform_skill_publications_revoked",
        AsyncMock(side_effect=RuntimeError("db down")),
    )
    monkeypatch.setattr(svc, "remove_conversation_mounts", AsyncMock(return_value=0))

    report = await svc.remove_skill_references(
        _FakeDbSession(), skill_id="public-demo-12345678", scope="global"
    )
    assert len(report["warnings"]) == 2

    no_session = await svc.remove_skill_references(None, skill_id="public-demo-12345678", scope="global")
    assert no_session["warnings"], "没有会话时必须提示未同步，而不是静默成功"
    assert no_session["synced"].get("agents") is None


@pytest.mark.asyncio
async def test_remove_skill_references_personal_warns_about_live_platform_copy(monkeypatch):
    """删除个人技能不会替用户下架平台副本，但必须明确提示。"""
    monkeypatch.setattr(svc, "remove_conversation_mounts", AsyncMock(return_value=0))
    monkeypatch.setattr(
        "app.services.skill_publication_service.list_active_platform_skills_for_personal_skill",
        AsyncMock(return_value=["public-demo-12345678"]),
    )

    report = await svc.remove_skill_references(
        _FakeDbSession(), skill_id="demo", scope="personal", actor={"user_id": 7}
    )

    assert any("public-demo-12345678" in item for item in report["warnings"])


# ---------------------------------------------------------------------------
# 审查回归（第四轮 review）：改名必须同步「禁用技能」权限行
# ---------------------------------------------------------------------------


class _RowcountSession:
    """支持先 select 行再 update 的最简会话替身。"""

    def __init__(self, rowcount: int = 1, rows=None):
        self._rowcount = rowcount
        self._rows = list(rows or [])
        self.statements = []
        self.commits = 0

    async def execute(self, statement, *_args, **_kwargs):
        self.statements.append(statement)
        if getattr(statement, "is_select", False):
            return _RowsResult(self._rows)
        return _RowcountResult(self._rowcount)

    async def commit(self):
        self.commits += 1


class _RowcountResult:
    def __init__(self, rowcount: int):
        self.rowcount = rowcount


class _RowsResult:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)


@pytest.mark.asyncio
async def test_sync_forbidden_skill_permissions_rewrites_id():
    """★ 平台技能改名必须把 ``forbidden_skill`` 权限行的 resource_id 一起改。

    不改就是**权限旁路**：管理员禁用了某平台技能，把它改个名字，禁用规则静默失配，
    同一个技能换个 ID 立刻对所有人重新可用（fail-open），运行时的 ``skill_paths``
    与令牌也随之把它当作可用技能。
    """
    session = _RowcountSession(
        rowcount=3,
        rows=[
            ("perm-1", "public-demo-12345678"),
            ("perm-2", " public-demo-12345678 "),
            ("perm-3", "PUBLIC-DEMO-12345678"),
        ],
    )

    changed = await svc.sync_forbidden_skill_permissions(
        session, old_skill_id="public-demo-12345678", new_skill_id="public-demo-abcdef01"
    )

    assert changed == 3
    assert session.commits == 1, "改完要落库"
    assert len(session.statements) == 2
    select_sql = str(
        session.statements[0].compile(compile_kwargs={"literal_binds": True})
    )
    assert "forbidden_skill" in select_sql
    update_statement = session.statements[1]
    assert update_statement.table.name == "ai_agent_resource_permissions"
    sql = str(update_statement.compile(compile_kwargs={"literal_binds": True}))
    assert "public-demo-abcdef01" in sql
    assert "perm-1" in sql and "perm-2" in sql and "perm-3" in sql


@pytest.mark.asyncio
async def test_sync_forbidden_skill_permissions_is_quiet_when_nothing_to_change():
    """没有匹配行时不要空提交（改名主流程还要继续做别的同步）。"""
    session = _RowcountSession(rows=[("perm-1", "other-skill")], rowcount=0)

    changed = await svc.sync_forbidden_skill_permissions(
        session, old_skill_id="public-demo-12345678", new_skill_id="public-demo-abcdef01"
    )

    assert changed == 0
    assert session.commits == 0
    assert len(session.statements) == 1, "无匹配时不应发 update"


@pytest.mark.asyncio
async def test_sync_forbidden_skill_permissions_matches_with_python_strip_casefold():
    """运行时 strip().casefold() 会去掉 tab/换行；SQL lower(trim()) 只去空格会漏改。"""
    from sqlalchemy.dialects import postgresql

    session = _RowcountSession(
        rows=[
            ("perm-tab", "\tPublic-Demo\n"),
            ("perm-other", "other-skill"),
        ],
        rowcount=1,
    )
    changed = await svc.sync_forbidden_skill_permissions(
        session, old_skill_id="Public-Demo", new_skill_id="new-demo"
    )

    assert changed == 1
    assert len(session.statements) == 2
    update_sql = str(
        session.statements[1].compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "perm-tab" in update_sql
    assert "perm-other" not in update_sql


@pytest.mark.asyncio
async def test_rename_skill_reports_permission_sync(skill_tree, monkeypatch):
    """平台技能改名把权限行同步结果回报给调用方；失败也要如实警告而不是静默成功。"""
    calls = []

    async def fake_sync(session, *, old_skill_id, new_skill_id):
        calls.append((old_skill_id, new_skill_id))
        return 2

    monkeypatch.setattr(svc, "sync_agent_bindings", AsyncMock(return_value=[]))
    monkeypatch.setattr(svc, "sync_publication_lineage", AsyncMock(return_value=0))
    monkeypatch.setattr(svc, "sync_forbidden_skill_permissions", fake_sync)
    monkeypatch.setattr(
        "app.services.skill_rename_service.ConversationResourceService.rewrite_skill_mounts",
        AsyncMock(return_value=0),
    )
    monkeypatch.setattr(
        "app.services.skill_env_binding_service.rename_skill_secret_bindings",
        AsyncMock(return_value=0),
    )

    report = await svc.rename_skill(
        AsyncMock(),
        current_dir=str(skill_tree / "old-skill"),
        old_skill_id="old-skill",
        new_skill_id="new-skill",
        scope="global",
    )

    assert calls == [("old-skill", "new-skill")]
    assert report["synced"]["permissions"] == 2


@pytest.mark.asyncio
async def test_rename_skill_rolls_back_when_permission_sync_fails(skill_tree, monkeypatch):
    """权限同步失败必须取消改名，不能只回 warning 后让被禁技能换个 ID 继续可用。"""
    monkeypatch.setattr(svc, "sync_agent_bindings", AsyncMock(return_value=[]))
    monkeypatch.setattr(svc, "sync_publication_lineage", AsyncMock(return_value=0))
    monkeypatch.setattr(
        svc,
        "sync_forbidden_skill_permissions",
        AsyncMock(side_effect=RuntimeError("db down")),
    )
    monkeypatch.setattr(
        "app.services.skill_rename_service.ConversationResourceService.rewrite_skill_mounts",
        AsyncMock(return_value=0),
    )
    monkeypatch.setattr(
        "app.services.skill_env_binding_service.rename_skill_secret_bindings",
        AsyncMock(return_value=0),
    )

    with pytest.raises(RuntimeError, match="禁用技能"):
        await svc.rename_skill(
            AsyncMock(),
            current_dir=str(skill_tree / "old-skill"),
            old_skill_id="old-skill",
            new_skill_id="new-skill",
            scope="global",
        )

    assert (skill_tree / "old-skill" / "SKILL.md").is_file()
    assert not (skill_tree / "new-skill").exists()


def test_platform_rename_rejects_casefold_sibling_skill(tmp_path, monkeypatch):
    """Linux 上大小写兄弟技能共存时，casefold 迁移禁用行会把另一个技能静默解禁。"""
    parent = tmp_path / "skills"
    parent.mkdir()
    old = parent / "demo"
    old.mkdir()
    (old / "SKILL.md").write_text("# demo\n", encoding="utf-8")

    original_listdir = svc.os.listdir

    def _fake_listdir(path):
        if str(path) == str(parent):
            return ["demo", "Demo"]
        return original_listdir(path)

    original_isdir = svc.os.path.isdir

    def _fake_isdir(path):
        if str(path) == str(parent / "Demo"):
            return True
        return original_isdir(path)

    monkeypatch.setattr(svc.os, "listdir", _fake_listdir)
    monkeypatch.setattr(svc.os.path, "isdir", _fake_isdir)

    with pytest.raises(svc.SkillRenameError, match="大小写"):
        svc._assert_platform_skill_casefold_rename_safe(
            str(old), old_skill_id="demo", new_skill_id="new-demo"
        )


@pytest.mark.asyncio
async def test_personal_rename_does_not_touch_global_forbidden_rows(skill_tree, monkeypatch):
    """个人技能改名不碰权限表：那会跨用户改到别人禁用的同名技能配置。"""
    called = []
    monkeypatch.setattr(svc, "sync_publication_lineage", AsyncMock(return_value=0))
    monkeypatch.setattr(
        svc,
        "sync_forbidden_skill_permissions",
        AsyncMock(side_effect=lambda *a, **k: called.append(1)),
    )
    monkeypatch.setattr(
        "app.services.skill_rename_service.ConversationResourceService.rewrite_skill_mounts",
        AsyncMock(return_value=0),
    )
    monkeypatch.setattr(
        "app.services.skill_env_binding_service.rename_skill_secret_bindings",
        AsyncMock(return_value=0),
    )

    await svc.rename_skill(
        AsyncMock(),
        current_dir=str(skill_tree / "old-skill"),
        old_skill_id="old-skill",
        new_skill_id="new-skill",
        scope="personal",
    )

    assert called == []


def test_reserved_ids_cover_every_single_segment_literal_route():
    """个人技能下所有「单段字面路由」都必须是保留字。

    这些路由注册在 ``/{skill_id}`` **之前**（FastAPI 按注册顺序匹配），同 ID 的技能详情页
    会被它们顶掉。``share-targets`` 就是这么漏的：路由存在、保留字集合里却没有它，
    于是可以创建一个永远打不开的技能。
    """
    from app.api.portal.endpoints import personal_skills, skills

    for module, label in ((personal_skills, "个人技能"), (skills, "平台技能")):
        for route in module.router.routes:
            path = str(getattr(route, "path", ""))
            segments = [seg for seg in path.strip("/").split("/") if seg]
            # 只关心会与 /{skill_id} 直接冲突的单段字面路径
            if len(segments) != 1 or segments[0].startswith("{"):
                continue
            assert segments[0] in svc.RESERVED_SKILL_IDS, (
                f"{label}字面路由 /{segments[0]} 未登记为保留字，同名技能详情页会被遮蔽"
            )


@pytest.mark.asyncio
async def test_sync_personal_skill_shares_rewrites_source_and_accepted_side_for_owner():
    """个人技能改名要同步 source 与接收方 accepted 两侧，且都只改本人名下的行。"""
    from datetime import datetime

    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker

    from app.models.skill_share import SkillShare

    engine = create_engine("sqlite://")
    SkillShare.__table__.create(engine)
    SessionLocal = sessionmaker(bind=engine)
    base = {
        "name": "demo",
        "status": "ACCEPTED",
        "content_sha256": "0" * 64,
        "file_count": 0,
        "total_size": 0,
        "created_at": datetime.now(),
    }
    rows = [
        # 用户 1 分享出去的源技能：改名后 source 改掉，但不能动接收方副本 ID。
        dict(base, id="source-own", source_user_id=1, source_skill_id="old-skill",
             target_user_id=2, accepted_skill_id="copy-a"),
        # 用户 1 收到的副本：改名后 accepted 改掉，源技能是别人的，不能动。
        dict(base, id="accepted-own", source_user_id=2, source_skill_id="other-skill",
             target_user_id=1, accepted_skill_id="old-skill"),
        # 其他用户同名源技能 / 副本：跨用户的行必须原样保留。
        dict(base, id="source-other", source_user_id=2, source_skill_id="old-skill",
             target_user_id=3, accepted_skill_id="copy-b"),
        dict(base, id="accepted-other", source_user_id=3, source_skill_id="other-2",
             target_user_id=2, accepted_skill_id="old-skill"),
    ]

    with SessionLocal() as sync_session:
        sync_session.execute(SkillShare.__table__.insert(), rows)
        sync_session.commit()
        changed = await svc.sync_personal_skill_shares(
            _SyncSessionAdapter(sync_session),
            old_skill_id="old-skill",
            new_skill_id="new-skill",
            owner_id=1,
        )
        after = {
            row.id: (row.source_skill_id, row.accepted_skill_id)
            for row in sync_session.execute(select(SkillShare)).scalars().all()
        }

    assert changed == 2
    assert after["source-own"] == ("new-skill", "copy-a")
    assert after["accepted-own"] == ("other-skill", "new-skill")
    assert after["source-other"] == ("old-skill", "copy-b")
    assert after["accepted-other"] == ("other-2", "old-skill")
    engine.dispose()


def test_rename_directory_flat_checks_reverse_seed_collision(skill_tree):
    """平铺目录改名到某 ID 时，要反向检查历史 ``.seed/<new_id>`` 是否已占用。"""
    seed_dir = skill_tree / ".seed" / "new-skill"
    seed_dir.mkdir(parents=True)
    (seed_dir / "SKILL.md").write_text("# seed 副本\n", encoding="utf-8")

    with pytest.raises(svc.SkillRenameError, match="已被占用"):
        svc.rename_skill_directory(
            str(skill_tree / "old-skill"), new_skill_id="new-skill"
        )

    assert (skill_tree / "old-skill" / "SKILL.md").is_file()
    assert not (skill_tree / "new-skill").exists()
    assert (seed_dir / "SKILL.md").read_text(encoding="utf-8") == "# seed 副本\n"


def test_rename_directory_flat_ignores_platform_seed_copy(skill_tree, monkeypatch):
    """``.seed/<new>`` 若只是平台技能的打包副本，按个人技能口径不算占用。"""
    seed_dir = skill_tree / ".seed" / "new-skill"
    seed_dir.mkdir(parents=True)
    (seed_dir / "SKILL.md").write_text("# 平台副本\n", encoding="utf-8")
    monkeypatch.setattr(
        "app.services.ai.skill_resolver.platform_skill_id_set",
        lambda: {"new-skill"},
    )

    new_dir = svc.rename_skill_directory(
        str(skill_tree / "old-skill"), new_skill_id="new-skill"
    )

    assert new_dir == str(skill_tree / "new-skill")
    assert (skill_tree / "new-skill" / "SKILL.md").is_file()
    assert seed_dir.is_dir()


@pytest.mark.asyncio
async def test_platform_rename_prechecks_revoked_publication_id_collision(
    skill_tree, monkeypatch
):
    """新 ID 撞已下架谱系时必须在改盘前拒绝，不能先改目录再被唯一索引打断。"""
    from app.models.skill_publication import SkillPublication

    conflict = SkillPublication(
        id="pub-revoked",
        platform_skill_id="new-skill",
        source_personal_skill_id="some-source",
        name="old-skill",
        status="REVOKED",
    )
    session = _FakeDbSession(_FakeResult([conflict]))
    lineage = AsyncMock(return_value=0)
    monkeypatch.setattr(svc, "sync_publication_lineage", lineage)

    with pytest.raises(svc.SkillRenameError, match="发布谱系"):
        await svc.rename_skill(
            session,
            current_dir=str(skill_tree / "old-skill"),
            old_skill_id="old-skill",
            new_skill_id="new-skill",
            scope="global",
        )

    assert (skill_tree / "old-skill" / "SKILL.md").is_file()
    assert not (skill_tree / "new-skill").exists()
    lineage.assert_not_awaited()


@pytest.mark.asyncio
async def test_sync_forbidden_skill_permissions_matches_case_and_whitespace_insensitively():
    """PostgreSQL 的大小写敏感等值匹配会漏掉禁用行；SQL 归一后必须把各类变体一起改走。"""
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker

    from app.models.permission import ResourcePermission

    engine = create_engine("sqlite://")
    ResourcePermission.__table__.create(engine)
    SessionLocal = sessionmaker(bind=engine)
    rows = [
        dict(id=1, user_id=1, resource_type="forbidden_skill", resource_id="PUBLIC-Demo", enabled=True),
        dict(id=2, user_id=2, resource_type="forbidden_skill", resource_id=" public-demo ", enabled=True),
        dict(id=3, user_id=3, resource_type="forbidden_skill", resource_id="other", enabled=True),
        dict(id=4, user_id=4, resource_type="forbidden_tool", resource_id="public-demo", enabled=True),
    ]

    with SessionLocal() as sync_session:
        sync_session.execute(ResourcePermission.__table__.insert(), rows)
        sync_session.commit()
        changed = await svc.sync_forbidden_skill_permissions(
            _SyncSessionAdapter(sync_session),
            old_skill_id="public-demo",
            new_skill_id="new-demo",
        )
        after = {
            row.id: row.resource_id
            for row in sync_session.execute(select(ResourcePermission)).scalars().all()
        }

    assert changed == 2
    assert after == {1: "new-demo", 2: "new-demo", 3: "other", 4: "public-demo"}
    engine.dispose()
