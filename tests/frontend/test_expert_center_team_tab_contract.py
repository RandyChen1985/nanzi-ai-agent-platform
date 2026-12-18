"""专家选择器命令面板的「专家团」分类与成员预览契约。

分类保持**互斥**：团主一律归到「专家团」，不再出现在系统 / 自定义里——
否则同一专家在两个分类各算一次，分类计数之和会对不上总专家数。
同时解析子专家成员名单用于按团成员名搜索（底部 Inspector 预览区已按实机反馈移除）。
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

MENU = Path("frontend/src/components/embed/ExpertCascadeMenu.vue").read_text(encoding="utf-8")


def _block(start: str, end: str) -> str:
    return MENU.split(start, 1)[1].split(end, 1)[0]


def test_category_filter_includes_team_and_all():
    assert "type FilterCategory = 'all' | 'starred' | 'team' | 'system' | 'custom'" in MENU
    assert "const switchCategory = (cat: FilterCategory) => {" in MENU


def test_team_leads_are_classified_into_expert_teams_only():
    team = _block("const expertTeams = computed", "const allOrderedAgents")
    assert "agent.is_expert_team_lead === true" in team

    system = _block("const systemAgents = computed", "const customAgents = computed")
    assert "!agent.is_expert_team_lead" in system

    custom = _block("const customAgents = computed", "const expertTeams = computed")
    assert "!agent.is_expert_team_lead" in custom


def test_team_category_counts_its_own_list():
    assert "{{ expertTeams.length }}" in MENU
    assert "{{ systemAgents.length }}" in MENU
    assert "{{ customAgents.length }}" in MENU


def test_team_row_shows_member_count_badge_and_member_search_resolves_members():
    assert "resolveTeamMemberNames" in MENU
    assert "team_member_ids" in MENU
    assert "const memberNames = resolveTeamMemberNames(agent).join(' ')" in MENU
    assert "teamSubtitle" in MENU
    # 底部 Inspector 已移除，不再保留仅为其服务的成员摘要计算
    assert "focusedTeamMemberSummary" not in MENU
    assert "focusedTeamMemberNames" not in MENU
