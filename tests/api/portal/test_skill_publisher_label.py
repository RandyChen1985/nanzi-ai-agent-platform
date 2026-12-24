"""平台技能列表要能看出「由谁发布」。

现状：``GET /api/portal/skills`` 只扫目录 + 解析 SKILL.md，不查发布谱系；
发布时写进 SKILL.md 的 frontmatter 也只有 ``platform_skill_id`` / ``publication_version``，
没有作者。于是平台技能库里有几十个技能，管理员看不出哪个是谁做的。

这里补的是**只读**信息：按 ``platform_skill_id`` 批量反查 ``skill_publications`` 的作者，
挂到列表项的 ``publisher`` 上。不新增表、不改发布流程。

口径：
* 有谱系且有作者 → ``{"user_id": 7, "name": "林晓"}``（real_name 优先，回退登录名）
* 有谱系但作者已删（source_user_id 为 NULL）→ ``{"user_id": None, "name": "已注销用户"}``
* 没有谱系（手工拷进目录的平台技能）→ ``publisher`` 为 None，前端不占位
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.api.portal.endpoints import skills as skills_module

pytestmark = pytest.mark.no_infrastructure


class _FakeResult:
    def __init__(self, rows):
        self._rows = list(rows)

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def scalars(self):
        return self


class _FakeSession:
    def __init__(self, *results):
        self._results = list(results)

    async def execute(self, *_args, **_kwargs):
        return self._results.pop(0) if self._results else _FakeResult([])


def _make_skills_dir(tmp_path, monkeypatch):
    from app.core.config import settings

    skills_root = tmp_path / "skills"
    for skill_id in ("report-helper", "pdf"):
        skill_dir = skills_root / skill_id
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            f"---\nname: {skill_id}\ndescription: 测试\n---\n", encoding="utf-8"
        )

    # SKILLS_DIR 是 Settings 上的 property，只能替换类属性
    monkeypatch.setattr(
        type(settings),
        "SKILLS_DIR",
        property(lambda self: str(skills_root)),
    )
    return skills_root


@pytest.fixture(autouse=True)
def _no_forbidden_skills(monkeypatch):
    import app.services.ai.skills.policy as policy

    async def _empty(*_args, **_kwargs):
        return set(), True

    monkeypatch.setattr(policy, "get_forbidden_skill_ids_with_resolution", _empty)


@pytest.mark.asyncio
async def test_platform_skill_carries_publisher_name(tmp_path, monkeypatch):
    _make_skills_dir(tmp_path, monkeypatch)
    session = _FakeSession(
        # publication 查询：platform_skill_id, publication_id, source_user_id
        _FakeResult([("report-helper", "pub-1", 7)]),
        # 用户查询：id, real_name, user_name
        _FakeResult([(7, "林晓", "linxiao")]),
    )

    result = await skills_module.list_skills(
        user={"user_id": 1}, agent_id=None, session=session
    )

    by_id = {item["id"]: item for item in result["data"]}
    assert by_id["report-helper"]["publisher"] == {"user_id": 7, "name": "林晓"}
    # 管理员的发布历史要按谱系 ID 查
    assert by_id["report-helper"]["publication_id"] == "pub-1"
    assert by_id["pdf"]["publisher"] is None, "没有发布记录的平台技能不显示发布人"
    assert by_id["pdf"]["publication_id"] is None


@pytest.mark.asyncio
async def test_deleted_author_shows_placeholder(tmp_path, monkeypatch):
    """作者被删后 source_user_id 置 NULL：显示「已注销用户」，与发布历史同一口径。"""
    _make_skills_dir(tmp_path, monkeypatch)
    session = _FakeSession(_FakeResult([("report-helper", "pub-1", None)]))

    result = await skills_module.list_skills(
        user={"user_id": 1}, agent_id=None, session=session
    )

    item = {row["id"]: row for row in result["data"]}["report-helper"]
    assert item["publisher"] == {"user_id": None, "name": "已注销用户"}
    assert item["publication_id"] == "pub-1", "作者没了谱系还在，历史仍要能点开"


@pytest.mark.asyncio
async def test_publisher_lookup_failure_does_not_break_the_list(tmp_path, monkeypatch, caplog):
    """发布谱系查询失败时降级为「不显示发布人」，技能列表本身必须照常返回。"""

    _make_skills_dir(tmp_path, monkeypatch)

    class _BrokenSession:
        async def execute(self, *_args, **_kwargs):
            raise RuntimeError("db is down")

    result = await skills_module.list_skills(
        user={"user_id": 1}, agent_id=None, session=_BrokenSession()
    )

    assert len(result["data"]) == 2
    assert all(item["publisher"] is None for item in result["data"])
