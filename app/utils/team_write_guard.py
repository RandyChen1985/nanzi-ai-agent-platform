"""团队空间 AI 写入目标的共享条目校验与路径级写互斥锁。

从 ``workspace._assert_workspace_file_access`` 的 Write 分支抽出：原生 ``Write`` /
``Edit``、``copy_to_team_space`` 与宿主 ``apply_team_patch`` 必须共用同一份
「哪些团队条目不能写」的校验口径，否则迟早一条放行、另一条拒绝。

调用方必须先确认 ``normalized_target`` 是团队路径（``is_team_fs_path``）并通过
``is_runtime_path_writable``；这里只补齐条目级限制（空间子目录归属、控制字符、
隐藏点、保留名、高危扩展名、目录文件数）以及写互斥，不做权限判定。

写锁的粒度是**有界条带**（stripe）：所有团队路径按规范化路径的 SHA-256 落到
固定数量的条带上，每个条带用一个 lockfile + 进程内 RLock。这样既保证同一路径
（以及目录级结构操作）的跨线程 / 跨进程互斥，也不会因为一次批量合并持有
「每个目标文件一个 fd」而在大目录上把进程 fd 打爆。同条带的不同文件会多一次
串行化，这是有意的取舍。异步调用方必须使用 ``team_file_write_lock_async`` /
``team_files_write_lock_async``：线程局部重入深度不能跨 ``await`` 使用，否则同
事件循环里另一个协程会被误判成「重入」而完全跳过互斥。
"""
from __future__ import annotations

import asyncio
import functools
import hashlib
import logging
import os
import re
import stat
import tempfile
import threading
import weakref
from contextlib import AsyncExitStack, ExitStack, asynccontextmanager, contextmanager
from typing import Any, Iterable, Iterator

try:
    import fcntl
except ImportError:  # pragma: no cover - 非 POSIX 平台无法提供跨进程锁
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

#: 写锁条带数量。所有团队写都只可能占用这 256 个跨进程 lockfile 之一。
#: 取值要同时满足 ① 足够分散常见的并发写、② 一次批量操作不会把进程 fd 打满。
_TEAM_WRITE_LOCK_STRIPE_COUNT = 256

#: 进程内按条带组织的写互斥锁表：``{stripe: [threading.RLock(), refcount]}``。
_TEAM_WRITE_META_LOCK = threading.Lock()
_TEAM_WRITE_LOCKS: dict[int, list[Any]] = {}
#: 线程局部重入深度表。仅同步调用方使用；异步调用方使用下方的 task 级状态。
_THREAD_HELD_LOCKS = threading.local()

#: 每个事件循环一张异步条带锁表：``{loop: {stripe: _AsyncStripeLock}}``。
#: 使用 WeakKeyDictionary 保证事件循环销毁后表项可以回收。
_TEAM_ASYNC_LOCKS: "weakref.WeakKeyDictionary[Any, dict[int, _AsyncStripeLock]]" = (
    weakref.WeakKeyDictionary()
)


class TeamWriteLockError(RuntimeError):
    """团队写锁不可用；调用方必须放弃写入（fail-closed），不能退回无锁写入。"""


class _AsyncStripeLock:
    """一个事件循环内的条带锁状态。

    ``asyncio.Lock`` 负责同循环、不同协程之间的互斥；``owner`` 只用于同一任务
    嵌套获取时的可重入计数（与 ``threading.local`` 不同，它不会把同一个线程上
    的其他协程误判为重入）。``refs`` 由全局元锁保护，用于回收表项。
    """

    __slots__ = ("lock", "owner", "depth", "refs")

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.owner: Any = None
        self.depth = 0
        self.refs = 0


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


def _stripe_for_key(key: str) -> int:
    """把规范路径稳定映射到条带。跨进程 / 跨线程必须使用同一映射。"""
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") % _TEAM_WRITE_LOCK_STRIPE_COUNT


def _team_stripe_for_path(path: str) -> int:
    return _stripe_for_key(os.path.normpath(os.path.realpath(str(path))))


def _path_stripe_set(paths: Iterable[str]) -> list[int]:
    return sorted(
        {
            _team_stripe_for_path(path)
            for path in paths
            if path
        }
    )


def _open_stripe_lock_fd(stripe: int) -> int:
    """打开并 ``flock(LOCK_EX)`` 某条带的锁文件；任何异常都 fail-closed 抛错。

    不跟随锁目录与锁文件的软链，且用目录 fd 打开锁文件，避免「校验目录后目录被
    替换」的竞态。锁目录的属主必须是当前 UID（避免本机其他用户预置同名目录）。
    """
    if fcntl is None:
        raise TeamWriteLockError(
            "当前平台不支持跨进程团队文件写锁；为避免并发覆盖，本次写入已中止。"
        )
    lock_dir = _team_write_lock_dir()
    dir_fd: int | None = None
    lock_fd: int | None = None
    try:
        os.makedirs(lock_dir, mode=0o700, exist_ok=True)
        open_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(
            os, "O_NOFOLLOW", 0
        )
        dir_fd = os.open(lock_dir, open_flags)
        dir_stat = os.fstat(dir_fd)
        if not stat.S_ISDIR(dir_stat.st_mode):
            raise TeamWriteLockError(
                f"团队写锁目录不是目录：{lock_dir}"
            )
        if hasattr(os, "getuid") and dir_stat.st_uid != os.getuid():
            raise TeamWriteLockError(
                f"团队写锁目录属主({dir_stat.st_uid})与当前进程 UID({os.getuid()})不一致：{lock_dir}"
            )
        lock_name = f"stripe-{stripe:03d}.lock"
        lock_fd = os.open(
            lock_name,
            os.O_CREAT
            | os.O_RDWR
            | getattr(os, "O_NOFOLLOW", 0),
            0o600,
            dir_fd=dir_fd,
        )
        lock_stat = os.fstat(lock_fd)
        if not stat.S_ISREG(lock_stat.st_mode):
            raise TeamWriteLockError(
                f"团队写锁文件不是普通文件：{os.path.join(lock_dir, lock_name)}"
            )
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        return lock_fd
    except TeamWriteLockError:
        if lock_fd is not None:
            _close_fd_quietly(lock_fd)
        raise
    except OSError as exc:
        if lock_fd is not None:
            _close_fd_quietly(lock_fd)
        raise TeamWriteLockError(
            f"无法获取团队空间写锁（{lock_dir}）：{exc}；本次写入已中止。"
        ) from exc
    finally:
        if dir_fd is not None:
            _close_fd_quietly(dir_fd)


def _close_fd_quietly(fd: int) -> None:
    try:
        os.close(fd)
    except OSError:
        pass


def _release_stripe_lock_fd(fd: int) -> None:
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        logger.debug("[team_write_guard] 释放 flock 失败", exc_info=True)
    finally:
        _close_fd_quietly(fd)


def _thread_held_lock_counts() -> dict[int, int]:
    held = getattr(_THREAD_HELD_LOCKS, "counts", None)
    if held is None:
        held = {}
        _THREAD_HELD_LOCKS.counts = held
    return held


@contextmanager
def _team_stripe_write_lock(stripe: int) -> Iterator[None]:
    """同步条带写锁：进程内 RLock（同线程可重入）+ 跨进程 flock。"""
    with _TEAM_WRITE_META_LOCK:
        entry = _TEAM_WRITE_LOCKS.get(stripe)
        if entry is None:
            entry = [threading.RLock(), 0]
            _TEAM_WRITE_LOCKS[stripe] = entry
        entry[1] += 1
        thread_lock: threading.RLock = entry[0]

    held_counts = _thread_held_lock_counts()
    acquired_thread_lock = False
    reentrant = False
    lock_fd: int | None = None
    try:
        thread_lock.acquire()
        acquired_thread_lock = True
        depth = held_counts.get(stripe, 0)
        if depth > 0:
            reentrant = True
            held_counts[stripe] = depth + 1
        else:
            held_counts[stripe] = 1
            # fail-closed：锁目录异常、fcntl 不可用、EMFILE 等都向上抛错，绝不静默降级。
            lock_fd = _open_stripe_lock_fd(stripe)
        yield
    finally:
        if acquired_thread_lock:
            remaining = held_counts.get(stripe, 1) - 1
            if remaining <= 0:
                held_counts.pop(stripe, None)
            else:
                held_counts[stripe] = remaining
        if not reentrant and lock_fd is not None:
            _release_stripe_lock_fd(lock_fd)
        if acquired_thread_lock:
            thread_lock.release()
        with _TEAM_WRITE_META_LOCK:
            entry[1] -= 1
            if entry[1] <= 0 and _TEAM_WRITE_LOCKS.get(stripe) is entry:
                _TEAM_WRITE_LOCKS.pop(stripe, None)


@contextmanager
def team_file_write_lock(normalized_path: str) -> Iterator[None]:
    """同步路径写锁（委托到该路径所属条带）。

    适用于线程池中的同步写入 / 直接单元测试；异步协程路径必须使用
    :func:`team_file_write_lock_async`，不能在线程锁与 ``await`` 之间混用。
    """
    with _team_stripe_write_lock(_team_stripe_for_path(normalized_path)):
        yield


@contextmanager
def team_files_write_lock(paths: Iterable[str]) -> Iterator[None]:
    """按条带全局字典序依次加锁，消除多文件写入的交叉死锁。"""
    with ExitStack() as stack:
        for stripe in _path_stripe_set(paths):
            stack.enter_context(_team_stripe_write_lock(stripe))
        yield


@contextmanager
def team_all_files_write_lock() -> Iterator[None]:
    """锁住全部条带，用于目录改名 / 移动 / 删除等结构性操作。

    结构操作必须与「对子树内任意文件的工作区写」互斥；条带映射无法从目录路径
    推导出子树内所有文件的条带，因此这里锁全部条带。该操作会短暂阻塞其他团队
    写请求，但目录结构操作频率低且必须与内部文件写保持一致。
    """
    with ExitStack() as stack:
        for stripe in range(_TEAM_WRITE_LOCK_STRIPE_COUNT):
            stack.enter_context(_team_stripe_write_lock(stripe))
        yield


def _async_state_retain(loop: Any, stripe: int) -> _AsyncStripeLock:
    with _TEAM_WRITE_META_LOCK:
        states = _TEAM_ASYNC_LOCKS.get(loop)
        if states is None:
            states = {}
            _TEAM_ASYNC_LOCKS[loop] = states
        state = states.get(stripe)
        if state is None:
            state = _AsyncStripeLock()
            states[stripe] = state
        state.refs += 1
        return state


def _async_state_release(loop: Any, stripe: int, state: _AsyncStripeLock) -> None:
    with _TEAM_WRITE_META_LOCK:
        state.refs -= 1
        if state.refs > 0:
            return
        states = _TEAM_ASYNC_LOCKS.get(loop)
        if states is not None and states.get(stripe) is state:
            states.pop(stripe, None)
            if not states:
                try:
                    del _TEAM_ASYNC_LOCKS[loop]
                except KeyError:
                    pass


def _acquire_async_flock_fd(stripe: int) -> int:
    return _open_stripe_lock_fd(stripe)


async def _open_stripe_lock_fd_async(stripe: int) -> int:
    """在线程池中阻塞获取 flock，避免阻塞事件循环。

    使用 ``asyncio.shield``：即使外层协程被取消，后台线程也一定会把 fd 返回给
    这里，再由 done-callback 释放，避免取消瞬间持有的跨进程锁泄漏。
    """
    loop = asyncio.get_running_loop()
    future = loop.run_in_executor(None, _acquire_async_flock_fd, stripe)
    try:
        return await asyncio.shield(future)
    except BaseException:
        def _release_late(done: "asyncio.Future[int]") -> None:
            try:
                fd = done.result()
            except BaseException:  # noqa: BLE001 - 等待线程失败时没有 fd
                return
            _release_stripe_lock_fd(fd)

        future.add_done_callback(_release_late)
        raise


@asynccontextmanager
async def _async_stripe_write_lock(stripe: int) -> Any:
    """异步条带写锁：事件循环内 asyncio.Lock + 跨线程/跨进程 flock。

    与同步锁的 RLock 不同，异步重入归属绑定到当前 ``asyncio.Task``；因此同循环
    的另一个协程即使运行在同一个 OS 线程里也会等待，而不是被误判为重入。
    """
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    state = _async_state_retain(loop, stripe)
    reentrant = state.owner is task
    if reentrant:
        state.depth += 1
    else:
        try:
            await state.lock.acquire()
        except BaseException:
            _async_state_release(loop, stripe, state)
            raise
        state.owner = task
        state.depth = 1

    lock_fd: int | None = None
    try:
        if not reentrant:
            lock_fd = await _open_stripe_lock_fd_async(stripe)
        yield
    finally:
        try:
            if reentrant:
                if state.owner is task and state.depth > 0:
                    state.depth -= 1
            elif state.owner is task:
                state.depth = 0
                state.owner = None
                if lock_fd is not None:
                    _release_stripe_lock_fd(lock_fd)
                state.lock.release()
        finally:
            _async_state_release(loop, stripe, state)


@asynccontextmanager
async def team_file_write_lock_async(normalized_path: str) -> Any:
    """异步路径写锁（异步调用方的唯一入口，支持在持锁期间 ``await``）。"""
    async with _async_stripe_write_lock(_team_stripe_for_path(normalized_path)):
        yield


@asynccontextmanager
async def team_files_write_lock_async(paths: Iterable[str]) -> Any:
    """异步多文件写锁：按条带全局字典序依次获取。"""
    async with AsyncExitStack() as stack:
        for stripe in _path_stripe_set(paths):
            await stack.enter_async_context(_async_stripe_write_lock(stripe))
        yield


@asynccontextmanager
async def team_all_files_write_lock_async() -> Any:
    """异步目录结构写锁：锁住全部条带。"""
    async with AsyncExitStack() as stack:
        for stripe in range(_TEAM_WRITE_LOCK_STRIPE_COUNT):
            await stack.enter_async_context(_async_stripe_write_lock(stripe))
        yield


async def run_blocking_result_cancellation_safe(
    func: Any,
    /,
    *args: Any,
    on_cancelled_result: Any = None,
    **kwargs: Any,
) -> Any:
    """在线程池执行同步函数；任务取消时等待结果并交给回调清理后再抛出。

    典型场景是覆盖写前创建历史副本：创建动作已经在线程里发生，若 ``await``
    被取消就直接丢掉返回值，会留下无人清理的新备份。这里用 ``asyncio.shield``
    保持后台任务，取消后等待其最终结果，调用清理回调（例如「目标未变则删掉
    刚建的历史副本」）后再重新抛出 ``CancelledError``。

    ``func`` 本身应只做可安全等待完成的短事务；不要在回调里阻塞事件循环。
    """
    loop = asyncio.get_running_loop()
    future = loop.run_in_executor(
        None, functools.partial(func, *args, **kwargs)
    )
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError as cancelled:
        result: Any = None
        have_result = False
        while True:
            try:
                result = await asyncio.shield(future)
                have_result = True
                break
            except asyncio.CancelledError:
                if future.cancelled():
                    break
                continue
            except BaseException:  # noqa: BLE001 - 后台失败时原始取消仍优先
                break
        if have_result and on_cancelled_result is not None:
            try:
                on_cancelled_result(result)
            except Exception:  # noqa: BLE001 - 清理失败只能告警，不能吞掉取消
                logger.warning(
                    "[team_write_guard] 取消后的结果清理失败", exc_info=True
                )
        raise cancelled


def fsync_file(path: str) -> None:
    """把已写完的文件数据刷到磁盘；失败向上抛，调用方据此放弃 replace。"""
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def fsync_directory(path: str) -> None:
    """目录 fsync（best-effort）：部分文件系统不支持目录 fsync，但不能因此放大写入失败。"""
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        logger.debug("[team_write_guard] 目录 fsync 失败: %s", path, exc_info=True)
    finally:
        _close_fd_quietly(fd)


def fsync_parent_directory(path: str) -> None:
    fsync_directory(os.path.dirname(os.path.abspath(path)))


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
    if any(part.startswith(".") for part in rel_parts):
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
