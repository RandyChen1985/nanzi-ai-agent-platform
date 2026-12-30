"""契约：用户模式侧栏在任意平台页面显示会话运行状态（仅行内标识）。

最终确认的范围是：
- 会话标题前 14px 转圈，固定占位，状态切换不横跳；
- 不显示列表顶部聚合条（用户反馈与行内标识重复）；
- 疑似僵死必须保持静态，不得旋转；
- 其他页面（工作台、数据门户等）都能看到，进入页面时可立即拉取，低频轮询兜底。
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure

SIDEBAR = ROOT / "frontend/src/components/layout/UserModeSidebar.vue"


def _sidebar() -> str:
    return SIDEBAR.read_text(encoding="utf-8")


def _block(source: str, signature: str, terminator: str = "\n}") -> str:
    start = source.index(signature)
    return source[start : source.index(terminator, start)]


def test_active_run_helpers_parse_and_build_state_ids():
    """真跑纯函数：解析、去重与 active/stale 状态映射。"""
    node = shutil.which("node")
    if not node:
        pytest.skip("node 不可用，跳过真跑校验")

    probe = ROOT / "tests/frontend/user_mode_active_runs_probe.cjs"
    result = subprocess.run(
        [node, str(probe)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])

    parsed = payload["parsed"]
    assert parsed["ttlSeconds"] == 45
    assert parsed["staleBeforeTtlSeconds"] == 15
    assert parsed["items"] == [
        {
            "conversation_id": "c1",
            "trace_id": "trace-1",
            "ttl_seconds": 30,
            "state": "active",
        },
        {
            "conversation_id": "c2",
            "trace_id": None,
            "ttl_seconds": None,
            "state": "stale",
        },
    ]
    assert payload["emptyParsed"] == {
        "ttlSeconds": 0,
        "staleBeforeTtlSeconds": 0,
        "items": [],
    }
    assert payload["states"] == {
        "runningConversationIds": ["c1", "c3"],
        "staleConversationIds": ["c2"],
    }

def test_active_runs_runtime_handles_auth_visibility_focus_and_cleanup():
    """真跑可注入环境的运行时：停表、恢复、单飞与卸载清理。"""
    node = shutil.which("node")
    if not node:
        pytest.skip("node 不可用，跳过真跑校验")

    probe = ROOT / "tests/frontend/user_mode_active_runs_runtime_probe.cjs"
    result = subprocess.run(
        [node, str(probe)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])

    assert payload["afterInstall"] == {
        "calls": 1,
        "items": ["c1"],
        "visibilityListeners": 1,
        "focusListeners": 1,
        "authExpiredListeners": 1,
        "authRestoredListeners": 1,
        "listenersAfterSecondInstall": {
            "visibility": 1,
            "focus": 1,
            "authExpired": 1,
            "authRestored": 1,
        },
    }
    # 两个 focus 同时到达时，控制器单飞去重只请求一次。
    assert payload["afterDoubleFocus"] == 2
    assert payload["afterHidden"] == 2
    assert payload["afterExpiredHidden"] == 2
    assert payload["afterRestoredHidden"] == 2
    assert payload["afterVisible"] == 3
    assert payload["afterExpiredVisible"] == 3
    assert payload["afterRestoredVisible"] == 4
    assert payload["afterUninstall"] == 4
    assert payload["listenersAfterUninstall"] == {
        "visibility": 0,
        "focus": 0,
        "authExpired": 0,
        "authRestored": 0,
    }
    # 安装时已隐藏 / 已失效都不能立即请求；后续恢复可见、恢复鉴权才启动。
    assert payload["callsWhileInstalledHidden"] == 0
    assert payload["callsAfterHiddenInstallBecomesVisible"] == 1
    assert payload["callsWhileInstalledExpired"] == 0
    assert payload["callsAfterExpiredInstallRestores"] == 1
    # 会话事件改为延迟补刷：同一协议下重复调度合并、锁释放后拿到空列表、卸载取消在途补刷。
    assert payload["callsBeforeTrailingRefresh"] == 1
    assert payload["callsWhileTrailingRefreshPending"] == 1
    assert payload["callsAfterTrailingRefresh"] == 2
    assert payload["itemsAfterTrailingRefresh"] == 0
    assert payload["callsAfterTrailingRefreshUninstall"] == 2
    # 延迟补刷到期时旧请求仍在途：控制器必须在旧响应落地后再补一次，不能丢这次结束事件。
    assert payload["overlapCallsBeforeTrailingRefresh"] == 1
    assert payload["overlapCallsAfterInFlightResolved"] == 2
    assert payload["overlapItemsAfterInFlightResolved"] == 0
    # 本地 401 熔断不能被 visibilitychange 清除；显式鉴权恢复后才允许重新请求。
    assert payload["callsAfterLocal401"] == 1
    assert payload["callsAfterLocal401VisibilityBounce"] == 1
    assert payload["callsAfterLocal401AuthRestore"] == 2


def test_sidebar_uses_runtime_and_refreshes_on_auth_visibility_and_page_switches():
    source = _sidebar()
    assert 'import { createUserModeActiveRunsRuntime } from "@/utils/userModeActiveRunsRuntime"' in source
    assert 'axios.get("/api/v1/chat/active-runs")' in source
    assert "parseActiveRunsPayload(res?.data?.data || {})" in source
    assert "createUserModeActiveRunsRuntime(fetchActiveRuns)" in source
    # 进入其他页面后要立即刷新，不能等 15 秒轮询；窗口重新聚焦也要补一次。
    route_watch = _block(source, "watch(() => route.path, (path) => {")
    assert "refreshActiveRunsWhenActive()" in route_watch
    event_handler = _block(source, "const onConversationActive = (event: Event) => {")
    # 轮次结束信号可能早于运行锁释放：必须走延迟补刷，不能同步立即读旧状态。
    assert "scheduleActiveRunsRefresh()" in event_handler
    assert "refreshActiveRunsWhenActive()" not in event_handler
    assert "scheduleRefreshWhenActive: scheduleActiveRunsRefresh" in source
    # 生命周期统一收口到运行时，组件只负责安装、卸载与主动补刷。
    assert 'document.addEventListener("visibilitychange"' not in source
    assert 'window.addEventListener("focus"' not in source
    mounted = _block(source, "onMounted(() => {")
    assert "installActiveRunsRuntime()" in mounted
    # 卸载必须收干净，避免组件销毁后继续打接口。
    unmount = _block(source, "onUnmounted(() => {")
    assert "uninstallActiveRunsRuntime()" in unmount


def test_running_row_gets_fixed_slot_spinner_and_stale_row_stays_static():
    source = _sidebar()
    running = source.index('v-if="isTaskRunning(item)"')
    running_branch = source[running : source.index("</span>", running)]
    assert "animate-spin" in running_branch
    stale = source.index('v-else-if="isTaskStale(item)"', running)
    stale_branch = source[stale : source.index("</span>", stale)]
    assert "bg-amber-700" in stale_branch and "bg-amber-500" in stale_branch
    assert "animate-spin" not in stale_branch, "疑似僵死也在转圈，会误导为仍在运行"
    click_at = source.index('@click="openConversation(item)"')
    row_start = source.rfind("<button", 0, click_at)
    row = source[row_start : source.index("</button>", row_start)]
    # 固定状态槽位：无运行态时也占位，状态变化不会让标题左右横跳。
    assert 'class="inline-grid h-4 w-4 flex-shrink-0 place-items-center"' in row
    assert "motion-reduce:animate-none" in row
    assert ':aria-label="taskAccessibilityLabel(item)"' in source
    label = _block(source, "const taskAccessibilityLabel = (item: ChatHistoryItem): string =>")
    assert "任务正在后台运行" in label
    assert "任务疑似僵死" in label
    # 读屏名称不能因为补状态而丢掉可见的时间。
    assert "formatTaskTime(item.created_at)" in label


def test_list_top_aggregate_bar_is_removed():
    source = _sidebar()
    # 聚合条及专用摘要/播报代码必须一起移除，避免留下死代码或重新渲染入口。
    assert "activeRunSummary" not in source
    assert "openActiveRunSummary" not in source
    assert "activeRunLiveMessage" not in source
    assert "buildUserModeActiveRunSummary" not in source
    assert "个会话正在后台处理" not in source
    # 会话列表标题行恢复为单独的 sticky 行，不保留原聚合条容器高度。
    assert (
        'class="sticky top-0 z-10 flex items-center justify-between gap-2 px-2.5 py-1.5"'
        in source
    )
