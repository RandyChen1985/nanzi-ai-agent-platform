"""知识库「功能未开启」占位页契约（动效版：知识网络）。

用户反馈（截图）：「这个空态的页面，感觉要重搞一个才行」——功能关闭时页面仍渲染完整工作台，
四处「新建知识库」点了只弹提示，两条黄色提示并列打架，空态还说「还没有可见的知识库」。
后续又要求「搞一些什么动画，体现知识的感觉」，于是整页占位从灰骨架改成一张会动的知识网络。

定稿：
- 未开启 → 整页换成 KnowledgeDisabledState：中心是知识库本体（书 + 呼吸光晕），
  外圈六个节点（文档 / 链接 / 标签 / 对话 / 检索 / 目录）公转，六条虚线流动；
- **不放任何按钮**：普通用户没有系统配置权限，跳过去只会撞权限墙；
- 动画只用 transform / opacity / stroke-dashoffset，并尊重 prefers-reduced-motion。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "frontend/src/views/KnowledgeBaseManagement.vue"
STATE = ROOT / "frontend/src/components/knowledge/KnowledgeDisabledState.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _read_visible(path: Path) -> str:
    """去掉注释后的正文：注释里解释「原来有四处新建」是允许的，断言只针对真正渲染的内容。"""
    text = _read(path)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"^\s*//.*$", "", text, flags=re.M)
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return text


def test_workbench_is_gated_by_flag():
    src = _read(PAGE)
    assert '<template v-if="isKnowledgeEnabled">' in src
    assert "<KnowledgeDisabledState v-else />" in src
    assert "import KnowledgeDisabledState from '../components/knowledge/KnowledgeDisabledState.vue'" in src


def test_old_amber_banner_is_gone():
    assert "knowledge_base_enabled」开关后，再使用知识库管理与文档解析能力" not in _read(PAGE)


def test_disabled_state_has_no_action_buttons():
    src = _read_visible(STATE)
    assert "<button" not in src
    assert "router.push" not in src
    for banned in ("新建知识库", "从 RAGFlow 同步", "搜索知识库"):
        assert banned not in src


def test_copy_is_one_line_and_hides_config_key():
    src = _read_visible(STATE)
    assert "知识库功能未开启" in src
    assert "请联系管理员在「系统配置 → 知识库设置」中开启。" in src
    assert "knowledge_base_enabled" not in src


def test_knowledge_network_has_six_orbiters_and_links():
    src = _read(STATE)
    # 六个节点：文档 / 链接 / 标签 / 对话 / 检索 / 目录
    for icon in (
        "DocumentTextIcon",
        "LinkIcon",
        "TagIcon",
        "ChatBubbleLeftIcon",
        "MagnifyingGlassIcon",
        "FolderIcon",
        "BookOpenIcon",
    ):
        assert icon in src, icon
    # 六个方向均分圆周，连线端点由同一个半径算出，保证节点与虚线对齐
    assert "const ORBIT_RADIUS = 104;" in src
    assert "Array.from({ length: 6 }" in src
    assert "const angle = (index * 60 * Math.PI) / 180;" in src
    # 卫星用与连线相同的角度定位（rotate 后沿 x 轴推出），不能再用 translateY
    assert "transform: rotate(var(--a)) translateX(var(--orbit-r)) rotate(calc(-1 * var(--a)));" in src
    assert "translateY(calc(-1 * var(--orbit-r)))" not in src


def test_stage_ratio_matches_svg_viewbox():
    """容器宽高必须与 viewBox(250) 同比例，否则卫星的 CSS 半径与画出来的圆环会错位。"""
    src = _read(STATE)
    assert 'viewBox="0 0 250 250"' in src
    assert "--orbit-r: 104px;" in src
    assert "width: 250px;" in src and "height: 250px;" in src
    # 手机档同比例缩小：104/250 ≈ 78/188
    assert "--orbit-r: 78px;" in src
    assert "width: 188px;" in src


def test_motion_respects_reduced_motion():
    src = _read(STATE)
    assert "@media (prefers-reduced-motion: reduce)" in src
    # 只用不触发 layout 的属性
    for prop in ("transform", "opacity", "stroke-dashoffset"):
        assert prop in src
    # 不允许出现会拉高 layout 成本的过渡属性
    for banned in ("transition: height", "transition: width", "transition: top", "transition: left"):
        assert banned not in src, banned


def test_dark_mode_uses_global_selector():
    """scoped 样式里写 `.dark xxx` 会被加上 data-v 属性而永不匹配，必须用 :global()。"""
    src = _read(STATE)
    assert ":global(.dark) .kb-net__core" in src
    assert "\n.dark .kb-net__core" not in src


def test_disabled_state_is_pure_presentation():
    src = _read(STATE)
    for banned in ("axios", "useRoute", "defineProps", "defineEmits", "fetch("):
        assert banned not in src, banned
