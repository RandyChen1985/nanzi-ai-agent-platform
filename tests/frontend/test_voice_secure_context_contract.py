"""语音输入「安全上下文」判定契约测试。

用户用 `http://192.168.x.x` 访问时看到「当前浏览器环境无法访问麦克风（请确认使用
HTTPS 或 localhost 访问，并更新浏览器）」，无法判断该改访问方式还是换浏览器。

本契约锁住三件事：判定拆成可枚举原因且唯一入口在 `utils/voiceAvailability.ts`；
不可用时按钮置灰并在进入页面时说明原因；startRecording 与按钮读同一份判定。
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
CHAT_INPUT = ROOT / "frontend/src/components/embed/ChatInput.vue"
VOICE_RECORDER = ROOT / "frontend/src/composables/chat/useVoiceRecorder.ts"
VOICE_AVAILABILITY = ROOT / "frontend/src/utils/voiceAvailability.ts"
BEHAVIOR_TEST = ROOT / "tests/frontend/voice_availability.mjs"


def test_availability_rules_live_in_one_pure_module():
    source = VOICE_AVAILABILITY.read_text(encoding="utf-8")

    # 三种原因必须可区分，不能退回一句「无法访问麦克风」
    assert '"insecure_context"' in source
    assert '"unsupported_browser"' in source
    assert '"no_media_recorder"' in source
    # localhost 系列在多数浏览器算安全上下文，Host 兜底避免误判成「浏览器不支持」
    assert 'new Set(["localhost", "127.0.0.1", "[::1]", "::1"])' in source
    # 判定顺序：先环境、再 API，否则 HTTP 会被误报成浏览器不支持（只在函数体内比较，跳过文件头注释）
    body = source[source.index("export function detectVoiceUnavailableReason") :]
    assert body.index("window.isSecureContext") < body.index("navigator.mediaDevices")
    # 文案要给出可执行下一步
    assert "浏览器只在 HTTPS 或 localhost 下开放麦克风" in source
    assert "http://localhost" in source


def test_composable_uses_the_shared_detection():
    source = VOICE_RECORDER.read_text(encoding="utf-8")

    assert 'from "@/utils/voiceAvailability"' in source
    assert "detectVoiceUnavailableReason()" in source
    # 对外 API 保持兼容，别的调用点不需要改 import 路径
    assert "export { describeVoiceUnavailable, detectVoiceUnavailableReason };" in source
    assert "const voiceSupported = computed(() => !voiceUnavailableReason.value);" in source
    assert "const voiceUnavailableHint = computed(() =>" in source
    # 旧的一刀切文案已删除
    assert "当前浏览器环境无法访问麦克风" not in source
    # 浏览器能力判定只应存在于 voiceAvailability.ts，避免两处口径漂移
    assert "navigator.mediaDevices?.getUserMedia" not in source


def test_entering_page_explains_why_the_button_is_disabled():
    source = VOICE_RECORDER.read_text(encoding="utf-8")

    assert "voiceUnavailableReason.value = detectVoiceUnavailableReason();" in source
    # 已配置语音模型却用不了时，进入页面就把原因写进提示条（触屏没有 hover）
    assert "if (voiceEnabled.value && voiceUnavailableReason.value && !voiceError.value) {" in source
    assert "voiceError.value = voiceUnavailableHint.value;" in source


def test_microphone_button_is_disabled_with_a_reason_tooltip():
    source = CHAT_INPUT.read_text(encoding="utf-8")

    assert "voiceSupported," in source
    assert "voiceUnavailableHint," in source
    assert ':disabled="isInteractionLocked || !voiceSupported"' in source
    assert ':title="voiceSupported ? (voiceModelName' in source
    assert ":aria-label=\"voiceSupported ? '语音转文字' : `语音不可用：${voiceUnavailableHint}`\"" in source


def test_behavior_probe_covers_the_reported_case():
    """源码断言挡不住判定顺序写反，必须有一份真实模块的行为探针。"""

    assert BEHAVIOR_TEST.exists()
    probe = BEHAVIOR_TEST.read_text(encoding="utf-8")

    assert "loadModule(" in probe
    assert "frontend/src/utils/voiceAvailability.ts" in probe
    assert "http + 内网 IP 判为不安全上下文" in probe
    assert "HTTP 优先归因为不安全上下文" in probe
