"""公开分享页水印的契约与行为测试：时间+分享人账号名、两页共用、打印隐藏、防篡改。"""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_watermark_util_is_zero_dependency_pure_module():
    source = _read("frontend/src/utils/shareWatermark.ts")
    for banned in ("import axios", "fetch(", "document.", "window."):
        assert banned not in source, banned


def test_watermark_component_is_non_blocking_hidden_in_print_and_guarded():
    """水印不得拦截鼠标交互、打印必须隐藏、支持动态尺寸与 MutationObserver 防删改且卸载清理。"""
    comp = _read("frontend/src/components/share/ShareWatermark.vue")
    assert "pointer-events: none;" in comp
    assert "user-select: none;" in comp
    assert 'aria-hidden="true"' in comp
    assert "@media print" in comp
    assert "display: none !important;" in comp
    assert "buildWatermarkSvgTile" in comp
    assert "FORBIDDEN_INLINE_PROPS" in comp
    assert "MutationObserver" in comp
    assert "disconnectObservers()" in comp
    assert "window.clearInterval" in comp


def test_both_public_share_pages_mount_watermark_in_ready_state():
    """会话分享页与文件分享页都必须在正文态挂载 ShareWatermark，且按 meta.watermark_enabled 控制显隐。"""
    for path in (
        "frontend/src/views/SharedConversation.vue",
        "frontend/src/views/SharedFile.vue",
    ):
        page = _read(path)
        assert "import ShareWatermark from '@/components/share/ShareWatermark.vue'" in page, path
        assert "<ShareWatermark" in page, path
        assert 'v-if="phase === \'ready\'"' in page, path
        assert ':owner-display="meta?.owner_display || \'\'"' in page, path
        assert ':enabled="meta?.watermark_enabled !== false"' in page, path


def test_both_share_dialogs_expose_default_on_watermark_switch():
    """会话分享弹窗与文件分享弹窗都应提供默认开启的水印开关，并在创建时提交 watermark_enabled。"""
    for path in (
        "frontend/src/components/ShareConversationDialog.vue",
        "frontend/src/components/ShareFileDialog.vue",
    ):
        dialog = _read(path)
        assert 'role="switch"' in dialog, path
        assert ':aria-checked="watermarkEnabled"' in dialog, path
        assert "const watermarkEnabled = ref(true)" in dialog, path
        assert "watermark_enabled: watermarkEnabled.value" in dialog, path


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行行为测试")
def test_share_watermark_behaviour():
    script = Path("tests/frontend/share_watermark.mjs")
    assert script.exists(), "行为测试脚本缺失"
    proc = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(script)],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "分享页水印纯函数测试全部通过" in proc.stdout
