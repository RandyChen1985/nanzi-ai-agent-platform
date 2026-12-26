"""团队空间 AI 写入目标的共享条目校验。

从 ``workspace._assert_workspace_file_access`` 的 Write 分支抽出：原生 ``Write`` /
``Edit`` 与宿主 ``apply_team_patch`` 必须共用同一份「哪些团队条目不能写」的校验，
否则迟早一条口径放行、另一条拒绝。

调用方必须先确认 ``normalized_target`` 是团队路径（``is_team_fs_path``）并通过
``is_runtime_path_writable``；这里只补齐条目级限制（隐藏点、保留名、高危扩展名、
目录文件数），不做权限判定。
"""
from __future__ import annotations

import os


def assert_team_write_target_allowed(normalized_target: str) -> None:
    """对已通过写权限判定的团队目标做条目级校验；违规抛 ``PermissionError``。"""
    from app.core.upload_limits import MAX_FILES_PER_DIRECTORY, count_files_for_limit
    from app.services.fs_team_copy_service import FORBIDDEN_COPY_EXTENSIONS
    from app.utils.fs_access import (
        assert_not_reserved_team_entry_name,
        get_team_root,
        is_team_fs_path,
    )

    if not is_team_fs_path(normalized_target):
        return

    team_root_real = os.path.realpath(get_team_root())
    rel_team = os.path.relpath(normalized_target, team_root_real).replace("\\", "/")
    rel_parts = [p for p in rel_team.split("/") if p not in ("", ".")]
    if (rel_parts and rel_parts[0].startswith(".")) or any(
        part.startswith(".") for part in rel_parts[1:]
    ):
        raise PermissionError(
            f"文件访问被拒绝：团队空间禁止写入隐藏点目录或点文件（{normalized_target}）。"
        )
    base_name = os.path.basename(normalized_target)
    try:
        assert_not_reserved_team_entry_name(
            os.path.dirname(normalized_target), base_name
        )
    except Exception as exc:
        raise PermissionError(f"文件访问被拒绝：{exc}") from exc
    ext = os.path.splitext(base_name.strip().rstrip("."))[1].lower()
    if ext in FORBIDDEN_COPY_EXTENSIONS:
        raise PermissionError(
            f"文件访问被拒绝：团队空间禁止写入该高危类型文件（{ext}）。"
        )
    if not os.path.exists(normalized_target):
        parent_dir = os.path.dirname(normalized_target)
        if (
            os.path.isdir(parent_dir)
            and count_files_for_limit(parent_dir) + 1 > MAX_FILES_PER_DIRECTORY
        ):
            raise PermissionError(
                f"文件访问被拒绝：目标目录文件数已达上限（{MAX_FILES_PER_DIRECTORY} 个）。"
            )
