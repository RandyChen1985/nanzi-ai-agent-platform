"""回收站路径判定（本人工作区 / 他人工作区 / 团队空间三类 `.trash`）。

为什么单独成模块
----------------
这套判定原先住在 ``app/api/v1/endpoints/fs.py`` 里，但「源路径能不能被复制到团队空间」
现在有两个入口：HTTP 端点（``/fs/copy-to-team-space``）与 AI 工具
（``copy_to_team_space``）。工具层不允许 import endpoint 模块（反向依赖 + FastAPI 依赖），
于是同一个判定被复制成两份 —— 那正是最容易漂移的地方：改了一处，另一处仍然放行回收站。

所以判定下沉到这里，两个入口共用同一份实现。口径与下沉前逐字一致：

- ``.trash`` 只认**目录名**这一段，大小写不敏感（macOS / Windows 上 ``.TRASH`` 就是同一个目录）；
- **绝不跟随软链**：软链本身不是 ``.trash``，是否在回收站里取决于它所在的父目录；
- 团队空间的判定不依赖授权快照（``<team>/<slug>/.trash`` 只看第二段），
  这样管理员浏览没有快照的空间时，回收站保护仍与有快照时同一口径。
"""
from __future__ import annotations

import os
from typing import Any, Dict, Optional

from app.utils.fs_access import (
    canonical_fs_path,
    get_data_base_dir,
    get_team_root,
    get_user_private_workspace_root,
    is_team_fs_path,
)

#: 回收站目录名（三类工作区同名）。
TRASH_DIR_NAME = ".trash"

def workspaces_root_realpath() -> str:
    """``agent_workspaces`` 根的真实物理路径（与 ``assert_path_allowed()`` 的 realpath 口径一致）。"""
    return os.path.normpath(
        os.path.realpath(os.path.join(get_data_base_dir(), "agent_workspaces"))
    )


def resolve_owner_workspace_root(path: str) -> Optional[str]:
    """根据物理路径解析其归属的私有工作区根目录（agent_workspaces/<user_key>）。

    管理员浏览/删除其他用户工作区内的条目时，需要据此定位原用户的 .trash，
    避免把他人文件误丢进管理员自己的回收站。

    两侧统一走 realpath：admin 的路径来自 `assert_path_allowed()`，返回值已被解引用，
    而 agent_workspaces 前缀若按 normpath 拼（data 根或任一层是软链时）会与本函数
    失配，导致归属推断静默失效——管理员删他人文件就又落回自己的回收站。
    """
    if not path:
        return None
    real_path = os.path.realpath(path)
    root = workspaces_root_realpath()
    if not real_path.startswith(root + os.sep):
        return None
    rel = os.path.relpath(real_path, root)
    parts = rel.split(os.sep)
    if not parts or parts[0] in ("", ".", ".."):
        return None
    return os.path.normpath(os.path.join(root, parts[0]))


def is_private_trash_path(path: str, user_info: Dict[str, Any]) -> bool:
    """路径是否落在**当前用户**私有工作区的 ``.trash`` 根或其子树内。"""
    private_root = get_user_private_workspace_root(user_info)
    if not private_root:
        return False
    trash = os.path.normpath(os.path.join(os.path.realpath(private_root), TRASH_DIR_NAME)).casefold()
    normalized = os.path.normpath(os.path.realpath(path)).casefold() if path else ""
    return bool(normalized) and (normalized == trash or normalized.startswith(trash + os.sep))


def is_team_trash_path(path: str | None) -> bool:
    """路径是否落在某个团队空间的 `.trash`（`<team>/<slug>/.trash`）根或其子树内。

    只看相对团队根的第二段：目录名就是 slug，所以不依赖授权快照——管理员浏览
    没有授权快照的空间时，回收站保护必须与有快照时同一口径。
    """
    if not path or not is_team_fs_path(path):
        return False
    relative = os.path.relpath(canonical_fs_path(path), canonical_fs_path(get_team_root()))
    parts = [part for part in relative.split(os.sep) if part not in ("", ".")]
    # 大小写不敏感：`.TRASH` 与 `.trash` 在 macOS / Windows 上是同一个目录
    return len(parts) >= 2 and parts[1].casefold() == TRASH_DIR_NAME.casefold()


def logical_entry_target(path: str) -> str:
    """获取条目逻辑归属判定所用的路径。

    对于符号链接（含悬空/指向跨空间的软链），绝不能把链接本身传进会做 `realpath` 的
    团队归属/回收站判定函数，否则私有目录内的恶意软链会被误认作指向目标所属的团队空间，
    而团队回收站内的悬空软链则会因目标不在团队根内被拒 403。
    统一按其所在父目录的真实路径判定归属。
    """
    if path and os.path.islink(path):
        parent = os.path.dirname(os.path.normpath(path))
        if parent:
            return parent
    return path


def is_logical_team_entry(path: str | None) -> bool:
    """判断条目的逻辑存放位置是否位于团队空间（软链按其父目录判定）。"""
    if not path:
        return False
    return is_team_fs_path(logical_entry_target(path))


def is_any_trash_path(path: str, user_info: Dict[str, Any] | None = None) -> bool:
    """判断路径是否落在本人/他人工作区或团队空间的 .trash 根目录或其子树内。"""
    if not path:
        return False
    # 软链本身不是 .trash 目录，是否处于回收站内取决于其父目录，绝不跟随软链目标。
    if os.path.islink(path):
        parent = os.path.dirname(os.path.normpath(path))
        return bool(parent) and is_any_trash_path(parent, user_info)
    normalized = os.path.normpath(os.path.realpath(path))
    if is_team_trash_path(normalized):
        return True
    if user_info and is_private_trash_path(normalized, user_info):
        return True
    owner_root = resolve_owner_workspace_root(normalized)
    if owner_root:
        owner_trash = os.path.normpath(os.path.join(owner_root, TRASH_DIR_NAME)).casefold()
        normalized_cf = normalized.casefold()
        if normalized_cf == owner_trash or normalized_cf.startswith(owner_trash + os.sep):
            return True
    return False
