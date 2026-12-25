"""契约：智能体技能面板必须能勾选个人技能，且白名单对个人技能是硬边界。

需求来源（用户实测踩到）：个人开发的 a/b/c 都发布成了平台技能，某个智能体只勾了 a，
在该智能体里执行 b 却读到了**个人版 b** 并正常跑完。根因是历史实现里「个人技能始终
合并」，白名单只过滤平台技能——个人技能成了绕过智能体技能边界的暗道。

这里钉死前端侧的两件事：
1. 候选请求必须带上 ``include_personal``，否则面板永远勾不到个人技能；
2. 面板按来源分组展示，并对「同名覆盖」显式标注——勾它跑的是个人版，不能让管理员误以为
   可以选「只用公共版」。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "frontend" / "src" / "views" / "AgentManagement.vue"
DRAWER = ROOT / "frontend" / "src" / "components" / "agent" / "AgentVersionEditorDrawer.vue"
RESOLVER = ROOT / "app" / "services" / "ai" / "skill_resolver.py"
TOOLS = ROOT / "app" / "services" / "ai" / "tools" / "system_executive_tools.py"
INJECTOR = ROOT / "app" / "services" / "ai" / "skills" / "injector.py"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_page_requests_personal_skill_candidates():
    page = _read(PAGE)
    assert "include_personal: true" in page, "技能候选请求没带 include_personal，面板勾不到个人技能"
    # 计数口径必须涵盖公共 + 个人，否则会显示「已选 3/5」但可选项其实更多
    assert ":enabled-skills-count=" in page
    assert "enabledGlobalSkills" not in page, "命名仍停留在「只看公共技能」的旧口径"


def test_drawer_groups_skills_and_marks_override():
    drawer = _read(DRAWER)
    assert "skillGroups" in drawer, "技能候选没有按来源分组"
    assert "我的技能" in drawer and "平台技能" in drawer
    assert "覆盖同名平台" in drawer, "同名覆盖没有提示，管理员会以为可以只选平台版"
    assert "overrides_platform" in drawer
    # 两个来源分 tab 展示，不并排堆在一屏
    assert "skillScopeTabs" in drawer and "activeSkillTab" in drawer
    assert "activeSkillScope" in drawer


def test_deleted_skill_ids_left_in_allowlist_are_called_out():
    """白名单存的是 id，技能被删/改名后会留下幽灵 id，否则会出现「已选 3/可选 1」。"""
    page = _read(PAGE)
    drawer = _read(DRAWER)
    assert "missingSelectedSkillsCount" in page
    assert ":missing-selected-skills-count=" in page
    assert "missingSelectedSkillsCount" in drawer
    assert "已不存在" in drawer
    # 白名单含个人技能后，「至少选一个公共技能」的文案不再成立
    assert "至少选择 1 个公共技能" not in drawer
    assert "至少选择 1 个技能" in drawer


def test_resolver_filters_personal_with_allowlist():
    """白名单同时约束公共与个人：少这一行就又是越权暗道。"""
    resolver = _read(RESOLVER)
    assert "allowed_skill_ids: Optional[List[str]] = None" in resolver, (
        "参数名与语义必须一致：它约束的是技能 id 集合，不只是 global"
    )
    # 公共与个人两条过滤都在。白名单必须精确匹配：技能 ID 允许大小写（Foo/foo
    # 可以并存），casefold 会把未授权的 foo 一并放行；只有 forbidden 兼容大小写。
    assert 'global_metas = [m for m in global_metas if m.get("id") in allowlist]' in resolver
    assert 'personal_metas = [m for m in personal_metas if m.get("id") in allowlist]' in resolver
    assert "casefold() in allowlist" not in resolver


def test_read_tool_reports_allowlist_boundary_for_personal_skills():
    tools = _read(TOOLS)
    assert "个人技能同样受白名单约束" in tools, "拒绝文案没说清个人技能也受限，模型会当成故障重试"
    assert "该智能体当前允许使用的技能" in tools, "没有给出可用清单，模型只能瞎猜或反复重试"


def test_injector_no_longer_exempts_personal_skills():
    injector = _read(INJECTOR)
    assert "个人技能（scope=personal）始终放行" not in injector
    assert "个人技能不再豁免" in injector
