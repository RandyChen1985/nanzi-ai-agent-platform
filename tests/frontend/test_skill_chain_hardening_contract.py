"""技能管理/选择/运行时前端链路的竞态、作用域与禁用态收紧契约。

这些缺口都只在特定时序或同名双作用域下出现，源码契约确保后续重构不会把保护删掉。
"""

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure


def _source(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def _run_scope_key():
    script = """
(async () => {
const fs = require('fs');
const ts = require('./frontend/node_modules/typescript');
const source = fs.readFileSync('frontend/src/utils/skillFlowBadges.ts', 'utf8');
const code = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }
}).outputText;
const moduleRef = { exports: {} };
new Function('module', 'exports', 'require', code)(moduleRef, moduleRef.exports, require);
const api = moduleRef.exports;
process.stdout.write(JSON.stringify([
  api.skillScopeIdentityKey('personal', 'demo'),
  api.skillScopeIdentityKey('global', 'demo'),
]));
})().catch(error => { console.error(error); process.exit(1); });
"""
    completed = subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def test_skill_scope_identity_key_keeps_same_id_distinct():
    assert _run_scope_key() == ["personal:demo", "global:demo"]


def test_skill_selection_uses_scope_identity_keys_everywhere():
    chat_input = _source("frontend/src/components/embed/ChatInput.vue")
    cascade = _source("frontend/src/components/embed/SkillCascadeMenu.vue")
    composer = _source("frontend/src/components/task/TaskPromptComposer.vue")

    assert "skillScopeIdentityKey(scope, skill.id)" in chat_input
    assert "attachedSkillIds.value.includes(skillScopeIdentityKey(scope, skill.id))" in chat_input
    assert "skillScopeIdentityKey(skill.scope, skill.id)" in cascade
    assert "hasAttachedSiblingScope" in cascade  # 同 ID 不同作用域仍需要分别挂载
    assert "itemScopeKey('skills', item)" in composer
    assert "skill:${skillScopeIdentityKey(item.scope, item.id || item.name)}" in composer


def test_stale_async_responses_do_not_overwrite_latest_state():
    checks = {
        "frontend/src/views/SkillsManagement.vue": [
            "skillsRequestSeq",
            "personalSkillsRequestSeq",
            "publicationQueueRequestSeq",
            "skillDrawerStatsRequestSeq",
            "skillBindingsRequestSeq",
            "shareMenuCountsRequestSeq",
        ],
        "frontend/src/components/embed/SkillCascadeMenu.vue": ["loadSkillsRequestSeq"],
        "frontend/src/components/task/TaskPromptComposer.vue": ["loadOptionsRequestSeq"],
        "frontend/src/composables/embed/useEmbedResourceScope.ts": ["resourceOptionsRequestSeq"],
    }
    for path, names in checks.items():
        source = _source(path)
        for name in names:
            assert f"let {name} = 0" in source, f"{path} 缺少请求序号 {name}"
            assert f"++{name}" in source, f"{path} 未递增请求序号 {name}"


def test_drawer_close_guards_env_binding_draft_and_save_uses_frozen_target():
    source = _source("frontend/src/views/SkillsManagement.vue")
    assert "skillEnvBindingsPanelRef.value?.hasUnsavedChanges?.()" in source
    assert "const targetSkillId = activeSkillId.value" in source
    assert "const contentSnapshot = editingContent.value" in source
    assert "const stillSameFile = activeSkillId.value === targetSkillId" in source
    assert "&& activeSkillScope.value === targetScope" in source
    assert "preserveEditing: true" in source
    # 保存中不能并发上传/删除同一文件，否则旧保存请求会覆盖新上传或复活已删文件
    assert "文件保存中，请稍候再上传" in source
    assert "文件保存中，请稍候再删除" in source


def test_forbidden_skills_cannot_be_newly_selected_in_agent_editors():
    agent = _source("frontend/src/views/AgentManagement.vue")
    drawer = _source("frontend/src/components/agent/AgentVersionEditorDrawer.vue")
    assert "if (isSkillForbidden(candidate))" in agent
    assert ".filter((skill) => !select || !isSkillForbidden(skill))" in agent
    assert "const isSkillLocked = (skill: SkillItem) =>" in drawer
    assert "!isSkillLocked(skill) && emit('toggleSkill', skill.id)" in drawer
    assert "bucket.items.filter((skill) => !isSkillForbidden(skill))" in drawer


def test_embed_agent_switch_invalidates_inflight_resource_options():
    embed = _source("frontend/src/views/EmbedChat.vue")
    routing = _source("frontend/src/composables/embed/useEmbedRoutingAndAgents.ts")
    assert "useEmbedRoutingAndAgents(" in embed
    assert "bindRoutingAgentWatchers();" in embed
    start = routing.index("watch(\n      effectiveEmbedChatAgentId")
    body = routing[start : routing.index("watch(\n      () => config.expertAgentId", start)]
    assert "options.invalidateResourceOptionsOnAgentChange()" in body

    composable = _source("frontend/src/composables/embed/useEmbedResourceScope.ts")
    fn_start = composable.index("const invalidateResourceOptionsOnAgentChange")
    fn_body = composable[fn_start : fn_start + 350]
    assert "resourceOptionsRequestSeq += 1" in fn_body
    assert "resourceOptionsLoading.value = false" in fn_body
    assert "resourceOptionsLoaded.value = false" in fn_body


def test_toggle_and_upload_inputs_cleanup_on_all_outcomes():
    source = _source("frontend/src/views/SkillsManagement.vue")
    assert "checkbox.checked = wasEnabled" in source
    assert "handleFileUpload" in source and "handleImportFileChange" in source
    # 上传后清 input.value，同一文件才能再次选择/重试
    assert source.count("target.value = ''") >= 2


def test_skill_toggle_rejects_overlapping_clicks_and_uses_current_scope_row():
    source = _source("frontend/src/views/SkillsManagement.vue")
    assert "const pendingSkillToggleKeys = ref<Set<string>>(new Set())" in source
    assert "if (pendingSkillToggleKeys.value.has(toggleKey))" in source
    assert "pendingSkillToggleKeys.value.add(toggleKey)" in source
    assert "pendingSkillToggleKeys.value.delete(toggleKey)" in source
    assert "const currentSkill = scopePool.find((item) => item.id === skill.id) || skill" in source
    assert ':key="`${skill.scope || \'global\'}:${skill.id}`"' in source
    assert ':disabled="isSkillToggling(skill)"' in source


def test_composer_hides_stale_skill_options_while_reloading_after_agent_switch():
    source = _source("frontend/src/components/task/TaskPromptComposer.vue")
    start = source.index("const skillsForActiveScope = computed")
    body = source[start : start + 500]
    assert "if (optionsLoading.value) return []" in body
    assert "if (group === 'skills' && optionsLoading.value) return" in source


def test_agent_editor_can_deselect_legacy_forbidden_only_group():
    source = _source("frontend/src/components/agent/AgentVersionEditorDrawer.vue")
    assert "if (selectable.length > 0)" in source
    assert "isSkillForbidden(skill) && props.isSkillSelected(skill.id)" in source
