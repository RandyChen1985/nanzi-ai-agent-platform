"""按「先打开、再核对」的方式下发静态文件，堵住检查与打开之间的竞态。

为什么需要它：`/chat/fs/serve` 与 `/share/file/{id}/site` 都是「先 `realpath` 判归属、
再按同一条字符串路径 open」。两步之间把路径里的某一段换成软链，就能让「校验时看到的
普通文件」和「真正被读出来的文件」不是同一个 —— 典型后果是把 `/proc/self/environ`、
仓库 `.env` 这类服务器密文当资源读走。

做法：
1. `os.open(O_RDONLY | O_NOFOLLOW)` 先拿到 fd（叶子节点是软链直接失败）；
2. 用 fd 反查它真正指向哪个文件（Linux `/proc/self/fd/<fd>`），再核对是否在允许的根内；
3. 之后**只从这个 fd 读**，不再按路径 open 第二次（Starlette 的 `FileResponse` 会在
   `__call__` 里再 open 一次，等于把窗口还回来，所以这里自己拼 `StreamingResponse`）。

平台差异：`/proc` 只存在于 Linux（生产容器）。没有 `/proc` 的系统（macOS 开发机）退化成
「再 realpath 一次」，窗口不能完全消除，但内容仍然从同一个 fd 出，开发环境可接受。
"""

from __future__ import annotations

import os
import stat
from typing import Callable, Dict, Iterable, Optional

from fastapi import HTTPException
from starlette.responses import Response, StreamingResponse

#: 单次读的块大小
_CHUNK = 64 * 1024


def _sanitize_roots(roots: Iterable[str]) -> list[str]:
    cleaned: list[str] = []
    for root in roots:
        real = os.path.realpath(str(root or "")).rstrip(os.sep)
        if real:
            cleaned.append(real)
    return cleaned


def _is_within(roots: list[str], path: str) -> bool:
    real = os.path.realpath(str(path or ""))
    return any(real == root or real.startswith(root + os.sep) for root in roots)


def _fd_realpath(fd: int, fallback_path: str) -> str:
    """fd 真正指向的路径；没有 `/proc` 时退回对原路径再 realpath 一次。"""
    proc_link = f"/proc/self/fd/{fd}"
    try:
        if os.path.exists("/proc/self/fd"):
            return os.path.realpath(os.readlink(proc_link))
    except OSError:
        pass
    return os.path.realpath(fallback_path)


def open_verified_file(
    path: str,
    roots: Iterable[str],
    *,
    validate_real_path=None,
) -> tuple[int, os.stat_result]:
    """打开并核对；不在允许根内 / 未通过附加校验 / 不是普通文件一律抛 `HTTPException`。

    返回 `(fd, stat)`：调用方**必须**只在 `fd` 上读，读完后由 `fd_stream_response`
    负责关闭。核对失败时这里保证已经关闭 fd。
    """
    allowed = _sanitize_roots(roots)
    if not allowed:
        raise HTTPException(status_code=403, detail="资源不可访问。")
    try:
        fd = os.open(str(path or ""), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as exc:
        # ELOOP（叶子是软链）/ ENOENT / EACCES 都按「不存在」处理，不给状态码差异
        raise HTTPException(status_code=404, detail="资源不存在。") from exc

    try:
        opened_real = _fd_realpath(fd, path)
        if not _is_within(allowed, opened_real):
            raise HTTPException(status_code=403, detail="资源不在允许的目录范围内。")
        if validate_real_path is not None and not validate_real_path(opened_real):
            raise HTTPException(status_code=403, detail="资源路径不符合安全策略。")
        file_stat = os.fstat(fd)
        if not stat.S_ISREG(file_stat.st_mode):
            raise HTTPException(status_code=404, detail="资源不存在。")
    except BaseException:
        os.close(fd)
        raise
    return fd, file_stat


def fd_stream_response(
    fd: int,
    *,
    media_type: str,
    size: int,
    headers: Optional[Dict[str, str]] = None,
) -> Response:
    """从已经核对过的 fd 流式下发；响应结束（或客户端断开）时关闭 fd。"""

    def _iter() -> Iterable[bytes]:
        try:
            while True:
                chunk = os.read(fd, _CHUNK)
                if not chunk:
                    return
                yield chunk
        finally:
            try:
                os.close(fd)
            except OSError:
                pass

    merged: Dict[str, str] = dict(headers or {})
    merged.setdefault("Content-Length", str(size))
    merged["content-type"] = media_type
    return StreamingResponse(_iter(), media_type=media_type, headers=merged)
