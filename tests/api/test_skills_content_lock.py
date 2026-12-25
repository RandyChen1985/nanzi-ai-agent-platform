"""技能工作台公共技能内容锁罩：后端内容接口守卫。

列表仍保留被禁/被禁用的条目（供前端显示原因），但普通用户不能进入详情，
也不能通过 preview / files / 凭据体检 / 环境变量绑定的接口绕过页面读内容。
平台技能管理员仍保留管理入口；个人技能不受这组公共技能守卫影响。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from unittest.mock import AsyncMock, patch

from app.api.portal.endpoints import skills as skills_endpoint

pytestmark = pytest.mark.no_infrastructure


def run(coro):
    return asyncio.run(coro)


def _write_skill(
    root: Path,
    skill_id: str,
    *,
    enabled: str = "true",
    description: str = "这段描述只应在可访问时出现",
) -> None:
    skill_dir = root / skill_id
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {skill_id}\ndescription: {description}\nenabled: {enabled}\n---\n\n"
        f"# {skill_id}\n\n这是技能正文。\n",
        encoding="utf-8",
    )
    (skill_dir / "scripts").mkdir(exist_ok=True)
    (skill_dir / "scripts" / "run.py").write_text("print('secret')\n", encoding="utf-8")


@pytest.fixture()
def locked_env(tmp_path, monkeypatch):
    test_settings = SimpleNamespace(SKILLS_DIR=str(tmp_path))
    with patch("app.api.portal.endpoints.skills.settings", test_settings):
        yield tmp_path


def _forbidden_ids(monkeypatch, ids: set[str]) -> None:
    async def fake_get_forbidden_skill_ids(explicit_user_id=None, explicit_agent_id=None, **kwargs):
        return set(ids)

    async def fake_get_forbidden_skill_ids_with_resolution(
        explicit_user_id=None, explicit_agent_id=None, **kwargs
    ):
        return set(ids), True

    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        fake_get_forbidden_skill_ids,
    )
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids_with_resolution",
        fake_get_forbidden_skill_ids_with_resolution,
    )


def _not_manager(monkeypatch) -> None:
    monkeypatch.setattr(
        skills_endpoint,
        "_user_can_manage_platform_skills",
        AsyncMock(return_value=False),
    )


def test_disabled_skill_detail_is_forbidden_for_normal_user(locked_env, monkeypatch):
    _write_skill(locked_env, "secret-skill", enabled="false", description="内部正文摘要")
    _forbidden_ids(monkeypatch, set())
    _not_manager(monkeypatch)
    user = {"user_id": 7, "role": "user"}

    with pytest.raises(HTTPException) as error:
        run(skills_endpoint.get_skill_detail("secret-skill", user=user))

    assert error.value.status_code == 403
    assert "禁用" in error.value.detail


@pytest.mark.parametrize("route", ["preview", "detail", "file"])
def test_forbidden_skill_content_is_denied_on_every_read_route(locked_env, monkeypatch, route):
    _write_skill(locked_env, "blocked-skill", description="不应该被读取的描述")
    _forbidden_ids(monkeypatch, {"blocked-skill"})
    _not_manager(monkeypatch)
    user = {"user_id": 8, "role": "user"}

    with pytest.raises(HTTPException) as error:
        if route == "preview":
            run(skills_endpoint.preview_skill_md("blocked-skill", user=user))
        elif route == "detail":
            run(skills_endpoint.get_skill_detail("blocked-skill", user=user))
        else:
            run(
                skills_endpoint.get_skill_file_content(
                    "blocked-skill", path="scripts/run.py", user=user
                )
            )

    assert error.value.status_code == 403
    assert "权限" in error.value.detail


@pytest.mark.parametrize("route", ["preview", "detail", "file"])
def test_disabled_skill_content_is_denied_on_every_read_route(locked_env, monkeypatch, route):
    _write_skill(locked_env, "paused-skill", enabled="false")
    _forbidden_ids(monkeypatch, set())
    _not_manager(monkeypatch)
    user = {"user_id": 8, "role": "user"}

    with pytest.raises(HTTPException) as error:
        if route == "preview":
            run(skills_endpoint.preview_skill_md("paused-skill", user=user))
        elif route == "detail":
            run(skills_endpoint.get_skill_detail("paused-skill", user=user))
        else:
            run(
                skills_endpoint.get_skill_file_content(
                    "paused-skill", path="scripts/run.py", user=user
                )
            )

    assert error.value.status_code == 403
    assert "禁用" in error.value.detail


@pytest.mark.parametrize(
    ("skill_id", "enabled", "forbidden"),
    [
        ("blocked-skill", "true", {"blocked-skill"}),
        ("paused-skill", "false", set()),
    ],
)
def test_multiple_content_readers_are_guarded_for_locked_skills(
    locked_env, monkeypatch, skill_id, enabled, forbidden
):
    _write_skill(locked_env, skill_id, enabled=enabled)
    _forbidden_ids(monkeypatch, forbidden)
    _not_manager(monkeypatch)
    user = {"user_id": 8, "role": "user"}
    empty_bindings = skills_endpoint.SkillEnvBindingsSaveRequest(items=[])

    with pytest.raises(HTTPException) as audit_error:
        run(
            skills_endpoint.audit_platform_skill_credentials(
                skill_id, user=user, session=object()
            )
        )
    assert audit_error.value.status_code == 403

    with pytest.raises(HTTPException) as get_bindings_error:
        run(
            skills_endpoint.get_platform_skill_env_bindings(
                skill_id, user=user, session=object()
            )
        )
    assert get_bindings_error.value.status_code == 403

    with pytest.raises(HTTPException) as set_bindings_error:
        run(
            skills_endpoint.update_platform_skill_env_bindings(
                skill_id, empty_bindings, user=user, session=object()
            )
        )
    assert set_bindings_error.value.status_code == 403


def test_admin_can_still_open_disabled_skill_detail(locked_env, monkeypatch):
    _write_skill(locked_env, "paused-skill", enabled="false")
    _forbidden_ids(monkeypatch, {"paused-skill"})
    admin = {"user_id": 1, "role": "admin"}

    response = run(skills_endpoint.get_skill_detail("paused-skill", user=admin))

    assert response["status"] == "success"
    assert "这是技能正文" in response["data"]["skill_md_content"]


def test_platform_skill_manager_permission_still_keeps_management_access(locked_env, monkeypatch):
    _write_skill(locked_env, "paused-skill", enabled="false")
    _forbidden_ids(monkeypatch, set())
    monkeypatch.setattr(
        "app.services.permission_service.PermissionService.check_permission",
        AsyncMock(return_value=True),
    )

    response = run(
        skills_endpoint.get_skill_detail(
            "paused-skill",
            user={"user_id": 9, "role": "user"},
            session=SimpleNamespace(execute=AsyncMock()),
        )
    )

    assert response["status"] == "success"
    assert "这是技能正文" in response["data"]["skill_md_content"]


def test_content_guard_reads_only_the_global_forbidden_scope(locked_env, monkeypatch):
    """详情接口没有 agent 维度，不能把某个智能体里的 forbidden 偷换成全局判定。"""
    _write_skill(locked_env, "normal-skill")
    calls: list[dict] = []

    async def fake_get_forbidden_skill_ids(explicit_user_id=None, explicit_agent_id=None, **kwargs):
        calls.append({"user": explicit_user_id, "agent": explicit_agent_id, **kwargs})
        return set(), True

    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids_with_resolution",
        fake_get_forbidden_skill_ids,
    )

    response = run(
        skills_endpoint.get_skill_detail(
            "normal-skill", user={"user_id": 5, "role": "user"}
        )
    )

    assert response["status"] == "success"
    assert calls and calls[0]["global_only"] is True
    assert calls[0]["agent"] is None


def test_forbidden_resolution_failure_blocks_content_instead_of_failing_open(
    locked_env, monkeypatch
):
    """权限服务抖动/查询失败时，不能把“未知”当“无禁”，否则 forbidden 正文会临时放行。"""
    _write_skill(locked_env, "normal-skill")
    _not_manager(monkeypatch)

    async def failed_to_resolve(explicit_user_id=None, explicit_agent_id=None, **kwargs):
        return set(), False

    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids_with_resolution",
        failed_to_resolve,
    )

    with pytest.raises(HTTPException) as error:
        run(
            skills_endpoint.get_skill_detail(
                "normal-skill", user={"user_id": 6, "role": "user"}
            )
        )

    assert error.value.status_code == 503
    assert "无法校验" in error.value.detail


def test_list_redacts_locked_descriptions_and_paths_but_keeps_identity(locked_env, monkeypatch):
    _write_skill(locked_env, "open-skill", description="可以展示的描述")
    _write_skill(locked_env, "paused-skill", enabled="false", description="不应该展示的描述")
    _write_skill(locked_env, "blocked-skill", description="不应该展示的权限描述")
    _forbidden_ids(monkeypatch, {"blocked-skill"})
    _not_manager(monkeypatch)

    response = run(
        skills_endpoint.list_skills(user={"user_id": 5, "role": "user"})
    )
    by_id = {item["id"]: item for item in response["data"]}

    assert set(by_id) == {"open-skill", "paused-skill", "blocked-skill"}
    assert by_id["open-skill"]["description"] == "可以展示的描述"
    assert by_id["open-skill"]["path"]
    for skill_id in ("paused-skill", "blocked-skill"):
        item = by_id[skill_id]
        assert item["description"] == "", "锁定技能的描述不能在清单接口里泄露"
        assert item["path"] == "", "锁定技能的物理路径也不应随清单下发"
        assert item["name"] == skill_id
        assert item["id"] == skill_id
        assert "enabled" in item and "forbidden" in item


def test_list_hides_details_when_forbidden_resolution_fails(locked_env, monkeypatch):
    """列表可用性可以保留，但权限集合解析失败时不能再下发可能属于 forbidden 的描述/路径。"""
    _write_skill(locked_env, "open-skill", description="可能属于被禁技能的描述")
    _not_manager(monkeypatch)

    async def unresolved(*args, **kwargs):
        return set(), False

    async def legacy_empty(*args, **kwargs):
        return set()

    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids_with_resolution",
        unresolved,
    )
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids", legacy_empty
    )

    response = run(skills_endpoint.list_skills(user={"user_id": 6, "role": "user"}))

    assert len(response["data"]) == 1, "列表仍要可用，不能因权限解析失败整个 500"
    assert response["data"][0]["description"] == ""
    assert response["data"][0]["path"] == ""


def test_list_keeps_locked_skill_details_for_platform_admin(locked_env, monkeypatch):
    _write_skill(locked_env, "paused-skill", enabled="false", description="管理员仍可见")
    _forbidden_ids(monkeypatch, set())

    response = run(
        skills_endpoint.list_skills(user={"user_id": 1, "role": "admin"})
    )
    item = response["data"][0]

    assert item["description"] == "管理员仍可见"
    assert item["path"]


def test_list_and_access_check_hide_publisher_time_and_block_case_bypass(locked_env, monkeypatch):
    _write_skill(locked_env, "secret-skill", description="机密技能正文")
    _not_manager(monkeypatch)
    _forbidden_ids(monkeypatch, {"secret-skill"})

    response = run(skills_endpoint.list_skills(user={"user_id": 6, "role": "user"}))
    item = response["data"][0]
    assert item["description"] == ""
    assert item["path"] == ""
    assert item["publisher"] is None
    assert item["publication_id"] is None
    assert item["modified_at"] == 0

    forbidden, denial = run(
        skills_endpoint._resolve_platform_skill_content_access(
            "SECRET-SKILL",
            {"enabled": "true"},
            {"user_id": 6, "role": "user"},
            None,
        )
    )
    assert forbidden is True
    assert denial is not None
