"""调用日志上下文：操作人 + 是否跳过写库（探测）。"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

_operator_name: ContextVar[str] = ContextVar("plugin_call_operator", default="系统")
_skip_call_log: ContextVar[bool] = ContextVar("plugin_skip_call_log", default=False)


def set_operator_name(name: str | None) -> None:
    text = (name or "").strip() or "系统"
    _operator_name.set(text)


def get_operator_name() -> str:
    return _operator_name.get() or "系统"


def should_skip_call_log() -> bool:
    return bool(_skip_call_log.get())


@contextmanager
def skip_call_log() -> Iterator[None]:
    token = _skip_call_log.set(True)
    try:
        yield
    finally:
        _skip_call_log.reset(token)
