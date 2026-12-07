"""聊天浮标「沙箱空闲计时」契约（方案 B + C）。

需求来源（用户截图）：浮标只有「运行时长：7 秒」和一句「空闲 30m 自动回收」，
看不出**已经空闲多久、还剩几分钟被收走**；而「我的沙箱」弹层与管理台早就算出了
剩余时间。阈值本身还有一层「会话引用倍数」（后端常量，现值 1.2），所以界面必须把
「实际生效阈值」和「为什么是它」写清楚，而不是只显示裸配置值。

这组断言锁住五件事：

1. 文案与阈值来自同一份工具（`utils/sandboxIdle.ts`），三处入口说同一句话；
2. 浮标有两行：已运行 / 最后活动 + 空闲进度 + 剩余倒计时；
3. 拿不到计时时退回单行阈值说明，**不编造数字**；
4. 「保持活跃」只刷新计时（emit 给宿主，由 composable 打 touch 接口）；
5. 逐秒递减在 composable 里做（本地时钟推进），不是每秒请求一次。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
UTIL = ROOT / "frontend/src/utils/sandboxIdle.ts"
COMPOSABLE = ROOT / "frontend/src/composables/chat/useSandboxWorkspace.ts"
CHAT_INPUT = ROOT / "frontend/src/components/embed/ChatInput.vue"
EMBED_CHAT = ROOT / "frontend/src/views/EmbedChat.vue"
AGENT_DEBUG = ROOT / "frontend/src/views/AgentDebug.vue"
MY_SANDBOXES = ROOT / "frontend/src/components/chat/MySandboxesModal.vue"
PROBE = ROOT / "tests/frontend/sandbox_idle_probe.cjs"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _run_probe() -> dict:
    if not (ROOT / "frontend/node_modules").exists():
        pytest.skip("前端依赖未安装")
    proc = subprocess.run(["node", str(PROBE)], cwd=str(ROOT), capture_output=True, text=True)
    assert proc.returncode == 0, f"探针执行失败：\n{proc.stdout}\n{proc.stderr}"
    return json.loads(proc.stdout)


# --------------------------------------------------------------------------
# 真跑：文案与解析
# --------------------------------------------------------------------------


def test_probe_passes_all_cases():
    out = _run_probe()
    assert out["total"] >= 30
    assert out["failures"] == []


def test_remaining_text_never_shows_negative_time():
    """超阈值要写清「等下一轮巡检」，不能出现「剩余 -1 秒后回收」。

    为什么不是「已超阈值，等待回收」：回收器是 `sleep(60)` 的定时循环，归零后最长还要
    等一轮巡检才真正销毁。原句会让人以为卡住了。
    """
    out = _run_probe()
    assert out["total"] >= 30
    # 探针里已断言 left_overdue / left_overdue_negative / 自定义巡检间隔
    source = _read(UTIL)
    assert "已超阈值 · 约 " in source and "分钟内回收" in source
    assert "等待回收" not in source
    assert "Math.max(0, Math.floor(idleSecondsLeft))" in source
    # 巡检间隔与后端常量同源，且详情行也读同一个常量（不写死「60 秒」）
    assert "export const SANDBOX_IDLE_REAPER_INTERVAL_SECONDS = 60" in source
    chat_input = _read(CHAT_INPUT)
    assert "每 {{ SANDBOX_IDLE_REAPER_INTERVAL_SECONDS }} 秒一轮" in chat_input


def test_threshold_text_spells_out_reference_multiplier():
    """阈值必须写成「36 分（会话引用 ×1.2）」——用户问过「为什么要乘」，界面要回答它。

    倍数取后端下发的值（当前 1.2），前端不写死；小数的 1.2 也不能被四舍五入成 1。
    """
    source = _read(UTIL)
    assert "会话引用 ×" in source
    assert "export function formatSandboxThresholdText" in source
    out = _run_probe()
    assert out["total"] >= 30
    assert out["failures"] == []


# --------------------------------------------------------------------------
# composable：快照 + 本地递减 + 续期
# --------------------------------------------------------------------------


def test_composable_snapshots_idle_payload():
    src = _read(COMPOSABLE)
    assert "parseSandboxIdleSnapshot" in src
    assert "const applySandboxIdlePayload" in src
    # 每处状态解析都要收一次空闲字段（否则刷新后倒计时不校准）
    assert src.count("applySandboxIdlePayload(data);") >= 5
    for name in (
        "sandboxIdleSeconds",
        "sandboxIdleSecondsLeft",
        "sandboxEffectiveIdleSeconds",
        "sandboxIdleMultiplier",
        "sandboxIdleRefcount",
        "sandboxBusy",
        "sandboxIdleKnown",
        "sandboxLastUsedAt",
    ):
        assert f"    {name}," in src, f"{name} 必须导出给宿主"


def test_countdown_ticks_locally_not_by_polling():
    """倒计时用本地时钟逐秒推进：面板开着 10 分钟数字不动，比不显示更误导。"""
    src = _read(COMPOSABLE)
    assert "sandboxIdleClock" in src
    assert "sandboxIdleCapturedAt" in src
    assert "sandboxIdleElapsed" in src
    # 至少有一个 1s ticker，并在卸载时清掉
    assert "setInterval(() => {" in src
    assert "sandboxIdleTicker" in src
    assert "clearInterval(sandboxIdleTicker)" in src
    # 执行中不推进（心跳在刷新，计时本就该停住）
    assert "sandboxIdleRaw.value?.busy" in src


def test_keep_alive_only_touches_timer():
    src = _read(COMPOSABLE)
    assert "const keepSandboxAlive = async () => {" in src
    assert "/touch`" in src
    # 只 POST touch，不许顺手 ensure（那会建容器）
    touch_block = src[src.index("const keepSandboxAlive"):]
    touch_block = touch_block[: touch_block.index("onUnmounted(")]
    assert "/ensure" not in touch_block
    assert "applySandboxIdlePayload(data)" in touch_block
    # 被限频时把后端文案透出来，不能只说「失败」
    assert "detail?.message" in touch_block


# --------------------------------------------------------------------------
# 浮标模板
# --------------------------------------------------------------------------


def test_banner_shows_idle_progress_and_countdown():
    src = _read(CHAT_INPUT)
    assert 'data-testid="sandbox-idle-meter"' in src
    assert 'data-testid="sandbox-idle-left"' in src
    assert 'data-testid="sandbox-idle-last-used"' in src
    # 进度条带无障碍语义
    assert 'role="progressbar"' in src
    assert ":aria-valuenow=" in src
    # 两行结构：已运行 + 最后活动；下面进度 + 剩余
    assert "已运行 " in src
    assert "sandboxIdleView.lastUsed" in src
    assert "sandboxIdleView.left" in src


def test_banner_degrades_without_idle_data():
    """老后端 / 未受管实例查不到计时：退回原来那行阈值说明，不显示 0%。"""
    src = _read(CHAT_INPUT)
    assert "v-if=\"sandboxIdleKnown\"" in src
    assert "v-else" in src
    assert "sandboxReclaimHint" in src
    # 反硬编码：「空闲 30 分钟」这类写死文案不许回来
    assert "沙箱连续空闲 30 分钟后将自动销毁" not in src


def test_banner_can_keep_alive_from_details():
    src = _read(CHAT_INPUT)
    assert "data-testid=\"sandbox-idle-details-toggle\"" in src
    assert "data-testid=\"sandbox-idle-details\"" in src
    assert "data-testid=\"sandbox-keep-alive\"" in src
    assert "emit('keep-sandbox-alive')" in src
    # 执行中禁点：本来就不会被回收，点了只会误导
    assert "sandboxIdleView.keepDisabled" in src
    assert "(e: 'keep-sandbox-alive'): void;" in src


def test_banner_props_cover_idle_snapshot():
    src = _read(CHAT_INPUT)
    for prop in (
        "sandboxIdleSeconds?: number | null;",
        "sandboxIdleSecondsLeft?: number | null;",
        "sandboxEffectiveIdleSeconds?: number | null;",
        "sandboxIdleMultiplier?: number;",
        "sandboxIdleRefcount?: number;",
        "sandboxBusy?: boolean;",
        "sandboxIdleKnown?: boolean;",
        "sandboxLastUsedAt?: string | null;",
        "sandboxTouching?: boolean;",
    ):
        assert prop in src, f"缺少 prop：{prop}"


# --------------------------------------------------------------------------
# 宿主透传
# --------------------------------------------------------------------------

@pytest.mark.parametrize("host", [EMBED_CHAT, AGENT_DEBUG])
def test_hosts_forward_idle_payload(host: Path):
    src = _read(host)
    for binding in (
        ':sandbox-idle-seconds="sandboxIdleSeconds"',
        ':sandbox-idle-seconds-left="sandboxIdleSecondsLeft"',
        ':sandbox-effective-idle-seconds="sandboxEffectiveIdleSeconds"',
        ':sandbox-idle-multiplier="sandboxIdleMultiplier"',
        ':sandbox-busy="sandboxBusy"',
        ':sandbox-idle-known="sandboxIdleKnown"',
        ':sandbox-last-used-at="sandboxLastUsedAt"',
        ':sandbox-touching="sandboxTouching"',
        '@keep-sandbox-alive="keepSandboxAlive"',
    ):
        assert binding in src, f"{host.name} 缺少透传：{binding}"
    assert "keepSandboxAlive," in src and "sandboxIdleSeconds," in src


# --------------------------------------------------------------------------
# 口径统一
# --------------------------------------------------------------------------


def test_my_sandboxes_modal_reuses_same_formatter():
    src = _read(MY_SANDBOXES)
    assert "formatSandboxIdleLeftText" in src
    assert "return formatSandboxIdleLeftText(left);" in src
    # 旧的两套句式（约 N 分钟后回收 / 已超阈值 N 分钟）不再各写一份
    assert "约 ${Math.ceil(left / 60)} 分钟后回收" not in src
