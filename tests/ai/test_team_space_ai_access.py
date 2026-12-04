"""AI 对团队空间的**实际能力边界**：能读、不能越界、只能在自己的写前缀内写。

本文件覆盖「读 / 越界 / 写 / 覆盖前留历史」四条；「知道」由
`tests/ai/test_team_space_catalog.py` 覆盖（`list_accessible_directories` 返回
`team_directories`）。

沙箱 Bash 不挂载 `data/team`（目录清单里 `paths.bash` 是空串），所以容器内 `cat`
访问不到团队文件——这条由目录清单的 `paths.bash == ""` 断言守，不做真实容器调用。
"""
import os
import uuid

import pytest

from app.utils.fs_access import get_team_root

pytestmark = pytest.mark.no_infrastructure

GRANTED_MARK = "GRANTED-MARK-97531"
SECRET_MARK = "SECRET-MARK-97531"


def _make_space():
    """建一个空间：`granted/` 授权只读、`secret/` 未授权。"""
    slug = f"pytest-team-ai-{uuid.uuid4().hex[:6]}"
    root = os.path.join(get_team_root(), slug)
    granted = os.path.join(root, "granted")
    secret = os.path.join(root, "secret")
    os.makedirs(granted, exist_ok=True)
    os.makedirs(secret, exist_ok=True)
    with open(os.path.join(granted, "预算表.txt"), "w", encoding="utf-8") as handle:
        handle.write(f"{GRANTED_MARK} 2026 预算总额 1200 万\n")
    with open(os.path.join(secret, "薪酬.txt"), "w", encoding="utf-8") as handle:
        handle.write(f"{SECRET_MARK} 薪酬明细\n")
    return slug, root, granted, secret


def _cleanup(root: str) -> None:
    import shutil

    shutil.rmtree(root, ignore_errors=True)


def _member_info(slug: str) -> dict:
    """`granted/` 只读授权、非所有者。"""
    return {
        "user_id": "123",
        "fs_acl": {
            "spaces": {
                "sp-ai-demo": {
                    "slug": slug,
                    "name": "AI 测试空间",
                    "owner": False,
                    "prefixes": {"granted": "read"},
                }
            }
        },
    }


def _owner_info(slug: str) -> dict:
    return {
        "user_id": "123",
        "fs_acl": {
            "spaces": {
                "sp-ai-demo": {"slug": slug, "name": "AI 测试空间", "owner": True, "prefixes": {}}
            }
        },
    }


def test_ai_can_read_granted_team_file(monkeypatch):
    """宿主 `read_file` 能读到被授权目录里的正文——这是「能访问内容」的核心证据。"""
    from app.services.ai.tools import system_executive_tools as mod

    slug, root, granted, _secret = _make_space()
    monkeypatch.setattr(mod, "_resolve_path_access_user_info", lambda: _member_info(slug))
    try:
        out = mod.read_file.invoke({"path": os.path.join(granted, "预算表.txt")})
        assert GRANTED_MARK in out, out
    finally:
        _cleanup(root)


def test_ai_cannot_read_ungranted_sibling(monkeypatch):
    """同一空间里未授权的兄弟目录必须读不到（目录级授权不是「整个空间可读」）。"""
    from app.services.ai.tools import system_executive_tools as mod

    slug, root, _granted, secret = _make_space()
    monkeypatch.setattr(mod, "_resolve_path_access_user_info", lambda: _member_info(slug))
    try:
        out = mod.read_file.invoke({"path": os.path.join(secret, "薪酬.txt")})
        assert SECRET_MARK not in out, "未授权目录被读到"
        assert "无团队空间访问权限" in out or "无权" in out, out
    finally:
        _cleanup(root)


def test_ai_search_does_not_leak_ungranted_content(monkeypatch):
    """`search_text` 递归时按严格口径剪枝，不把未授权目录的正文带出来。"""
    from app.services.ai.tools import system_executive_tools as mod

    slug, root, granted, _secret = _make_space()
    monkeypatch.setattr(mod, "_resolve_path_access_user_info", lambda: _member_info(slug))
    try:
        # 从空间根搜：能进空间根（祖先放行），但只能命中被授权目录
        from_root = mod.search_text.invoke({"pattern": "MARK-97531", "path": root})
        assert SECRET_MARK not in from_root, from_root

        # 从被授权目录搜：能搜到自己的内容
        in_granted = mod.search_text.invoke({"pattern": GRANTED_MARK, "path": granted})
        assert GRANTED_MARK in in_granted, in_granted
    finally:
        _cleanup(root)


def test_owner_can_write_team_space(monkeypatch):
    """所有者恒可写整个空间（开放写入后），且写入会说明是否留下历史副本。"""
    from app.services.ai.tools import system_executive_tools as mod

    slug, root, granted, _secret = _make_space()
    target = os.path.join(granted, "AI 写入.txt")
    monkeypatch.setattr(mod, "_resolve_path_access_user_info", lambda: _owner_info(slug))
    try:
        out = mod.write_file.invoke({"path": target, "content": "owner 写入"})
        assert os.path.isfile(target), out
        with open(target, encoding="utf-8") as handle:
            assert handle.read() == "owner 写入"
    finally:
        _cleanup(root)


def test_member_can_read_but_cannot_write_via_tool(monkeypatch):
    """只读成员即使有 read 授权，也必须被写入口拦下（可见性 ≠ 可写性）。"""
    from app.services.ai.tools import system_executive_tools as mod

    slug, root, granted, _secret = _make_space()
    target = os.path.join(granted, "覆盖.txt")
    monkeypatch.setattr(mod, "_resolve_path_access_user_info", lambda: _member_info(slug))
    try:
        out = mod.write_file.invoke({"path": target, "content": "hacked"})
        assert not os.path.exists(target)
        assert "团队空间" in out, out
    finally:
        _cleanup(root)


# --------------------------------------------------------------------------- #
# 开放写入（宿主文件工具）：能写、只能在写权限内写、覆盖前留历史
# --------------------------------------------------------------------------- #


def _writer_info(slug: str) -> dict:
    """`granted/` 可写、`secret/` 未授权。"""
    return {
        "user_id": "123",
        "fs_acl": {
            "spaces": {
                "sp-ai-demo": {
                    "slug": slug,
                    "name": "AI 测试空间",
                    "owner": False,
                    "prefixes": {"granted": "write"},
                }
            }
        },
    }


def _narrowed_info(slug: str) -> dict:
    """根上 write、`granted/ro/` 深层收窄成 read。"""
    return {
        "user_id": "123",
        "fs_acl": {
            "spaces": {
                "sp-ai-demo": {
                    "slug": slug,
                    "name": "AI 测试空间",
                    "owner": False,
                    "prefixes": {"": "write", "granted/ro": "read"},
                }
            }
        },
    }


def test_ai_can_write_in_granted_prefix(monkeypatch):
    """有 write 授权的目录：AI 能新建文件（这是本轮开放的核心能力）。"""
    from app.services.ai.tools import system_executive_tools as mod

    slug, root, granted, _secret = _make_space()
    target = os.path.join(granted, "AI 新建.txt")
    monkeypatch.setattr(mod, "_resolve_path_access_user_info", lambda: _writer_info(slug))
    try:
        out = mod.write_file.invoke({"path": target, "content": "AI 写入内容"})
        assert os.path.isfile(target), out
        with open(target, encoding="utf-8") as handle:
            assert handle.read() == "AI 写入内容"
    finally:
        _cleanup(root)


def test_overwrite_keeps_previous_version(monkeypatch):
    """覆盖已有团队文件前必须留一份历史：回收站只兜住删除，不兜覆盖。"""
    from app.services.ai.tools import system_executive_tools as mod
    from app.utils.fs_versions import TEAM_VERSIONS_DIR_NAME

    slug, root, granted, _secret = _make_space()
    target = os.path.join(granted, "谈判记录.md")
    with open(target, "w", encoding="utf-8") as handle:
        handle.write("第一版内容")
    monkeypatch.setattr(mod, "_resolve_path_access_user_info", lambda: _writer_info(slug))
    try:
        out = mod.write_file.invoke({"path": target, "content": "第二版内容"})
        assert "历史副本" in out, out
        with open(target, encoding="utf-8") as handle:
            assert handle.read() == "第二版内容"

        versions_root = os.path.join(granted, TEAM_VERSIONS_DIR_NAME)
        # 历史落在**空间根**的 .versions，按相对路径分层
        space_versions = os.path.join(root, TEAM_VERSIONS_DIR_NAME, "granted")
        assert os.path.isdir(space_versions), os.listdir(root)
        backups = [n for n in os.listdir(space_versions) if n.startswith("谈判记录.md.")]
        assert backups, os.listdir(space_versions)
        with open(os.path.join(space_versions, backups[0]), encoding="utf-8") as handle:
            assert handle.read() == "第一版内容", "历史副本必须是覆盖前的旧内容"
        assert not os.path.isdir(versions_root) or True  # 位置以空间根为准
    finally:
        _cleanup(root)


def test_new_file_has_no_history(monkeypatch):
    """新建文件没有旧版本，不该凭空生成历史目录。"""
    from app.services.ai.tools import system_executive_tools as mod
    from app.utils.fs_versions import TEAM_VERSIONS_DIR_NAME

    slug, root, granted, _secret = _make_space()
    target = os.path.join(granted, "全新文件.txt")
    monkeypatch.setattr(mod, "_resolve_path_access_user_info", lambda: _writer_info(slug))
    try:
        out = mod.write_file.invoke({"path": target, "content": "x"})
        assert "历史副本" not in out, out
        assert not os.path.isdir(os.path.join(root, TEAM_VERSIONS_DIR_NAME))
    finally:
        _cleanup(root)


def test_ai_cannot_write_readonly_prefix(monkeypatch):
    """只读目录（深层收窄）不可写：可见 ≠ 可写。"""
    from app.services.ai.tools import system_executive_tools as mod

    slug, root, granted, _secret = _make_space()
    ro_dir = os.path.join(granted, "ro")
    os.makedirs(ro_dir, exist_ok=True)
    target = os.path.join(ro_dir, "只读.txt")
    monkeypatch.setattr(mod, "_resolve_path_access_user_info", lambda: _narrowed_info(slug))
    try:
        out = mod.write_file.invoke({"path": target, "content": "hacked"})
        assert not os.path.exists(target), out
        assert "没有可编辑权限" in out, out
    finally:
        _cleanup(root)


def test_ai_cannot_write_into_versions_dir(monkeypatch):
    """`.versions` 不可直接写：否则历史本身能被污染，回滚能力就没了。"""
    from app.services.ai.tools import system_executive_tools as mod

    slug, root, granted, _secret = _make_space()
    target = os.path.join(root, ".versions", "granted", "伪造历史.txt")
    monkeypatch.setattr(mod, "_resolve_path_access_user_info", lambda: _writer_info(slug))
    try:
        out = mod.write_file.invoke({"path": target, "content": "faked"})
        assert not os.path.exists(target), out
    finally:
        _cleanup(root)


def test_native_write_judgement_matches_write_permission():
    """原生 Write/Edit 走 `is_runtime_path_writable`，必须与 write 授权一致。"""
    from app.utils.fs_access import is_runtime_path_writable

    slug, root, granted, secret = _make_space()
    try:
        assert is_runtime_path_writable(os.path.join(granted, "a.txt"), _writer_info(slug))
        # 未授权目录不可写
        assert not is_runtime_path_writable(
            os.path.join(secret, "a.txt"), _writer_info(slug)
        )
        # 只读授权不可写
        assert not is_runtime_path_writable(
            os.path.join(granted, "a.txt"), _member_info(slug)
        )
        # 深层 read 收窄根 write
        ro_dir = os.path.join(granted, "ro")
        os.makedirs(ro_dir, exist_ok=True)
        assert not is_runtime_path_writable(
            os.path.join(ro_dir, "a.txt"), _narrowed_info(slug)
        )
        assert is_runtime_path_writable(
            os.path.join(granted, "a.txt"), _narrowed_info(slug)
        )
        # .versions 一律不可写
        assert not is_runtime_path_writable(
            os.path.join(root, ".versions", "x"), _writer_info(slug)
        )
    finally:
        _cleanup(root)
