"""契约：技能工作台（/dashboard/skills）移动端方案 A 响应式优化。

对应原型：`prototypes/2026-12-01-skills-mobile.html`（方案 A）。
锁定 5 项核心改造（桌面端零改动，同时 100% 守住既有 `test_skill_workbench_mobile_contract.py`
与 `test_skill_card_actions_menu_contract.py`、`test_skill_publication_revoke_contract.py` 全部锚点）：
1. 外壳与顶栏：独立页补 `px-3 pt-2.5 sm:px-0 sm:pt-0`，隐藏重复 h1，移动端 1 行精简工具条 + 排序/新建 Bottom Sheet；
2. 卡片与列表：徽章下移副标题行释放标题全宽，列表视图在 `<768px` 自动退化为触屏卡片流，卡片 `⋯` 在移动端走 `<Teleport to="body">` Bottom Sheet；
3. 全屏双 Tab 详情抽屉：移动端去除 `pl-10` 左缝并补安全区留白与 `← 返回`，改用 `文档 / 代码` 与 `文件树与统计` 双 Tab 切屏（告别 60vh/40vh 双重滚动），选中文件自动切回编辑区、切统计页自动重绘/resize 图表；
4. 待审核 & 已发布：待审核 `<lg` 升级 Master-Detail 切屏，已发布 `<768px` 升级卡片流；
5. 分享协作：`SentSharesPanel` `<768px` 升级卡片流告别 6 列宽表，`ReceivedSharesPanel` 头部防挤与底部双按钮等宽。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SKILLS_VIEW = ROOT / "frontend/src/views/SkillsManagement.vue"
SENT_PANEL = ROOT / "frontend/src/components/skill/SentSharesPanel.vue"
RECEIVED_PANEL = ROOT / "frontend/src/components/skill/ReceivedSharesPanel.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_skills_mobile_layout_toolbar_and_sheets():
    src = _read(SKILLS_VIEW)
    # 独立页补移动端边距且外层用 overflow-x-clip + md:overflow-x-visible
    assert "px-3 pt-2.5 sm:space-y-4 sm:px-0 sm:pt-0 overflow-x-clip md:overflow-x-visible" in src
    # 隐藏移动端重复 h1
    assert "hidden flex-wrap items-center gap-3 sm:flex" in src
    # 移动端 1 行精简工具条 + 排序/新建 Bottom Sheet（含互斥打开与跨断点复位）
    assert "mobileToolsSheetOpen" in src
    assert "mobileCreateSheetOpen" in src
    assert "const resetMobileOverlays = () => {" in src
    assert "openMobileToolsSheet" in src
    assert "openMobileCreateSheet" in src
    assert "window.matchMedia('(max-width: 767px)')" in src
    # 卡片 ⋯ 菜单桌面浮层与移动端 Bottom Sheet 双态互斥
    assert "hidden md:block fixed z-[61] w-44" in src
    assert "fixed inset-0 z-[115] flex items-end bg-gray-900/45 backdrop-blur-[1px] md:hidden" in src
    # 列表视图移动端自动卡片流兜底
    assert 'key="`m-list-${skill.id}`"' in src


def test_skills_mobile_fullscreen_dual_tab_drawer():
    src = _read(SKILLS_VIEW)
    # 去除移动端 pl-10 左缝
    assert "pl-0 lg:pl-10" in src
    # 双 Tab 切屏与返回按钮 + 安全区
    assert "mobileDrawerTab" in src
    assert "文档 / 代码" in src
    assert "文件树与统计" in src
    assert "pt-[calc(0.75rem+env(safe-area-inset-top))]" in src
    assert "skillDrawerChartRef.value.clientWidth === 0" in src
    assert "renderSkillDrawerChart()" in src
    assert "skillDrawerChartInstance?.resize()" in src
    assert "opacity-100 md:opacity-0 md:group-hover/editor:opacity-100" in src


def test_skills_mobile_review_publications_and_share_panels():
    src = _read(SKILLS_VIEW)
    # 已发布移动端卡片流 + 桌面表格
    assert 'key="`m-pub-${item.version_id}`"' in src
    assert "下架该版本" in src
    # 待审核 Master-Detail 切屏
    assert "← 待审列表" in src
    assert "activePublicationReview ? 'hidden lg:block' : 'block'" in src

    sent = _read(SENT_PANEL)
    assert 'key="`m-sent-${item.id}`"' in sent
    assert 'class="hidden overflow-x-auto md:block"' in sent
    assert "撤回分享" in sent

    received = _read(RECEIVED_PANEL)
    assert "grid grid-cols-[1fr_1.8fr] sm:flex sm:items-center sm:justify-end" in received
