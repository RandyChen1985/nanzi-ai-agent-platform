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


def normalize_rel_path(raw: str | None, *, enforce_max_length: bool = True) -> str:
    text = str(raw or "").replace("\\", "/").strip().strip("/")
    if not text:
        return ""
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise ValueError("授权路径不允许包含 ..")
    normalized = "/".join(parts)
    if enforce_max_length and len(normalized) > MAX_REL_PATH_LENGTH:
        raise ValueError(f"授权路径过长，最多 {MAX_REL_PATH_LENGTH} 个字符")
    return normalized


def rel_path_covers(prefix: str, target: str) -> bool:
    """`prefix` 是否覆盖 `target`（空串=空间根，覆盖一切）。

    采用大小写不敏感匹配：一方面与 MySQL `_ci` 唯一索引口径一致，另一方面防止在
    macOS APFS / Windows / SMB 等大小写不敏感文件系统上通过改写路径大小写（如 `ARCHIVE/x`）
    绕过深层只读收窄（`archive -> read`）。
    """
    if prefix == "":
        return True
    p = prefix.casefold()
    t = target.casefold()
    return t == p or t.startswith(p + "/")


def max_permission(left: str | None, right: str | None) -> str | None:
    if left is None:
        return right
    if right is None:
        return left
    return left if _RANK.get(left, 0) >= _RANK.get(right, 0) else right


def normalize_dept_path(raw: str | None) -> str:
    """部门物化路径的**唯一比较口径**：统一补尾斜杠，根级一律归为 `/`。

    为什么必须自己补：`compute_department_path()` 生成的路径确实带尾斜杠
    （`/1/7/`），但那只是**当前写入口**的保证。历史数据、手工 SQL、外部同步过来的
    部门行都可能是 `/1/7`（缺尾斜杠）或列默认值 `/`。判定若直接 `startswith`：

    - `/1/7` 会把 `/1/70/` 当成自己的下级（越权授权给错部门）；
    - `/`（默认值）会让 `startswith("/")` 命中**所有**部门（等于全平台授权）。

    所以比较前两侧都过这个函数，把「格式」问题挡在匹配之外。
    """
    text = str(raw or "").strip()
    if not text or text == "/":
        return "/"
    parts = [part for part in text.split("/") if part]
    if not parts:
        return "/"
    return "/" + "/".join(parts) + "/"


def dept_path_covers(prefix: str | None, target: str | None) -> bool:
    """`prefix` 部门是否覆盖 `target` 部门（`prefix == target` 也算覆盖）。

    两侧都先规范化，因此结果与历史数据是否带尾斜杠无关：
    `normalize_dept_path("/1/7")` 覆盖 `normalize_dept_path("/1/7/23")`，
    但 `/1/7` **不**覆盖 `/1/70/`（那是另一个部门）。
    """
    normalized_prefix = normalize_dept_path(prefix)
    normalized_target = normalize_dept_path(target)
    if normalized_target == "/":
        return False
    if normalized_prefix == "/":
        # 根级前缀不是合法授权目标：它会覆盖所有部门，等于全平台可见。
        # 判定侧一律不认，宁可不授权也不误授权（脏数据必须靠维护脚本修，不能靠匹配兜）。
        return False
    return normalized_target == normalized_prefix or normalized_target.startswith(
        normalized_prefix
    )


def _grant_matches(
    grant: Mapping[str, Any],
    *,
    user_id: int | None,
    dept_paths: Sequence[str],
    dept_path_by_id: Mapping[int, str],
    role_ids: AbstractSet[int],
    user_dept_ids: AbstractSet[int] | None = None,
) -> bool:
    target_type = grant.get("target_type")
    target_id = int(grant.get("target_id") or 0)
    if target_id <= 0:
        return False

    if target_type == TARGET_USER:
        return user_id is not None and int(user_id) > 0 and int(user_id) == target_id
    if target_type == TARGET_ROLE:
        return target_id in role_ids
    if target_type == TARGET_DEPT:
        if not grant.get("include_children"):
            # 不含下级部门时优先按部门 ID 精确匹配，避免脏数据或重复物化路径跨部门越权；
            # 若调用方未提供 user_dept_ids（兼容旧纯函数调用），再退回路径精确匹配并拒绝根默认值 `/`
            if user_dept_ids is not None:
                return target_id in user_dept_ids
            target_path = dept_path_by_id.get(target_id)
            if not target_path:
                return False
            normalized_target = normalize_dept_path(target_path)
            if normalized_target == "/":
                return False
            return any(normalize_dept_path(path) == normalized_target for path in dept_paths)
        target_path = dept_path_by_id.get(target_id)
        if not target_path:
            return False
        # 走规范化比较而不是裸 `startswith`：后者依赖「路径一定带尾斜杠」这个
        # **写入口的假设**，历史脏数据会让 `/1/7` 误命中 `/1/70/`、根默认值 `/`
        # 命中所有部门。规范化之后比较结果与格式无关。
        return any(dept_path_covers(target_path, path) for path in dept_paths)
    return False


def expand_grants(
    grants: Iterable[Mapping[str, Any]],
    *,
    user_id: int | None,
    dept_paths: Sequence[str],
    dept_path_by_id: Mapping[int, str],
    role_ids: AbstractSet[int],
    user_dept_ids: AbstractSet[int] | None = None,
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
            user_dept_ids=user_dept_ids,
        ):
            continue
        perm = grant.get("permission")
        if perm not in _RANK:
            # 非法或空权限值一律 fail-closed 忽略，绝不静默提权为 read
            continue
        rel = normalize_rel_path(grant.get("rel_path"))
        best = max_permission(expanded.get(rel), perm)
        if best in _RANK:
            expanded[rel] = best
    return expanded


def _depth(rel_path: str) -> int:
    """层级深度：空串=空间根为 0，`a/b` 为 2。"""
    return 0 if not rel_path else rel_path.count("/") + 1


def effective_permission(expanded: Mapping[str, str], target_rel: str) -> str | None:
    """`target_rel` 的有效权限：**最深的命中前缀说了算**。

    授权向下继承、深层可覆盖（规格 §1.3 / §4），所以根上的 `write` 可以在子目录用
    `read` 收窄；只有同一个前缀（同一深度）上并列的多条授权才取最宽（`max_permission`）。
    """
    # 读取/判定路径不受数据库 rel_path 512 字符写列宽上限约束，避免授权成员访问深层文件被误拒
    normalized = normalize_rel_path(target_rel, enforce_max_length=False)
    best_permission: str | None = None
    best_depth = -1
    for prefix, permission in expanded.items():
        if permission not in _RANK:
            continue
        if not rel_path_covers(prefix, normalized):
            continue
        depth = _depth(prefix)
        if depth > best_depth:
            best_depth = depth
            best_permission = permission
        elif depth == best_depth:
            best_permission = max_permission(best_permission, permission)
    return best_permission

