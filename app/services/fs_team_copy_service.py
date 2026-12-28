"""把本人工作区的文件/目录复制到团队空间：判权 + 复制口径的单一实现。

为什么单独成模块
----------------
这段逻辑原先整段内联在 ``app/api/v1/endpoints/fs.py`` 的 ``copy_to_team_space`` 端点的
闭包里。现在它有两个入口：

1. HTTP 端点 ``POST /fs/copy-to-team-space``（工作空间页「复制到团队空间」菜单）；
2. AI 工具 ``copy_to_team_space``（模型把交付物目录整体推进团队空间）。

工具层不能 import endpoint 模块（反向依赖 + FastAPI 依赖），所以判权与复制必须住在这里，
两个入口共用同一份实现。**不要在任一侧另写一份判权**：团队写权限的口径（深沉前缀说了算、
`.versions` / `.trash` 硬拒绝、逐子路径复验）一旦分裂，最容易的表现是
「网页上点不动的东西，模型反而能推上去」。

判权口径（与端点下沉前逐字一致）
--------------------------------
| 位置 | 判什么 |
| --- | --- |
| 源 | 必须能被 ``assert_path_allowed`` 放行，且**在本人私有工作区根内**（公共目录/他人目录一律拒） |
| 源 | 不能在回收站里（回收站里的东西不该被一步「共享」出去） |
| 目标 | 必须在团队空间内，且 ``team_path_permission == "write"`` |
| 目标子落点 | 再判一次（防「空间根 write + 深层 read 收窄」被一次 copytree 绕过） |
| 复制过程中 | **每个子目录、每个文件**再判一次（同上，沿途收窄） |

复制口径
--------
- 只复制不移动，源文件保留（需要「移动」语义请调用方自己再做一步删除，那一步会单独判权）；
- 点开头的目录/文件**一律跳过**：`.trash`、会话内部目录、以及 ``.git`` 都不带进团队空间
  （`git clone` 出来的仓库复制进去是**工作树快照**，不是可 clone 的仓库）；
- 软链一律跳过：`os.path.isfile` / `shutil.copy2` 都会跟随软链，用户在自己工作区里
  `ln -s /app/.env d/leak.txt` 后整目录复制，就会把宿主密钥拷成团队空间里的普通文件；
- **默认（``overwrite=False``）不覆盖**：目标同名目录 → 409，同名文件 → 追加短后缀；
- **显式 ``overwrite=True``**：同名文件用源内容覆盖（覆盖前把旧内容备份到 ``.versions``，
  备份失败就放弃覆盖），同名目录逐层合并（源里没有的旧文件保留），文件/目录类型冲突仍 409；
- 中途超限/报错要清理**本次新建**的文件/目录；合并覆盖失败时不能误删目标原有内容
  （已覆盖的文件尽量从 ``.versions`` 还原，备份保留不删）。
"""
from __future__ import annotations

import errno
import logging
import os
import shutil
import stat
from dataclasses import dataclass
from typing import Any, BinaryIO, Dict

from fastapi import HTTPException

from app.core.upload_limits import (
    MAX_FILES_PER_DIRECTORY,
    count_files_for_limit,
    count_files_under,
    format_size_limit,
    workspace_upload_max_bytes,
)
from app.utils.fs_access import (
    assert_not_reserved_team_entry_name,
    assert_path_allowed,
    canonical_fs_path,
    get_team_root,
    get_user_private_workspace_root,
    is_fs_admin,
    is_team_fs_path,
    open_upload_storage_file,
    sanitize_upload_storage_name,
    team_path_permission,
)
from app.utils.fs_trash import is_any_trash_path
from app.utils.fs_versions import is_versions_path
from app.utils.team_write_guard import (
    FORBIDDEN_TEAM_EXTENSIONS,
    TeamWriteLockError,
    forbidden_extension_for_name,
    fsync_directory,
    has_control_chars,
    team_all_files_write_lock,
    team_file_write_lock,
    team_files_write_lock,
)

logger = logging.getLogger(__name__)

#: 禁止复制进团队的扩展名（高危可执行 / 服务端脚本）。
#:
#: 与上传黑名单 ``FORBIDDEN_UPLOAD_EXTENSIONS`` 刻意不同：公共目录（如 skills）里本身
#: 就有大量可读的 ``.py`` / ``.sh`` 脚本，把它们一起拦掉会让「把技能模板复制到团队」直接
#: 不可用。这里只留真正的双击即执行与可被 Web 服务直接解析的类型，与
#: ``team_write_guard.FORBIDDEN_TEAM_EXTENSIONS`` 保持单一口径。
FORBIDDEN_COPY_EXTENSIONS = set(FORBIDDEN_TEAM_EXTENSIONS)

#: 块拷贝的读写粒度（1MB）。
COPY_CHUNK_BYTES = 1024 * 1024


@dataclass(frozen=True)
class TeamCopyResult:
    """一次「复制到团队空间」的结果（供端点响应用）。"""

    source_name: str
    target_path: str
    target_dir: str
    is_dir: bool
    copied_files: int
    copied_bytes: int
    #: 本次覆盖掉的团队既有文件数（默认口径恒为 0）。
    overwritten_files: int = 0


def copy_entry_to_team_space(
    *,
    source: str,
    target_dir: str,
    user_info: Dict[str, Any] | None,
    overwrite: bool = False,
) -> TeamCopyResult:
    """把 ``source``（文件或目录）复制到团队空间目录 ``target_dir`` 下。

    入参是**已解析的绝对路径**（``ref`` / 别名解析留在调用方）。所有校验都会在这里再走
    一遍——安全边界不外包给调用方，否则新入口迟早会漏掉某一条。

    ``overwrite=False``（默认）保持历史口径：同名文件追加短后缀、同名目录 409。
    ``overwrite=True`` 时同名文件覆盖、同名目录逐层合并（详见模块 docstring）。

    失败一律抛 :class:`fastapi.HTTPException`（status_code 语义与端点一致：
    403 无权限 / 404 源不存在 / 409 目标同名目录 / 413 超限 / 500 磁盘错误）。
    """
    if not user_info:
        # 没有身份上下文（定时任务 / 内部自调用）：团队文件必须有明确身份才能判定。
        raise HTTPException(status_code=403, detail="缺少用户身份，无法写入团队空间。")
    if not source:
        raise HTTPException(status_code=400, detail="缺少源路径。")
    if not target_dir:
        raise HTTPException(status_code=400, detail="缺少目标目录。")

    # 归一化 + 可见性：源必须落在当前用户可访问范围内（否则后续 private_root 判断
    # 会在越权路径上做推断）。这里的结果会被解引用，与下面的 realpath 口径一致。
    source_abs = assert_path_allowed(source, user_info)
    if not os.path.exists(source_abs):
        raise HTTPException(status_code=404, detail="源文件不存在。")

    private_root = get_user_private_workspace_root(user_info)
    if not private_root:
        raise HTTPException(status_code=403, detail="当前账号没有私有工作区。")
    private_norm = canonical_fs_path(private_root)
    source_norm = canonical_fs_path(source_abs)
    if source_norm == private_norm:
        raise HTTPException(
            status_code=403,
            detail="不能整棵复制本人工作区根目录，请选择具体文件或子目录。",
        )
    if not source_norm.startswith(private_norm + os.sep):
        raise HTTPException(
            status_code=403,
            detail="只能把本人工作区内的文件复制到团队空间；公共目录或他人目录请先复制到我的目录。",
        )
    # 回收站里的东西不该被一步「共享」出去：它在用户心智里是被删掉的内容
    if is_any_trash_path(source_norm, user_info):
        raise HTTPException(status_code=403, detail="回收站内的条目不能复制到团队空间，请先还原。")

    target_norm = canonical_fs_path(assert_path_allowed(target_dir, user_info))
    if not is_team_fs_path(target_norm):
        raise HTTPException(status_code=400, detail="目标目录必须位于团队空间内。")
    if team_path_permission(target_norm, user_info) != "write":
        raise HTTPException(
            status_code=403, detail="你在该团队空间目录没有可编辑权限（只读或未授权）。"
        )
    if not os.path.isdir(target_norm):
        raise HTTPException(status_code=400, detail="目标路径不是目录。")
    if is_versions_path(target_norm) or is_any_trash_path(target_norm, user_info):
        raise HTTPException(status_code=403, detail="不能复制到团队空间的回收站或历史副本目录。")

    raw_source_name = os.path.basename(source_norm)
    if has_control_chars(raw_source_name):
        raise HTTPException(
            status_code=400,
            detail=f"源条目名称包含非法控制字符（{raw_source_name!r}），禁止复制到团队空间。",
        )
    source_name = sanitize_upload_storage_name(raw_source_name)
    assert_not_reserved_team_entry_name(target_norm, source_name)
    # 顶层条目也要按「点开头一律不进团队」处理：递归里早就跳过 `.git` / `.env` 这类名字，
    # 但**被复制条目本身**的名字此前没人判——`source=<工作区>/proj/.git` 或 `.env` 能整块
    # 推进团队空间，而工具文案却告诉模型「点开头已被跳过」。团队空间是全体成员可读，
    # `.env` 进得去就是一次凭据外泄；`.git` 进去还会让人误以为能在团队里 `git pull`。
    if source_name.startswith("."):
        # 刻意「一刀切」而不是只拦 `.git` / `.env` 黑名单：递归复制本来就跳过**所有**点开头
        # 条目，若单独挑几个名字放行，同一份内容「整体复制」与「单独复制」的结果会不一致，
        # 而「哪些点开头算凭据」是一份永远会漏的清单（`.npmrc` / `.pypirc` / `.ssh` …）。
        raise HTTPException(
            status_code=400,
            detail=(
                f"「{source_name}」是以点开头的条目，团队空间不接受隐藏条目"
                "（与整目录复制的口径一致：递归时点开头条目本就会被跳过）。"
                "如需共享其内容，请先重命名为普通文件名再复制。"
            ),
        )
    # 目标子落点也必须可写：防止目标路径命中团队空间里预配置的只读收窄子目录
    planned_dest = os.path.normpath(os.path.join(target_norm, source_name))
    # `is_fs_admin` 短路只是省一次判定：`team_path_permission()` 对管理员恒返回 "write"，
    # 所以两者等价。真正拦住管理员的只有上面那条**在短路之前**的 `.versions` / `.trash`
    # 判定——不要把那条挪到短路后面，否则管理员就能把文件灌进历史副本目录。
    if not is_fs_admin(user_info) and team_path_permission(planned_dest, user_info) != "write":
        raise HTTPException(
            status_code=403, detail="目标路径在团队空间内无写权限（只读收窄或未授权）。"
        )

    is_dir = os.path.isdir(source_norm)
    max_bytes = workspace_upload_max_bytes()

    try:
        if not is_dir:
            if overwrite:
                target_path, copied_bytes, overwritten_files = _overwrite_single_file(
                    source_norm, source_name, target_norm, max_bytes
                )
            else:
                # 非覆盖复制会先分配唯一目标名；锁目标目录条带以挡住并发目录改名/删除
                # （结构操作会拿全部条带），文件名本身仍由 O_EXCL 排他确保不覆盖。
                with team_file_write_lock(target_norm):
                    target_path, copied_bytes = _copy_single_file(
                        source_norm, source_name, target_norm, user_info, max_bytes
                    )
                overwritten_files = 0
            result = TeamCopyResult(
                source_name=source_name,
                target_path=target_path,
                target_dir=target_norm,
                is_dir=False,
                copied_files=1,
                copied_bytes=copied_bytes,
                overwritten_files=overwritten_files,
            )
        else:
            # 目录复制（默认非覆盖 / 覆盖合并）都锁全部条带：目录结构操作必须与子树内
            # 所有文件写互斥；内部文件锁在已持有全部条带时会按同线程重入直接跳过，
            # 不会额外打开每个目标文件一个 fd。
            with team_all_files_write_lock():
                destination, copied_files, copied_bytes, overwritten_files = (
                    _copy_directory(
                        source_norm,
                        source_name,
                        target_norm,
                        user_info,
                        max_bytes,
                        overwrite=overwrite,
                    )
                )
            result = TeamCopyResult(
                source_name=source_name,
                target_path=destination,
                target_dir=target_norm,
                is_dir=True,
                copied_files=copied_files,
                copied_bytes=copied_bytes,
                overwritten_files=overwritten_files,
            )
    except TeamWriteLockError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"团队空间写锁不可用，已中止本次复制: {exc}",
        ) from exc

    # 团队空间是全员可见的写入点：留一条可回溯的日志（谁、从哪、到哪、多少文件）。
    # 不写「用量缓存失效」：`/fs/usage` 的缓存键是**本人私有工作区根**，团队路径永远
    # 命中不到，那次 invalidation 是 no-op（老端点里那行也一样）。
    logger.info(
        "[fs] team copy user=%s src=%s dst=%s files=%s bytes=%s overwritten=%s overwrite=%s",
        (user_info or {}).get("user_id") if isinstance(user_info, dict) else None,
        source_norm,
        result.target_path,
        result.copied_files,
        result.copied_bytes,
        result.overwritten_files,
        overwrite,
    )
    return result


def _copy_single_file(
    source_norm: str,
    source_name: str,
    target_dir: str,
    user_info: Dict[str, Any],
    max_bytes: int,
) -> tuple[str, int]:
    """复制单个文件：文件数预算 + 大小上限 + 扩展名黑名单 + 同名自动加后缀。"""
    existing_target_files = count_files_for_limit(target_dir)
    if existing_target_files + 1 > MAX_FILES_PER_DIRECTORY:
        raise HTTPException(
            status_code=413,
            detail=(
                f"目标目录文件数已达上限（{MAX_FILES_PER_DIRECTORY} 个），"
                "请先清理不再需要的文件后再复制。"
            ),
        )
    size = os.path.getsize(source_norm)
    if size > max_bytes:
        raise HTTPException(
            status_code=413, detail=f"文件大小超出 {format_size_limit(max_bytes)} 上限"
        )
    forbidden_ext = forbidden_extension_for_name(source_name)
    if forbidden_ext:
        raise HTTPException(status_code=403, detail=f"禁止复制该类型文件: {forbidden_ext}")
    target, handle = open_upload_storage_file(target_dir, source_name)
    try:
        with handle:
            with open(source_norm, "rb") as src_handle:
                shutil.copyfileobj(src_handle, handle, length=COPY_CHUNK_BYTES)
            handle.flush()
            os.fsync(handle.fileno())
        fsync_directory(target_dir)
        return target, os.stat(target).st_size
    except OSError:
        try:
            os.remove(target)
        except OSError:
            pass
        raise


def _source_changed_error() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail="源文件在复制过程中发生了变化或已不是普通文件，已中止复制，请重新调用。",
    )


def _target_changed_error() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail=(
            "目标路径在复制过程中发生了变化或已被替换/删除，已中止覆盖，请重新调用。"
        ),
    )


_OPEN_DIR_FLAGS = (
    os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
)


def _open_team_root_fd(team_root: str) -> int:
    return os.open(team_root, _OPEN_DIR_FLAGS)


def _path_parts_within_team(team_root: str, path: str) -> tuple[str, ...]:
    """把目标路径拆成团队根下的相对分量（只做字面归一化，不解析软链）。"""
    normalized = os.path.normpath(path)
    try:
        relative = os.path.relpath(normalized, team_root)
    except ValueError as exc:
        raise _target_changed_error() from exc
    if relative == os.curdir:
        return ()
    parts = tuple(relative.split(os.sep))
    if not parts or any(part in ("", os.curdir, os.pardir) for part in parts):
        raise _target_changed_error()
    return parts


def _open_dir_no_follow(parent_fd: int, name: str) -> int:
    try:
        return os.open(name, _OPEN_DIR_FLAGS, dir_fd=parent_fd)
    except OSError as exc:
        raise _target_changed_error() from exc


def _same_dir_identity(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        stat.S_ISDIR(left.st_mode)
        and stat.S_ISDIR(right.st_mode)
        and left.st_dev == right.st_dev
        and left.st_ino == right.st_ino
    )


def _same_file_snapshot(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        stat.S_ISREG(left.st_mode)
        and stat.S_ISREG(right.st_mode)
        and left.st_dev == right.st_dev
        and left.st_ino == right.st_ino
        and left.st_size == right.st_size
        and left.st_mtime_ns == right.st_mtime_ns
    )


def _same_file_identity(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        stat.S_ISREG(left.st_mode)
        and stat.S_ISREG(right.st_mode)
        and left.st_dev == right.st_dev
        and left.st_ino == right.st_ino
    )


def _open_verified_dir_chain(
    root_fd: int,
    team_root: str,
    parts: tuple[str, ...],
    expected_dir_stats: dict[str, os.stat_result],
) -> int:
    """从团队根逐段 O_NOFOLLOW 打开目录，并核对预检记录的 dev/ino。"""
    fd = os.dup(root_fd)
    path = team_root
    try:
        for part in parts:
            next_fd = _open_dir_no_follow(fd, part)
            os.close(fd)
            fd = next_fd
            path = os.path.join(path, part)
            expected = expected_dir_stats.get(path)
            if expected is not None:
                actual = os.fstat(fd)
                if not _same_dir_identity(actual, expected):
                    raise _target_changed_error()
        return fd
    except BaseException:
        os.close(fd)
        raise


def _assert_regular_file_unchanged(
    dir_fd: int, name: str, expected: os.stat_result
) -> None:
    try:
        actual = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except OSError as exc:
        raise _target_changed_error() from exc
    if not _same_file_snapshot(actual, expected):
        raise _target_changed_error()


def _open_verified_parent(
    root_fd: int,
    team_root: str,
    path: str,
    expected_dir_stats: dict[str, os.stat_result],
) -> tuple[int, str]:
    parts = _path_parts_within_team(team_root, path)
    parent_fd = _open_verified_dir_chain(
        root_fd, team_root, parts[:-1], expected_dir_stats
    )
    return parent_fd, parts[-1]


def _lstat_directory_for_verification(path: str) -> os.stat_result:
    try:
        target_stat = os.lstat(path)
    except OSError as exc:
        raise _target_changed_error() from exc
    if not stat.S_ISDIR(target_stat.st_mode):
        raise _target_changed_error()
    return target_stat


def _ensure_overwrite_directories(
    root_fd: int,
    team_root: str,
    target_dir: str,
    target_dir_stat: os.stat_result,
    target_dirs: list[str],
    created_dirs: list[str],
    expected_dir_stats: dict[str, os.stat_result],
) -> None:
    """在写任何文件前安全创建/复验所有目标目录（预检后不得再跟随软链）。"""
    expected_dir_stats[target_dir] = target_dir_stat
    created = set(created_dirs)
    all_dirs = set(target_dirs)
    all_dirs.add(target_dir)
    for directory in sorted(
        all_dirs, key=lambda value: (value.rstrip(os.sep).count(os.sep), value)
    ):
        parts = _path_parts_within_team(team_root, directory)
        if directory == target_dir:
            fd = _open_verified_dir_chain(
                root_fd, team_root, parts, expected_dir_stats
            )
            try:
                if not _same_dir_identity(os.fstat(fd), target_dir_stat):
                    raise _target_changed_error()
            finally:
                os.close(fd)
            continue
        parent_fd = _open_verified_dir_chain(
            root_fd, team_root, parts[:-1], expected_dir_stats
        )
        try:
            name = parts[-1]
            if directory in created:
                try:
                    os.mkdir(name, dir_fd=parent_fd)
                except FileExistsError as exc:
                    raise _target_changed_error() from exc
                child_fd = _open_dir_no_follow(parent_fd, name)
                try:
                    actual = os.fstat(child_fd)
                    if not stat.S_ISDIR(actual.st_mode):
                        raise _target_changed_error()
                    expected_dir_stats[directory] = actual
                finally:
                    os.close(child_fd)
            else:
                child_fd = _open_dir_no_follow(parent_fd, name)
                try:
                    actual = os.fstat(child_fd)
                    expected = expected_dir_stats.get(directory)
                    if expected is None or not _same_dir_identity(actual, expected):
                        raise _target_changed_error()
                finally:
                    os.close(child_fd)
        finally:
            os.close(parent_fd)


def _open_verified_source(source_path: str, expected_stat: os.stat_result) -> BinaryIO:
    """以 O_NOFOLLOW 打开源文件，确认打开的仍是 preflight 看到的那一个普通文件。

    preflight 与落盘之间（尤其是合并模式的整树遍历 + 批量备份）存在时间窗口；只信任
    preflight 的 `islink()` 结果不够——路径可能已被同用户进程换成软链或被改写。
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(source_path, flags)
    except OSError as exc:
        raise _source_changed_error() from exc
    try:
        actual = os.fstat(fd)
        if (
            not stat.S_ISREG(actual.st_mode)
            or actual.st_dev != expected_stat.st_dev
            or actual.st_ino != expected_stat.st_ino
            or actual.st_size != expected_stat.st_size
            or actual.st_mtime_ns != expected_stat.st_mtime_ns
        ):
            raise _source_changed_error()
    except BaseException:
        os.close(fd)
        raise
    try:
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def _copy_exact_bytes(
    source_handle: BinaryIO, out_handle: BinaryIO, expected_size: int
) -> None:
    """只拷贝 preflight 记下的那么多字节；被截断或变长都中止。"""
    remaining = expected_size
    while remaining > 0:
        chunk = source_handle.read(min(COPY_CHUNK_BYTES, remaining))
        if not chunk:
            raise _source_changed_error()
        out_handle.write(chunk)
        remaining -= len(chunk)
    if source_handle.read(1):
        raise _source_changed_error()


def _apply_source_metadata(
    destination: str | int,
    source_stat: os.stat_result,
    *,
    dir_fd: int | None = None,
) -> None:
    """新文件沿用旧目录复制（shutil.copy2）的口径：带过来源文件的权限位与时间。

    ``destination`` 可以是路径，也可以是已打开的文件描述符：后者用于目标侧
    已经通过 dir_fd 锁定的落盘路径，避免 chmod/utime 再沿路径解析。
    """
    safe_mode = stat.S_IMODE(source_stat.st_mode) & 0o0777
    try:
        if isinstance(destination, int):
            os.fchmod(destination, safe_mode)
        else:
            os.chmod(destination, safe_mode, dir_fd=dir_fd)
    except OSError:
        pass
    try:
        if isinstance(destination, int):
            os.utime(
                destination,
                ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns),
            )
        else:
            os.utime(
                destination,
                ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns),
                dir_fd=dir_fd,
            )
    except OSError:
        pass


def _backup_team_file_before_overwrite(
    path: str,
    *,
    prune: bool = True,
    expected_stat: os.stat_result | None = None,
) -> str | None:
    """覆盖前留历史；异常转成 HTTPException，调用方据此放弃本次覆盖。"""
    from app.utils.fs_versions import (
        VersionSourceChangedError,
        VersionsPathError,
        backup_team_file_before_overwrite,
    )

    try:
        kwargs: dict[str, Any] = {"prune": prune}
        if expected_stat is not None:
            kwargs["expected_stat"] = expected_stat
        return backup_team_file_before_overwrite(path, **kwargs)
    except VersionSourceChangedError as exc:
        raise _target_changed_error() from exc
    except VersionsPathError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"无法保留覆盖前的历史副本，已放弃本次覆盖: {exc}",
        ) from exc


def _prune_after_overwrite(destination: str, backup_path: str) -> None:
    """批量/单文件覆盖成功后再按上限清理旧历史；清理失败不影响已成功的复制。"""
    try:
        from app.utils.fs_versions import prune_team_file_versions

        prune_team_file_versions(
            destination, protect={os.path.basename(backup_path)}
        )
    except Exception:  # noqa: BLE001 - 清理旧历史是收尾动作，不该让成功复制变失败
        logger.warning("[fs] 清理覆盖前历史失败: %s", destination, exc_info=True)


def _discard_new_backup(backup_path: str) -> None:
    """删掉本次失败操作新建的备份：目标未变（或已还原），它只是重复副本。

    不删它会让失败重试不断突破 `.versions` 的 20 份上限，之后一次成功覆盖
    还会一次淘汰多份旧历史。还原失败的文件不能调这个函数（备份是唯一退路）。
    """
    try:
        os.unlink(backup_path)
    except OSError:
        logger.warning(
            "[fs] 清理本次失败操作新建的历史备份失败: %s",
            backup_path,
            exc_info=True,
        )


def _restore_overwritten_file(
    backup_path: str,
    destination: str,
    original_stat: os.stat_result,
    *,
    destination_dir_fd: int | None = None,
    destination_name: str | None = None,
) -> None:
    """用备份原地恢复已覆盖文件：`os.replace` 只换目录项，不再次复制数据。

    `.versions` 与目标在同一团队空间/文件系统下。原实现再次 mkstemp + 复制整份旧内容，
    磁盘满时回滚自身最可能失败；直接换回备份既不占额外空间，也顺带消费掉本次新建的
    重复备份（还原成功后历史仍恰好是操作前的份数）。权限/时间按覆盖前目标恢复。
    """
    if destination_dir_fd is not None:
        name = destination_name or os.path.basename(destination)
        os.replace(backup_path, name, dst_dir_fd=destination_dir_fd)
        try:
            fd = os.open(
                name,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=destination_dir_fd,
            )
        except OSError:
            return
        try:
            os.fchmod(fd, stat.S_IMODE(original_stat.st_mode))
            os.utime(
                fd,
                ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns),
            )
        except OSError:
            pass
        finally:
            os.close(fd)
        return
    os.replace(backup_path, destination)
    try:
        os.chmod(destination, stat.S_IMODE(original_stat.st_mode))
    except OSError:
        pass
    try:
        os.utime(
            destination,
            ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns),
        )
    except OSError:
        pass


def _create_new_file_from_source(
    source_path: str,
    destination: str,
    *,
    expected_stat: os.stat_result | None = None,
    destination_dir_fd: int | None = None,
    destination_name: str | None = None,
) -> os.stat_result:
    """排他创建一个不存在的目标文件；失败时只清理本次写了一半的文件。

    传入 ``destination_dir_fd`` 时，创建与清理都只通过已锁定的父目录 fd 进行，
    不按路径重新解析父级，因此预检后父目录被换成软链也不能把文件写去别处。
    """
    if expected_stat is None:
        try:
            expected_stat = os.lstat(source_path)
        except OSError as exc:
            raise _source_changed_error() from exc
        if not stat.S_ISREG(expected_stat.st_mode):
            raise _source_changed_error()
    own_dir_fd = destination_dir_fd is None
    if destination_dir_fd is None:
        try:
            destination_dir_fd = os.open(
                os.path.dirname(destination), _OPEN_DIR_FLAGS
            )
        except OSError as exc:
            raise _target_changed_error() from exc
    name = destination_name or os.path.basename(destination)
    created_identity: os.stat_result | None = None
    try:
        try:
            fd = os.open(
                name,
                os.O_WRONLY
                | os.O_CREAT
                | os.O_EXCL
                | getattr(os, "O_NOFOLLOW", 0),
                0o666,
                dir_fd=destination_dir_fd,
            )
        except OSError as exc:
            if exc.errno in (errno.EEXIST, getattr(errno, "ELOOP", errno.EEXIST)):
                raise _target_changed_error() from exc
            raise
        created_identity = os.fstat(fd)
        try:
            out_handle = os.fdopen(fd, "wb")
        except BaseException:
            os.close(fd)
            raise
        with out_handle:
            with _open_verified_source(source_path, expected_stat) as src_handle:
                _copy_exact_bytes(src_handle, out_handle, expected_stat.st_size)
            out_handle.flush()
            os.fsync(out_handle.fileno())
            _apply_source_metadata(out_handle.fileno(), expected_stat)
            written_stat = os.fstat(out_handle.fileno())
        _fsync_dir_fd_quietly(destination_dir_fd)
    except BaseException:
        if created_identity is not None:
            try:
                current = os.stat(
                    name, dir_fd=destination_dir_fd, follow_symlinks=False
                )
                if _same_file_identity(current, created_identity):
                    os.unlink(name, dir_fd=destination_dir_fd)
            except OSError:
                pass
        raise
    finally:
        if own_dir_fd:
            os.close(destination_dir_fd)
    return written_stat


def _create_temp_file_in_dir(parent_fd: int) -> tuple[int, str]:
    for _ in range(100):
        name = f".team-copy-{os.urandom(8).hex()}.tmp"
        try:
            fd = os.open(
                name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
                dir_fd=parent_fd,
            )
            return fd, name
        except FileExistsError:
            continue
    raise OSError("无法在目标目录创建唯一的临时文件")


def _fsync_dir_fd_quietly(fd: int) -> None:
    """目录项落盘（best-effort）：逐级 fsync 失败不应把已成功的复制报成失败。"""
    try:
        os.fsync(fd)
    except OSError:
        logger.debug("[fs] 复制后目录 fsync 失败", exc_info=True)


def _replace_file_atomically(
    source_path: str,
    destination: str,
    *,
    expected_stat: os.stat_result | None = None,
    expected_target_stat: os.stat_result | None = None,
    destination_dir_fd: int | None = None,
    destination_name: str | None = None,
) -> os.stat_result:
    """同目录临时文件 + os.replace 原子覆盖，写失败时既有目标保持原样。

    ``destination_dir_fd`` 是已经由调用方逐段校验过的父目录 fd。覆盖时先确认目标
    仍是 preflight 看到的那个普通文件（dev/ino/size/mtime），在真正 replace 前再
    核对一次，避免把备份之后别人刚保存的内容静默覆盖掉。
    """
    if expected_stat is None:
        try:
            expected_stat = os.lstat(source_path)
        except OSError as exc:
            raise _source_changed_error() from exc
        if not stat.S_ISREG(expected_stat.st_mode):
            raise _source_changed_error()
    own_dir_fd = destination_dir_fd is None
    if destination_dir_fd is None:
        try:
            destination_dir_fd = os.open(
                os.path.dirname(destination), _OPEN_DIR_FLAGS
            )
        except OSError as exc:
            raise _target_changed_error() from exc
    name = destination_name or os.path.basename(destination)
    tmp_name = ""
    try:
        if expected_target_stat is not None:
            _assert_regular_file_unchanged(
                destination_dir_fd, name, expected_target_stat
            )
            existing_mode = stat.S_IMODE(expected_target_stat.st_mode) & 0o0777
        else:
            try:
                current_stat = os.stat(
                    name, dir_fd=destination_dir_fd, follow_symlinks=False
                )
                if not stat.S_ISREG(current_stat.st_mode):
                    raise _target_changed_error()
                existing_mode = stat.S_IMODE(current_stat.st_mode) & 0o0777
            except FileNotFoundError:
                existing_mode = None
            except OSError as exc:
                raise _target_changed_error() from exc

        fd, tmp_name = _create_temp_file_in_dir(destination_dir_fd)
        # 先接管临时文件的 fd：即使下面打开源文件失败（例如已被换成软链），
        # with 的退出也会关掉临时文件 fd，避免失败路径泄漏文件描述符。
        try:
            out_handle = os.fdopen(fd, "wb")
        except BaseException:
            os.close(fd)
            raise
        with out_handle:
            with _open_verified_source(source_path, expected_stat) as src_handle:
                _copy_exact_bytes(src_handle, out_handle, expected_stat.st_size)
            out_handle.flush()
            # 临时文件必须先落盘再 replace；否则掉电后可能发布出 0 字节/半截文件。
            os.fsync(out_handle.fileno())
            if existing_mode is not None:
                try:
                    os.fchmod(out_handle.fileno(), existing_mode)
                except OSError:
                    pass
            written_stat = os.fstat(out_handle.fileno())
        if expected_target_stat is not None:
            # 写临时文件也需要时间；replace 前最后再确认目标还是同一份旧内容。
            _assert_regular_file_unchanged(
                destination_dir_fd, name, expected_target_stat
            )
        os.replace(
            tmp_name,
            name,
            src_dir_fd=destination_dir_fd,
            dst_dir_fd=destination_dir_fd,
        )
        tmp_name = ""
        _fsync_dir_fd_quietly(destination_dir_fd)
        return written_stat
    finally:
        if tmp_name:
            try:
                os.unlink(tmp_name, dir_fd=destination_dir_fd)
            except OSError:
                pass
        if own_dir_fd:
            os.close(destination_dir_fd)


def _overwrite_single_file(
    source_norm: str,
    source_name: str,
    target_dir: str,
    max_bytes: int,
) -> tuple[str, int, int]:
    """覆盖模式下的单文件复制：同名文件替换并留历史，类型冲突 409。"""
    try:
        source_stat = os.lstat(source_norm)
    except OSError as exc:
        raise HTTPException(status_code=404, detail="源文件不存在。") from exc
    if not stat.S_ISREG(source_stat.st_mode):
        raise _source_changed_error()

    team_root = canonical_fs_path(get_team_root())
    target_dir_stat = _lstat_directory_for_verification(target_dir)
    target_parts = _path_parts_within_team(team_root, target_dir)
    expected_dir_stats = {target_dir: target_dir_stat}
    destination = os.path.join(target_dir, source_name)
    size = source_stat.st_size
    if size > max_bytes:
        raise HTTPException(
            status_code=413, detail=f"文件大小超出 {format_size_limit(max_bytes)} 上限"
        )
    forbidden_ext = forbidden_extension_for_name(source_name)
    if forbidden_ext:
        raise HTTPException(status_code=403, detail=f"禁止复制该类型文件: {forbidden_ext}")

    with team_file_write_lock(destination):
        try:
            target_stat: os.stat_result | None = os.lstat(destination)
        except FileNotFoundError:
            target_stat = None
        if target_stat is not None:
            if stat.S_ISDIR(target_stat.st_mode):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"目标已存在同名目录「{source_name}」，不能用文件覆盖目录，"
                        "请改名或换一个目标目录。"
                    ),
                )
            if not stat.S_ISREG(target_stat.st_mode):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"目标已存在同名符号链接或特殊文件「{source_name}」，不能覆盖，"
                        "请先人工处理该条目。"
                    ),
                )
        existed = target_stat is not None
        if not existed:
            existing_target_files = count_files_for_limit(target_dir)
            if existing_target_files + 1 > MAX_FILES_PER_DIRECTORY:
                raise HTTPException(
                    status_code=413,
                    detail=(
                        f"目标目录文件数已达上限（{MAX_FILES_PER_DIRECTORY} 个），"
                        "请先清理不再需要的文件后再复制。"
                    ),
                )
        root_fd = _open_team_root_fd(team_root)
        try:
            # fail-closed：备份失败就不覆盖，绝不留下无法回滚的覆盖。
            backup_path: str | None = None
            replaced = False
            try:
                if existed:
                    backup_path = _backup_team_file_before_overwrite(
                        destination, prune=False, expected_stat=target_stat
                    )
                    if not backup_path:
                        raise HTTPException(
                            status_code=500,
                            detail=(
                                f"无法为「{source_name}」保留覆盖前的历史副本，已放弃本次覆盖。"
                            ),
                        )
                # 备份期间目标父目录可能已被替换：此处重新从团队根逐段 O_NOFOLLOW 打开，
                # 并核对预检时记录的 dev/ino，之后所有落盘都只用这个 fd，不再按路径解析。
                target_dir_fd = _open_verified_dir_chain(
                    root_fd, team_root, target_parts, expected_dir_stats
                )
                try:
                    if not target_parts and not _same_dir_identity(
                        os.fstat(target_dir_fd), target_dir_stat
                    ):
                        raise _target_changed_error()
                    if existed:
                        written_stat = _replace_file_atomically(
                            source_norm,
                            destination,
                            expected_stat=source_stat,
                            expected_target_stat=target_stat,
                            destination_dir_fd=target_dir_fd,
                            destination_name=source_name,
                        )
                        replaced = True
                    else:
                        written_stat = _create_new_file_from_source(
                            source_norm,
                            destination,
                            expected_stat=source_stat,
                            destination_dir_fd=target_dir_fd,
                            destination_name=source_name,
                        )
                    if written_stat is None:
                        written_stat = os.stat(
                            source_name, dir_fd=target_dir_fd, follow_symlinks=False
                        )
                    copied_size = written_stat.st_size
                finally:
                    os.close(target_dir_fd)
            except BaseException:
                if backup_path and not replaced:
                    _discard_new_backup(backup_path)
                raise
            if backup_path:
                _prune_after_overwrite(destination, backup_path)
            return destination, copied_size, 1 if existed else 0
        finally:
            os.close(root_fd)


def _copy_directory(
    source_norm: str,
    source_name: str,
    target_dir: str,
    user_info: Dict[str, Any],
    max_bytes: int,
    *,
    overwrite: bool = False,
) -> tuple[str, int, int, int]:
    """整棵复制目录；返回 ``(目标路径, 文件数, 字节数, 覆盖文件数)``。

    默认目标已有同名项（含悬空软链）就 409——静默合并会让「复制」变成不可预期的覆盖。
    ``overwrite=True`` 且目标是同名目录时逐层合并（详见 ``_merge_directory``）。
    """
    existing_target_files = count_files_for_limit(target_dir)
    destination = os.path.join(target_dir, source_name)
    try:
        dest_stat: os.stat_result | None = os.lstat(destination)
    except FileNotFoundError:
        dest_stat = None
    if dest_stat is not None:
        if not overwrite:
            raise HTTPException(
                status_code=409,
                detail=f"目标目录已存在同名「{source_name}」，请先改名或换一个目标目录。",
            )
        if stat.S_ISLNK(dest_stat.st_mode) or not stat.S_ISDIR(dest_stat.st_mode):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"目标已存在同名文件「{source_name}」，不能用目录覆盖文件，"
                    "请改名或换一个目标目录。"
                ),
            )
        return _merge_directory(
            source_norm,
            destination,
            user_info,
            max_bytes,
            existing_target_files,
        )
    total_files = count_files_under(source_norm, stop_above=MAX_FILES_PER_DIRECTORY)
    if existing_target_files + total_files > MAX_FILES_PER_DIRECTORY:
        raise HTTPException(
            status_code=413,
            detail=f"复制后目标目录文件数将超过 {MAX_FILES_PER_DIRECTORY} 个上限，请分批复制。",
        )
    os.makedirs(destination, exist_ok=False)
    copied = 0
    copied_bytes = 0
    try:
        for root, dirs, files in os.walk(source_norm):
            # 跳过点开头目录：`.trash` / 会话内部目录不该被带进团队空间；同时跳过软链目录
            # （os.walk 默认不跟随，但保留在 dirs 里会被下面的 makedirs 建成空目录，语义
            # 上反而像是「复制成功」）。注意 `.git` 也在这里被跳过——这正是
            # 「clone 出来的仓库复制进团队 = 工作树快照」的由来。
            dirs[:] = [
                name
                for name in dirs
                if not name.startswith(".")
                and not os.path.islink(os.path.join(root, name))
            ]
            for dir_name in dirs:
                if has_control_chars(dir_name):
                    raise HTTPException(
                        status_code=400,
                        detail=f"目录中包含含非法控制字符的子目录名（{dir_name!r}），禁止复制到团队空间。",
                    )
            relative = os.path.relpath(root, source_norm)
            target_root = (
                destination if relative == "." else os.path.join(destination, relative)
            )
            # 入口只校验了顶层 source。深层可能落进 ``sandbox/skills-*`` 这类
            # 被 fs_access 禁止读取的旧技能快照，复制时不能再绕过一次。
            assert_path_allowed(root, user_info)
            if not is_fs_admin(user_info) and team_path_permission(
                target_root, user_info
            ) != "write":
                raise HTTPException(
                    status_code=403,
                    detail="目标子路径在团队空间内无写权限（只读收窄或未授权）。",
                )
            os.makedirs(target_root, exist_ok=True)
            for name in files:
                if name.startswith("."):
                    continue
                src_file = os.path.join(root, name)
                # 软链必须跳过：`os.path.isfile` 会跟随链接、`shutil.copy2` 也跟随，
                # 用户在自己的工作区里 `ln -s /app/.env d/leak.txt` 后整目录复制，
                # 就会把宿主机或他人目录的正文拷成团队空间的**普通文件**。
                if os.path.islink(src_file):
                    continue
                if not os.path.isfile(src_file):
                    continue
                assert_path_allowed(src_file, user_info)
                if has_control_chars(name):
                    raise HTTPException(
                        status_code=400,
                        detail=f"目录中包含含非法控制字符的文件名（{name!r}），禁止复制到团队空间。",
                    )
                forbidden_ext = forbidden_extension_for_name(name)
                if forbidden_ext:
                    raise HTTPException(
                        status_code=403,
                        detail=f"目录中包含禁止复制的文件类型: {forbidden_ext}（{name}）",
                    )
                if copied_bytes + os.path.getsize(src_file) > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"目录内容超出 {format_size_limit(max_bytes)} 上限，请分批复制。",
                    )
                dest_file = os.path.join(target_root, name)
                if not is_fs_admin(user_info) and team_path_permission(
                    dest_file, user_info
                ) != "write":
                    raise HTTPException(
                        status_code=403,
                        detail="目标子文件在团队空间内无写权限（只读收窄或未授权）。",
                    )
                # 与合并复制共用同一条落盘链路：校验源仍是预检看到的那一份、fsync
                # 临时内容、排他发布并同步父目录，不再直接 `shutil.copy2` 写裸目标。
                written_stat = _create_new_file_from_source(src_file, dest_file)
                copied += 1
                copied_bytes += written_stat.st_size
        fsync_directory(target_dir)
        return destination, copied, copied_bytes, 0
    except HTTPException:
        # 限额中断时不要留下半个目录：用户会以为复制成功了
        shutil.rmtree(destination, ignore_errors=True)
        raise
    except OSError:
        shutil.rmtree(destination, ignore_errors=True)
        raise


def _merge_directory(
    source_norm: str,
    destination: str,
    user_info: Dict[str, Any],
    max_bytes: int,
    existing_target_files: int,
) -> tuple[str, int, int, int]:
    """把源目录逐层合并进已有的同名团队目录；保留目标里源没有的文件。

    先完整 preflight（逐子路径判权、类型冲突、扩展名、体积/文件数）再落盘：预检失败
    不会写任何内容。真正覆盖前逐文件备份（``prune=False``，成功后再统一清理旧历史）；
    任一备份失败就整体放弃。落盘阶段失败只清理本次新建的文件/空目录，并用备份还原
    已覆盖文件；还原也失败时在错误里明确列出未能还原的文件与备份路径。
    """
    team_root = canonical_fs_path(get_team_root())
    target_dir = os.path.dirname(destination)
    target_dir_stat = _lstat_directory_for_verification(target_dir)
    expected_dir_stats: dict[str, os.stat_result] = {
        target_dir: target_dir_stat,
    }
    plan: list[tuple[str, str, bool, os.stat_result]] = []
    original_dest_stats: dict[str, os.stat_result] = {}
    target_dirs: list[str] = []
    created_dirs: list[str] = []
    new_file_count = 0
    total_bytes = 0
    for root, dirs, files in os.walk(source_norm):
        dirs[:] = [
            name
            for name in dirs
            if not name.startswith(".")
            and not os.path.islink(os.path.join(root, name))
        ]
        for dir_name in dirs:
            if has_control_chars(dir_name):
                raise HTTPException(
                    status_code=400,
                    detail=f"目录中包含含非法控制字符的子目录名（{dir_name!r}），禁止复制到团队空间。",
                )
        relative = os.path.relpath(root, source_norm)
        target_root = (
            destination if relative == "." else os.path.join(destination, relative)
        )
        assert_path_allowed(root, user_info)
        try:
            target_root_stat: os.stat_result | None = os.lstat(target_root)
        except FileNotFoundError:
            target_root_stat = None
        if target_root_stat is not None:
            if stat.S_ISLNK(target_root_stat.st_mode) or not stat.S_ISDIR(
                target_root_stat.st_mode
            ):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"目标已存在同名的非目录项「{relative}」，无法合并，"
                        "请改名或换一个目标目录。"
                    ),
                )
            expected_dir_stats[target_root] = target_root_stat
        else:
            created_dirs.append(target_root)
        if not is_fs_admin(user_info) and team_path_permission(
            target_root, user_info
        ) != "write":
            raise HTTPException(
                status_code=403,
                detail="目标子路径在团队空间内无写权限（只读收窄或未授权）。",
            )
        target_dirs.append(target_root)
        for name in files:
            if name.startswith("."):
                continue
            src_file = os.path.join(root, name)
            try:
                src_stat = os.lstat(src_file)
            except OSError:
                # 与 os.walk 扫描后文件消失时旧实现（isfile -> False）一致：跳过。
                continue
            if not stat.S_ISREG(src_stat.st_mode):
                # 软链（含指向普通文件）、FIFO、socket 等一律跳过，与旧口径一致。
                continue
            assert_path_allowed(src_file, user_info)
            if has_control_chars(name):
                raise HTTPException(
                    status_code=400,
                    detail=f"目录中包含含非法控制字符的文件名（{name!r}），禁止复制到团队空间。",
                )
            forbidden_ext = forbidden_extension_for_name(name)
            if forbidden_ext:
                raise HTTPException(
                    status_code=403,
                    detail=f"目录中包含禁止复制的文件类型: {forbidden_ext}（{name}）",
                )
            dest_file = os.path.join(target_root, name)
            if not is_fs_admin(user_info) and team_path_permission(
                dest_file, user_info
            ) != "write":
                raise HTTPException(
                    status_code=403,
                    detail="目标子文件在团队空间内无写权限（只读收窄或未授权）。",
                )
            try:
                dest_stat: os.stat_result | None = os.lstat(dest_file)
            except FileNotFoundError:
                dest_stat = None
            if dest_stat is not None:
                if stat.S_ISDIR(dest_stat.st_mode):
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            f"目标已存在同名目录「{name}」，不能用文件覆盖目录，"
                            "请改名或换一个目标目录。"
                        ),
                    )
                if not stat.S_ISREG(dest_stat.st_mode):
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            f"目标已存在同名符号链接或特殊文件「{name}」，不能覆盖，"
                            "请先人工处理该条目。"
                        ),
                    )
                original_dest_stats[dest_file] = dest_stat
                will_overwrite = True
            else:
                will_overwrite = False
                new_file_count += 1
                if existing_target_files + new_file_count > MAX_FILES_PER_DIRECTORY:
                    raise HTTPException(
                        status_code=413,
                        detail=(
                            f"复制后目标目录文件数将超过 {MAX_FILES_PER_DIRECTORY} 个上限，"
                            "请分批复制。"
                        ),
                    )
            total_bytes += src_stat.st_size
            if total_bytes > max_bytes:
                raise HTTPException(
                    status_code=413,
                    detail=f"目录内容超出 {format_size_limit(max_bytes)} 上限，请分批复制。",
                )
            plan.append((src_file, dest_file, will_overwrite, src_stat))

    # 所有校验通过后、写任何文件前先备份将被覆盖的既有文件。
    # `prune=False`：一次合并要备份多个文件，等整轮写入成功后再统一清理旧历史；
    # 否则第二批备份失败时，第一批的 prune 已经永久删掉了旧历史。失败时本次新建的
    # 备份要回收（未覆盖/已还原的目标内容没变，它们只是重复副本），否则失败重试会
    # 不断突破 20 份上限，下一次成功覆盖还会一次淘汰多份旧历史。
    backups: dict[str, str] = {}
    created_files: list[tuple[str, os.stat_result | None]] = []
    applied_overwrites: list[tuple[str, str, os.stat_result | None]] = []
    lock_paths = [dest_file for _src_file, dest_file, _will_overwrite, _src_stat in plan]
    with team_files_write_lock(lock_paths):
        root_fd = _open_team_root_fd(team_root)
        try:
            try:
                for _src_file, dest_file, will_overwrite, _src_stat in plan:
                    if not will_overwrite:
                        continue
                    backup_path = _backup_team_file_before_overwrite(
                        dest_file,
                        prune=False,
                        expected_stat=original_dest_stats[dest_file],
                    )
                    if not backup_path:
                        raise HTTPException(
                            status_code=500,
                            detail=f"无法为「{dest_file}」保留覆盖前的历史副本，已放弃本次覆盖。",
                        )
                    backups[dest_file] = backup_path

                # 备份期间目标目录可能已经被换成软链。从团队根逐段 O_NOFOLLOW 打开并
                # 核对预检的 dev/ino，之后所有目录创建和文件落盘都只用这些 fd。
                _ensure_overwrite_directories(
                    root_fd,
                    team_root,
                    target_dir,
                    target_dir_stat,
                    target_dirs,
                    created_dirs,
                    expected_dir_stats,
                )

                for src_file, dest_file, will_overwrite, src_stat in plan:
                    parent_fd, name = _open_verified_parent(
                        root_fd, team_root, dest_file, expected_dir_stats
                    )
                    try:
                        if will_overwrite:
                            written_stat = _replace_file_atomically(
                                src_file,
                                dest_file,
                                expected_stat=src_stat,
                                expected_target_stat=original_dest_stats[dest_file],
                                destination_dir_fd=parent_fd,
                                destination_name=name,
                            )
                            if written_stat is None:
                                try:
                                    written_stat = os.stat(
                                        name, dir_fd=parent_fd, follow_symlinks=False
                                    )
                                except OSError:
                                    written_stat = None
                            applied_overwrites.append(
                                (dest_file, backups[dest_file], written_stat)
                            )
                        else:
                            written_stat = _create_new_file_from_source(
                                src_file,
                                dest_file,
                                expected_stat=src_stat,
                                destination_dir_fd=parent_fd,
                                destination_name=name,
                            )
                            if written_stat is None:
                                try:
                                    written_stat = os.stat(
                                        name, dir_fd=parent_fd, follow_symlinks=False
                                    )
                                except OSError:
                                    written_stat = None
                            created_files.append((dest_file, written_stat))
                    finally:
                        os.close(parent_fd)
            except BaseException as exc:
                # 只清理本次新建的内容；目标原有的目录/文件绝不能 rmtree。清理前
                # 核对目录项仍是本次写入的 inode，不能把别人刚改的新文件删掉。
                for path, created_stat in reversed(created_files):
                    try:
                        parent_fd, name = _open_verified_parent(
                            root_fd, team_root, path, expected_dir_stats
                        )
                        try:
                            try:
                                current = os.stat(
                                    name, dir_fd=parent_fd, follow_symlinks=False
                                )
                            except OSError:
                                current = None
                            if (
                                current is not None
                                and created_stat is not None
                                and _same_file_snapshot(current, created_stat)
                            ):
                                try:
                                    os.unlink(name, dir_fd=parent_fd)
                                except OSError:
                                    pass
                        finally:
                            os.close(parent_fd)
                    except Exception:  # noqa: BLE001 - 清理失败不能掩盖原始错误
                        logger.warning(
                            "[fs] 合并失败后清理本次新建文件失败，已保留: %s",
                            path,
                            exc_info=True,
                        )
                for path in sorted(
                    created_dirs, key=lambda p: p.count(os.sep), reverse=True
                ):
                    try:
                        parent_fd, name = _open_verified_parent(
                            root_fd, team_root, path, expected_dir_stats
                        )
                        try:
                            expected = expected_dir_stats.get(path)
                            try:
                                current = os.stat(
                                    name, dir_fd=parent_fd, follow_symlinks=False
                                )
                            except OSError:
                                current = None
                            if (
                                current is not None
                                and expected is not None
                                and _same_dir_identity(current, expected)
                            ):
                                try:
                                    os.rmdir(name, dir_fd=parent_fd)
                                except OSError:
                                    pass
                        finally:
                            os.close(parent_fd)
                    except Exception:  # noqa: BLE001 - 清理失败不能掩盖原始错误
                        logger.warning(
                            "[fs] 合并失败后清理本次新建目录失败，已保留: %s",
                            path,
                            exc_info=True,
                        )

                # 已经替换掉的既有文件用刚才的备份还原。还原前必须确认目标仍是本次
                # 写入的那份内容；如果别人已改写，就保留其新内容、保留备份并报告。
                restore_failures: list[tuple[str, str]] = []
                restored_dests: set[str] = set()
                for dest_file, backup_path, written_stat in reversed(applied_overwrites):
                    try:
                        parent_fd, name = _open_verified_parent(
                            root_fd, team_root, dest_file, expected_dir_stats
                        )
                        try:
                            try:
                                current = os.stat(
                                    name, dir_fd=parent_fd, follow_symlinks=False
                                )
                            except OSError:
                                current = None
                            if (
                                written_stat is None
                                or current is None
                                or not _same_file_snapshot(current, written_stat)
                            ):
                                raise _target_changed_error()
                            _restore_overwritten_file(
                                backup_path,
                                dest_file,
                                original_dest_stats[dest_file],
                                destination_dir_fd=parent_fd,
                                destination_name=name,
                            )
                            restored_dests.add(dest_file)
                        finally:
                            os.close(parent_fd)
                    except Exception:  # noqa: BLE001 - 记录后统一转成明确的错误
                        logger.warning(
                            "[fs] 合并失败后还原已覆盖文件失败或目标已被改写: %s（备份 %s）",
                            dest_file,
                            backup_path,
                            exc_info=True,
                        )
                        restore_failures.append((dest_file, backup_path))
                restore_failed_dests = {dest for dest, _ in restore_failures}
                for dest_file, backup_path in backups.items():
                    if dest_file in restore_failed_dests or dest_file in restored_dests:
                        continue
                    _discard_new_backup(backup_path)
                if restore_failures:
                    shown_failures = restore_failures[:5]
                    failure_details = "；".join(
                        f"{dest_file}（备份 {backup_path}）"
                        for dest_file, backup_path in shown_failures
                    )
                    if len(restore_failures) > len(shown_failures):
                        failure_details += (
                            f"；……共 {len(restore_failures)} 个（完整列表见服务日志）"
                        )
                    original_error = (
                        exc.detail if isinstance(exc, HTTPException) else str(exc)
                    )
                    raise HTTPException(
                        status_code=500,
                        detail=(
                            "合并中途失败，部分已覆盖文件未能自动还原，已保留 .versions 备份："
                            f"{failure_details}。原始错误：{original_error}"
                        ),
                    ) from exc
                raise
        finally:
            os.close(root_fd)
        overwritten = len(backups)
        for dest_file, backup_path in backups.items():
            _prune_after_overwrite(dest_file, backup_path)
    return destination, len(plan), total_bytes, overwritten
