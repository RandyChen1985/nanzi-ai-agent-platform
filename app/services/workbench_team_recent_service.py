"""个人工作台「团队空间最近更新」的只读扫描。

调用方必须已经通过 ``hydrate_fs_acl`` 把团队授权快照灌进 ``user_info``，
这里只做同步文件扫描，不查数据库。扫描结果只包含当前用户实际可读的文件，
避免把「能进入父目录」误当成「能看见目录里的所有文件」。
"""

from __future__ import annotations

import os
import time
from datetime import datetime
from typing import Any, Mapping, Sequence

from app.utils.fs_access import get_team_root, is_team_path_allowed, team_path_permission
from app.utils.fs_ref import _is_ref_safe_segments, build_ref


TEAM_RECENT_SCAN_MAX_DEPTH = 5
TEAM_RECENT_SCAN_MAX_NODES = 4000
TEAM_RECENT_SKIP_DIR_NAMES = frozenset(
    {"node_modules", "__pycache__", ".git", ".venv", "venv"}
)


def _modified_at(timestamp: float) -> str:
    try:
        return datetime.fromtimestamp(timestamp).astimezone().isoformat(timespec="seconds")
    except (OverflowError, OSError, ValueError):
        return ""


def _utf8_safe(text: str) -> bool:
    try:
        text.encode("utf-8")
        return True
    except UnicodeEncodeError:
        return False


def _safe_space_root(team_root: str, slug: str) -> str | None:
    """返回团队空间根目录；拒绝 slug 越界、空间根软链和指向团队根外的软链。"""
    try:
        root = os.path.abspath(team_root)
        candidate = os.path.abspath(os.path.join(root, slug))
        if candidate == root or os.path.commonpath([root, candidate]) != root:
            return None
        # 正常空间目录由创建接口直接 makedirs；根目录本身是软链不是合法空间。
        if os.path.islink(candidate):
            return None
        real_root = os.path.realpath(root)
        real_candidate = os.path.realpath(candidate)
        if real_candidate == real_root:
            return None
        if os.path.commonpath([real_root, real_candidate]) != real_root:
            return None
    except (OSError, ValueError):
        return None
    return candidate


def collect_recent_team_files(
    spaces: Sequence[Mapping[str, Any]],
    *,
    user_info: Mapping[str, Any],
    now: float | None = None,
    days: int = 7,
    limit: int = 20,
    space_id: str | None = None,
    keyword: str | None = None,
    max_nodes: int = TEAM_RECENT_SCAN_MAX_NODES,
    max_depth: int = TEAM_RECENT_SCAN_MAX_DEPTH,
) -> tuple[list[dict[str, Any]], dict[str, int], bool, int]:
    """扫描可见团队空间最近更新的文件。

    返回 ``(items, recent_counts, truncated, matched_total)``。
    ``recent_counts`` 是应用关键词过滤后、选中空间过滤前的各空间计数（供
    空间筛选 chips，避免搜索时 chip 数字与「全部空间」的结果口径分裂）；
    ``items`` 先按下发过滤条件过滤，再按 mtime 倒序截到 ``limit``；
    ``matched_total`` 是关键词 + 选中空间过滤后、limit 前的匹配数量。
    """

    cutoff_now = time.time() if now is None else float(now)
    try:
        safe_days = max(1, min(90, int(days)))
    except (TypeError, ValueError):
        safe_days = 7
    try:
        safe_limit = max(1, min(100, int(limit)))
    except (TypeError, ValueError):
        safe_limit = 20
    cutoff = cutoff_now - safe_days * 86400
    target_space_id = str(space_id or "").strip()
    keyword_norm = str(keyword or "").strip().casefold()

    counts: dict[str, int] = {}
    recent: list[dict[str, Any]] = []
    scanned_nodes = 0
    truncated = False
    team_root = get_team_root()

    ordered_spaces = list(spaces)
    if target_space_id:
        # 在共享扫描预算下，先扫用户正在看的空间，避免名称排序靠后的空间被饿死。
        ordered_spaces.sort(
            key=lambda space: 0
            if str(space.get("id") or "").strip() == target_space_id
            else 1
        )
    per_space_budget = max(1, max_nodes // max(1, len(ordered_spaces)))

    for space in ordered_spaces:
        current_space_id = str(space.get("id") or "").strip()
        if not current_space_id:
            continue
        counts[current_space_id] = 0
        # 停用空间对成员不可见；管理员能拿到停用条目的元信息，但这里也不应
        # 展示其中的文件，避免把「可恢复的管理入口」误用成最近更新来源。
        status_raw = space.get("status", 1)
        try:
            enabled = int(status_raw) != 0
        except (TypeError, ValueError):
            enabled = True
        if not enabled:
            continue
        slug = str(space.get("slug") or "").strip()
        if not slug:
            continue
        space_root = _safe_space_root(team_root, slug)
        if not space_root or not os.path.isdir(space_root):
            continue

        stack: list[tuple[str, int]] = [(space_root, 0)]
        space_scanned = 0
        while stack:
            if scanned_nodes >= max_nodes:
                truncated = True
                break
            if space_scanned >= per_space_budget:
                # 该空间还留有未扫目录，但本空间的公平份额已用完。
                truncated = True
                break
            directory, depth = stack.pop()
            try:
                with os.scandir(directory) as iterator:
                    for entry in iterator:
                        if scanned_nodes >= max_nodes or space_scanned >= per_space_budget:
                            truncated = True
                            break
                        scanned_nodes += 1
                        space_scanned += 1
                        name = entry.name
                        if name.startswith("."):
                            continue
                        try:
                            if entry.is_symlink():
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                if name in TEAM_RECENT_SKIP_DIR_NAMES:
                                    continue
                                if not is_team_path_allowed(entry.path, user_info):
                                    continue
                                if depth < max_depth:
                                    stack.append((entry.path, depth + 1))
                                else:
                                    # 达到深度上限说明还有可读目录没有扫描；
                                    # 不设标记就会让这份结果被误认为完整快照。
                                    truncated = True
                                continue
                            if not entry.is_file(follow_symlinks=False):
                                continue
                            if team_path_permission(entry.path, user_info) is None:
                                continue
                            mtime = entry.stat(follow_symlinks=False).st_mtime
                        except OSError:
                            continue
                        if mtime < cutoff:
                            continue
                        rel_path = os.path.relpath(entry.path, space_root).replace(os.sep, "/")
                        space_name = str(space.get("name") or "")
                        if not _utf8_safe(rel_path) or not _utf8_safe(space_name):
                            continue
                        if keyword_norm and keyword_norm not in (
                            f"{name}\n{rel_path}\n{space_name}".casefold()
                        ):
                            continue
                        ref_segments = [current_space_id, *rel_path.split("/")]
                        if not _is_ref_safe_segments(ref_segments) or not _utf8_safe(name):
                            continue
                        # 各空间 chip 的计数按关键词过滤、但不按当前选中的空间过滤，
                        # 这样搜索时 chip 数字与「全部空间」的结果口径保持一致。
                        counts[current_space_id] += 1
                        if target_space_id and current_space_id != target_space_id:
                            continue
                        # 用与 /fs/list 相同的 ref 语法；管理员快照缺空间时 build_ref 会回
                        # None，但当前路径已经通过 ACL，退回人工拼的合法 team ref 仍可解析。
                        ref_value = build_ref(entry.path, user_info) or (
                            f"team/{current_space_id}/{rel_path}"
                        )
                        recent.append(
                            {
                                "space_id": current_space_id,
                                "space_name": space_name,
                                "name": name,
                                "ref": ref_value,
                                "rel_path": rel_path,
                                "modified_at": _modified_at(mtime),
                                "_mtime": mtime,
                            }
                        )
            except OSError:
                continue

    recent.sort(key=lambda item: float(item.get("_mtime") or 0), reverse=True)
    matched_total = len(recent)
    items: list[dict[str, Any]] = []
    for item in recent[:safe_limit]:
        item = dict(item)
        item.pop("_mtime", None)
        items.append(item)
    return items, counts, truncated, matched_total
