"""浏览器面板 header 图标体系契约（钉住 / 模式 / 关闭 / 更多）。

用户反馈的原话：「这个 icon 都重新设计一下，包括关闭，和下拉」。
改之前这排混着三种东西：emoji（📌 图钉）、文本字符（`×`、`⌄`）、SVG（盾牌），
视觉重量差很远，跨平台渲染也不一致，点击热区还随字号漂移。

统一后的规范（见 prototypes/2026-12-07-browser-header-icons.html）：
24 视框 / stroke 1.75 的 heroicons 线性图标、17px 渲染、28×28 热区、组间 1px 竖线；
「已钉住」文字徽标退成图钉填充态；模式改成图标 + 菜单（不做单击即切）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
PANEL = ROOT / "frontend/src/components/embed/BrowserPanel.vue"


def _src() -> str:
    return PANEL.read_text(encoding="utf-8")


def _header() -> str:
    """只取 header 片段，避免面板其它位置的历史 emoji 干扰断言。"""
    src = _src()
    start = src.index("<header")
    end = src.index("</header>", start)
    return src[start:end]


def test_header_uses_svg_icons_only():
    header = _header()
    # 不许再有 emoji 与文本字符充当图标
    for banned in ("📌", ">×<", "⌄"):
        assert banned not in header
    # 图标本体必须来自 heroicons
    for icon in (
        "<GlobeAltIcon",
        "<MapPinIcon",
        "<MapPinSolidIcon",
        "<ShieldCheckIcon",
        "<BoltIcon",
        "<XMarkIcon",
        "<ChevronDownIcon",
    ):
        assert icon in header, icon


def test_no_native_select_for_approval_mode():
    src = _src()
    assert "<select" not in src
    assert "@change=\"emit('update:approval-mode'" not in src


def test_pin_state_is_expressed_by_icon_not_badge_text():
    header = _header()
    # 「已钉住」不再作为文字徽标出现（它在注释里被提到是允许的，所以只看标签文本）
    assert ">已钉住<" not in header
    assert ":aria-pressed=\"pinned\"" in header
    # 钉住 / 未钉住用填充与描边两个图标区分
    assert "MapPinSolidIcon v-if=\"pinned\"" in header
    assert "MapPinIcon v-else" in header


def test_all_header_buttons_share_one_hit_area():
    header = _header()
    # 28px 热区 + 7px 圆角，四个控件一套数字
    assert header.count("h-7 w-7 items-center justify-center rounded-[7px]") >= 3
    # 分组靠 1px 竖线而不是留白
    assert header.count("h-4 w-px bg-gray-200") >= 2


def test_approval_mode_needs_two_steps_not_single_click():
    """安全开关不能单击即切：图标只开菜单，真正切换在菜单项里。"""
    src = _src()
    # 图标按钮点的是 openApprovalMenu，而不是直接 emit
    icon_button = src[src.index('data-testid="browser-approval-toggle"'):]
    icon_button = icon_button[: icon_button.index(">") + 200]
    assert "openApprovalMenu()" in icon_button
    assert "update:approval-mode" not in icon_button
    # 菜单项才切换
    assert "selectApprovalMode('guarded')" in src
    assert "selectApprovalMode('autopilot')" in src
    assert "role=\"menuitemradio\"" in src


def test_menus_are_mutually_exclusive():
    src = _src()
    assert "const approvalMenuOpen = ref(false);" in src
    # 打开一个要收起另一个，避免两个浮层叠在一起
    assert "if (approvalMenuOpen.value) closeMenuOpen.value = false;" in src
    assert "if (closeMenuOpen.value) approvalMenuOpen.value = false;" in src


def test_testids_for_contract_stability():
    header = _header()
    for tid in (
        "browser-pin-toggle",
        "browser-approval-toggle",
        "browser-approval-menu",
        "browser-close-panel",
        "browser-more-menu",
    ):
        assert f'data-testid="{tid}"' in header, tid
