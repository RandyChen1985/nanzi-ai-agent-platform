"""AI 追问按钮 Tooltip 的契约与行为测试。

背景：AI 追问按钮可能出现「按钮文案显示不全」或「按钮只是摘要、实际发送的是完整问题」。
方案 A 在按钮上方展示完整标签，并在标签与实际发送内容不同时补一行「点击后发送」。

这里锁住三块行为：
1. 气泡标签与实际发送问题使用同一份解码结果，且装饰 emoji 不参与「是否不同」的比较；
2. 气泡定位的上下翻转、视口夹紧与箭头跟随（纯函数，可直接用 Node 验）；
3. 渲染器集成与气泡交互：Teleport、键盘聚焦、Esc、触摸不拦截、清理监听。
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure


def _source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def _run_typescript(module_path: str, expression: str):
    """用 frontend 里的 TypeScript 转译单个工具模块，再执行表达式。"""
    script = f"""
(async () => {{
const fs = require('fs');
const ts = require('./frontend/node_modules/typescript');
const source = fs.readFileSync({json.dumps(module_path)}, 'utf8');
const code = ts.transpileModule(source, {{
  compilerOptions: {{ module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }}
}}).outputText;
const moduleRef = {{ exports: {{}} }};
new Function('module', 'exports', 'require', code)(moduleRef, moduleRef.exports, require);
const api = moduleRef.exports;
const result = await (async () => {{ {expression} }})();
process.stdout.write(JSON.stringify(result));
}})().catch(error => {{ console.error(error); process.exit(1); }});
"""
    completed = subprocess.run(
        ["node", "-e", script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(completed.stdout)


def test_tooltip_content_keeps_label_and_target_distinct():
    result = _run_typescript(
        "frontend/src/utils/quickButtons.ts",
        """
const target = "把每日安全简报改到工作日（周一至周五）08:30 发送，周末不推送。";
return {
  roundTrip: api.decodeQuickTarget("quick:" + api.encodeQuickTarget(target)) === target,
  trimmedLabel: api.getQuickActionTooltipContent(" 继续分析 ", "继续分析").label,
  decoratedSame: api.getQuickActionTooltipContent("🙋 改成工作日才发", "改成工作日才发"),
  decoratedFlag: api.getQuickActionTooltipContent("🇨🇳 改成工作日才发", "改成工作日才发"),
  decoratedKeycap: api.getQuickActionTooltipContent("1️⃣ 改成工作日才发", "改成工作日才发"),
  different: api.getQuickActionTooltipContent("改成工作日才发", target),
  same: api.getQuickActionTooltipContent("现在手动跑一次", "现在手动跑一次"),
  missingTarget: api.getQuickActionTooltipContent("继续分析", ""),
  malformed: api.decodeQuickTarget("quick:%E4%B8"),
  literalPercent: api.decodeQuickTarget("quick:100%25"),
  doubleEncoded: api.decodeQuickTarget("quick:%2541"),
};
""",
    )

    assert result["roundTrip"] is True
    assert result["trimmedLabel"] == "继续分析"
    assert result["decoratedSame"]["label"] == "🙋 改成工作日才发"
    assert result["decoratedSame"]["showTarget"] is False
    assert result["decoratedFlag"]["showTarget"] is False
    assert result["decoratedKeycap"]["showTarget"] is False
    assert result["different"]["showTarget"] is True
    assert result["different"]["target"].endswith("周末不推送。")
    assert result["same"]["showTarget"] is False
    assert result["missingTarget"]["showTarget"] is False
    assert result["missingTarget"]["target"] == ""
    assert result["malformed"] == "%E4%B8"
    assert result["literalPercent"] == "100%"
    assert result["doubleEncoded"] == "A"


def test_tooltip_geometry_flips_clamps_and_tracks_arrow():
    result = _run_typescript(
        "frontend/src/utils/quickTooltipPosition.ts",
        """
const viewport = { width: 1440, height: 900 };
const tip = { width: 340, height: 138 };
return {
  centered: api.computeQuickTooltipPlacement(
    { top: 300, bottom: 326, left: 400, right: 560 }, tip, viewport),
  flipped: api.computeQuickTooltipPlacement(
    { top: 20, bottom: 46, left: 400, right: 560 }, tip, viewport),
  rightEdge: api.computeQuickTooltipPlacement(
    { top: 300, bottom: 326, left: 900, right: 960 }, tip, { width: 1000, height: 900 }),
  leftEdge: api.computeQuickTooltipPlacement(
    { top: 300, bottom: 326, left: 0, right: 80 }, tip, viewport),
  shortViewport: api.computeQuickTooltipPlacement(
    { top: 100, bottom: 126, left: 400, right: 560 },
    { width: 340, height: 180 },
    { width: 1440, height: 220 }),
  visible: api.isQuickTooltipAnchorVisible(
    { top: 10, bottom: 36, left: 0, right: 100 }, viewport),
  hiddenBelow: api.isQuickTooltipAnchorVisible(
    { top: -60, bottom: 0, left: 0, right: 100 }, viewport),
  hiddenRight: api.isQuickTooltipAnchorVisible(
    { top: 10, bottom: 36, left: 1440, right: 1520 }, viewport),
};
""",
    )

    centered = result["centered"]
    assert centered["placement"] == "top"
    assert centered["left"] == 310
    assert centered["top"] == 152
    assert centered["arrowLeft"] == 170

    flipped = result["flipped"]
    assert flipped["placement"] == "bottom"
    assert flipped["top"] == 56
    assert flipped["left"] == 310
    assert flipped["arrowLeft"] == 170

    right_edge = result["rightEdge"]
    assert right_edge["left"] == 648
    assert right_edge["arrowLeft"] == 282
    assert right_edge["left"] + 340 <= 1000 - 12

    left_edge = result["leftEdge"]
    assert left_edge["left"] == 12
    assert left_edge["arrowLeft"] == 28

    short_viewport = result["shortViewport"]
    assert short_viewport["placement"] == "top"
    assert short_viewport["top"] == 12
    assert short_viewport["top"] + 180 <= 220 - 12

    assert result["visible"] is True
    assert result["hiddenBelow"] is False
    assert result["hiddenRight"] is False


def test_tooltip_intent_keeps_hover_and_focus_independent():
    result = _run_typescript(
        "frontend/src/utils/quickTooltipIntent.ts",
        """
const A = "anchor-a";
const B = "anchor-b";
const base = {
  visible: true,
  activeAnchor: A,
  hoveredAnchor: null,
  hoverReadyAnchor: null,
  focusedAnchor: null,
  tooltipHovered: false,
  preferredSource: "hover",
};
return {
  focusSurvivesPointerLeave: api.resolveQuickTooltipAnchor({
    ...base, focusedAnchor: A,
  }),
  hoverSurvivesFocusLoss: api.resolveQuickTooltipAnchor({
    ...base, hoveredAnchor: A, hoverReadyAnchor: A, focusedAnchor: null, preferredSource: "focus",
  }),
  tooltipHoverKeepsActive: api.resolveQuickTooltipAnchor({
    ...base, tooltipHovered: true,
  }),
  latestFocusWinsOverHover: api.resolveQuickTooltipAnchor({
    ...base, activeAnchor: B, hoveredAnchor: A, hoverReadyAnchor: A, focusedAnchor: B, preferredSource: "focus",
  }),
  latestHoverWinsOverFocus: api.resolveQuickTooltipAnchor({
    ...base, hoveredAnchor: A, hoverReadyAnchor: A, focusedAnchor: B, preferredSource: "hover",
  }),
  noIntentLeft: api.resolveQuickTooltipAnchor(base),
};
""",
    )

    assert result["focusSurvivesPointerLeave"] == "anchor-a"
    assert result["hoverSurvivesFocusLoss"] == "anchor-a"
    assert result["tooltipHoverKeepsActive"] == "anchor-a"
    assert result["latestFocusWinsOverHover"] == "anchor-b"
    assert result["latestHoverWinsOverFocus"] == "anchor-a"
    assert result["noIntentLeft"] is None


def test_quick_href_helper_is_case_insensitive():
    result = _run_typescript(
        "frontend/src/utils/quickButtons.ts",
        """
return {
  lower: api.isQuickHref("quick:next"),
  upper: api.isQuickHref("QUICK:next"),
  mixed: api.isQuickHref("QuIcK:next"),
  padded: api.isQuickHref("  quick:next  "),
  other: api.isQuickHref("https://example.com/quick:next"),
  empty: api.isQuickHref(""),
  missing: api.isQuickHref(null),
};
""",
    )

    assert result["lower"] is True
    assert result["upper"] is True
    assert result["mixed"] is True
    assert result["padded"] is True
    assert result["other"] is False
    assert result["empty"] is False
    assert result["missing"] is False


def test_message_renderer_mounts_tooltip_and_reuses_decoder():
    source = _source("frontend/src/components/MessageRenderer.vue")
    markdown_source = _source("frontend/src/utils/markdown.ts")
    file_preview_source = _source("frontend/src/utils/workspaceFilePreview.ts")

    assert "import QuickActionTooltip from './QuickActionTooltip.vue';" in source
    assert "const rootEl = ref<HTMLElement | null>(null);" in source
    assert 'ref="rootEl"' in source
    assert "<QuickActionTooltip" in source
    assert '<QuickActionTooltip v-if="!hideQuickButtons && canSendQuickQuestion"' in source
    assert ':root="rootEl"' in source
    assert "decodeQuickTarget(href)" in source
    assert "isQuickHref(href)" in source
    assert "isQuickHref(val)" in source
    assert "isQuickHref(href)" in markdown_source
    assert "import { isQuickHref } from './quickButtons'" in markdown_source
    assert "isQuickHref(url)" in file_preview_source
    assert "const canSendQuickQuestion = Boolean(getCurrentInstance()?.vnode.props?.onQuickQuestion);" in source


def test_quick_action_tooltip_component_contract():
    path = ROOT / "frontend/src/components/QuickActionTooltip.vue"
    assert path.exists(), "QuickActionTooltip.vue 必须存在"
    source = path.read_text(encoding="utf-8")

    required = (
        '<Teleport to="body">',
        'role="tooltip"',
        ':id="tooltipId"',
        "aria-describedby",
        "content.showTarget",
        "点击后发送",
        "pointerover",
        "pointerout",
        "focusin",
        "focusout",
        "pointerType !== 'mouse'",
        "anchor.matches(':focus-visible')",
        "event.key === 'Escape'",
        "getBoundingClientRect()",
        "computeQuickTooltipPlacement",
        "resolveQuickTooltipAnchor",
        "isQuickTooltipAnchorVisible",
        "preferredSource",
        "hoverReadyAnchor",
        "focusedAnchor",
        "tooltipPointerInside",
        "MutationObserver",
        "scroll",
        "resize",
        "useId",
        "<Transition",
        "quick-action-tooltip-enter-active",
        "translateY(5px)",
        "translateY(-5px)",
        "position: fixed",
        "max-width: 340px",
        "pointer-events: auto",
        "z-index: 9999",
        "quick-action-tooltip__content",
        "max-height: calc(100vh - 48px)",
        "overflow-y: auto",
        "overscroll-behavior: contain",
        "@pointerenter",
        "@pointerleave",
        "prefers-reduced-motion",
        ":global(.dark .quick-action-tooltip)",
        "onBeforeUnmount",
        "removeEventListener('pointerover', onPointerOver)",
        "removeEventListener('pointerout', onPointerOut)",
        "removeEventListener('focusin', onFocusIn)",
        "removeEventListener('focusout', onFocusOut)",
        "removeEventListener('click', onRootClick, true)",
    )
    missing = [token for token in required if token not in source]
    assert not missing, f"Tooltip 实现缺少关键交互：{missing}"
