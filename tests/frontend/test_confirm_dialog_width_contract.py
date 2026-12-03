"""Contract: 确认弹窗统一放宽到 512px，长文案不再折成碎行。

需求来源（用户截图）：「我们的这些确认框是不是可以统一更宽一些，这样里面的文字不会折行成
乱七八糟的」。原宽度 `max-w-sm`(384px)，一段 60 字的中文说明会被折成 4~5 行、每行十来个字。

统一口径：
- 确认类弹窗容器统一 `max-w-lg`(512px)：通用 `ConfirmModal`、`useConfirm` 的全局出口
  `ConfirmHost`、以及各页面内联实现；
- 正文 `leading-relaxed`，并按长度切换对齐：超过 40 字左对齐（居中的长段落每行参差不齐），
  短确认句仍居中，保留原有紧凑观感；
- 弹窗必须限高可滚（`max-h` + `overflow-y-auto`），否则长文案会把按钮挤出视口
  —— 数据集弹窗当年就踩过「看不到确定按钮」这个坑。

已知边界（不是漏项，改前请先看这里）：
- 本契约守的是 **384px 这个历史下限**。448px（`max-w-md`）在 400px 内容宽度下约 20 字/行，
  中文说明 3 行内可读，属**可接受区间**；仓里还有 20+ 处 448px 的表单/抽屉弹窗，
  是否统一到 512 是另一件事（会牵动抽屉布局），不在这里强制。
- 高度侧：只有 7 处确认框加了 `max-h`（ConfirmModal / ConfirmHost / SystemBroadcastPanel /
  数据集 ×3 / 表批量删除 ×1）。其余 ~28 处内联确认框**没有高度上限**是历史现状，属待还技术债。
- 判据只扫 `class="..."` 静态属性；`:class` 动态拼接的窄宽扫不到。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "frontend" / "src"
CONFIRM = SRC / "components" / "ConfirmModal.vue"
CONFIRM_HOST = SRC / "components" / "common" / "ConfirmHost.vue"
MEMORY_DRAWER = SRC / "components" / "embed" / "MemoryBrowserDrawer.vue"
WS_DRAWER = SRC / "components" / "embed" / "WorkspaceBrowserDrawer.vue"

#: 判据（弹窗壳特征）：`w-full` + `rounded` + `shadow-xl|2xl` + 窄宽度。
#: 这四条一起用可以把「碰巧也用了 max-w-sm 的非弹窗」自然排除，**不需要按文件豁免**：
#: - 侧栏 aside（`absolute inset-y-0 right-0 w-full max-w-sm shadow-2xl`）：没有 `rounded`；
#: - 空状态卡片（`w-full max-w-sm rounded-xl shadow-sm`）：shadow 只有 `sm`；
#: - 裁剪器滑块条（`w-full max-w-sm flex flex-col`）：既无 rounded 也无 shadow。
#: 早先按「整文件豁免」会连有确认弹窗的文件（BrowserPanel）一起放过，等于给自己留盲区。
DIALOG_SHADOW = re.compile(r"shadow-(?:xl|2xl)\b")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _class_attributes(text: str) -> list[tuple[int, str]]:
    """提取所有 class 属性值（跨行书写也能取全），返回 (行号, class 值)。"""
    found: list[tuple[int, str]] = []
    for match in re.finditer(r'class="([^"]*)"', text, re.S):
        line_no = text.count("\n", 0, match.start()) + 1
        found.append((line_no, match.group(1)))
    return found


def test_confirm_modal_is_wide_enough():
    text = _read(CONFIRM)
    assert "w-full max-w-lg" in text
    assert "max-w-sm w-full" not in text and "w-full max-w-sm" not in text


def test_confirm_modal_is_height_capped_and_scrollable():
    """加宽后仍需限高：多段说明在小屏会把按钮挤出视口（数据集弹窗踩过这个坑）。

    高度用 `dvh`（`--app-height` 回退）而不是 `vh`：iOS Safari 地址栏收起时
    `100vh` 大于可视高度，正是「按钮不可见」最容易复发的场景。
    """
    text = _read(CONFIRM)
    assert "max-h-[calc(var(--app-height,100dvh)-2rem)]" in text
    assert "overflow-y-auto" in text


def test_long_message_is_left_aligned_short_is_centered():
    text = _read(CONFIRM)
    assert "(message.length > 40 || message.includes('\\n')) ? 'text-left' : 'text-center'" in text
    assert "leading-relaxed" in text, "多行说明需要更松的行高"
    assert "break-words" in text, "长路径或无空格文本必须自动换行"


def test_use_confirm_host_uses_the_same_width():
    """`useConfirm()` 的全局出口是另一套确认框（7 个组件在用），必须同宽。"""
    text = _read(CONFIRM_HOST)
    assert "w-full max-w-lg" in text
    assert "max-w-md" not in text
    assert "overflow-y-auto" in text, "确认框内容可能很长，必须可滚"


def test_drawer_confirm_dialogs_share_the_same_width():
    for path in (MEMORY_DRAWER, WS_DRAWER):
        text = _read(path)
        assert "w-full max-w-sm rounded-2xl" not in text, f"{path.name} 里仍有窄确认弹窗"


def test_no_narrow_confirm_dialogs_left_in_app():
    """全站扫描：弹窗壳 = class 同时含 `max-w-sm`、`rounded`、`shadow`（跨行也算）。

    宽度按 token 精确匹配：`sm:max-w-sm` 这类**断点内**的窄宽（下拉浮层）不算确认弹窗。
    """
    offenders: list[str] = []
    for path in SRC.rglob("*.vue"):
        for line_no, class_value in _class_attributes(_read(path)):
            narrow = re.search(r"(?<![-\w:])max-w-sm\b", class_value) is not None
            looks_like_dialog = (
                "rounded" in class_value
                and "w-full" in class_value
                and DIALOG_SHADOW.search(class_value) is not None
            )
            if narrow and looks_like_dialog:
                offenders.append(f"{path.name}:{line_no}")
    assert not offenders, f"仍有窄确认弹窗（统一为 max-w-lg）：{offenders}"
