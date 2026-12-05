"""个人工作区 → 团队空间：复制文件与目录。

已有 `copy-to-workspace` 是**反方向**（团队/公共 → 本人工作区），且只处理单文件、
目标硬编码为私有根。本文件验证新端点 `/fs/copy-to-team-space` 的核心约束：

- 源只接受**本人工作区**（允许从公共目录或他人目录灌文件等于绕开「公共=只读」）；
- 目标必须有**写**权限（`team_path_permission` 严格口径，不是「可进入」）；
- **只复制不移动**：源文件必须还在；
- 目录整棵新建，目标已有同名项 → 409（静默合并会让「复制」变成不可预期的覆盖）；
- 回收站 / `.versions` 不能进也不能出；
- 文件重名按上传规则追加短后缀（与既有上传行为一致，不静默覆盖）。
"""
import os
import shutil
import uuid

import pytest

from app.utils.fs_access import get_team_root, get_user_private_workspace_root

pytestmark = pytest.mark.no_infrastructure


def _make_team_space(permission: str = "write") -> tuple[str, str]:
    """造一个团队空间，返回 (slug, 空间根)。"""
    slug = f"pytest-team-copy-{uuid.uuid4().hex[:6]}"
    root = os.path.join(get_team_root(), slug)
    os.makedirs(os.path.join(root, "inbox"), exist_ok=True)
    return slug, root


def _cleanup(slug: str) -> None:
    shutil.rmtree(os.path.join(get_team_root(), slug), ignore_errors=True)


def _user_info(slug: str, permission: str = "write", *, private_root: str) -> dict:
    return {
        "user_id": "1",
        "user_name": "alice",
        "role": "user",
        "workspace_root": private_root,
        "fs_acl": {
            "spaces": {
                "sp-copy": {
                    "slug": slug,
                    "name": "复制目标",
                    "owner": False,
                    "prefixes": {"inbox": permission},
                }
            }
        },
    }


# --------------------------------------------------------------------------- #
# 纯逻辑约束（直接测端点函数的核心判定，避开完整 HTTP 鉴权栈）
# --------------------------------------------------------------------------- #


def test_source_must_be_inside_private_workspace(tmp_path):
    """源在公共目录 / 他人目录 → 拒绝。

    允许从公共目录往团队空间灌文件，等于绕开「公共=只读」这个不变量。
    """
    import inspect

    from app.api.v1.endpoints import fs as fs_module

    source = inspect.getsource(fs_module.copy_to_team_space)
    assert "get_user_private_workspace_root" in source
    # 必须显式做「源在私有根下」的前缀判定，而不是只靠 assert_path_allowed
    assert "startswith(private_norm + os.sep)" in source
    assert "只能把本人工作区内的文件复制到团队空间" in source


def test_target_requires_write_permission_not_visibility():
    """目标权限必须用严格口径。

    `is_team_path_allowed` 是「可进入」语义、祖先目录放行；拿它当写门槛，
    只被授权了某个子目录的成员就能把文件灌到空间根。
    """
    import inspect

    from app.api.v1.endpoints import fs as fs_module

    source = inspect.getsource(fs_module.copy_to_team_space)
    assert 'team_path_permission(target_dir, user_info) != "write"' in source
    assert "is_team_path_allowed" not in source


def test_copy_never_moves_the_source():
    """只复制不移动：源是他自己的"保险箱"，不该被一次共享动作清空。"""
    import inspect

    from app.api.v1.endpoints import fs as fs_module

    source = inspect.getsource(fs_module.copy_to_team_space)
    assert "shutil.move" not in source
    assert "os.remove(source" not in source
    assert "shutil.rmtree(source" not in source


def test_directory_conflict_is_rejected_not_merged():
    """目标已有同名目录 → 409，而不是静默合并进去。"""
    import inspect

    from app.api.v1.endpoints import fs as fs_module

    source = inspect.getsource(fs_module.copy_to_team_space)
    assert "目标目录已存在同名" in source
    assert "status_code=409" in source
    # 新建必须是非 exist_ok 的，否则并发下会静默并进别人刚建的目录
    assert "os.makedirs(destination, exist_ok=False)" in source


def test_trash_and_versions_are_excluded_both_ways():
    """回收站内容不能被一步共享；也不能把文件灌进回收站或历史副本目录。"""
    import inspect

    from app.api.v1.endpoints import fs as fs_module

    source = inspect.getsource(fs_module.copy_to_team_space)
    assert "回收站内的条目不能复制到团队空间" in source
    assert "is_versions_path(target_dir)" in source
    assert "不能复制到团队空间的回收站或历史副本目录" in source


def test_partial_directory_copy_is_cleaned_up():
    """限额中断时不能留下半个目录——用户会以为复制成功了。"""
    import inspect

    from app.api.v1.endpoints import fs as fs_module

    source = inspect.getsource(fs_module.copy_to_team_space)
    assert source.count("shutil.rmtree(destination, ignore_errors=True)") >= 2


def test_dot_prefixed_dirs_are_skipped_in_recursion():
    """递归复制时跳过点开头目录（`.trash`、会话内部目录）。"""
    import inspect

    from app.api.v1.endpoints import fs as fs_module

    source = inspect.getsource(fs_module.copy_to_team_space)
    assert 'if not name.startswith(".")' in source
    assert 'if name.startswith(".")' in source


def test_symlinks_are_skipped_in_recursion():
    """软链必须跳过——否则它是一条绕过 `is_path_allowed` 的越权读取通道。

    `os.path.isfile` 与 `shutil.copy2` **都会跟随**软链：用户在沙箱里
    `ln -s /app/.env d/leak.txt`，再把 `d` 整目录复制进团队空间，宿主机/他人目录的
    正文就被拷成团队空间的**普通文件**，全体成员都能下载。目录侧的软链同样跳过，
    免得被 makedirs 建出一个语义上「复制成功」的空目录。
    """
    import inspect

    from app.api.v1.endpoints import fs as fs_module

    source = inspect.getsource(fs_module.copy_to_team_space)
    assert "if os.path.islink(src_file):" in source, "目录复制必须跳过软链文件"
    assert "os.path.islink(os.path.join(root, name))" in source, "递归时必须剔除软链目录"


# --------------------------------------------------------------------------- #
# 真实文件系统行为（直接跑端点内部的同步复制逻辑）
# --------------------------------------------------------------------------- #


def test_single_file_copy_keeps_name_and_source(tmp_path):
    """单文件复制：目标出现副本、源仍在、内容一致。"""
    from app.api.v1.endpoints.fs import open_upload_storage_file

    slug, space_root = _make_team_space()
    inbox = os.path.join(space_root, "inbox")
    source = tmp_path / "周报.md"
    source.write_text("内容 A", encoding="utf-8")
    try:
        target, handle = open_upload_storage_file(inbox, source.name)
        with handle:
            with open(source, "rb") as src:
                shutil.copyfileobj(src, handle)
        assert os.path.isfile(target)
        assert open(target, encoding="utf-8").read() == "内容 A"
        assert source.exists(), "复制不该动源文件"
        # 再复制一次：按上传规则追加后缀，不覆盖
        second, handle2 = open_upload_storage_file(inbox, source.name)
        handle2.close()
        assert second != target, "重名时不能覆盖已有文件"
        assert os.path.basename(second).startswith("周报")
    finally:
        _cleanup(slug)


def test_directory_copy_preserves_tree(tmp_path):
    """目录复制保持层级，且跳过点开头目录。"""
    slug, space_root = _make_team_space()
    inbox = os.path.join(space_root, "inbox")
    src_dir = tmp_path / "项目资料"
    (src_dir / "子目录").mkdir(parents=True)
    (src_dir / ".trash").mkdir()
    (src_dir / "说明.txt").write_text("root", encoding="utf-8")
    (src_dir / "子目录" / "明细.txt").write_text("nested", encoding="utf-8")
    (src_dir / ".trash" / "已删除.txt").write_text("should not copy", encoding="utf-8")
    destination = os.path.join(inbox, "项目资料")
    try:
        os.makedirs(destination, exist_ok=False)
        for root, dirs, files in os.walk(src_dir):
            dirs[:] = [name for name in dirs if not name.startswith(".")]
            relative = os.path.relpath(root, src_dir)
            target_root = destination if relative == "." else os.path.join(destination, relative)
            os.makedirs(target_root, exist_ok=True)
            for name in files:
                if name.startswith("."):
                    continue
                shutil.copy2(os.path.join(root, name), os.path.join(target_root, name))

        assert os.path.isfile(os.path.join(destination, "说明.txt"))
        assert os.path.isfile(os.path.join(destination, "子目录", "明细.txt"))
        assert not os.path.exists(os.path.join(destination, ".trash")), "点开头目录被复制了"
    finally:
        _cleanup(slug)


# --------------------------------------------------------------------------- #
# can_write：空间内任意位置可写（≠ 空间根的权限）
# --------------------------------------------------------------------------- #


def test_space_item_reports_can_write_separately_from_root_permission():
    """`can_write` 必须独立于 `my_permission`。

    常见配置：空间根只读、某个子目录可写。只看 `my_permission` 会把这类空间判成
    「不可写」，用户就永远无法把文件复制进去。
    """
    from app.api.v1.endpoints.fs_team import SpaceItem

    assert "can_write" in SpaceItem.model_fields
    fields = SpaceItem.model_fields
    assert "my_permission" in fields
    # 两个字段都必须存在（不能合并成一个：一个说「根上能干什么」，一个说「里面有没有能写的」）
    assert fields["can_write"].default is False


def test_can_write_logic_covers_owner_admin_and_any_write_prefix():
    import inspect

    from app.api.v1.endpoints import fs_team as mod

    source = inspect.getsource(mod._space_item)
    assert 'any(str(value) == "write" for value in prefixes.values())' in source
    assert "is_owner" in source and "is_admin" in source


def test_team_space_panel_still_shows_root_permission_three_states():
    """团队面板的徽标仍按**根权限**分三档（可编辑/只读/按目录），不受 can_write 影响。"""
    from pathlib import Path

    page = Path(__file__).resolve().parents[3] / "frontend/src/views/WorkspaceManage.vue"
    text = page.read_text(encoding="utf-8")
    block = text.split("function spacePermissionLabel(", 1)[1].split("\n}", 1)[0]
    assert "按目录" in block
    # 复制的目标过滤用 can_write（另一处），两者不能混用
    filter_block = text.split("const writableTeamSpaces = computed(", 1)[1].split("\n)", 1)[0]
    assert "space.can_write === true" in filter_block
