import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services.ai.tools.resource_catalog_tools import list_accessible_directories


pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_list_accessible_directories_without_context_rejects():
    with patch("app.services.ai.tools.resource_catalog_tools.get_current_agent_context", return_value=None):
        res = await list_accessible_directories.ainvoke({})
        assert "无法识别当前用户" in res


@pytest.mark.asyncio
async def test_list_accessible_directories_normal_user_local_mode():
    mock_ctx = SimpleNamespace(
        user_id=101,
        is_admin=False,
        conversation_id="test-conv-12345",
        user_dimensions={"username": "zhangsan"},
    )

    with (
        patch("app.services.ai.tools.resource_catalog_tools.get_current_agent_context", return_value=mock_ctx),
        patch("app.services.config_service.ConfigService.get", AsyncMock(return_value="local")),
    ):
        raw = await list_accessible_directories.ainvoke({})
        data = json.loads(raw)

        assert data["sandbox_execution_mode"] == "host_local"
        assert "deployment_environment" in data
        assert data["user_identity"]["user_id"] == 101
        assert data["user_identity"]["user_name"] == "zhangsan"
        assert data["user_identity"]["is_admin"] is False
        assert "admin_notice" not in data

        # 检查用户目录
        user_ws = data["user_workspace"]
        assert user_ws["access"] == "read_write"
        assert "backend_service_root" in user_ws
        assert "host_physical_root" not in user_ws
        subdirs = {d["directory_name"]: d for d in user_ws["subdirectories"]}
        
        assert "docs" in subdirs
        assert subdirs["docs"]["permission"] == "read_write"
        assert "backend_service_path" in subdirs["docs"]
        assert "host_physical_path" not in subdirs["docs"]
        assert "AI 产物落盘" in subdirs["docs"]["recommended_for"]

        assert "sessions/test-conv-12345" in subdirs
        assert subdirs["sessions/test-conv-12345"]["permission"] == "read_write"

        assert "uploads" in subdirs
        assert "skills" in subdirs
        assert ".trash" in subdirs

        # 检查公共目录
        pub = data["public_directories"]
        assert pub["access"] == "read_only"
        pub_dirs = {d["directory_name"]: d for d in pub["directories"]}
        assert "skills" in pub_dirs
        assert pub_dirs["skills"]["permission"] == "read_only"
        assert "branding" in pub_dirs
        assert "docs" in pub_dirs
        assert pub_dirs["docs"]["permission"] == "read_only"
        assert "platform_global_docs" == pub_dirs["docs"]["category"]
        assert data["platform_help_files"]
        assert any(item["path"].endswith("FAQ.md") for item in data["platform_help_files"])
        assert all(item["permission"] == "read_only" for item in data["platform_help_files"])
        assert all(
            item["path_semantics"] == "service_root_host_file_tool_path"
            for item in data["platform_help_files"]
        )
        assert all(item["access_via"] == ["Read", "Glob", "Grep"] for item in data["platform_help_files"])


@pytest.mark.asyncio
async def test_list_accessible_directories_docker_sandbox_mode():
    mock_ctx = SimpleNamespace(
        user_id=202,
        is_admin=False,
        conversation_id="conv:abc",
        user_dimensions={"user_name": "lisi"},
    )

    with (
        patch("app.services.ai.tools.resource_catalog_tools.get_current_agent_context", return_value=mock_ctx),
        patch("app.services.config_service.ConfigService.get", AsyncMock(return_value="docker")),
        patch("app.utils.fs_access.get_public_runtime_help_files", return_value=["/app/FAQ.md"]),
        patch(
            "app.services.ai.runtime.agentscope.workspace._resolve_docker_public_docs_source",
            return_value="/data/host_nanzi/docs",
        ),
        patch.dict("os.environ", {"HOST_DATA_DIR": "/data/host_nanzi"}),
    ):
        raw = await list_accessible_directories.ainvoke({})
        data = json.loads(raw)

        assert data["sandbox_execution_mode"] == "docker_sandbox"
        assert data["user_workspace"]["container_sandbox_root"] == "/workspace"

        subdirs = {d["directory_name"]: d for d in data["user_workspace"]["subdirectories"]}
        assert subdirs["docs"]["container_sandbox_path"] == "/workspace/docs"
        assert subdirs["sessions/conv:abc"]["container_sandbox_path"] == "/workspace/sessions/conv_abc"
        assert subdirs["sessions/conv:abc"]["paths"]["file_tools"] == "sessions/conv_abc"
        assert subdirs["uploads"]["container_sandbox_path"] == "/workspace/uploads"
        # 个人技能源目录：Docker 下以只读方式挂载到 /workspace/personal-skills（不再是 None），
        # 这样沙箱里的 Bash 能直接执行个人技能自带脚本
        assert subdirs["skills"]["container_sandbox_path"] == "/workspace/personal-skills"
        assert subdirs["skills"]["paths"] == {
            "bash": "/workspace/personal-skills",
            "file_tools": "skills",
        }
        assert subdirs["skills"]["path_namespace"] == {
            "bash": "docker_sandbox",
            "file_tools": "backend_service",
        }
        assert "host_physical_path" not in subdirs["docs"]
        assert subdirs["docs"]["paths"]["bash"] == "/workspace/docs"
        assert subdirs["docs"]["paths"]["file_tools"] == "docs"
        assert subdirs["docs"]["path_namespace"] == {
            "bash": "docker_sandbox",
            "file_tools": "backend_service",
        }

        public_dirs = {
            item["directory_name"]: item
            for item in data["public_directories"]["directories"]
        }
        assert public_dirs["docs"]["container_sandbox_path"] == "/workspace/public/docs"
        assert public_dirs["docs"]["paths"]["bash"] == "/workspace/public/docs"
        assert public_dirs["docs"]["paths"]["file_tools"] == "/workspace/public/docs"
        assert public_dirs["docs"]["path_namespace"] == {
            "bash": "docker_sandbox",
            "file_tools": "backend_service",
        }
        assert public_dirs["docs"]["access_via"] == ["Bash", "Read", "Glob", "Grep"]
        assert data["platform_help_files"]
        assert all(item["container_sandbox_path"] is None for item in data["platform_help_files"])
        assert all(item["backend_service_path"].startswith("/app/") for item in data["platform_help_files"])
        assert all(
            item["path_semantics"] == "service_root_host_file_tool_path"
            for item in data["platform_help_files"]
        )
        assert all(item["access_via"] == ["Read", "Glob", "Grep"] for item in data["platform_help_files"])
        assert public_dirs["branding"]["container_sandbox_path"] is None
        assert public_dirs["branding"]["path_namespace"]["bash"] is None
        assert public_dirs["branding"]["access_via"] == ["Read", "Glob", "Grep"]
        assert public_dirs["skills"]["container_sandbox_path"] == "/workspace/skills"
        assert public_dirs["skills"]["path_semantics"] == "per_user_readonly_mounted"
        # Docker 沙箱采用零复制平铺只读直挂：/workspace/skills/<skill_id>/SKILL.md，
        # 不再有隐藏的 .seed 子目录，也不应再引导模型用 ls -a 摸索 .seed。
        skills_description = public_dirs["skills"]["description"]
        assert "只读" in skills_description
        assert ".seed" not in skills_description
        assert "ls -a" not in skills_description
        skills_guideline = next(
            item for item in data["usage_guidelines"] if "两份 skills 的区别" in item
        )
        assert "只读" in skills_guideline
        assert ".seed" not in skills_guideline
        assert "ls -a" not in skills_guideline
        assert "paths.file_tools" in data["usage_guidelines"][0]


@pytest.mark.asyncio
async def test_list_accessible_directories_docker_without_public_docs_mount():
    mock_ctx = SimpleNamespace(
        user_id=203,
        is_admin=False,
        conversation_id="conv-no-docs",
        user_dimensions={"user_name": "wangwu"},
    )

    with (
        patch("app.services.ai.tools.resource_catalog_tools.get_current_agent_context", return_value=mock_ctx),
        patch("app.services.config_service.ConfigService.get", AsyncMock(return_value="docker")),
        patch("app.services.ai.runtime.agentscope.workspace._resolve_docker_public_docs_source", return_value=None),
        patch("app.utils.fs_access.get_public_runtime_help_files", return_value=[]),
    ):
        raw = await list_accessible_directories.ainvoke({})
        data = json.loads(raw)

    public_docs = next(
        item
        for item in data["public_directories"]["directories"]
        if item["directory_name"] == "docs"
    )
    assert public_docs["container_sandbox_path"] is None
    assert public_docs["paths"] == {
        "bash": None,
        "file_tools": public_docs["backend_service_path"],
    }
    assert public_docs["access_via"] == ["Read", "Glob", "Grep"]
    assert "未挂载到沙箱 Bash" in data["usage_guidelines"][4]


@pytest.mark.asyncio
async def test_list_accessible_directories_admin_user():
    mock_ctx = SimpleNamespace(
        user_id=1,
        is_admin=True,
        conversation_id=None,
        user_dimensions={"username": "admin"},
    )

    with (
        patch("app.services.ai.tools.resource_catalog_tools.get_current_agent_context", return_value=mock_ctx),
        patch("app.services.config_service.ConfigService.get", AsyncMock(return_value="local")),
    ):
        raw = await list_accessible_directories.ainvoke({})
        data = json.loads(raw)

        assert data["user_identity"]["is_admin"] is True
        assert "admin_notice" in data
        assert "全量文件浏览器" in data["admin_notice"]


def test_public_docs_directory_fs_access_read_only(tmp_path):
    from app.utils.fs_access import is_path_allowed, is_path_writable, get_public_data_roots
    import os

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    sample_file = docs_dir / "manual.pdf"
    sample_file.write_text("Public manual content")

    user_info = {
        "user_id": 999,
        "username": "normal_user",
        "role": "user",
    }

    with patch("app.utils.fs_access.get_data_base_dir", return_value=str(tmp_path)):
        public_roots = get_public_data_roots()
        assert str(docs_dir) in public_roots

        # 普通用户可以读
        assert is_path_allowed(str(sample_file), user_info) is True
        # 普通用户不可写
        assert is_path_writable(str(sample_file), user_info) is False


def test_enhance_workspace_error_message():
    from app.services.ai.runtime.agentscope.workspace import enhance_workspace_error_message

    # 1. 找不到文件异常
    err1 = FileNotFoundError("No such file or directory: '/workspace/data/docs/FAQ.md'")
    msg1 = enhance_workspace_error_message(err1)
    assert "list_accessible_directories" in msg1
    assert "目标路径不存在、无法访问或权限受限" in msg1

    # 2. 权限受限异常
    err2 = PermissionError("Permission denied: cannot write to '/data/docs/FAQ.md'")
    msg2 = enhance_workspace_error_message(err2)
    assert "list_accessible_directories" in msg2

    # 3. 越界异常
    err3 = ValueError("path escapes Docker workspace: ../../etc/passwd")
    msg3 = enhance_workspace_error_message(err3)
    assert "list_accessible_directories" in msg3

    # 4. 已经包含 list_accessible_directories 的文本不会重复追加
    msg4 = enhance_workspace_error_message("FileNotFoundError: please call list_accessible_directories")
    assert msg4.count("list_accessible_directories") == 1

    # 5. 普通无关异常不追加
    err5 = ZeroDivisionError("division by zero")
    msg5 = enhance_workspace_error_message(err5)
    assert "list_accessible_directories" not in msg5


def test_agent_prompts_file_anti_guessing_guidelines():
    from app.services.ai.agent_prompts import AgentServicePrompts

    # 包含文件工具与 list_accessible_directories 时的 prompt 构建
    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        "你是一个专业助手。",
        runtime_tool_names=[
            "Read",
            "Write",
            "list_accessible_directories",
            "directory_tree_navigator",
            "Bash",
        ],
    )

    # 验证包含防盲猜规则
    assert "文件读写与路径防盲猜规范" in prompt
    assert "严禁盲目臆造不同前缀路径反复试错" in prompt
    assert "list_accessible_directories" in prompt
    # 公共目录（data/docs 等）仍恒只读；团队共享空间按目录授权，单独的 team_directories 分支表达，
    # 提示词不写明的话模型会反复尝试写入、失败后重试。
    assert "平台公共目录（data/docs/、skills/、branding/）" in prompt
    assert "团队共享空间（data/team/）" in prompt
    assert "read_only" in prompt
    assert "查找公共手册/FAQ/文档路径" in prompt
    assert "目录发现与树形导航分工" in prompt
    assert "路径、权限或 Docker/宿主机映射不确定时，**调用 list_accessible_directories**" in prompt
    assert "目标目录已经明确、只需要查看目录树时，调用 directory_tree_navigator" in prompt


def test_platform_docs_are_routed_through_host_file_tools():
    """平台公共文档只读、且必须经宿主侧文件工具检索（沙箱 Bash 不可见）。

    该守则原先内联在全局 system prompt 里，现已下沉到工具层：由 nudge 策略
    （tool_nudge_policy）与目录清单工具描述（resource_catalog_tools）承载，
    因此改为校验实际承载位置，而不是拼接后的全局提示词。
    """
    from pathlib import Path as _Path

    from app.services.ai import tool_nudge_policy
    from app.services.ai.tools import resource_catalog_tools

    nudge_src = _Path(tool_nudge_policy.__file__).read_text(encoding="utf-8")
    catalog_src = _Path(resource_catalog_tools.__file__).read_text(encoding="utf-8")

    # nudge 策略：公共文档仅宿主可读、优先宿主文件工具、禁止递归扫描 /app
    assert "平台公共文档 data/docs/ 仅宿主侧可读" in nudge_src
    assert "优先通过宿主侧文件工具检索" in nudge_src
    assert "禁止递归扫描 /app" in nudge_src
    # 目录清单工具描述：platform_help_files 兜底 + 仅宿主只读访问
    assert "platform_help_files" in catalog_src
    assert "宿主 Read/Glob/Grep" in catalog_src

def test_agent_prompts_directory_navigator_does_not_require_unbound_catalog_tool():
    from app.services.ai.agent_prompts import AgentServicePrompts

    prompt = AgentServicePrompts.prepend_platform_global_system_prompt(
        "你是一个专业助手。",
        runtime_tool_names=["directory_tree_navigator"],
    )

    assert "目标目录已经明确、只需要查看目录树时，调用 directory_tree_navigator" in prompt
    assert "list_accessible_directories" not in prompt


@pytest.mark.asyncio
async def test_list_accessible_directories_k8s_sandbox_uses_docker_aligned_paths():
    """K8s 沙箱的技能路径必须与 Docker 一致（方案 B：两条技能挂载对齐）。

    历史问题：K8s 分支未挂载技能目录，且清单按 ``policy == docker`` 判定，导致
    K8s 下给模型的是宿主绝对路径 ``/app/data/agent_workspaces/<key>/skills``——
    该路径在 K8s 沙箱内并不存在（沙箱内是 ``/workspace/...``）。
    """
    mock_ctx = SimpleNamespace(
        user_id=204,
        is_admin=False,
        conversation_id="conv-k8s",
        user_dimensions={"user_name": "k8suser"},
    )

    with (
        patch(
            "app.services.ai.tools.resource_catalog_tools.get_current_agent_context",
            return_value=mock_ctx,
        ),
        patch(
            "app.services.config_service.ConfigService.get",
            AsyncMock(return_value="k8s"),
        ),
    ):
        raw = await list_accessible_directories.ainvoke({})
        data = json.loads(raw)

        # 机读执行模式必须能区分策略：否则模型在 K8s 下读到的仍是 "docker_sandbox"，
        # 会做出错误的执行环境与路径推断
        assert data["sandbox_execution_mode"] == "k8s_sandbox"

        public_dirs = {
            item["directory_name"]: item
            for item in data["public_directories"]["directories"]
        }
        # 公共技能 = 沙箱内打包副本根（真实技能目录在其隐藏子目录 .seed/ 下）
        assert public_dirs["skills"]["container_sandbox_path"] == "/workspace/skills"
        assert public_dirs["skills"]["paths"]["bash"] == "/workspace/skills"
        # 公共文档：K8s 适配器固定挂载 subPath docs（public_docs_mounted=True）
        assert public_dirs["docs"]["container_sandbox_path"] == "/workspace/public/docs"
        assert public_dirs["docs"]["paths"]["bash"] == "/workspace/public/docs"

        subdirs = {
            d["directory_name"]: d
            for d in data["user_workspace"]["subdirectories"]
        }
        # 个人技能源：只读挂载，路径与 Docker 完全一致（不再是宿主绝对路径）
        assert (
            subdirs["skills"]["container_sandbox_path"]
            == "/workspace/personal-skills"
        )
        assert subdirs["skills"]["paths"]["bash"] == "/workspace/personal-skills"
        assert subdirs["skills"]["path_namespace"]["bash"] == "k8s_sandbox"


@pytest.mark.asyncio
async def test_list_accessible_directories_local_skills_use_backend_path():
    """回归：local 策略下清单里的技能路径与描述都必须是后端真实路径。"""
    mock_ctx = SimpleNamespace(
        user_id=104,
        is_admin=False,
        conversation_id="conv-local-skills",
        user_dimensions={"username": "zhaoliu"},
    )

    with (
        patch("app.services.ai.tools.resource_catalog_tools.get_current_agent_context", return_value=mock_ctx),
        patch("app.services.config_service.ConfigService.get", AsyncMock(return_value="local")),
        patch("app.utils.fs_access.get_platform_skills_root", return_value="/app/data/skills"),
    ):
        raw = await list_accessible_directories.ainvoke({})
        data = json.loads(raw)

    skills = next(
        item
        for item in data["public_directories"]["directories"]
        if item["directory_name"] == "skills"
    )
    # Bash 与宿主文件工具同根：两条路径都是后端技能库
    assert skills["container_sandbox_path"] == "/app/data/skills"
    assert skills["backend_service_path"] == "/app/data/skills"
    assert skills["paths"] == {"bash": "/app/data/skills", "file_tools": "/app/data/skills"}
    assert skills["path_namespace"]["bash"] == "backend_service"
    assert skills["path_semantics"] == "platform_directory"

    # local 下不得再出现沙箱专属路径 / .seed 布局 / ls -a 探测指令
    assert "/workspace/skills" not in skills["description"]
    assert ".seed" not in skills["description"]
    assert "ls -a" not in skills["description"]
    assert "read_skill_instruction(skill_id)" in skills["description"]

    guideline = next(item for item in data["usage_guidelines"] if item.startswith("7."))
    assert "/workspace/skills" not in guideline
    assert ".seed" not in guideline
    assert "/app/data/skills" in guideline
    assert "read_skill_instruction(skill_id)" in guideline



@pytest.mark.asyncio
async def test_list_accessible_directories_e2b_skills_use_e2b_logical_root():
    """回归：e2b 的逻辑根是 /home/user/workspace，且它没有 personal-skills / docs 挂载。"""
    mock_ctx = SimpleNamespace(
        user_id=105,
        is_admin=False,
        conversation_id="conv-e2b-skills",
        user_dimensions={"username": "sunqi"},
    )

    async def _config(key, default=None):
        return "e2b" if key == "sandbox_policy" else default

    with (
        patch("app.services.ai.tools.resource_catalog_tools.get_current_agent_context", return_value=mock_ctx),
        patch("app.services.config_service.ConfigService.get", AsyncMock(side_effect=_config)),
        patch("app.utils.fs_access.get_platform_skills_root", return_value="/app/data/skills"),
    ):
        raw = await list_accessible_directories.ainvoke({})
        data = json.loads(raw)

    assert data["sandbox_execution_mode"] == "e2b_sandbox"
    skills = next(
        item
        for item in data["public_directories"]["directories"]
        if item["directory_name"] == "skills"
    )
    assert skills["paths"]["bash"] == "/home/user/workspace/skills"
    assert skills["paths"]["file_tools"] == "/app/data/skills"
    assert skills["path_namespace"]["bash"] == "e2b_sandbox"
    assert ".seed" in skills["description"]

    subdirs = {d["directory_name"]: d for d in data["user_workspace"]["subdirectories"]}
    # 宿主用户工作区没有挂进 e2b：这些子目录在 Bash 内不存在
    assert subdirs["docs"]["paths"]["bash"] is None
    assert subdirs["skills"]["paths"]["bash"] is None
    assert subdirs["uploads"]["paths"]["bash"] is None
    assert data["user_workspace"]["paths"]["bash"] == "/home/user/workspace"

    docs = next(
        item
        for item in data["public_directories"]["directories"]
        if item["directory_name"] == "docs"
    )
    assert docs["paths"]["bash"] is None


@pytest.mark.asyncio
async def test_list_accessible_directories_ssh_skills_use_configured_workdir():
    """回归：ssh 的技能根跟随 sandbox_ssh_remote_workdir，且是平铺复制（无 .seed）。"""
    mock_ctx = SimpleNamespace(
        user_id=106,
        is_admin=False,
        conversation_id="conv-ssh-skills",
        user_dimensions={"username": "wuba"},
    )

    async def _config(key, default=None):
        if key == "sandbox_policy":
            return "ssh"
        if key == "sandbox_ssh_remote_workdir":
            return "/srv/agent"
        return default

    with (
        patch("app.services.ai.tools.resource_catalog_tools.get_current_agent_context", return_value=mock_ctx),
        patch("app.services.config_service.ConfigService.get", AsyncMock(side_effect=_config)),
        patch("app.utils.fs_access.get_platform_skills_root", return_value="/app/data/skills"),
    ):
        raw = await list_accessible_directories.ainvoke({})
        data = json.loads(raw)

    assert data["sandbox_execution_mode"] == "ssh_sandbox"
    skills = next(
        item
        for item in data["public_directories"]["directories"]
        if item["directory_name"] == "skills"
    )
    # SSH 的 Bash cwd 与技能副本都在 <remote_workdir>/.nanzi-users/<user_key>/ 下
    assert skills["paths"]["bash"] == "/srv/agent/.nanzi-users/wuba__106/skills"
    assert (
        data["user_workspace"]["paths"]["bash"]
        == "/srv/agent/.nanzi-users/wuba__106"
    )
    assert skills["path_namespace"]["bash"] == "ssh_sandbox"
    # ssh 是平铺复制，脚本里不生成 .seed 布局
    assert ".seed" not in skills["description"]
    assert "平铺副本" in skills["description"]

    guideline = next(item for item in data["usage_guidelines"] if item.startswith("7."))
    assert "/srv/agent/.nanzi-users/wuba__106/skills" in guideline
    assert "平铺" in guideline
    assert ".seed" not in guideline


@pytest.mark.asyncio
async def test_projects_directory_is_listed_alongside_docs():
    """`projects/` 与 `docs/` 并列：同为跨会话可写，但装的是成套工程。

    两者语义必须分开写清楚，否则模型会在「报告该放哪个目录」上摇摆：
    docs/ 装单份交付物（报告/表格/PDF），projects/ 装需要整体保留、内部相互引用
    的多文件工程（源码/配置/资源）。
    """
    import os as _os

    mock_ctx = SimpleNamespace(
        user_id=303,
        is_admin=False,
        conversation_id="conv-proj",
        user_dimensions={"username": "wangwu"},
    )

    with (
        patch("app.services.ai.tools.resource_catalog_tools.get_current_agent_context", return_value=mock_ctx),
        patch("app.services.config_service.ConfigService.get", AsyncMock(return_value="local")),
    ):
        raw = await list_accessible_directories.ainvoke({})
        data = json.loads(raw)

    subdirs = {d["directory_name"]: d for d in data["user_workspace"]["subdirectories"]}
    assert "projects" in subdirs, "projects 必须出现在目录清单里"
    project = subdirs["projects"]
    assert project["permission"] == "read_write"
    assert project["category"] == "user_projects"
    assert project["backend_service_path"].endswith("/projects")
    assert project["paths"]["file_tools"] == "projects"
    # 与 docs 同级：同一个用户工作区根下
    assert _os.path.dirname(project["backend_service_path"]) == _os.path.dirname(
        subdirs["docs"]["backend_service_path"]
    )
    # 使用规范里点明两者不互相替代
    assert any("projects/" in line and "docs/" in line for line in data["usage_guidelines"])


@pytest.mark.asyncio
async def test_projects_directory_maps_into_docker_sandbox():
    """Docker 沙箱下 projects/ 随工作区根一起挂载，容器内是 /workspace/projects。"""
    mock_ctx = SimpleNamespace(
        user_id=404,
        is_admin=False,
        conversation_id="conv:proj",
        user_dimensions={"user_name": "zhaoliu"},
    )

    with (
        patch("app.services.ai.tools.resource_catalog_tools.get_current_agent_context", return_value=mock_ctx),
        patch("app.services.config_service.ConfigService.get", AsyncMock(return_value="docker")),
        patch("app.utils.fs_access.get_public_runtime_help_files", return_value=["/app/FAQ.md"]),
        patch(
            "app.services.ai.runtime.agentscope.workspace._resolve_docker_public_docs_source",
            return_value="/data/host_nanzi/docs",
        ),
        patch.dict("os.environ", {"HOST_DATA_DIR": "/data/host_nanzi"}),
    ):
        raw = await list_accessible_directories.ainvoke({})
        data = json.loads(raw)

    subdirs = {d["directory_name"]: d for d in data["user_workspace"]["subdirectories"]}
    assert subdirs["projects"]["container_sandbox_path"] == "/workspace/projects"
    assert subdirs["projects"]["paths"]["bash"] == "/workspace/projects"


@pytest.mark.asyncio
async def test_platform_owned_dirs_are_listed_as_normal_writable_dirs():
    """generated / export / sandbox 都要列出来，且权限与 docs 一样是 read_write。

    它们是本人工作区下的普通目录：用户能读写、AI 也能读写。列出来的目的只是补
    「认知」——以前 AI 完全不知道这些目录存在，被问「我刚生成的图在哪」只能瞎猜；
    「该不该由 AI 直接写」靠 description 引导，不做强制拒绝（沙箱 Bash 本来也绕得过，
    强制拒绝只会制造一条说不清的分层规则）。
    """
    mock_ctx = SimpleNamespace(
        user_id=505,
        is_admin=False,
        conversation_id="conv-owned",
        user_dimensions={"username": "sunqi"},
    )

    with (
        patch("app.services.ai.tools.resource_catalog_tools.get_current_agent_context", return_value=mock_ctx),
        patch("app.services.config_service.ConfigService.get", AsyncMock(return_value="local")),
    ):
        data = json.loads(await list_accessible_directories.ainvoke({}))

    subdirs = {d["directory_name"]: d for d in data["user_workspace"]["subdirectories"]}
    for name, category in (
        ("generated", "platform_generated_artifacts"),
        ("export", "data_export"),
        ("sandbox", "sandbox_runtime"),
    ):
        assert name in subdirs, f"目录清单缺 {name}"
        assert subdirs[name]["permission"] == "read_write", f"{name} 不应被降级为只读"
        assert subdirs[name]["category"] == category

    # generated 的说明要引导「交付物写 docs / 用 publish_generated_file」，而不是宣称只读
    desc = subdirs["generated"]["description"]
    assert "publish_generated_file" in desc and "docs/" in desc
    # 使用规范也点明了这三个目录的来源
    assert any("generated/" in line and "sandbox/" in line for line in data["usage_guidelines"])


@pytest.mark.asyncio
async def test_directory_catalog_skill_ids_respect_agent_allowlist(monkeypatch):
    """skills_custom=True 时，目录的 available_skill_ids 必须与运行时白名单同口径。"""
    mock_ctx = SimpleNamespace(
        user_id=606,
        is_admin=False,
        conversation_id="conv-skill-allowlist",
        user_dimensions={"username": "wangwu"},
        skills_custom=True,
        skills=["alpha"],
    )

    async def _forbidden():
        return {"gamma"}

    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids", _forbidden
    )
    monkeypatch.setattr(
        "app.services.ai.skill_resolver.list_global_skill_metas",
        lambda: [{"id": "alpha"}, {"id": "beta"}, {"id": "gamma"}],
    )

    with (
        patch("app.services.ai.tools.resource_catalog_tools.get_current_agent_context", return_value=mock_ctx),
        patch("app.services.config_service.ConfigService.get", AsyncMock(return_value="local")),
    ):
        data = json.loads(await list_accessible_directories.ainvoke({}))

    skills_entry = {
        item["directory_name"]: item
        for item in data["public_directories"]["directories"]
    }["skills"]
    assert skills_entry["available_skill_ids"] == ["alpha"]


@pytest.mark.asyncio
async def test_directory_catalog_empty_skill_allowlist_hides_all_skills(monkeypatch):
    mock_ctx = SimpleNamespace(
        user_id=607,
        is_admin=False,
        conversation_id="conv-skill-empty",
        user_dimensions={"username": "wangwu"},
        skills_custom=True,
        skills=[],
    )

    async def _forbidden():
        return set()

    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids", _forbidden
    )
    monkeypatch.setattr(
        "app.services.ai.skill_resolver.list_global_skill_metas",
        lambda: [{"id": "alpha"}, {"id": "beta"}],
    )

    with (
        patch("app.services.ai.tools.resource_catalog_tools.get_current_agent_context", return_value=mock_ctx),
        patch("app.services.config_service.ConfigService.get", AsyncMock(return_value="local")),
    ):
        data = json.loads(await list_accessible_directories.ainvoke({}))

    skills_entry = {
        item["directory_name"]: item
        for item in data["public_directories"]["directories"]
    }["skills"]
    assert skills_entry["available_skill_ids"] == []


@pytest.mark.asyncio
async def test_team_guideline_bans_bash_writes_and_qualifies_patch_tool_in_local_mode():
    """local 没有团队只读挂载：指南不得给出 /workspace/.team 或把补丁工具说成必选。"""
    mock_ctx = SimpleNamespace(
        user_id=808,
        is_admin=False,
        conversation_id="conv-team-guideline",
        user_dimensions={"username": "zhaoliu"},
    )

    with (
        patch(
            "app.services.ai.tools.resource_catalog_tools.get_current_agent_context",
            return_value=mock_ctx,
        ),
        patch("app.services.config_service.ConfigService.get", AsyncMock(return_value="local")),
    ):
        data = json.loads(await list_accessible_directories.ainvoke({}))

    guideline = next(item for item in data["usage_guidelines"] if item.startswith("8."))
    assert "禁止用 Bash 直接写团队目录" in guideline
    assert "apply_team_patch" in guideline
    assert "若该工具已绑定" in guideline
    assert "/workspace/.team" not in guideline


@pytest.mark.asyncio
async def test_team_guideline_hides_readonly_view_when_k8s_user_mount_failure_active():
    """K8s 该用户命中挂载失败熔断时，描述和指南不能再声称有只读视图。"""
    mock_ctx = SimpleNamespace(
        user_id=909,
        is_admin=False,
        conversation_id="conv-k8s-team-failure",
        user_dimensions={"username": "k8suser"},
    )
    fake_plan = SimpleNamespace(
        entries=[SimpleNamespace(space_id="sp-1")],
        signature="sig",
    )

    with (
        patch(
            "app.services.ai.tools.resource_catalog_tools.get_current_agent_context",
            return_value=mock_ctx,
        ),
        patch("app.services.config_service.ConfigService.get", AsyncMock(return_value="k8s")),
        patch(
            "app.services.ai.runtime.agentscope.team_mounts.plan_from_user_snapshot",
            return_value=fake_plan,
        ),
        patch(
            "app.services.ai.runtime.agentscope.workspace.k8s_team_mounts_capability_sync",
            return_value=True,
        ),
        patch(
            "app.services.ai.runtime.agentscope.workspace._sandbox_user_key_from_user_info",
            return_value="k8s-user",
        ),
        patch(
            "app.services.ai.runtime.agentscope.workspace._k8s_team_mount_failure_active",
            return_value=True,
        ),
    ):
        data = json.loads(await list_accessible_directories.ainvoke({}))

    team = data["team_directories"]
    guideline = next(item for item in data["usage_guidelines"] if item.startswith("8."))
    assert "沙箱 Bash 里的团队目录是只读视图" not in team["description"]
    assert "/workspace/.team" not in team["description"]
    assert "沙箱 Bash 里的团队目录是只读视图" not in guideline
    assert "/workspace/.team" not in guideline
    assert "当前运行时没有把团队目录挂进沙箱 Bash" in guideline
