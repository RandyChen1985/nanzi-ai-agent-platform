"""个人技能与平台技能在聊天前端的来源区分与双挂提示契约及行为测试。"""

import json
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
MODULE = "frontend/src/utils/skillFlowBadges.ts"
pytestmark = pytest.mark.no_infrastructure


def _run_ts(expression: str):
    script = f"""
(async () => {{
const fs = require('fs');
const ts = require('./frontend/node_modules/typescript');
const source = fs.readFileSync({json.dumps(MODULE)}, 'utf8');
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
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def test_skill_flow_badges_preserves_dual_scope_for_same_name():
    """显式同时挂载个人版与平台版同名技能时，两个徽标必须分别展示并带各自 scope。"""
    result = _run_ts("""
const badges = api.buildSkillFlowBadges(
  [
    { type: 'skill', filename: '日志排障助手 (技能)', scope: 'personal', skillMeta: { id: 'log-triage', name: '日志排障助手', scope: 'personal' } },
    { type: 'skill', filename: '日志排障助手 (技能)', scope: 'global', skillMeta: { id: 'public-log-triage-a1b2', name: '日志排障助手', scope: 'global' } },
  ],
  [],
);
return badges.map(b => ({ label: b.label, scope: b.scope, kind: b.kind }));
""")
    assert len(result) == 2
    assert result[0] == {"label": "日志排障助手", "scope": "personal", "kind": "manual"}
    assert result[1] == {"label": "日志排障助手", "scope": "global", "kind": "manual"}


def test_skill_flow_badges_extracts_scope_from_log_details_and_merges_legacy():
    """日志带 scope=personal/个人技能 时能提取 scope；旧无 scope 记录合并时不丢 scope。"""
    result = _run_ts("""
const fromDetails = api.buildSkillFlowBadges([], [
  {
    title: '已启用技能: 日志排障助手',
    details: '已从本轮问题匹配个人技能「日志排障助手」(ID: log-triage · scope=personal)。已预载完整 SKILL.md 指令。',
  },
]);
const mergedLegacy = api.buildSkillFlowBadges(
  [{ type: 'skill', filename: '日志排障助手 (技能)' }],
  [{ title: '已启用技能: 日志排障助手', skill_scope: 'global' }],
);
return {
  fromDetails: fromDetails.map(b => ({ label: b.label, scope: b.scope })),
  mergedLegacy: mergedLegacy.map(b => ({ label: b.label, scope: b.scope })),
  labels: [
    api.skillScopeDisplayLabel('personal'),
    api.skillScopeDisplayLabel('global'),
    api.skillScopeDisplayLabel(undefined),
  ],
  tags: [
    api.skillScopeShortTag('personal'),
    api.skillScopeShortTag('global'),
    api.skillScopeShortTag(undefined),
  ],
};
""")
    assert result["fromDetails"] == [{"label": "日志排障助手", "scope": "personal"}]
    assert result["mergedLegacy"] == [{"label": "日志排障助手", "scope": "global"}]
    assert result["labels"] == ["个人技能", "平台技能", "生态技能"]
    assert result["tags"] == ["个人", "平台", ""]


def test_skill_flow_badges_does_not_misclassify_skill_name_containing_personal_keyword():
    """平台技能名若本身包含「个人技能」，必须按 scope=global 识别，不能被名称字样误导。"""
    result = _run_ts("""
const badges = api.buildSkillFlowBadges([], [
  {
    title: '已启用技能: 个人技能迁移助手',
    details: '已从本轮问题匹配平台技能「个人技能迁移助手」(ID: public-xxx · scope=global)。已预载完整 SKILL.md 指令。',
  },
]);
return badges.map(b => ({ label: b.label, scope: b.scope }));
""")
    assert result == [{"label": "个人技能迁移助手", "scope": "global"}]


def test_frontend_chat_components_render_skill_scope_and_dual_mount_hint():
    timeline = (ROOT / "frontend/src/components/chat/ChatExecutionTimeline.vue").read_text(encoding="utf-8")
    assert "skill.scope === 'personal'" in timeline
    assert "skill.scope === 'global'" in timeline
    assert ">个人<" in timeline
    assert ">平台<" in timeline

    chat_input = (ROOT / "frontend/src/components/embed/ChatInput.vue").read_text(encoding="utf-8")
    assert "resolveSkillScopeFromFile" in chat_input
    assert "skillScopeDisplayLabel" in chat_input
    assert ":attached-skills=\"attachedSkills\"" in chat_input

    cascade = (ROOT / "frontend/src/components/embed/SkillCascadeMenu.vue").read_text(encoding="utf-8")
    assert "hasAttachedSiblingScope" in cascade
    assert "已同时挂载" in cascade
    assert "已挂另一版本" in cascade

    assert "<EmbedUserMessage" in (ROOT / "frontend/src/views/EmbedChat.vue").read_text(encoding="utf-8")
    for view_rel in ("frontend/src/components/embed/EmbedUserMessage.vue", "frontend/src/views/AgentDebug.vue"):
        src = (ROOT / view_rel).read_text(encoding="utf-8")
        assert "resolveSkillScopeFromFile(file)" in src
        assert "skillScopeDisplayLabel(resolveSkillScopeFromFile(file))" in src
        assert "skillScopeShortTag(resolveSkillScopeFromFile(file))" in src
