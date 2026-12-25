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


def test_skill_file_read_and_download_reject_hidden_paths(mock_skills_dir, monkeypatch):
    """在线读取与单文件下载都必须拒绝隐藏文件（.config.yaml / .secrets.json）。"""
    skill_dir = mock_skills_dir / "hidden-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text("# hidden", encoding="utf-8")
    (skill_dir / ".config.yaml").write_text("token: secret", encoding="utf-8")
    (skill_dir / ".secrets.json").write_text('{"token": "secret"}', encoding="utf-8")

    async def allow_content_access(*_args, **_kwargs):
        return False

    monkeypatch.setattr(skills, "_ensure_platform_skill_content_access", allow_content_access)
    user = {"user_id": 7, "role": "admin"}

    for hidden_path in (".config.yaml", ".secrets.json"):
        with pytest.raises(HTTPException) as exc:
            run(
                skills.get_skill_file_content(
                    "hidden-skill", hidden_path, user=user, session=None
                )
            )
        assert exc.value.status_code == 400
        assert "隐藏" in exc.value.detail

        with pytest.raises(HTTPException) as exc:
            run(skills.download_skill_file("hidden-skill", hidden_path, user=user))
        assert exc.value.status_code == 400
        assert "隐藏" in exc.value.detail


def test_skill_file_read_directory_returns_404_not_500(mock_skills_dir, monkeypatch):
    """路径是目录时必须先 isfile 判 404，不能走到 open 抛 IsADirectoryError 变 500。"""
    skill_dir = mock_skills_dir / "directory-read-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text("# dir", encoding="utf-8")
    (skill_dir / "scripts.md").mkdir()

    async def allow_content_access(*_args, **_kwargs):
        return False

    monkeypatch.setattr(skills, "_ensure_platform_skill_content_access", allow_content_access)

    with pytest.raises(HTTPException) as exc:
        run(
            skills.get_skill_file_content(
                "directory-read-skill",
                "scripts.md",
                user={"user_id": 7, "role": "admin"},
                session=None,
            )
        )
    assert exc.value.status_code == 404


def test_skill_file_edit_quota_not_bypassed_by_truncated_total(mock_skills_dir, monkeypatch):
    """早停的截断总量不能用于「总量 - 被覆写旧文件 + 新内容」的配额判断。"""
    monkeypatch.setattr(skills, "MAX_EXTRACTED_BYTES", 1000)
    skill_dir = mock_skills_dir / "quota-edit-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text("# t", encoding="utf-8")
    (skill_dir / "big.py").write_text("x" * 3000, encoding="utf-8")
    (skill_dir / "other.txt").write_text("y" * 1500, encoding="utf-8")

    with pytest.raises(HTTPException) as exc:
        run(
            skills.edit_skill_file(
                "quota-edit-skill",
                FileEditRequest(path="big.py", content="tiny"),
                user={"role": "admin"},
            )
        )
    assert exc.value.status_code == 400
    assert "总占用" in exc.value.detail
    assert (skill_dir / "big.py").read_text(encoding="utf-8") == "x" * 3000


def test_skill_file_upload_quota_not_bypassed_by_truncated_total(mock_skills_dir, monkeypatch):
    """单文件覆盖上传同样要按未截断的真实总量判断，不能借替换大文件绕过 500MB。"""
    monkeypatch.setattr(skills, "MAX_EXTRACTED_BYTES", 1000)
    skill_dir = mock_skills_dir / "quota-upload-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text("# t", encoding="utf-8")
    (skill_dir / "big.py").write_text("x" * 3000, encoding="utf-8")
    (skill_dir / "other.txt").write_text("y" * 1500, encoding="utf-8")

    upload = UploadFile(filename="big.py", file=BytesIO(b"tiny"))
    with pytest.raises(HTTPException) as exc:
        run(skills.upload_skill_file("quota-upload-skill", folder=None, file=upload, user={"role": "admin"}))
    assert exc.value.status_code == 400
    assert "总占用" in exc.value.detail
    assert (skill_dir / "big.py").read_text(encoding="utf-8") == "x" * 3000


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


def test_get_skills_stats_filters_other_private_and_forbidden_skills(mock_skills_dir, monkeypatch):
    """调用统计绝不下发他人私有 / 被禁用 / 已删除的平台技能 ID。"""
    from app.services.ai import skills_stats_service as stats_module

    for name, enabled in (("alpha", True), ("beta", True), ("gamma", False)):
        directory = mock_skills_dir / name
        directory.mkdir()
        (directory / "SKILL.md").write_text(
            f"---\nname: {name}\nenabled: {str(enabled).lower()}\n---\n\n# {name}\n",
            encoding="utf-8",
        )
    raw = {
        "total": {"alpha": 1, "beta": 2, "gamma": 3, "someone-personal": 999, "ghost": 4},
        "trend": {
            "2026-12-24": {"alpha": 1, "beta": 2, "someone-personal": 999},
            "2026-12-25": {"gamma": 3, "ghost": 4},
        },
    }

    async def fake_stats(*args, **kwargs):
        return raw

    async def forbidden(*args, **kwargs):
        return {"BETA"}, True  # 权限表里的历史大小写也必须生效

    monkeypatch.setattr(stats_module.skills_stats_service, "get_stats", fake_stats)
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids_with_resolution", forbidden
    )

    user = {"user_name": "alice", "role": "user", "user_id": 42}
    response = run(skills.get_skills_stats(user_info=user, session=SimpleNamespace()))
    assert response["total"] == {"alpha": 1}
    assert response["trend"] == {
        "2026-12-24": {"alpha": 1},
        "2026-12-25": {},
    }

    admin_response = run(skills.get_skills_stats(
        user_info={"user_name": "root", "role": "admin", "user_id": 1},
        session=SimpleNamespace(),
    ))
    # 管理员不受 disabled/forbidden 影响，但同样看不到别人的个人技能和不存在目录
    assert set(admin_response["total"]) == {"alpha", "beta", "gamma"}
    assert "someone-personal" not in admin_response["total"]


def test_get_skills_stats_empty_when_forbidden_resolution_fails(mock_skills_dir, monkeypatch):
    """权限服务故障不能 fail-open 泄露被禁技能的使用量。"""
    from app.services.ai import skills_stats_service as stats_module

    async def fake_stats(*args, **kwargs):
        return {"total": {"alpha": 1}, "trend": {"2026-12-25": {"alpha": 1}}}

    async def forbidden(*args, **kwargs):
        return set(), False

    monkeypatch.setattr(stats_module.skills_stats_service, "get_stats", fake_stats)
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids_with_resolution", forbidden
    )

    response = run(skills.get_skills_stats(
        user_info={"user_name": "alice", "role": "user", "user_id": 42},
        session=SimpleNamespace(),
    ))

    assert response == {"total": {}, "trend": {"2026-12-25": {}}}


def test_delete_skill_file_blocks_root_and_normalized_core_file(mock_skills_dir):
    """删除接口不能通过 ./SKILL.md、scripts/../SKILL.md 或根目录别名绕过保留文件守卫。"""
    skill_dir = mock_skills_dir / "demo"
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("---\nname: demo\n---\n\n# demo\n", encoding="utf-8")
    (skill_dir / "scripts" / "helper.py").write_text("print('ok')\n", encoding="utf-8")

    for path in ("./SKILL.md", "scripts/../SKILL.md", ".", ""):
        with pytest.raises(HTTPException) as error:
            run(skills.delete_skill_file("demo", path=path, user={"user_id": 1}))
        assert error.value.status_code == 400, path

    assert (skill_dir / "SKILL.md").is_file()
    assert (skill_dir / "scripts").is_dir()


def test_skill_detail_and_preview_reject_symlink_skill_md(mock_skills_dir, tmp_path):
    """详情/预览不能跟随技能根 SKILL.md 软链去读库外文件。"""
    secret = tmp_path / "outside-secret.md"
    secret.write_text("TOP SECRET", encoding="utf-8")
    skill_dir = mock_skills_dir / "demo"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").symlink_to(secret)
    user = {"user_name": "admin", "role": "admin"}

    with pytest.raises(HTTPException) as detail_error:
        run(skills.get_skill_detail("demo", user=user))
    assert detail_error.value.status_code == 403

    with pytest.raises(HTTPException) as preview_error:
        run(skills.preview_skill_md("demo", user=user))
    assert preview_error.value.status_code == 403

    assert secret.read_text(encoding="utf-8") == "TOP SECRET"


def test_delete_skill_file_blocks_symlink_named_skill_md(tmp_path):
    """SKILL.md 软链指向同目录 real.md 时不能拿 realpath 当作普通文件删掉。"""
    root = tmp_path / "skills"
    root.mkdir()
    import importlib

    skills_module = importlib.import_module("app.api.portal.endpoints.skills")
    from unittest.mock import patch

    settings = SimpleNamespace(SKILLS_DIR=str(root))
    skill_dir = root / "demo"
    skill_dir.mkdir()
    (skill_dir / "real.md").write_text("real skill", encoding="utf-8")
    (skill_dir / "SKILL.md").symlink_to(skill_dir / "real.md")

    with patch.object(skills_module, "settings", settings):
        with pytest.raises(HTTPException) as error:
            run(skills_module.delete_skill_file("demo", path="SKILL.md", user={"user_id": 1}))
    assert error.value.status_code == 400
    assert (skill_dir / "real.md").is_file()
    assert (skill_dir / "SKILL.md").is_symlink()
