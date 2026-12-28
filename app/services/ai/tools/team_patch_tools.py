"""宿主工具 ``apply_team_patch``：团队文本文件草稿的 diff 提交入口。

模型在自己的可写工作区改好草稿后，用当前可用的 diff 能力生成补丁，再由这个宿主工具带
``base_sha256`` 提交；不要用 Bash 直接写团队目录（是否提供只读视图取决于运行时）。
权限、写互斥、备份与原子写全部在宿主完成。
设计见 ``docs/superpowers/specs/2026-12-26-team-space-draft-patch-edit-design.md``。
"""
from __future__ import annotations

import errno
import hashlib
import logging
import os
import re
import stat
from contextlib import contextmanager
from typing import Annotated, Any

from pydantic import Field
from starlette.concurrency import run_in_threadpool

from app.services.ai.tools.document_paths import current_user_info
from app.services.ai.tools.tool_compat import tool
from app.services.ai.tools.workspace_transfer_tools import (
    _refresh_team_acl,
    _resolve_admin_team_target_from_db,
    _sandbox_roots,
    resolve_team_target,
)
from app.utils.team_patch import TeamPatchError, apply_unified_diff

logger = logging.getLogger(__name__)

#: v1 的文本补丁上限（实现常量，不新增配置项）。原文件超过这个大小，模型应当走
#: 现有 Write/Edit 或 Office 工具；补丁文本本身另设 1 MiB 上限。
TEAM_PATCH_MAX_FILE_BYTES = 4 * 1024 * 1024
TEAM_PATCH_MAX_PATCH_BYTES = 1024 * 1024

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")

_OPEN_DIR_FLAGS = (
    os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
)


@contextmanager
def _team_patch_write_lock(normalized: str):
    """团队写锁不可用时统一映射成可读的 ValueError（工具边界按它回给模型）。"""
    from app.utils.team_write_guard import TeamWriteLockError, team_file_write_lock

    try:
        with team_file_write_lock(normalized):
            yield
    except TeamWriteLockError as exc:
        raise ValueError(
            f"写入失败：团队空间写锁不可用（{exc}），本次写入已放弃。"
        ) from exc


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _too_large_file_error(max_bytes: int) -> ValueError:
    return ValueError(
        f"团队文本文件超过补丁工具上限（{max_bytes} 字节）；"
        "请改用 Write / Edit 或专用文档工具。"
    )


def _open_verified_parent_dir_fd(
    team_root_real: str, normalized_target: str
) -> tuple[int, str]:
    """从团队根逐段 ``O_NOFOLLOW`` 打开目标父目录，防父目录软链 TOCTOU。"""
    rel = os.path.relpath(normalized_target, team_root_real)
    parts = [part for part in rel.split(os.sep) if part not in ("", ".")]
    if len(parts) < 2 or any(part == ".." for part in parts):
        raise ValueError("apply_team_patch 的目标路径必须落在具体团队空间子目录内。")
    parent_parts = parts[:-1]
    base_name = parts[-1]
    fd = os.open(team_root_real, _OPEN_DIR_FLAGS)
    try:
        for part in parent_parts:
            next_fd = os.open(part, _OPEN_DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd, base_name
    except BaseException:
        os.close(fd)
        raise


def _read_regular_file_bytes_at(
    dir_fd: int, base_name: str, max_bytes: int
) -> tuple[bytes, os.stat_result]:
    """通过已锚定父目录 ``dir_fd`` 与 ``O_NOFOLLOW`` 读取普通文件字节流与 stat。"""
    fd = os.open(
        base_name,
        os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
        dir_fd=dir_fd,
    )
    try:
        file_stat = os.fstat(fd)
        if not stat.S_ISREG(file_stat.st_mode):
            raise OSError(errno.EINVAL, "目标已不是普通文件")
    except BaseException:
        os.close(fd)
        raise
    with os.fdopen(fd, "rb") as handle:
        raw = handle.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise _too_large_file_error(max_bytes)
    return raw, file_stat


def _decode_utf8_text(raw: bytes) -> str:
    if b"\x00" in raw:
        raise ValueError("apply_team_patch 只支持 UTF-8 文本文件，不支持二进制文件。")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(
            "apply_team_patch 只支持 UTF-8 文本文件（内容不是合法 UTF-8）。"
        ) from exc


def _stage_temp_bytes_in_dir(dir_fd: int, data: bytes) -> str:
    """在已锚定的 ``dir_fd`` 目录内写入临时文件并 ``fsync``，返回临时文件名。"""
    tmp_name = ""
    fd = -1
    for _ in range(100):
        candidate = f".team-patch-{os.urandom(8).hex()}.tmp"
        try:
            fd = os.open(
                candidate,
                os.O_WRONLY
                | os.O_CREAT
                | os.O_EXCL
                | getattr(os, "O_NOFOLLOW", 0),
                0o600,
                dir_fd=dir_fd,
            )
            tmp_name = candidate
            break
        except FileExistsError:
            continue
    if fd < 0 or not tmp_name:
        raise OSError("无法在目标目录创建唯一临时文件")
    try:
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        return tmp_name
    except BaseException:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_name, dir_fd=dir_fd)
        except OSError:
            pass
        raise


def _replace_staged_patch_file(
    dir_fd: int, tmp_name: str, base_name: str, mode: int
) -> None:
    """把已落盘的同目录临时文件设置权限并通过 ``dir_fd`` 原子替换目标文件。"""
    safe_mode = stat.S_IMODE(mode) & 0o0777
    tmp_fd = os.open(
        tmp_name,
        os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
        dir_fd=dir_fd,
    )
    try:
        os.fchmod(tmp_fd, safe_mode)
    finally:
        os.close(tmp_fd)
    os.replace(tmp_name, base_name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)


def _unlink_staged_temp(dir_fd: int, tmp_name: str) -> None:
    if not tmp_name:
        return
    try:
        os.unlink(tmp_name, dir_fd=dir_fd)
    except OSError:
        pass


def _discard_new_backup(backup_path: str) -> str | None:
    """回收本次操作新建的历史副本；返回清理失败原因，成功或本就不存在返回 None。"""
    try:
        os.unlink(backup_path)
    except FileNotFoundError:
        return None
    except OSError as exc:
        logger.warning(
            "[apply_team_patch] 清理本次新建的历史副本失败: %s",
            backup_path,
            exc_info=True,
        )
        return str(exc) or exc.__class__.__name__
    return None


def _cleanup_failure_note(backup_path: str, cleanup_error: str) -> str:
    return (
        f"本次新建的历史副本也未能清理（{cleanup_error}）：{backup_path}，"
        "请人工确认后处理。"
    )


def _same_dir_identity(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        stat.S_ISDIR(left.st_mode)
        and stat.S_ISDIR(right.st_mode)
        and left.st_dev == right.st_dev
        and left.st_ino == right.st_ino
    )


def _apply_team_patch_sync(
    target_path: str,
    patch: str,
    base_sha256: str,
    user_info: dict[str, Any] | None,
) -> dict[str, Any]:
    from app.core.upload_limits import workspace_upload_max_bytes
    from app.utils.fs_access import (
        get_team_root,
        is_runtime_path_writable,
        is_team_fs_path,
        normalize_fs_path,
    )
    from app.utils.team_write_guard import (
        assert_team_write_target_allowed,
    )

    normalized = normalize_fs_path(target_path) or os.path.realpath(target_path)
    if not is_team_fs_path(normalized):
        raise ValueError("apply_team_patch 只能修改团队空间内的文件。")
    team_root_real = os.path.realpath(get_team_root())
    try:
        inside_team = os.path.commonpath((team_root_real, normalized)) == team_root_real
    except ValueError:
        inside_team = False
    if not inside_team:
        raise ValueError("apply_team_patch 的目标路径必须落在团队空间内。")
    if not is_runtime_path_writable(normalized, user_info):
        raise ValueError(f"文件访问被拒绝：当前用户无权写入该团队文件 {normalized}")
    try:
        assert_team_write_target_allowed(normalized)
    except PermissionError as exc:
        raise ValueError(str(exc)) from exc
    if not os.path.isfile(normalized):
        raise ValueError("apply_team_patch 的目标必须是团队空间里已存在的文件。")

    max_bytes = min(TEAM_PATCH_MAX_FILE_BYTES, int(workspace_upload_max_bytes()))
    patch_bytes = len(patch.encode("utf-8"))
    if patch_bytes > TEAM_PATCH_MAX_PATCH_BYTES:
        raise ValueError(
            f"补丁文本超过上限（{TEAM_PATCH_MAX_PATCH_BYTES} 字节）；请拆小补丁或改用 Write / Edit。"
        )

    try:
        initial_dir_fd, initial_base = _open_verified_parent_dir_fd(
            team_root_real, normalized
        )
    except OSError as exc:
        raise ValueError(
            f"apply_team_patch 无法安全打开目标目录（{exc}）。"
        ) from exc
    try:
        raw, _initial_stat = _read_regular_file_bytes_at(
            initial_dir_fd, initial_base, max_bytes
        )
    except OSError as exc:
        raise ValueError(
            f"apply_team_patch 无法读取目标文件（{exc}）。"
        ) from exc
    finally:
        os.close(initial_dir_fd)

    original_text = _decode_utf8_text(raw)
    old_sha = _sha256_bytes(raw)
    requested_base = str(base_sha256 or "").strip().lower()
    if old_sha != requested_base:
        return {
            "status": "conflict",
            "file_path": normalized,
            "current_sha256": old_sha,
            "message": (
                "文件已被修改：base_sha256 与当前内容不符。本次未写入；"
                "请重新读取当前文件、重新做草稿并生成补丁后再提交，不要直接重试原补丁。"
            ),
        }

    try:
        result = apply_unified_diff(original_text, patch)
    except TeamPatchError as exc:
        raise ValueError(str(exc)) from exc

    if not result.changed:
        return {
            "status": "noop",
            "file_path": normalized,
            "hunks": result.hunks,
            "added_lines": result.added_lines,
            "removed_lines": result.removed_lines,
            "old_sha256": old_sha,
            "new_sha256": old_sha,
            "backup_created": False,
            "message": "补丁应用后内容没有变化，未写入，也未产生历史版本。",
        }

    new_bytes = result.text.encode("utf-8")
    if len(new_bytes) > max_bytes:
        raise ValueError(
            f"补丁后的文件超过补丁工具上限（{max_bytes} 字节）；"
            "请改用 Write / Edit 或拆小内容。"
        )

    # 先将新内容写入同目录临时文件并 fsync，缩短持锁临界区内的磁盘写入耗时。
    try:
        stage_dir_fd, base_name = _open_verified_parent_dir_fd(
            team_root_real, normalized
        )
    except OSError as exc:
        raise ValueError(f"写入团队文件失败：无法安全打开目标目录（{exc}）") from exc

    tmp_name = ""
    try:
        stage_dir_stat = os.fstat(stage_dir_fd)
        try:
            tmp_name = _stage_temp_bytes_in_dir(stage_dir_fd, new_bytes)
        except OSError as exc:
            raise ValueError(f"写入团队文件失败：{exc}") from exc

        from app.utils.fs_versions import (
            VersionSourceChangedError,
            backup_team_file_before_overwrite,
            prune_team_file_versions,
        )

        with _team_patch_write_lock(normalized):
            try:
                dir_fd, locked_base = _open_verified_parent_dir_fd(
                    team_root_real, normalized
                )
            except OSError as exc:
                raise ValueError(
                    f"写入团队文件失败：目标父目录在提交过程中不可访问或已被替换（{exc}），本次未写入。"
                ) from exc
            try:
                if locked_base != base_name or not _same_dir_identity(
                    os.fstat(dir_fd), stage_dir_stat
                ):
                    raise ValueError(
                        "写入团队文件失败：目标父目录在提交过程中已被替换，本次未写入。"
                    )

                # 锁内首次复核（备份前）：确认文件仍在、仍是普通文件、未超限且哈希未变。
                try:
                    latest, latest_stat = _read_regular_file_bytes_at(
                        dir_fd, base_name, max_bytes
                    )
                except OSError as exc:
                    raise ValueError(
                        f"写入团队文件失败：目标文件在提交过程中已不存在、不可读取或已被替换（{exc}），本次未写入。"
                    ) from exc

                latest_sha = _sha256_bytes(latest)
                if latest_sha != old_sha:
                    return {
                        "status": "conflict",
                        "file_path": normalized,
                        "current_sha256": latest_sha,
                        "message": (
                            "文件在提交过程中已被其他操作修改。本次未写入；"
                            "请重新读取当前文件并重新生成补丁。"
                        ),
                    }

                try:
                    backup_path = backup_team_file_before_overwrite(
                        normalized, prune=False, expected_stat=latest_stat
                    )
                except VersionSourceChangedError as exc:
                    try:
                        current_raw, _current_stat = _read_regular_file_bytes_at(
                            dir_fd, base_name, max_bytes
                        )
                    except ValueError:
                        raise
                    except OSError as read_exc:
                        raise ValueError(
                            f"写入团队文件失败：目标文件在备份前已不存在、不可读取或已不是普通文件（{read_exc}），本次未写入。"
                        ) from exc
                    return {
                        "status": "conflict",
                        "file_path": normalized,
                        "current_sha256": _sha256_bytes(current_raw),
                        "message": (
                            "文件在备份前已被其他操作修改。本次未写入；"
                            "请重新读取当前文件并重新生成补丁。"
                        ),
                    }
                except Exception as exc:  # noqa: BLE001 - 备份失败必须中止写入（fail-closed）
                    logger.warning(
                        "[apply_team_patch] 保留团队文件历史副本失败", exc_info=True
                    )
                    raise ValueError(
                        f"写入失败：无法保留覆盖前的历史副本（{exc}），本次写入已放弃。"
                    ) from exc
                if not backup_path:
                    logger.warning(
                        "[apply_team_patch] 保留团队文件历史副本失败：未返回备份路径"
                    )
                    raise ValueError(
                        "写入失败：无法保留覆盖前的历史副本（未返回备份路径），本次写入已放弃。"
                    )

                # 备份与 replace 之间仍可能存在不走本锁的外部写者：再次通过 dir_fd + O_NOFOLLOW 核验。
                try:
                    latest_after_backup, latest_stat_after_backup = (
                        _read_regular_file_bytes_at(dir_fd, base_name, max_bytes)
                    )
                except ValueError as exc:
                    cleanup_error = _discard_new_backup(backup_path)
                    if cleanup_error:
                        raise ValueError(
                            f"{exc} {_cleanup_failure_note(backup_path, cleanup_error)}"
                        ) from exc
                    raise
                except OSError as exc:
                    cleanup_error = _discard_new_backup(backup_path)
                    message = (
                        f"写入团队文件失败：目标文件在备份后已不存在、不可读取或已被替换（{exc}），本次未写入。"
                    )
                    if cleanup_error:
                        message = (
                            f"{message} {_cleanup_failure_note(backup_path, cleanup_error)}"
                        )
                    raise ValueError(message) from exc

                latest_after_sha = _sha256_bytes(latest_after_backup)
                if latest_after_sha != old_sha:
                    cleanup_error = _discard_new_backup(backup_path)
                    message = (
                        "文件在提交过程中又被修改了。本次未写入；请重新读取当前文件并重新生成补丁。"
                    )
                    if cleanup_error:
                        message = (
                            f"{message} {_cleanup_failure_note(backup_path, cleanup_error)}"
                        )
                    return {
                        "status": "conflict",
                        "file_path": normalized,
                        "current_sha256": latest_after_sha,
                        "message": message,
                    }

                try:
                    _replace_staged_patch_file(
                        dir_fd,
                        tmp_name,
                        base_name,
                        latest_stat_after_backup.st_mode,
                    )
                    tmp_name = ""
                except BaseException as exc:
                    cleanup_error = _discard_new_backup(backup_path)
                    if isinstance(exc, OSError):
                        message = f"写入团队文件失败：{exc}"
                        if cleanup_error:
                            message = (
                                f"{message}；{_cleanup_failure_note(backup_path, cleanup_error)}"
                            )
                        raise ValueError(message) from exc
                    raise

                # 只有真正 replace 成功后才清理旧历史。清理在锁内完成，避免并发 prune 冲突；
                # 清理失败只打告警，不能把已落盘的补丁反馈成失败。
                try:
                    prune_team_file_versions(
                        normalized,
                        protect={os.path.basename(backup_path)},
                    )
                except Exception:  # noqa: BLE001 - 清理失败只告警，不影响已成功的写入
                    logger.warning(
                        "[apply_team_patch] 补丁已写入，但清理旧历史副本失败: %s",
                        normalized,
                        exc_info=True,
                    )
            finally:
                os.close(dir_fd)
    finally:
        _unlink_staged_temp(stage_dir_fd, tmp_name)
        os.close(stage_dir_fd)

    new_sha = _sha256_bytes(new_bytes)
    return {
        "status": "ok",
        "file_path": normalized,
        "hunks": result.hunks,
        "added_lines": result.added_lines,
        "removed_lines": result.removed_lines,
        "old_sha256": old_sha,
        "new_sha256": new_sha,
        "backup_created": True,
        "message": (
            f"已应用 {result.hunks} 个 hunk（+{result.added_lines} / -{result.removed_lines} 行）。"
            "旧内容已备份到团队空间 .versions。"
        ),
    }


@tool
async def apply_team_patch(
    file_path: Annotated[
        str,
        Field(
            description=(
                "要修改的团队空间文本文件（必须已存在）。接受 list_accessible_directories "
                "给出的 backend_service_path、平台简写 team/<space_id|slug>/… 或 "
                "<空间名>/…；若当前运行时的沙箱提供团队只读视图，也可传该只读路径。"
                "一次只能改一个文件。"
            )
        ),
    ],
    patch: Annotated[
        str,
        Field(
            description=(
                "针对 file_path 的 unified diff 文本（diff -u 的输出，带上下文行）。"
                "只支持单个文件、UTF-8 文本；不要传多文件 diff、二进制 diff 或改 mode 的元数据。"
            )
        ),
    ],
    base_sha256: Annotated[
        str,
        Field(
            description=(
                "开始改草稿前原文件的 SHA-256（64 位十六进制；可在自己的可写工作区对原件"
                "副本计算，例如使用当前可用的哈希工具 sha256sum / macOS shasum -a 256，"
                "或由上游提供）。"
                "用于检测并发修改；与当前文件不一致时工具返回 conflict，不会写入。"
            )
        ),
    ],
) -> dict[str, Any]:
    """Apply a strict unified diff to one existing team-space text file.

    典型用法（不要用 Bash 直接写团队目录；是否提供只读视图取决于运行时）：

    1. 用当前可用的读取能力读取原件并记录改前的 SHA-256；若运行时提供团队只读视图，
       也可从该视图读取，不要猜测或尝试不存在的路径；
    2. 在自己的可写草稿区准备修改后的文本（可用当前已绑定的编辑 / 文档工具）；
    3. 使用当前可用的 diff 能力生成针对原件的 unified diff（若用命令行 diff，
       有差异时退出码为 1 属正常）；
    4. 带原件的 SHA-256 调这个工具提交；成功覆盖会自动留 ``.versions`` 备份。

    只支持已存在的团队 UTF-8 文本文件；新建、删除、重命名、二进制 / Office 文件、
    多文件补丁不在本工具支持范围；若当前绑定了 Write / Edit / Office / 复制工具，
    请改用对应工具，未绑定时请使用当前可用的其他写入工具。若文件在草稿期间被
    别人改过，会返回 ``status="conflict"`` 且不写入，需要重新读取后重做补丁。
    """
    user_info = current_user_info()
    if not user_info:
        raise ValueError(
            "缺少用户身份，无法提交团队空间补丁（定时任务 / 内部调用请改用受控接口）。"
        )
    requested_base = str(base_sha256 or "").strip()
    if not _SHA256_RE.fullmatch(requested_base):
        raise ValueError("base_sha256 必须是 64 位十六进制的 SHA-256（可用 sha256sum 得到）。")

    await _refresh_team_acl(user_info)
    logical_root, team_container_root = await _sandbox_roots(user_info)
    try:
        target_path = resolve_team_target(
            file_path,
            user_info,
            logical_root=logical_root,
            team_container_root=team_container_root,
        )
    except ValueError:
        from app.utils.fs_access import is_fs_admin

        if not is_fs_admin(user_info):
            raise
        admin_target = await _resolve_admin_team_target_from_db(
            file_path,
            logical_root=logical_root,
            team_container_root=team_container_root,
        )
        if not admin_target:
            raise
        target_path = admin_target

    return await run_in_threadpool(
        _apply_team_patch_sync,
        target_path,
        patch,
        requested_base,
        user_info,
    )
