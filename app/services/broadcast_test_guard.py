"""群发「试发给自己」的限频闸门。

为什么单独一个模块：站内信与邮件两个通道都要限频，规则完全一样（同一管理员、
60 秒一次），写两份迟早两份不一致；而它又不属于任何一个投递服务。

为什么需要限频：试发是**真实投递**（写自己的消息中心 / 用自己的邮箱收一封），
连点几次就等于用平台出口给同一个地址连发几封，邮件侧还可能因此触发服务商的
频率告警。按钮置灰只是前端礼貌，接口必须自己拦。
"""

from __future__ import annotations

import time
from typing import Dict

#: 同一管理员两次试发之间的最小间隔（秒）
TEST_COOLDOWN_SECONDS = 60

#: {user_id: 上次试发的时间戳}
_last_sent_at: Dict[int, float] = {}


class TestSendRateLimited(Exception):
    """试发过于频繁。``wait_seconds`` 给前端用来显示「还要等几秒」。"""

    def __init__(self, wait_seconds: int) -> None:
        self.wait_seconds = max(1, int(wait_seconds))
        super().__init__(f"试发太频繁：请 {self.wait_seconds} 秒后再试")


def check_and_mark(user_id: int) -> None:
    """检查并记录本次试发。超频抛 ``TestSendRateLimited``。

    刻意用进程内字典而不是 Redis：部署约定是单进程（docker/README.md 明确不要
    ``--workers``），重启丢一次冷却窗口的代价远低于为它引入一次网络往返。
    """
    uid = int(user_id or 0)
    if uid <= 0:
        return
    now = time.monotonic()
    last = _last_sent_at.get(uid)
    if last is not None:
        elapsed = now - last
        if elapsed < TEST_COOLDOWN_SECONDS:
            raise TestSendRateLimited(round(TEST_COOLDOWN_SECONDS - elapsed) or 1)
    _last_sent_at[uid] = now


def reset_for_tests() -> None:
    """单测用：清空冷却状态，避免用例之间互相影响。"""
    _last_sent_at.clear()
