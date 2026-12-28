"""团队空间 AI 写入目标的共享条目校验与路径级写互斥锁。

从 ``workspace._assert_workspace_file_access`` 的 Write 分支抽出：原生 ``Write`` /
``Edit``、``copy_to_team_space`` 与宿主 ``apply_team_patch`` 必须共用同一份
「哪些团队条目不能写」的校验口径，否则迟早一条放行、另一条拒绝。

调用方必须先确认 ``normalized_target`` 是团队路径（``is_team_fs_path``）并通过
``is_runtime_path_writable``；这里只补齐条目级限制（空间子目录归属、控制字符、
隐藏点、保留名、高危扩展名、目录文件数）以及路径级写互斥，不做权限判定。
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import stat
import tempfile
import threading
from contextlib import ExitStack, contextmanager
from typing import Any, Iterable, Iterator

try:
    import fcntl
except ImportError:  # pragma: no cover - 非 POSIX 平台降级仅进程内锁
    fcntl = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

#: 禁止写入 / 复制进团队空间的高危扩展名（可执行文件与可被服务端直接解析的脚本）。
#:
#: ``team_write_guard`` 与 ``fs_team_copy_service`` 统一复用此常量与判定函数，
#: 避免两条入口口径漂移。
FORBIDDEN_TEAM_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".exe",
        ".bat",
        ".cmd",
        ".com",
        ".msi",
        ".php",
        ".jsp",
        ".asp",
    }
)

#: ASCII 控制字符（0x00-0x1F 与 DEL 0x7F），禁止出现在团队文件名/目录名中。
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")

#: 进程内按规范路径组织的写互斥锁表：``{canonical_path: [threading.RLock(), refcount]}``。
_TEAM_WRITE_META_LOCK = threading.Lock()
_TEAM_WRITE_LOCKS: dict[str, list[Any]] = {}
#: 线程局部重入深度表：避免同线程嵌套调用团队写入口时二次打开 lockfile 触发 POSIX flock 自死锁。
_THREAD_HELD_LOCKS = threading.local()


def has_control_chars(name: str) -> bool:
    """判断文件名/目录名是否包含 ASCII 控制字符（``[\\x00-\\x1f\\x7f]``）。"""
    return bool(_CONTROL_CHAR_RE.search(str(name or "")))


def forbidden_extension_for_name(name: str) -> str | None:
    """返回命中的高危扩展名（含前导点、小写）；未命中返回 ``None``。

    统一剥除末尾空白与点组合（等价于循环 ``strip().rstrip(".")``）后再取 ``splitext``，
    防止 ``evil.exe.``、``evil.php .``、``evil.php . .`` 等尾随点/空白变体绕过黑名单。
    """
    cleaned = re.sub(r"[\s.]+$", "", str(name or "").strip())
    ext = os.path.splitext(cleaned)[1].lower()
    if ext in FORBIDDEN_TEAM_EXTENSIONS:
        return ext
    return None


def is_forbidden_team_extension(filename: str) -> bool:
    """判断文件名是否属于团队空间禁止写入/复制的高危扩展名。"""
    return forbidden_extension_for_name(filename) is not None


def _team_write_lock_dir() -> str:
    """跨进程锁文件目录：按进程 UID 隔离在系统临时目录专用子目录，绝不污染团队业务目录。"""
    dir_name = (
        f"nanzi-team-write-locks-{os.getuid()}"
        if hasattr(os, "getuid")
        else "nanzi-team-write-locks"
    )
    return os.path.join(tempfile.gettempdir(), dir_name)


def _ensure_safe_lock_dir(lock_dir: str) -> bool:
    """创建并核验锁目录：必须为非符号链接的真实目录且属主为当前 UID。"""
    try:
        os.makedirs(lock_dir, mode=0o700, exist_ok=True)
        dir_stat = os.lstat(lock_dir)
    except OSError:
        logger.warning(
            "[team_write_guard] 无法创建或校验锁目录，降级为进程内锁: %s",
            lock_dir,
            exc_info=True,
        )
        return False

    if stat.S_ISLNK(dir_stat.st_mode) or not stat.S_ISDIR(dir_stat.st_mode):
        logger.warning(
            "[team_write_guard] 锁目录是符号链接或非目录，拒绝使用并降级为进程内锁: %s",
            lock_dir,
        )
        return False

    if hasattr(os, "getuid") and dir_stat.st_uid != os.getuid():
        logger.warning(
            "[team_write_guard] 锁目录属主(%s)与当前进程 UID(%s)不一致，拒绝使用并降级为进程内锁: %s",
            dir_stat.st_uid,
            os.getuid(),
            lock_dir,
        )
        return False

    return True


def _thread_held_lock_counts() -> dict[str, int]:
    held = getattr(_THREAD_HELD_LOCKS, "counts", None)
    if held is None:
        held = {}
        _THREAD_HELD_LOCKS.counts = held
    return held


@contextmanager
def team_file_write_lock(normalized_path: str) -> Iterator[None]:
    """路径级团队文件写互斥上下文管理器（进程内可重入 RLock + POSIX 跨进程 flock）。

    - 进程内按规范路径维护带引用计数的 ``threading.RLock``，支持同线程嵌套调用而不自死锁，
      最后一个持锁者退出时删除表项，防止长时间运行造成锁字典内存泄漏；
    - 跨进程（多 worker）在按 UID 隔离且经 ``lstat`` 校验的临时锁目录内，使用
      ``O_NOFOLLOW`` 打开目标路径 SHA-256 命名的 lockfile 并加 ``fcntl.flock(LOCK_EX)``，
      同线程重入不二次打开 flock；非 POSIX 平台或锁目录异常时记录 warning 降级为仅进程内锁。
    """
    key = os.path.normpath(os.path.realpath(normalized_path))
    with _TEAM_WRITE_META_LOCK:
        entry = _TEAM_WRITE_LOCKS.get(key)
        if entry is None:
            entry = [threading.RLock(), 0]
            _TEAM_WRITE_LOCKS[key] = entry
        entry[1] += 1
        thread_lock: threading.RLock = entry[0]

    held_counts = _thread_held_lock_counts()
    acquired_thread_lock = False
    reentrant = False
    lock_fd: int | None = None
    try:
        thread_lock.acquire()
        acquired_thread_lock = True
        depth = held_counts.get(key, 0)
        if depth > 0:
            reentrant = True
            held_counts[key] = depth + 1
        else:
            held_counts[key] = 1
            if fcntl is not None:
                lock_dir = _team_write_lock_dir()
                if _ensure_safe_lock_dir(lock_dir):
                    try:
                        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
                        lock_path = os.path.join(lock_dir, f"{digest}.lock")
                        open_flags = (
                            os.O_CREAT
                            | os.O_RDWR
                            | getattr(os, "O_NOFOLLOW", 0)
                        )
                        lock_fd = os.open(lock_path, open_flags, 0o600)
                        lock_stat = os.fstat(lock_fd)
                        if not stat.S_ISREG(lock_stat.st_mode):
                            raise OSError(f"锁文件不是普通文件: {lock_path}")
                        fcntl.flock(lock_fd, fcntl.LOCK_EX)
                    except OSError:
                        if lock_fd is not None:
                            try:
                                os.close(lock_fd)
                            except OSError:
                                pass
                            lock_fd = None
                        logger.warning(
                            "[team_write_guard] 跨进程文件锁不可用，降级为进程内锁: %s",
                            key,
                            exc_info=True,
                        )
        yield
    finally:
        if acquired_thread_lock:
            remaining = held_counts.get(key, 1) - 1
            if remaining <= 0:
                held_counts.pop(key, None)
            else:
                held_counts[key] = remaining
        if not reentrant and lock_fd is not None:
            try:
                if fcntl is not None:
                    fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(lock_fd)
            except OSError:
                pass
        if acquired_thread_lock:
            thread_lock.release()
        with _TEAM_WRITE_META_LOCK:
            entry[1] -= 1
            if entry[1] <= 0 and _TEAM_WRITE_LOCKS.get(key) is entry:
                _TEAM_WRITE_LOCKS.pop(key, None)


@contextmanager
def team_files_write_lock(paths: Iterable[str]) -> Iterator[None]:
    """按规范路径全局字典序依次对多份团队文件加写锁，消除多文件合并时的交叉死锁。"""
    ordered_keys = sorted(
        {
            os.path.normpath(os.path.realpath(path))
            for path in paths
            if path
        }
    )
    with ExitStack() as stack:
        for key in ordered_keys:
            stack.enter_context(team_file_write_lock(key))
        yield


def assert_team_write_target_allowed(normalized_target: str) -> None:
    """对已通过写权限判定的团队目标做条目级校验；违规抛 ``PermissionError``。"""
    from app.core.upload_limits import MAX_FILES_PER_DIRECTORY, count_files_for_limit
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
    if len(rel_parts) < 2 or any(part == ".." for part in rel_parts):
        raise PermissionError(
            f"文件访问被拒绝：团队空间写目标必须位于具体团队空间子目录内（{normalized_target}）。"
        )
    if any(has_control_chars(part) for part in rel_parts):
        raise PermissionError(
            f"文件访问被拒绝：团队空间禁止写入含非法控制字符的路径（{normalized_target}）。"
        )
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
    ext = forbidden_extension_for_name(base_name)
    if ext is not None:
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
