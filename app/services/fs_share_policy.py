"""团队空间授权的纯函数：路径规范化、前缀覆盖、授权展开、有效权限。

**这一层不许 import 数据库、Redis、settings**——它是 `fs_access.py` 同步判定的底座，
一旦引入 I/O，列表接口的逐条判定就会变成 N+1。

两种「取最宽」不要混：

- `expand_grants`：**同一个 `rel_path`** 被多条授权命中（人 + 部门 + 角色）时取最宽，
  所以「部门只读 + 个人可编辑」得到可编辑。
- `effective_permission`：**同一前缀（同一层级）取最宽，跨层级时最深前缀说了算**
  （规格 §1.3 / §4「更深的目录可覆盖」）。也就是说根上的 `write` 可以在子目录用 `read`
  收窄；不同深度的前缀不做「整体取最宽」，否则深层 `read` 永远收不掉根上的 `write`。
"""

from __future__ import annotations

from typing import AbstractSet, Any, Iterable, Mapping, Sequence

from app.models.fs_share import (
    PERMISSION_READ,
    PERMISSION_WRITE,
    TARGET_DEPT,
    TARGET_ROLE,
    TARGET_USER,
)

_RANK = {PERMISSION_READ: 1, PERMISSION_WRITE: 2}

# 与 `FsShareGrant.rel_path` 的列宽一致。不能放宽到 1024：唯一键 `ux_fs_share_grants_target`
# 把 rel_path 整列编进索引，utf8mb4 下 1024*4=4096 字节会撞 InnoDB 3072 字节键长上限，
# 建表直接报 Error 1071。所以在入口就校验长度，让超长路径变成业务层的 400，而不是数据库错。
MAX_REL_PATH_LENGTH = 512


def normalize_rel_path(raw: str | None) -> str:
    text = str(raw or "").replace("\\", "/").strip().strip("/")
    if not text:
        return ""
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise ValueError("授权路径不允许包含 ..")
    normalized = "/".join(parts)
    if len(normalized) > MAX_REL_PATH_LENGTH:
        raise ValueError(f"授权路径过长，最多 {MAX_REL_PATH_LENGTH} 个字符")
    return normalized


def rel_path_covers(prefix: str, target: str) -> bool:
    """`prefix` 是否覆盖 `target`（空串=空间根，覆盖一切）。"""
    if prefix == "":
        return True
    return target == prefix or target.startswith(prefix + "/")


def max_permission(left: str | None, right: str | None) -> str | None:
    if left is None:
        return right
    if right is None:
        return left
    return left if _RANK.get(left, 0) >= _RANK.get(right, 0) else right


def _grant_matches(
    grant: Mapping[str, Any],
    *,
    user_id: int | None,
    dept_paths: Sequence[str],
    dept_path_by_id: Mapping[int, str],
    role_ids: AbstractSet[int],
) -> bool:
    target_type = grant.get("target_type")
    target_id = int(grant.get("target_id") or 0)

    if target_type == TARGET_USER:
        return user_id is not None and int(user_id) == target_id
    if target_type == TARGET_ROLE:
        return target_id in role_ids
    if target_type == TARGET_DEPT:
        target_path = dept_path_by_id.get(target_id)
        if not target_path:
            return False
        if not grant.get("include_children"):
            return any(path == target_path for path in dept_paths)
        # 部门 path 形如 /1/7/，末尾带斜杠，所以前缀匹配天然含下级
        return any(path.startswith(target_path) for path in dept_paths)
    return False


def expand_grants(
    grants: Iterable[Mapping[str, Any]],
    *,
    user_id: int | None,
    dept_paths: Sequence[str],
    dept_path_by_id: Mapping[int, str],
    role_ids: AbstractSet[int],
) -> dict[str, str]:
    """把该用户命中的授权聚合成 `{rel_path: 最宽权限}`。"""
    expanded: dict[str, str] = {}
    for grant in grants:
        if not _grant_matches(
            grant,
            user_id=user_id,
            dept_paths=dept_paths,
            dept_path_by_id=dept_path_by_id,
            role_ids=role_ids,
        ):
            continue
        rel = normalize_rel_path(grant.get("rel_path"))
        expanded[rel] = max_permission(expanded.get(rel), grant.get("permission")) or PERMISSION_READ
    return expanded


def _depth(rel_path: str) -> int:
    """层级深度：空串=空间根为 0，`a/b` 为 2。"""
    return 0 if not rel_path else rel_path.count("/") + 1


def effective_permission(expanded: Mapping[str, str], target_rel: str) -> str | None:
    """`target_rel` 的有效权限：**最深的命中前缀说了算**。

    授权向下继承、深层可覆盖（规格 §1.3 / §4），所以根上的 `write` 可以在子目录用
    `read` 收窄；只有同一个前缀（同一深度）上并列的多条授权才取最宽（`max_permission`）。
    """
    normalized = normalize_rel_path(target_rel)
    best_permission: str | None = None
    best_depth = -1
    for prefix, permission in expanded.items():
        if not rel_path_covers(prefix, normalized):
            continue
        depth = _depth(prefix)
        if depth > best_depth:
            best_depth = depth
            best_permission = permission
        elif depth == best_depth:
            best_permission = max_permission(best_permission, permission)
    return best_permission

