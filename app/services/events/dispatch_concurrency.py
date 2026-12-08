"""Pure helpers: queue backlog → dispatch target concurrency (env-driven)."""

from __future__ import annotations

import os

_FALSE_VALUES = frozenset({"0", "false", "off", "no"})


def _env_bool(name: str, *, default: bool = True) -> bool:
    raw = os.environ.get(name, "1" if default else "0").strip().lower()
    return raw not in _FALSE_VALUES


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = str(os.environ.get(name) or "").strip()
    if not raw:
        return max(minimum, default)
    try:
        return max(minimum, int(raw))
    except ValueError:
        return max(minimum, default)


def is_event_dispatch_dynamic_enabled() -> bool:
    """Return False when ``EVENT_DISPATCH_DYNAMIC`` is 0/false/off."""
    return _env_bool("EVENT_DISPATCH_DYNAMIC", default=True)


def event_dispatch_concurrency_max() -> int:
    return _env_int("EVENT_DISPATCH_CONCURRENCY_MAX", 10, minimum=1)


def event_dispatch_scale_step() -> int:
    """保留 env：旧版按 backlog/step 爬升；现已改为按「在飞+排队」占满槽位。"""
    return _env_int("EVENT_DISPATCH_SCALE_STEP", 2, minimum=1)


def event_dispatch_idle_downgrade_sec() -> int:
    return _env_int("EVENT_DISPATCH_IDLE_DOWNGRADE_SEC", 30, minimum=0)


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def desired_from_queue(queue_len: int, *, in_flight: int = 0) -> int:
    """目标并发：覆盖「排队 + 在飞」直至上限；空闲时保留 1 以便继续取队。

    旧公式 ``1 + queue_len // step`` 会在「1 在飞 + 1 排队」时仍只要 1 槽，
    等于有空闲并发也不开第二路——表现为「上限 4 却长期排队」。
    """
    max_conc = event_dispatch_concurrency_max()
    if not is_event_dispatch_dynamic_enabled():
        return max_conc
    work = max(0, int(queue_len)) + max(0, int(in_flight))
    return _clamp(max(1, work), 1, max_conc)


def compute_target_concurrency(
    queue_len: int,
    *,
    current_target: int,
    in_flight: int,
    idle_seconds: float,
) -> int:
    """Next target concurrency given backlog, current target, and idle time."""
    max_conc = event_dispatch_concurrency_max()
    if not is_event_dispatch_dynamic_enabled():
        return _clamp(max_conc, 1, max_conc)

    desired = desired_from_queue(queue_len, in_flight=in_flight)
    target = current_target

    if desired > target:
        target = min(desired, max_conc)
    elif desired < target:
        idle_need = float(event_dispatch_idle_downgrade_sec())
        if (
            queue_len == 0
            and idle_seconds >= idle_need
            and in_flight < target
        ):
            target = target - 1

    return _clamp(target, 1, max_conc)
