import os

import pytest

from app.utils.fs_access import (
    get_allowed_fs_roots,
    get_public_runtime_help_files,
    get_user_docs_dir,
    get_user_sessions_dir,
    get_user_sandbox_dir,
    get_user_uploads_dir,
    is_fs_virtual_root,
    is_path_allowed,
    is_path_writable,
    is_runtime_path_allowed,
    is_runtime_path_writable,
    is_public_fs_path,
    is_session_dir_name,
    is_session_workdir_path,
    normalize_fs_path,
)
from app.utils.fs_paths import get_data_base_dir

pytestmark = pytest.mark.no_infrastructure


def test_regular_user_allowed_roots_include_platform_skills(tmp_path, monkeypatch):
    base = str(tmp_path / "data")
    uploads = os.path.join(base, "uploads")
    skills = str(tmp_path / "home-skills")
    os.makedirs(uploads, exist_ok=True)
    os.makedirs(skills, exist_ok=True)

    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: skills)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: os.path.join(base, "agent_workspaces"),
    )

    user_info = {"user_id": 1, "user_name": "alice", "role": "user"}
    roots = get_allowed_fs_roots(user_info)
    norm_roots = [os.path.normpath(r) for r in roots]
    assert os.path.normpath(skills) in norm_roots


def test_regular_user_allowed_roots_include_public_and_private(tmp_path, monkeypatch):
    base = str(tmp_path / "data")
    uploads = os.path.join(base, "uploads")
    branding = os.path.join(base, "branding")
    private = os.path.join(base, "agent_workspaces", "alice__1", "conv-1")
    os.makedirs(uploads, exist_ok=True)
    os.makedirs(branding, exist_ok=True)
    os.makedirs(private, exist_ok=True)

    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: None)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: os.path.join(base, "agent_workspaces"),
    )

    user_info = {"user_id": 1, "user_name": "alice", "role": "user"}
    roots = get_allowed_fs_roots(user_info)
    norm_roots = [os.path.normpath(r) for r in roots]
    assert os.path.normpath(uploads) not in norm_roots
    assert os.path.normpath(branding) in norm_roots
    assert os.path.normpath(os.path.join(base, "agent_workspaces", "alice__1")) in norm_roots


def test_normalize_fs_path_supports_platform_skills_outside_data(tmp_path, monkeypatch):
    base = str(tmp_path / "data")
    skills = str(tmp_path / "home-skills")
    skill_file = os.path.join(skills, "demo-skill", "SKILL.md")
    os.makedirs(os.path.dirname(skill_file), exist_ok=True)
    with open(skill_file, "w", encoding="utf-8") as handle:
        handle.write("demo")

    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: skills)

    resolved = normalize_fs_path(skill_file)
    assert resolved == os.path.normpath(skill_file)


def test_regular_user_cannot_access_other_workspace(tmp_path, monkeypatch):
    base = str(tmp_path / "data")
    other = os.path.join(base, "agent_workspaces", "bob__2", "secret.txt")
    os.makedirs(os.path.dirname(other), exist_ok=True)
    with open(other, "w", encoding="utf-8") as handle:
        handle.write("secret")

    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: None)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: os.path.join(base, "agent_workspaces"),
    )

    user_info = {"user_id": 1, "user_name": "alice", "role": "user"}
    assert not is_path_allowed(other, user_info)


def test_runtime_path_authorization_does_not_rewrite_external_workspace_prefix(
    tmp_path,
    monkeypatch,
):
    base = tmp_path / "data"
    own_root = base / "agent_workspaces" / "alice__1"
    external_root = tmp_path / "legacy" / "agent_workspaces" / "alice__1"
    public_docs = base / "docs"
    for directory in (own_root, external_root, public_docs):
        directory.mkdir(parents=True)

    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: None)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: str(base / "agent_workspaces"),
    )

    user_info = {"user_id": 1, "user_name": "alice", "role": "user"}
    assert is_runtime_path_allowed(str(own_root / "note.txt"), user_info)
    assert is_runtime_path_allowed("/app/data/docs/manual.md", user_info)
    assert not is_runtime_path_allowed(str(external_root / "secret.txt"), user_info)
    assert not is_runtime_path_writable(str(external_root / "secret.txt"), user_info)


def test_runtime_path_allows_only_explicit_public_document_symlink_targets(
    tmp_path,
    monkeypatch,
):
    base = tmp_path / "data"
    public_docs = base / "docs"
    public_docs.mkdir(parents=True)

    project_root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    for name in ("FAQ.md", "README.md"):
        os.symlink(os.path.join(project_root, name), public_docs / name)
    os.symlink(os.path.join(project_root, "docker", "README.md"), public_docs / "docker-readme.md")

    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: None)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: str(base / "agent_workspaces"),
    )

    user_info = {"user_id": 1, "user_name": "alice", "role": "user"}
    assert is_runtime_path_allowed(str(public_docs / "FAQ.md"), user_info)
    assert is_runtime_path_allowed(str(public_docs / "README.md"), user_info)
    assert not is_runtime_path_allowed(str(public_docs / "docker-readme.md"), user_info)
    assert not is_runtime_path_writable(str(public_docs / "FAQ.md"), user_info)


def test_runtime_help_whitelist_allows_only_direct_root_markdown_files(
    tmp_path,
    monkeypatch,
):
    from app.utils import fs_access

    project_root = tmp_path / "service"
    module_path = project_root / "app" / "utils" / "fs_access.py"
    module_path.parent.mkdir(parents=True)
    root_help = project_root / "HELP.md"
    nested_help = project_root / "docs" / "nested.md"
    root_text = project_root / "notes.txt"
    root_help.write_text("help", encoding="utf-8")
    nested_help.parent.mkdir()
    nested_help.write_text("nested", encoding="utf-8")
    root_text.write_text("not help", encoding="utf-8")

    base = tmp_path / "data"
    base.mkdir()
    monkeypatch.setattr(fs_access, "__file__", str(module_path))
    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr(fs_access, "get_platform_skills_root", lambda: None)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: str(base / "agent_workspaces"),
    )

    user_info = {"user_id": 1, "user_name": "alice", "role": "user"}
    assert fs_access.is_runtime_path_allowed(str(root_help), user_info)
    assert fs_access.is_path_allowed(str(root_help), user_info)
    assert not fs_access.is_runtime_path_writable(str(root_help), user_info)
    assert not fs_access.is_path_allowed(str(nested_help), user_info)
    assert not fs_access.is_runtime_path_allowed(str(root_text), user_info)
    assert str(root_help) in get_public_runtime_help_files()
    assert str(nested_help) not in get_public_runtime_help_files()


def test_regular_user_cannot_escape_workspace_through_symlink(tmp_path, monkeypatch):
    base = str(tmp_path / "data")
    own_root = os.path.join(base, "agent_workspaces", "alice__1")
    other_root = os.path.join(base, "agent_workspaces", "bob__2")
    other_file = os.path.join(other_root, "secret.txt")
    link = os.path.join(own_root, "linked-other")
    os.makedirs(own_root, exist_ok=True)
    os.makedirs(other_root, exist_ok=True)
    with open(other_file, "w", encoding="utf-8") as handle:
        handle.write("secret")
    os.symlink(other_root, link, target_is_directory=True)

    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: None)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: os.path.join(base, "agent_workspaces"),
    )

    user_info = {"user_id": 1, "user_name": "alice", "role": "user"}
    assert not is_path_allowed(os.path.join(link, "secret.txt"), user_info)


def test_admin_can_access_full_data_tree(tmp_path, monkeypatch):
    base = str(tmp_path / "data")
    os.makedirs(base, exist_ok=True)
    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: base)

    admin = {"user_id": 99, "user_name": "admin", "role": "admin"}
    assert is_fs_virtual_root(None, base)
    assert get_allowed_fs_roots(admin) == [os.path.normpath(base)]
    assert is_path_allowed(os.path.join(base, "agent_workspaces", "bob__2"), admin)


def test_writable_only_within_own_workspace(tmp_path, monkeypatch):
    base = str(tmp_path / "data")
    own_file = os.path.join(base, "agent_workspaces", "alice__1", "conv-1", "note.txt")
    own_root = os.path.join(base, "agent_workspaces", "alice__1")
    own_upload = os.path.join(base, "agent_workspaces", "alice__1", "uploads", "pic.png")
    legacy_uploads_file = os.path.join(base, "uploads", "note.txt")
    other_file = os.path.join(base, "agent_workspaces", "bob__2", "conv-1", "note.txt")
    os.makedirs(os.path.dirname(own_file), exist_ok=True)
    os.makedirs(os.path.dirname(own_upload), exist_ok=True)
    os.makedirs(os.path.dirname(legacy_uploads_file), exist_ok=True)
    os.makedirs(os.path.dirname(other_file), exist_ok=True)

    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: None)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: os.path.join(base, "agent_workspaces"),
    )

    user_info = {"user_id": 1, "user_name": "alice", "role": "user"}
    assert not is_path_allowed(legacy_uploads_file, user_info)
    assert not is_path_writable(legacy_uploads_file, user_info)
    assert is_path_allowed(own_upload, user_info)
    assert is_path_writable(own_upload, user_info)
    assert is_path_writable(own_file, user_info)
    assert is_path_writable(own_root, user_info)
    assert not is_path_writable(other_file, user_info)
    assert not is_path_writable(os.path.join(base, "agent_workspaces", "bob__2"), user_info)


def test_get_user_uploads_dir(tmp_path, monkeypatch):
    base = str(tmp_path / "data")
    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: base)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: os.path.join(base, "agent_workspaces"),
    )
    user_info = {"user_id": 1, "user_name": "alice", "role": "user"}
    expected = os.path.normpath(os.path.join(base, "agent_workspaces", "alice__1", "uploads"))
    assert get_user_uploads_dir(user_info) == expected


def test_get_user_docs_dir(tmp_path, monkeypatch):
    base = str(tmp_path / "data")
    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: base)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: os.path.join(base, "agent_workspaces"),
    )
    user_info = {"user_id": 1, "user_name": "alice", "role": "user"}
    expected = os.path.normpath(os.path.join(base, "agent_workspaces", "alice__1", "docs"))
    assert get_user_docs_dir(user_info) == expected


def test_user_workspace_paths_stable_for_cjk_user_name(tmp_path, monkeypatch):
    """中文账号名：上传/文档/会话目录必须落在**同一个稳定根**下。

    ``get_user_private_workspace_root`` 与 ``resolve_user_docs_dir`` 各自算一次
    user_key；只要其中任何一次落到随机兜底，同一次会话里上传的文件与工具读的
    目录就会错位（表现为「图片不在你的工作区」「看不到刚生成的文件」）。
    """
    base = str(tmp_path / "data")
    ws_root = os.path.join(base, "agent_workspaces")
    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: base)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: ws_root,
    )
    from app.services.ai.runtime.agentscope.workspace import (
        resolve_user_docs_dir,
        resolve_user_sessions_dir,
    )
    from app.utils.fs_access import get_user_private_workspace_root

    user_info = {"user_id": 42, "user_name": "张三", "role": "user"}

    first_root = get_user_private_workspace_root(user_info)
    second_root = get_user_private_workspace_root(user_info)
    assert first_root == second_root
    user_key = os.path.basename(first_root)
    assert user_key.startswith("user_")

    def _parent_name(path: str) -> str:
        return os.path.basename(os.path.dirname(path))

    assert _parent_name(get_user_uploads_dir(user_info)) == user_key
    assert _parent_name(get_user_docs_dir(user_info)) == user_key
    assert (
        _parent_name(resolve_user_docs_dir(root=ws_root, user_id=42, user_info=user_info))
        == user_key
    )
    assert (
        _parent_name(
            resolve_user_sessions_dir(root=ws_root, user_id=42, user_info=user_info)
        )
        == user_key
    )


def test_get_user_sessions_dir(tmp_path, monkeypatch):
    base = str(tmp_path / "data")
    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: base)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: os.path.join(base, "agent_workspaces"),
    )
    user_info = {"user_id": 1, "user_name": "alice", "role": "user"}
    expected = os.path.normpath(os.path.join(base, "agent_workspaces", "alice__1", "sessions"))
    assert get_user_sessions_dir(user_info) == expected


def test_is_session_dir_name():
    assert is_session_dir_name("f50e7890-8882-4dd7-b97f-598cd324826f") is True
    assert is_session_dir_name("conv_abc") is True
    assert is_session_dir_name("docs") is False
    assert is_session_dir_name("uploads") is False
    assert is_session_dir_name("sessions") is False
    assert is_session_dir_name("test") is False


def test_is_session_workdir_path(tmp_path):
    user_root = os.path.join(tmp_path, "alice__1")
    new_session = os.path.join(user_root, "sessions", "f50e7890-8882-4dd7-b97f-598cd324826f")
    legacy_session = os.path.join(user_root, "f50e7890-8882-4dd7-b97f-598cd324826f")
    assert is_session_workdir_path(user_root, new_session) is True
    assert is_session_workdir_path(user_root, legacy_session) is True
    assert is_session_workdir_path(user_root, os.path.join(user_root, "docs")) is False
    assert is_session_workdir_path(user_root, os.path.join(user_root, "sessions", "test")) is False


def test_get_user_sandbox_dir(tmp_path, monkeypatch):
    base = str(tmp_path / "data")
    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: base)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: os.path.join(base, "agent_workspaces"),
    )
    user_info = {"user_id": 1, "user_name": "alice", "role": "user"}
    expected = os.path.normpath(os.path.join(base, "agent_workspaces", "alice__1", "sandbox"))
    assert get_user_sandbox_dir(user_info) == expected


def test_is_public_fs_path(tmp_path, monkeypatch):
    base = str(tmp_path / "data")
    branding = os.path.join(base, "branding")
    docs = os.path.join(base, "docs")
    skills = str(tmp_path / "platform-skills")
    user_ws = os.path.join(base, "agent_workspaces", "alice__1")
    os.makedirs(branding, exist_ok=True)
    os.makedirs(docs, exist_ok=True)
    os.makedirs(skills, exist_ok=True)
    os.makedirs(user_ws, exist_ok=True)

    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: skills)

    assert is_public_fs_path(branding) is True
    assert is_public_fs_path(os.path.join(branding, "logo.png")) is True
    assert is_public_fs_path(docs) is True
    assert is_public_fs_path(os.path.join(docs, "manual.md")) is True
    assert is_public_fs_path(skills) is True
    assert is_public_fs_path(os.path.join(skills, "weather", "SKILL.md")) is True

    assert is_public_fs_path(user_ws) is False
    assert is_public_fs_path(os.path.join(user_ws, "docs", "note.md")) is False
    assert is_public_fs_path(None) is False


def test_public_fs_roots_dedupe_same_name_and_prefer_skills_dir(tmp_path, monkeypatch):
    """同名公共根只保留一个：SKILLS_DIR 回退到 ~/.agents/skills 时不能出现两个 skills。"""
    base = str(tmp_path / "data")
    data_skills = os.path.join(base, "skills")
    home_skills = os.path.join(str(tmp_path / "home-skills"), "skills")
    os.makedirs(data_skills, exist_ok=True)
    os.makedirs(home_skills, exist_ok=True)
    # data/skills 里放个文件，用来确认被保留的不是这个空占位目录
    with open(os.path.join(data_skills, "placeholder.txt"), "w", encoding="utf-8") as handle:
        handle.write("placeholder")

    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: base)
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: home_skills)

    from app.utils.fs_access import get_public_fs_roots

    roots = get_public_fs_roots()
    names = [os.path.basename(root) for root in roots]
    assert names.count("skills") == 1
    assert os.path.normpath(home_skills) in [os.path.normpath(root) for root in roots]
    assert os.path.normpath(data_skills) not in [os.path.normpath(root) for root in roots]


def test_private_workspace_root_is_realpath_and_writable(tmp_path, monkeypatch):
    """data 根是软链时：私有根必须返回 realpath，且目录内写入判定仍为可写。"""
    real_base = tmp_path / "data-real"
    link_base = tmp_path / "data"
    private_dir = real_base / "agent_workspaces" / "alice__1"
    private_dir.mkdir(parents=True)
    link_base.symlink_to(real_base, target_is_directory=True)

    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: str(link_base))
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: str(link_base))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: None)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: str(link_base / "agent_workspaces"),
    )

    from app.utils.fs_access import get_user_private_workspace_root

    user_info = {"user_id": 1, "user_name": "alice", "role": "user"}
    root = get_user_private_workspace_root(user_info)
    assert root == os.path.normpath(os.path.realpath(private_dir))

    target = os.path.join(root, "note.txt")
    with open(target, "w", encoding="utf-8") as handle:
        handle.write("note")
    assert is_path_allowed(target, user_info) is True
    assert is_path_writable(target, user_info) is True
    assert is_path_writable(root, user_info) is True


def _patch_fs_roots(monkeypatch, data_base: str, skills_root: str | None = None) -> None:
    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: data_base)
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: data_base)
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: skills_root)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: os.path.join(data_base, "agent_workspaces"),
    )


def test_public_dir_symlink_stays_accessible_for_regular_user(tmp_path, monkeypatch):
    """公共目录里挂的软链（data/docs/platform -> 外部）普通用户仍要能进。

    回归点：授权根改成 realpath 口径后，第 2 段只剩真实路径比较，
    under_base 的逻辑前缀失配 → 公共目录内的软链整片 403（该能力是代码里明写支持的）。
    """
    data = os.path.realpath(str(tmp_path / "data"))
    docs = os.path.join(data, "docs")
    outside = os.path.realpath(str(tmp_path / "outside"))
    os.makedirs(docs, exist_ok=True)
    os.makedirs(outside, exist_ok=True)
    link = os.path.join(docs, "platform")
    if not os.path.lexists(link):
        os.symlink(outside, link)
    with open(os.path.join(outside, "manual.md"), "w", encoding="utf-8") as handle:
        handle.write("manual")

    _patch_fs_roots(monkeypatch, data)
    user_info = {"user_id": 1, "user_name": "alice", "role": "user"}
    assert is_path_allowed(link, user_info) is True
    assert is_path_allowed(os.path.join(link, "manual.md"), user_info) is True


def test_same_name_skills_root_accessible_public_and_not_duplicated(tmp_path, monkeypatch):
    """skills 同名时（SKILLS_DIR 回退）：判定为公共就必须读得到，且授权根不能重复同一物理目录。"""
    data = os.path.realpath(str(tmp_path / "data"))
    data_skills = os.path.join(data, "skills")
    home_skills = os.path.join(str(tmp_path / "home-skills"), "skills")
    os.makedirs(os.path.join(data_skills, "inner"), exist_ok=True)
    os.makedirs(home_skills, exist_ok=True)

    _patch_fs_roots(monkeypatch, data, home_skills)
    user_info = {"user_id": 1, "user_name": "alice", "role": "user"}

    assert is_public_fs_path(data_skills) is True
    assert is_path_allowed(data_skills, user_info) is True

    from app.utils.fs_access import get_allowed_fs_roots

    roots = get_allowed_fs_roots(user_info)
    real_roots = [os.path.realpath(root) for root in roots]
    assert len(set(real_roots)) == len(real_roots), "授权根不能出现同一物理目录的两个别名"
    assert os.path.normpath(data_skills) in [os.path.normpath(root) for root in roots]


def test_logical_data_base_counts_as_virtual_root(tmp_path, monkeypatch):
    """data 根是软链时，旧书签给的逻辑 data 根也必须认成虚拟根（prefer 判空短路依赖它）。"""
    real = os.path.realpath(str(tmp_path / "data-real"))
    os.makedirs(os.path.join(real, "docs"), exist_ok=True)
    link = os.path.join(str(tmp_path), "data")
    if not os.path.lexists(link):
        os.symlink(real, link)

    _patch_fs_roots(monkeypatch, real)
    assert is_fs_virtual_root(real) is True
    assert is_fs_virtual_root(link) is True
    assert is_fs_virtual_root(os.path.join(link, "docs")) is False
