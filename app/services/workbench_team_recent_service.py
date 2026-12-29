"""个人工作台「团队空间最近更新」的只读扫描。

调用方必须已经通过 ``hydrate_fs_acl`` 把团队授权快照灌进 ``user_info``，
这里只做同步文件扫描，不查数据库。扫描结果只包含当前用户实际可读的文件，
避免把「能进入父目录」误当成「能看见目录里的所有文件」。
"""

from __future__ import annotations

from collections import deque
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
    """返回团队空间根目录；拒绝多段 slug、越界、空间根软链和指向团队根外的软链。"""
    clean_slug = str(slug or "").strip()
    if (
        not clean_slug
        or clean_slug in (".", "..")
        or "/" in clean_slug
        or "\\" in clean_slug
        or "\x00" in clean_slug
    ):
        return None
    try:
        root = os.path.abspath(team_root)
        candidate = os.path.abspath(os.path.join(root, clean_slug))
        if (
            candidate == root
            or os.path.dirname(candidate) != root
            or os.path.commonpath([root, candidate]) != root
        ):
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
    global_truncated = False
    target_truncated = False
    team_root = get_team_root()

    ordered_spaces = list(spaces)
    if target_space_id:
        # 在共享扫描预算下，先扫用户正在看的空间，避免名称排序靠后的空间被饿死。
        ordered_spaces.sort(
            key=lambda space: 0
            if str(space.get("id") or "").strip() == target_space_id
            else 1
        )

    # 先过滤出实际启用、slug 合法且本地目录存在的有效空间，避免停用或无效空间分摊扫描预算。
    active_spaces: list[tuple[Mapping[str, Any], str, str]] = []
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
        active_spaces.append((space, current_space_id, space_root))

    def _consume_space(
        space: Mapping[str, Any],
        current_space_id: str,
        space_root: str,
        queue: deque[tuple[str, int]],
        *,
        space_budget: int | None,
        pending_dir: tuple[str, int, set[str]] | None = None,
        track_pending_dir: bool = False,
    ) -> tuple[bool, bool, tuple[str, int, set[str]] | None]:
        nonlocal scanned_nodes
        space_scanned = 0
        depth_truncated = False

        def _scan_one_dir(
            directory: str,
            depth: int,
            skip_names: set[str] | None,
        ) -> tuple[bool, tuple[str, int, set[str]] | None]:
            nonlocal scanned_nodes, space_scanned, depth_truncated
            visited: set[str] | None = (
                set(skip_names)
                if (track_pending_dir and skip_names is not None)
                else (set() if track_pending_dir else None)
            )
            try:
                with os.scandir(directory) as iterator:
                    for entry in iterator:
                        name = entry.name
                        if skip_names is not None and name in skip_names:
                            continue
                        if scanned_nodes >= max_nodes or (
                            space_budget is not None and space_scanned >= space_budget
                        ):
                            next_pending = (
                                (directory, depth, visited)
                                if (
                                    track_pending_dir
                                    and visited is not None
                                    and scanned_nodes < max_nodes
                                )
                                else None
                            )
                            return True, next_pending
                        scanned_nodes += 1
                        space_scanned += 1
                        if visited is not None:
                            visited.add(name)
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
                                    queue.append((entry.path, depth + 1))
                                else:
                                    # 达到深度上限说明还有可读目录没有扫描；
                                    # 不设标记就会让这份结果被误认为完整快照。
                                    depth_truncated = True
                                continue
                            if not entry.is_file(follow_symlinks=False):
                                continue
                            mtime = entry.stat(follow_symlinks=False).st_mtime
                        except OSError:
                            continue
                        # 先用轻量 stat 过滤掉早于时间窗口的老文件，避免对其触发 realpath/ACL 判定。
                        if mtime < cutoff:
                            continue
                        try:
                            if team_path_permission(entry.path, user_info) is None:
                                continue
                        except OSError:
                            continue
                        rel_path = os.path.relpath(entry.path, space_root).replace(
                            os.sep, "/"
                        )
                        space_name = str(space.get("name") or "")
                        if not _utf8_safe(rel_path) or not _utf8_safe(space_name):
                            continue
                        if keyword_norm and keyword_norm not in (
                            f"{name}\n{rel_path}\n{space_name}".casefold()
                        ):
                            continue
                        ref_segments = [current_space_id, *rel_path.split("/")]
                        if not _is_ref_safe_segments(ref_segments) or not _utf8_safe(
                            name
                        ):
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
                return False, None
            return False, None

        if pending_dir is not None:
            if scanned_nodes >= max_nodes or (
                space_budget is not None and space_scanned >= space_budget
            ):
                return True, depth_truncated, pending_dir
            p_dir, p_depth, p_skip = pending_dir
            paused, next_pending = _scan_one_dir(p_dir, p_depth, p_skip)
            if paused:
                return True, depth_truncated, next_pending

        while queue:
            if scanned_nodes >= max_nodes or (
                space_budget is not None and space_scanned >= space_budget
            ):
                return True, depth_truncated, None
            directory, depth = queue.popleft()
            paused, next_pending = _scan_one_dir(directory, depth, None)
            if paused:
                return True, depth_truncated, next_pending

        return False, depth_truncated, None

    target_depth_truncated = False
    target_budget_truncated = False
    pending_spaces: list[dict[str, Any]] = []

    has_target_space = bool(
        target_space_id
        and any(sid == target_space_id for _space, sid, _root in active_spaces)
    )
    other_space_count = len(active_spaces) - 1 if has_target_space else 0
    # 指定目标空间时，Round 1 为目标空间大幅倾斜预算（至少保留主体预算，仅给非目标空间
    # 留出小额采样配额供筛选 chip 计数），防止大量非目标大空间按均分吃光全局 4000 预算把
    # 目标空间饿死；目标空间若自身很小，剩余预算仍流转给非目标空间，反之非目标空间省下
    # 的采样配额也会在 Round 2 回流给目标空间。
    non_target_reserve = (
        min(max_nodes - 1, max(1, min(max_nodes // 4, other_space_count * 60)))
        if (has_target_space and other_space_count > 0 and max_nodes > 1)
        else 0
    )

    for idx, (space, current_space_id, space_root) in enumerate(active_spaces):
        is_target = bool(target_space_id and current_space_id == target_space_id)
        if scanned_nodes >= max_nodes:
            global_truncated = True
            if is_target:
                target_budget_truncated = True
            break
        remaining_spaces = len(active_spaces) - idx
        if is_target:
            space_budget = max(1, max_nodes - scanned_nodes - non_target_reserve)
        else:
            # 动态剩余预算：前一个小空间未用完的配额自动回流给后续空间。
            space_budget = max(1, (max_nodes - scanned_nodes) // remaining_spaces)

        queue: deque[tuple[str, int]] = deque([(space_root, 0)])
        budget_paused, depth_truncated, pending_dir = _consume_space(
            space,
            current_space_id,
            space_root,
            queue,
            space_budget=space_budget,
            # 所有空间都保留“暂停目录 + 已扫描条目集合”，这样预算回补时不会漏掉
            # 暂停目录里尚未扫描的条目；此前只给选中空间保留，非选中空间会被截断。
            track_pending_dir=True,
        )
        if depth_truncated:
            global_truncated = True
            if is_target:
                target_depth_truncated = True
        if budget_paused:
            if scanned_nodes < max_nodes and (pending_dir is not None or queue):
                pending_spaces.append(
                    {
                        "space": space,
                        "space_id": current_space_id,
                        "space_root": space_root,
                        "queue": queue,
                        "pending_dir": pending_dir,
                        "is_target": is_target,
                    }
                )
                if is_target:
                    target_budget_truncated = True
            else:
                global_truncated = True
                if is_target:
                    target_budget_truncated = True

    # 第二轮：所有被分佣预算暂停的空间都可以继续使用剩余全局预算；目标空间
    # 因为排在首位，会优先拿到回补预算，其余空间随后按顺序使用剩余额度。
    for state in pending_spaces:
        is_target = bool(state["is_target"])
        if scanned_nodes < max_nodes:
            resumed_paused, resumed_depth_truncated, _ = _consume_space(
                state["space"],
                state["space_id"],
                state["space_root"],
                state["queue"],
                space_budget=None,
                pending_dir=state["pending_dir"],
                track_pending_dir=False,
            )
            if resumed_depth_truncated:
                global_truncated = True
                if is_target:
                    target_depth_truncated = True
            if resumed_paused:
                global_truncated = True
                if is_target:
                    target_budget_truncated = True
            elif is_target:
                target_budget_truncated = False
        else:
            global_truncated = True
            if is_target:
                target_budget_truncated = True

    target_truncated = target_depth_truncated or target_budget_truncated
    truncated = target_truncated if target_space_id else global_truncated

    recent.sort(key=lambda item: float(item.get("_mtime") or 0), reverse=True)
    matched_total = len(recent)
    items: list[dict[str, Any]] = []
    for item in recent[:safe_limit]:
        item = dict(item)
        item.pop("_mtime", None)
        items.append(item)
    return items, counts, truncated, matched_total
