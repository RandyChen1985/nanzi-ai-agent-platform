from io import BytesIO
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile
from unittest.mock import patch

from app.api.portal.endpoints import skills
from app.api.portal.endpoints.skills import FileEditRequest, SkillCreateRequest

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture
def mock_skills_dir(tmp_path):
    test_settings = SimpleNamespace(SKILLS_DIR=str(tmp_path))
    with patch("app.api.portal.endpoints.skills.settings", test_settings):
        yield tmp_path


def run(coro):
    return asyncio.run(coro)


def test_list_skills_without_menu_permission(mock_skills_dir, monkeypatch):
    """Embed 等场景：无技能管理菜单权限的用户仍可拉取全量技能列表。"""
    skill_dir = mock_skills_dir / "public-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(
        "---\nname: 公开技能\ndescription: 任意登录用户可见\n---\n\n# Body",
        encoding="utf-8",
    )
    user = {"user_id": 99, "user_name": "embed_user", "role": "user"}

    # 纯单测不碰真实权限服务：内容守卫现在对解析失败 fail-closed，需明确注入
    # “确实没有禁用技能”的结果。
    async def empty_forbidden(*args, **kwargs):
        return set()

    async def empty_forbidden_with_resolution(*args, **kwargs):
        return set(), True

    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids", empty_forbidden
    )
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids_with_resolution",
        empty_forbidden_with_resolution,
    )

    response = run(skills.list_skills(user=user))
    assert response["status"] == "success"
    assert len(response["data"]) == 1
    assert response["data"][0]["id"] == "public-skill"
    assert response["data"][0]["name"] == "公开技能"
    assert response["data"][0]["modified_at"] > 0

    preview = run(skills.preview_skill_md(skill_id="public-skill", user=user))
    assert preview["status"] == "success"
    assert preview["data"]["skill_md_content"].startswith("---")
    assert preview["data"]["name"] == "公开技能"


def test_skills_lifecycle_flow(mock_skills_dir):
    user = {"user_name": "admin", "role": "admin"}

    response = run(skills.list_skills(user=user))
    assert response["status"] == "success"
    assert response["data"] == []

    skill_req = SkillCreateRequest(
        id="test-cli-helper",
        name="测试CLI辅助技能",
        description="提供CLI脚本操作的测试工具技能",
    )
    response = run(skills.create_skill(skill_req, user=user))
    assert response["status"] == "success"

    response = run(skills.list_skills(user=user))
    data = response["data"]
    assert len(data) == 1
    assert data[0]["id"] == "test-cli-helper"
    assert data[0]["name"] == "测试CLI辅助技能"
    assert data[0]["description"] == "提供CLI脚本操作的测试工具技能"

    with pytest.raises(HTTPException) as duplicate_error:
        run(skills.create_skill(skill_req, user=user))
    assert duplicate_error.value.status_code == 400
    assert "已存在" in duplicate_error.value.detail

    response = run(skills.get_skill_detail("test-cli-helper", user=user))
    detail = response["data"]
    assert detail["id"] == "test-cli-helper"
    assert detail["name"] == "测试CLI辅助技能"
    assert "在此处编写该技能的具体战术规范" in detail["skill_md_content"]
    assert len(detail["file_tree"]) == 1
    assert detail["file_tree"][0]["name"] == "SKILL.md"
    assert detail["file_tree"][0]["is_dir"] is False

    updated_md = (
        "---\n"
        "name: 更新后的名称\n"
        "description: 更新后的描述\n"
        "---\n\n"
        "# 战术守则\n"
        "1. 绝不越权\n"
    )
    edit_req = FileEditRequest(path="SKILL.md", content=updated_md)
    response = run(skills.edit_skill_file("test-cli-helper", edit_req, user=user))
    assert response["status"] == "success"

    response = run(skills.list_skills(user=user))
    data = response["data"]
    assert data[0]["name"] == "更新后的名称"
    assert data[0]["description"] == "更新后的描述"

    upload = UploadFile(
        filename="helper.py",
        file=BytesIO(b"def say_hello():\n    print('hello')"),
    )
    response = run(
        skills.upload_skill_file(
            "test-cli-helper",
            folder="scripts",
            file=upload,
            user=user,
        )
    )
    assert "上传成功" in response["message"]

    response = run(skills.get_skill_detail("test-cli-helper", user=user))
    detail = response["data"]
    assert len(detail["file_tree"]) == 2
    scripts_dir = next(node for node in detail["file_tree"] if node["name"] == "scripts")
    assert scripts_dir["is_dir"] is True
    assert len(scripts_dir["children"]) == 1
    assert scripts_dir["children"][0]["name"] == "helper.py"

    response = run(
        skills.get_skill_file_content(
            "test-cli-helper",
            path="scripts/helper.py",
            user=user,
        )
    )
    assert "say_hello()" in response["content"]

    bad_edit = FileEditRequest(path="scripts/helper.exe", content="some text")
    with pytest.raises(HTTPException) as bad_edit_error:
        run(skills.edit_skill_file("test-cli-helper", bad_edit, user=user))
    assert bad_edit_error.value.status_code == 400
    assert "只允许在线编辑保存文本" in bad_edit_error.value.detail

    huge_edit = FileEditRequest(path="SKILL.md", content="x" * (2 * 1024 * 1024 + 10))
    with pytest.raises(HTTPException) as huge_edit_error:
        run(skills.edit_skill_file("test-cli-helper", huge_edit, user=user))
    assert huge_edit_error.value.status_code == 400
    assert "大小超出 2MB" in huge_edit_error.value.detail

    with pytest.raises(HTTPException) as delete_core_error:
        run(skills.delete_skill_file("test-cli-helper", path="SKILL.md", user=user))
    assert delete_core_error.value.status_code == 400
    assert "禁止直接删除核心规范文件" in delete_core_error.value.detail

    response = run(
        skills.delete_skill_file(
            "test-cli-helper",
            path="scripts/helper.py",
            user=user,
        )
    )
    assert "删除成功" in response["message"]

    response = run(skills.get_skill_detail("test-cli-helper", user=user))
    detail = response["data"]
    scripts_dir = next(node for node in detail["file_tree"] if node["name"] == "scripts")
    assert len(scripts_dir["children"]) == 0

    response = run(skills.delete_entire_skill("test-cli-helper", user=user))
    assert "物理彻底移除" in response["message"]

    response = run(skills.list_skills(user=user))
    assert response["data"] == []


def test_path_traversal_protection(mock_skills_dir):
    user = {"user_name": "admin", "role": "admin"}

    with pytest.raises(HTTPException) as bad_id_error:
        run(skills.get_skill_detail("../../etc", user=user))
    assert bad_id_error.value.status_code == 400
    assert "非法技能 ID 格式" in bad_id_error.value.detail

    edit_req = FileEditRequest(
        path="../../../etc/passwd",
        content="root:x:0:0:root:/root:/bin/bash",
    )
    with pytest.raises(HTTPException) as bad_edit_error:
        run(skills.edit_skill_file("test-skill", edit_req, user=user))
    assert bad_edit_error.value.status_code == 403
    assert "安全拦截" in bad_edit_error.value.detail

    with pytest.raises(HTTPException) as bad_read_error:
        run(
            skills.get_skill_file_content(
                "test-skill",
                path="../../../etc/passwd",
                user=user,
            )
        )
    assert bad_read_error.value.status_code == 403
    assert "安全拦截" in bad_read_error.value.detail


def test_create_skill_assets(mock_skills_dir):
    user = {"user_name": "admin", "role": "admin"}
    skill_dir = mock_skills_dir / "test-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text("# Test", encoding="utf-8")

    file_req = skills.SkillAssetCreateRequest(path="notes.md", type="file")
    response = run(skills.create_skill_asset("test-skill", file_req, user=user))
    assert response["status"] == "success"
    assert (skill_dir / "notes.md").read_text(encoding="utf-8") == ""

    folder_req = skills.SkillAssetCreateRequest(path="references", type="folder")
    response = run(skills.create_skill_asset("test-skill", folder_req, user=user))
    assert response["status"] == "success"
    assert (skill_dir / "references").is_dir()

    nested_file_req = skills.SkillAssetCreateRequest(
        path="references/guide.md",
        type="file",
    )
    response = run(
        skills.create_skill_asset("test-skill", nested_file_req, user=user)
    )
    assert response["status"] == "success"
    assert (skill_dir / "references" / "guide.md").is_file()


def test_create_skill_asset_rejects_conflicts_and_invalid_paths(mock_skills_dir):
    user = {"user_name": "admin", "role": "admin"}
    skill_dir = mock_skills_dir / "test-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text("# Test", encoding="utf-8")

    duplicate = skills.SkillAssetCreateRequest(path="SKILL.md", type="file")
    with pytest.raises(HTTPException) as duplicate_error:
        run(skills.create_skill_asset("test-skill", duplicate, user=user))
    assert duplicate_error.value.status_code == 409

    missing_parent = skills.SkillAssetCreateRequest(
        path="missing/guide.md",
        type="file",
    )
    with pytest.raises(HTTPException) as parent_error:
        run(skills.create_skill_asset("test-skill", missing_parent, user=user))
    assert parent_error.value.status_code == 400
    assert "父文件夹不存在" in parent_error.value.detail

    invalid_requests = [
        skills.SkillAssetCreateRequest(path="", type="folder"),
        skills.SkillAssetCreateRequest(path="/absolute.md", type="file"),
        skills.SkillAssetCreateRequest(path=".hidden", type="folder"),
        skills.SkillAssetCreateRequest(path="references/.hidden.md", type="file"),
        skills.SkillAssetCreateRequest(path="binary.exe", type="file"),
        skills.SkillAssetCreateRequest(path="references\\guide.md", type="file"),
        skills.SkillAssetCreateRequest(path="references/../guide.md", type="file"),
    ]
    for request in invalid_requests:
        with pytest.raises(HTTPException) as invalid_error:
            run(skills.create_skill_asset("test-skill", request, user=user))
        assert invalid_error.value.status_code == 400

    traversal = skills.SkillAssetCreateRequest(path="../escape.md", type="file")
    with pytest.raises(HTTPException) as traversal_error:
        run(skills.create_skill_asset("test-skill", traversal, user=user))
    assert traversal_error.value.status_code == 403


def test_skills_stats_service_recording(mock_skills_dir):
    from app.services.ai.skills_stats_service import skills_stats_service

    # 模拟写入 Redis 并读取
    run(skills_stats_service.record_activations(["test-skill-1", "test-skill-2"]))

    stats = run(skills_stats_service.get_stats(days=7))
    assert "total" in stats
    assert "trend" in stats


def test_get_skills_stats_endpoint(mock_skills_dir):
    # 只读接口：普通登录用户即可，不要求 element:skills:admin
    user = {"user_name": "alice", "role": "user", "user_id": 42}

    response = run(skills.get_skills_stats(user_info=user))
    assert "total" in response
    assert "trend" in response


def test_skills_stats_endpoint_is_login_readable_not_admin_gated():
    source = (Path(__file__).resolve().parents[1] / "app/api/portal/endpoints/skills.py").read_text(
        encoding="utf-8"
    )
    # 锁定 /stats 使用 require_api_key，避免回归成 skill_platform_admin
    assert "async def get_skills_stats(" in source
    stats_block = source.split("async def get_skills_stats(", 1)[1].split("\n\n", 1)[0]
    assert "Depends(require_api_key)" in stats_block
    assert "skill_platform_admin" not in stats_block


def test_platform_skill_read_endpoints_are_login_readable():
    """平台技能详情 / 文件 / 预览是只读接口：登录即可看。

    技能工作台的「平台技能」页签对所有登录用户可见（无 element:skills:admin 时
    只读浏览），因此这三条读接口不能再挂 admin 依赖；写操作仍是 admin。
    """
    from app.core.dependencies import require_api_key

    for path in ("/{skill_id}", "/{skill_id}/files", "/{skill_id}/preview"):
        route = next(
            r for r in skills.router.routes if r.path == path and "GET" in r.methods
        )
        calls = [getattr(item, "call", None) for item in route.dependant.dependencies]
        assert require_api_key in calls, path
        assert skills.skill_platform_admin not in calls, path


def test_platform_skill_export_download_and_bindings_stay_admin_only():
    """整包导出、任意文件下载、绑定反查属管理动作，仍然只给平台技能管理员。"""
    for path in ("/{skill_id}/export", "/{skill_id}/download", "/bindings"):
        route = next(
            r for r in skills.router.routes if r.path == path and "GET" in r.methods
        )
        calls = [getattr(item, "call", None) for item in route.dependant.dependencies]
        assert skills.skill_platform_admin in calls, path


def test_secure_skill_path_rejects_symlink_escape(mock_skills_dir):
    """只读接口对全部登录用户开放后，软链不能把读取带出技能库。"""
    outside = mock_skills_dir.parent / "outside-secret"
    outside.mkdir()
    (outside / "secret.md").write_text("leak", encoding="utf-8")

    skill_dir = mock_skills_dir / "linked-skill"
    skill_dir.mkdir()
    (skill_dir / "escape").symlink_to(outside, target_is_directory=True)

    with pytest.raises(HTTPException) as exc:
        skills.validate_secure_skill_path("linked-skill", "escape/secret.md")
    assert exc.value.status_code == 403


def test_enforce_command_blacklist(mock_skills_dir):
    from unittest.mock import patch, AsyncMock
    from app.services.ai.runtime.agentscope.tools import _enforce_command_blacklist
    from app.core.context import AgentContext
    from agentscope.permission import PermissionBehavior

    # 模拟 Context
    mock_ctx = AgentContext(
        agent_id="test-agent",
        agent_name="test-name",
        user_id=123,
        is_admin=False
    )

    mock_perms = SimpleNamespace(
        roles=["user"],
        permissions=SimpleNamespace(
            forbidden_commands=["rm", "shutdown"]
        )
    )

    with patch("app.core.context.get_current_agent_context", return_value=mock_ctx):
        with patch("app.services.permission_service.PermissionService.get_user_permissions", new_callable=AsyncMock) as mock_get_perms:
            mock_get_perms.return_value = mock_perms

            # 测试包含 rm 的命令被拦截
            res = run(_enforce_command_blacklist("exec_command", {"command": "rm -rf /"}))
            assert res is not None
            assert res.behavior == PermissionBehavior.DENY
            assert "安全策略拦截" in res.message

            # 测试不包含敏感词的命令放行
            res2 = run(_enforce_command_blacklist("exec_command", {"command": "git status"}))
            assert res2 is None

            # 测试非 exec_command 工具直接放行
            res3 = run(_enforce_command_blacklist("read_file", {"path": "/app/data"}))
            assert res3 is None
