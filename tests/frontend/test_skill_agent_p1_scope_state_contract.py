"""P1 审查修复契约：技能工作区切技能 / 权限收放，智能体版本技能候选。

钉住这一轮修复的几条边界：

- ``SkillsManagement.openSkillDetail`` 切换技能时先清空旧详情 / 文件树，加载期间
  不能再用旧文件树发起读取并作废新详情请求；
- 平台管理员权限变化时平台清单要重拉（脱敏字段随权限变化），被收回时管理员
  队列 / 弹窗 / 平台详情抽屉立即清场；
- 删除技能用菜单项所属技能的 scope（不再用当前列表作用域反推）；
- 分享入口切回「我的技能」时作用域同步；``personalOnly`` 刷新不拉平台全量；
- 智能体版本编辑页保留「已绑定但之后被停用」的技能供取消勾选，
  ``fetchTools`` 按当前智能体取 forbidden 标记且丢弃过期响应。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / "frontend/src/views/SkillsManagement.vue"
AGENT = ROOT / "frontend/src/views/AgentManagement.vue"
DRAWER = ROOT / "frontend/src/components/agent/AgentVersionEditorDrawer.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _between(source: str, start_marker: str, end_marker: str) -> str:
    start = source.index(start_marker)
    end = source.index(end_marker, start + len(start_marker))
    return source[start:end]


def test_open_skill_detail_clears_stale_detail_and_file_tree_before_loading() -> None:
    source = _read(SKILLS)
    body = _between(source, "const openSkillDetail = async", "const fetchSkillDetail = async")

    for reset in (
        "activeSkillName.value = ''",
        "activeSkillDesc.value = ''",
        "fileTree.value = []",
        "editingContent.value = ''",
        "originalContent.value = ''",
    ):
        assert reset in body, f"openSkillDetail 未清除旧状态：{reset}"
    # 清场必须早于发起详情加载，否则旧文件树在 loading 期间仍可点。
    assert body.index("fileTree.value = []") < body.index(
        "await Promise.all([fetchSkillDetail(skillId)"
    )


def test_skill_detail_scope_fallback_uses_target_row_scope() -> None:
    body = _between(
        _read(SKILLS), "const fetchSkillDetail = async", "const loadFileContent = async"
    )
    # 当前作用域优先，但 fallbackPool 里找到的跨作用域技能也必须按它自己的 scope 请求。
    assert "|| [...skills.value, ...personalSkills.value].find(s => s.id === skillId)" in body
    assert "? activeSkill.scope === 'personal'" in body
    assert ": activeScope.value === 'personal'" in body


def test_delete_skill_uses_clicked_skill_scope_not_current_list_scope() -> None:
    source = _read(SKILLS)
    body = _between(source, "const deleteSkill = (", "// 同一个 scope + id 的开关请求")

    assert "const deleteSkill = (skillId: string, scope: 'global' | 'personal') => {" in body
    assert "const isPersonal = scope === 'personal'" in body
    assert "activeScope.value === 'personal'" not in body, "删除不能按当前列表作用域反推"
    assert "activeSkillScope.value === scope" in body, "同名 id 另一作用域的抽屉不能被误关"
    assert "else deleteSkill(skill.id, scope)" in source, "菜单分发必须把 skill.scope 传下去"


def test_open_shared_skill_switches_workspace_and_scope_to_personal() -> None:
    body = _between(_read(SKILLS), "const openSharedSkill = async", "const submitSkillPublication")
    assert "activeWorkspaceTab.value = 'personal'" in body
    assert "activeScope.value = 'personal'" in body
    assert "personalMenu.value = 'mine'" in body


def test_refresh_related_skill_lists_does_not_fetch_platform_in_personal_only() -> None:
    body = _between(
        _read(SKILLS), "const refreshRelatedSkillLists = async", "const toggleRevokedPublications"
    )
    assert "if (!props.personalOnly) {" in body
    before_guard = body.split("if (!props.personalOnly) {", 1)[0]
    assert "fetchSkills()" not in before_guard, "平台清单只能在非 personalOnly 分支里拉"
    after_guard = body.split("if (!props.personalOnly) {", 1)[1]
    assert "tasks.push(fetchSkills())" in after_guard
    assert "if (canManagePlatformSkills.value) {" in after_guard
    assert "tasks.push(fetchSkillBindings(), fetchPublicationQueue(true), fetchPublications(true))" in after_guard


def test_admin_permission_watcher_refetches_catalog_and_clears_admin_state() -> None:
    source = _read(SKILLS)
    helper = _between(source, "const clearAdminPlatformState = () => {", "watch(canManagePlatformSkills")
    for clear in (
        "skillBindingsRequestSeq += 1",
        "skillBindings.value = {}",
        "closeBindingsModal()",
        "publicationQueueRequestSeq += 1",
        "publicationQueue.value = []",
        "clearActivePublicationReview()",
        "publicationsRequestSeq += 1",
        "publications.value = []",
        "closeStatsModal()",
        "statsRequestSeq += 1",
        "statsData.value = null",
        "loadingStats.value = false",
        "revokeTarget.value = null",
        "if (showDrawer.value && activeSkillScope.value === 'global') showDrawer.value = false",
    ):
        assert clear in helper, f"权限收回清场缺少：{clear}"

    watcher = _between(source, "watch(canManagePlatformSkills,", "onMounted(() => {")
    assert "if (props.personalOnly) return" in watcher
    # 拿回权限也要重拉清单，否则锁定技能仍保留后端按非管理员下发的脱敏空字段。
    assert "void fetchSkills()" in watcher
    assert watcher.index("void fetchSkills()") < watcher.index("if (!canManage)")
    assert "clearAdminPlatformState()" in watcher
    assert "void fetchSkillBindings()" in watcher
    assert "void fetchPublicationQueue(true)" in watcher
    assert "void fetchPublications(true)" in watcher


def test_stopped_bound_skill_stays_selectable_for_deselect() -> None:
    agent = _read(AGENT)
    enabled = _between(agent, "const enabledSkills = computed", "const missingSelectedSkillsCount")
    assert "const selectedIds = new Set((versionForm.value.skills || []).map((id) => String(id)));" in enabled
    assert "isSkillEnabled(s.enabled) || selectedIds.has(String(s.id))" in enabled

    drawer = _read(DRAWER)
    assert "import { isSkillEnabled } from '@/utils/skillEnabled';" in drawer
    assert "const isSkillDisabled = (skill: SkillItem) => !isSkillEnabled(skill.enabled);" in drawer
    assert "isSkillForbidden(skill) || isSkillDisabled(skill)" in drawer
    # 禁用/停用项只允许从历史勾选里取消，不能新选。
    assert "isSkillUnavailable(skill) && !props.isSkillSelected(skill.id);" in drawer
    assert 'v-else-if="isSkillDisabled(skill)"' in drawer
    assert "已停用" in drawer


def test_fetch_tools_passes_agent_id_and_discards_stale_responses() -> None:
    agent = _read(AGENT)
    assert "let fetchToolsRequestSeq = 0;" in agent
    body = _between(agent, "const fetchTools = async", "const allAvailableTools")
    assert "const requestSeq = ++fetchToolsRequestSeq;" in body
    assert "const isCurrent = () => requestSeq === fetchToolsRequestSeq;" in body
    assert "const agentId = String(selectedAgent.value?.id || '').trim();" in body
    # 旧智能体的技能候选（含 forbidden 标记）在请求完成前必须立刻清空，
    # 不能等新响应或等 toolApi 失败后才消失。
    start = body.index("const fetchTools = async")
    clear_at = body.index("availableSkills.value = [];", start)
    first_await = body.index("await toolApi.list()", start)
    assert clear_at < first_await
    # agent_id 必须和 include_personal 在同一个技能清单请求上：forbidden 按「全局 ∪ 该智能体」算。
    assert "include_personal: true, agent_id: agentId || undefined" in body
    # 每个 await 之后、每次写状态之前都有同一个令牌守卫，旧响应不能回写。
    assert body.count("if (!isCurrent()) return;") >= 9
