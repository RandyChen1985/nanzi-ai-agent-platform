"""宿主机向「用户可写目录」落盘时的防软链工具。

为什么需要（review C10）：脚本工具目录（`.script_tools` / `.pylibs`）、凭据 helper
（`.nanzi`）都是在**宿主机侧**写进会话工作区的，而工作区对沙箱内的用户是可写的。
容器里一条 `ln -s /app/data/skills .script_tools` 就足以让宿主机下一次写文件顺着软链
落进公共技能目录、别人的工作区，甚至宿主机任意路径——宿主机的写权限远大于沙箱。

所以这类写入统一走三条约束：

1. 路径上**每一级目录**都必须是非软链目录；
2. 校验与打开必须是同一条 fd 链（不能「先检查字符串、再按绝对路径 open」）：
   两步之间容器内把某一级换成软链，旧的写法会照跟不误（review P1 复核的 TOCTOU）；
3. 写文件用 `O_NOFOLLOW` + `dir_fd`，目标本身是软链时直接失败而不是跟随。
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

#: 目标本身是软链时 `O_NOFOLLOW` 会让 `open` 以 `ELOOP` 失败（不跟随、不覆盖）。
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
#: 逐级打开目录时要求「打开的是目录」，顺带把非目录条目挡在这里。
_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
#: 防止容器内预置 FIFO 管道导致宿主机 open(O_WRONLY) 永久阻塞。
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)


class UnsafeWorkdirPathError(OSError):
    """目标路径经软链逃出了工作区（或本身就是软链），拒绝落盘。"""


def _resolve_base(base: str | Path) -> Path:
    base_path = Path(base)
    try:
        return Path(os.path.realpath(base_path))
    except OSError as exc:  # pragma: no cover - 极端文件系统异常
        raise UnsafeWorkdirPathError(f"工作区目录不可用: {exc}") from exc


def _split_relative(base_path: Path, base_real: Path, target: Path) -> list[str]:
    """把目标目录换算成「相对工作区根」的段列表；越界或含 `..` 直接拒绝。"""
    if target.is_absolute():
        try:
            relative = target.relative_to(base_path)
        except ValueError:
            try:
                relative = target.relative_to(base_real)
            except ValueError as exc:
                raise UnsafeWorkdirPathError("目标路径不在工作区内") from exc
    else:
        relative = target

    parts: list[str] = []
    for part in relative.parts:
        if part in ("", "."):
            continue
        if part == "..":
            raise UnsafeWorkdirPathError("目标路径包含上跳段")
        parts.append(part)
    return parts


def _open_dir_chain(
    base_real: Path,
    parts: list[str],
    *,
    create: bool,
    mode: int,
) -> int:
    """从工作区根起**逐级 open**，返回最后一级目录的 fd（调用方负责关闭）。

    关键点：每一步都用 `dir_fd` 相对上一级 fd 打开，并对条目做
    `O_DIRECTORY | O_NOFOLLOW`。这样「校验」与「使用」是同一次内核解析，
    容器内即使在两步之间把某一级换成软链，也只会得到 ELOOP / ENOTDIR，
    而不是被悄悄重定向到工作区外。
    """
    fd = os.open(str(base_real), os.O_RDONLY | _O_DIRECTORY)
    try:
        for part in parts:
            created_here = False
            try:
                info = os.stat(part, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError as exc:
                if not create:
                    raise UnsafeWorkdirPathError(f"目标目录不存在：{part}") from exc
                try:
                    os.mkdir(part, mode, dir_fd=fd)
                    created_here = True
                except FileExistsError:
                    # 并发请求同时建目录：重新 stat 并走同一套软链/目录类型校验
                    pass
                info = os.stat(part, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode):
                raise UnsafeWorkdirPathError(f"路径层级是符号链接，拒绝落盘：{part}")
            if not stat.S_ISDIR(info.st_mode):
                raise UnsafeWorkdirPathError(f"目标不是目录：{part}")
            try:
                child = os.open(
                    part, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW, dir_fd=fd
                )
            except OSError as exc:
                # TOCTOU 窗口内条目被换成软链或非目录时，统一抛 UnsafeWorkdirPathError
                raise UnsafeWorkdirPathError(
                    f"路径层级不可安全打开（可能已被替换）：{part}: {exc}"
                ) from exc
            if create:
                try:
                    # 显式 fchmod：消除 Docker 默认 umask=0o022 剥掉 0o770 组写权限的问题；
                    # 并发 FileExistsError 竞态或存量目录缺少所需权限位时，若属主为当前进程亦补齐。
                    if created_here:
                        os.fchmod(child, mode)
                    else:
                        child_st = os.fstat(child)
                        if (
                            hasattr(os, "geteuid")
                            and child_st.st_uid == os.geteuid()
                            and (child_st.st_mode & mode) != mode
                        ):
                            os.fchmod(child, (child_st.st_mode & 0o777) | mode)
                except OSError:
                    os.close(child)
                    raise
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def assert_dir_within(
    base: str | Path,
    directory: str | Path,
    *,
    create: bool = False,
    mode: int = 0o700,
) -> Path:
    """确认 `directory` 位于 `base` 内，且路径上没有任何一级是符号链接。

    `create=True` 时逐级创建缺失目录，**每创建一级都重新校验**（否则中途被换成软链
    的层级仍会被跳过）。

    `mode` 默认 0700（凭据类目录的最小权限）。但 `.script_tools` / `.pylibs` 这类目录是
    **容器内**的非宿主 uid 在读写的（`uv pip install --target`、脚本输出重定向），
    0700 会让 rootless 沙箱直接 EACCES —— 调用方需要显式传 0o770。

    返回值是**已验证过**的真实路径。注意它只保证调用当下成立：真正落盘请直接用
    `write_private_file()`（校验与写入在同一条 fd 链上），不要在返回值上再按字符串拼路径写。
    """
    base_path = Path(base)
    base_real = _resolve_base(base_path)
    if not base_real.is_dir():
        raise UnsafeWorkdirPathError("工作区目录不存在")

    parts = _split_relative(base_path, base_real, Path(directory))
    fd = _open_dir_chain(base_real, parts, create=create, mode=mode)
    os.close(fd)

    resolved = Path(os.path.join(str(base_real), *parts)) if parts else base_real
    try:
        real = Path(os.path.realpath(resolved))
    except OSError as exc:  # pragma: no cover - 极端文件系统异常
        raise UnsafeWorkdirPathError(f"目标目录不可用: {exc}") from exc
    if real != base_real and base_real not in real.parents:
        raise UnsafeWorkdirPathError("目标目录经软链逃出了工作区")
    return real


def write_private_file(
    base: str | Path,
    path: str | Path,
    content: str,
    *,
    encoding: str = "utf-8",
    mode: int = 0o600,
    dir_mode: int = 0o700,
) -> Path:
    """在工作区内的（已校验）目录下以 `O_NOFOLLOW` 写文件，权限收紧到 `mode`。

    父目录用 fd 链打开，文件用 `dir_fd` 相对该 fd 创建：中途任何一级被换成软链，
    `open` 都会失败而不是把内容写进软链目标。`chmod` 也走 `fchmod`，避免「关掉 fd 后
    再按路径 chmod」被同一类竞态利用。

    返回值是**逻辑落点**（`base/相对路径`）。内容一定落在打开 fd 时的那一级真实目录里；
    但若目录在写入窗口内被换成软链，返回的字符串会指向新软链。调用方不得把返回值
    再用于安全判定或二次写盘。
    """
    target = Path(path)
    base_path = Path(base)
    base_real = _resolve_base(base_path)
    if not base_real.is_dir():
        raise UnsafeWorkdirPathError("工作区目录不存在")

    # 目录部分走 fd 链；文件名单独取出，最后一步用 dir_fd 创建。
    saved = _split_relative(base_path, base_real, target)
    if not saved:
        raise UnsafeWorkdirPathError("目标文件路径为空")
    name = saved[-1]
    if name in (".", ".."):
        raise UnsafeWorkdirPathError("目标文件名不合法")
    parent_parts = saved[:-1]

    dir_fd = _open_dir_chain(base_real, parent_parts, create=True, mode=dir_mode)
    try:
        try:
            file_fd = os.open(
                name,
                os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _O_NOFOLLOW | _O_NONBLOCK,
                mode,
                dir_fd=dir_fd,
            )
        except OSError as exc:
            # ELOOP（目标本身是软链）/ ENXIO（FIFO 无读端）/ ENOTDIR 统一按拒绝落盘上报
            raise UnsafeWorkdirPathError(
                f"目标文件不可安全写入（可能是符号链接或特殊文件）：{name}: {exc}"
            ) from exc
        owned_fd: int | None = file_fd
        try:
            st = os.fstat(file_fd)
            if not stat.S_ISREG(st.st_mode):
                raise UnsafeWorkdirPathError(f"目标不是普通文件，拒绝写入：{name}")
            os.fchmod(file_fd, mode)
            handle = os.fdopen(file_fd, "w", encoding=encoding)
            # os.fdopen 已接管 fd 所有权：绝不在 with 退出后二次 close(file_fd)，避免多线程 fd 复用误关
            owned_fd = None
            with handle:
                handle.write(content)
        except BaseException:
            if owned_fd is not None:
                try:
                    os.close(owned_fd)
                except OSError:
                    pass
            raise
    finally:
        os.close(dir_fd)

    resolved = Path(os.path.join(str(base_real), *saved))
    return resolved


def safe_unlink_file(base: str | Path, path: str | Path) -> bool:
    """在工作区内经 fd 链安全删除单个文件（不跟随任何中间目录软链），不存在返回 False。"""
    target = Path(path)
    base_path = Path(base)
    base_real = _resolve_base(base_path)
    if not base_real.is_dir():
        return False

    saved = _split_relative(base_path, base_real, target)
    if not saved:
        raise UnsafeWorkdirPathError("目标文件路径为空")
    name = saved[-1]
    if name in (".", ".."):
        raise UnsafeWorkdirPathError("目标文件名不合法")
    parent_parts = saved[:-1]

    try:
        dir_fd = _open_dir_chain(base_real, parent_parts, create=False, mode=0o700)
    except UnsafeWorkdirPathError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return False
        raise
    try:
        os.unlink(name, dir_fd=dir_fd)
        return True
    except FileNotFoundError:
        return False
    except (IsADirectoryError, PermissionError) as exc:
        try:
            st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        except OSError:
            st = None
        if st is not None and stat.S_ISDIR(st.st_mode):
            raise UnsafeWorkdirPathError(f"目标是目录而非文件，拒绝删除：{name}") from exc
        raise
    finally:
        os.close(dir_fd)
