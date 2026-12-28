"""Contract: 「无人值守」审批模式的前后端入口与安全边界。"""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CHAT_INPUT = ROOT / "frontend/src/components/embed/ChatInput.vue"
TASK_COMPOSER = ROOT / "frontend/src/components/task/TaskPromptComposer.vue"
TASK_CENTER = ROOT / "frontend/src/views/TaskCenter.vue"
EMBED_CHAT = ROOT / "frontend/src/views/EmbedChat.vue"
AGENT_DEBUG = ROOT / "frontend/src/views/AgentDebug.vue"
APPROVAL_MODE_UTIL = ROOT / "frontend/src/utils/approvalMode.ts"


def test_chat_input_exposes_unattended_with_confirmation():
    text = CHAT_INPUT.read_text(encoding="utf-8")

    assert 'import { needsUnattendedConfirmation, type ApprovalMode } from "@/utils/approvalMode";' in text
    assert "needsUnattendedConfirmation(activeApprovalMode.value, mode)" in text
    assert 'value: "unattended"' in text
    assert 'label: "无人值守"' in text
    assert 'shortLabel: "无人"' in text
    assert 'description: "跳过全部人工确认，包括删除、提交等危险操作"' in text
    assert "pendingUnattendedApproval" in text
    assert "ConfirmModal" in text
    assert 'title="切换为「无人值守」？"' in text
    assert 'confirm-text="我已知晓，开启无人值守"' in text
    # 新的红色盾牌语义 + 菜单里的「新」标签
    assert 'case "unattended":' in text
    assert "无人值守" in text


def test_task_prompt_composer_has_unattended_option_and_default():
    text = TASK_COMPOSER.read_text(encoding="utf-8")

    assert "export type TaskApprovalMode = 'ask' | 'allow' | 'unattended' | 'deny'" in text
    assert "approvalMode: 'unattended'," in text
    assert "value: 'unattended'" in text
    assert "label: '无人值守'" in text
    assert "跳过全部人工确认" in text
    assert "pendingUnattendedApproval" in text
    assert "ConfirmModal" in text
    assert "showUnattendedWarning" in text
    assert "approvalMode === 'unattended'" in text


def test_task_center_defaults_new_tasks_to_unattended():
    text = TASK_CENTER.read_text(encoding="utf-8")

    assert "const taskApprovalMode = ref<TaskApprovalMode>('unattended')" in text
    assert "import { normalizeTaskApprovalMode } from '../utils/approvalMode'" in text
    assert "taskApprovalMode.value = normalizeTaskApprovalMode(cfg.approval_mode)" in text
    assert "taskApprovalSummary" in text
    assert "无人值守" in text
    util = APPROVAL_MODE_UTIL.read_text(encoding="utf-8")
    assert "export type ApprovalMode = 'ask' | 'allow' | 'deny' | 'unattended'" in util
    assert "if (value) return 'ask'" in util
    assert "return 'unattended'" in util


def test_chat_surfaces_accept_persisted_unattended_mode():
    embed = EMBED_CHAT.read_text(encoding="utf-8")
    debug = AGENT_DEBUG.read_text(encoding="utf-8")

    assert '"ask" | "allow" | "deny" | "unattended"' in embed
    assert '"ask" | "allow" | "deny" | "unattended"' in debug
    assert 'savedApprovalMode === "unattended"' in embed


def test_unattended_confirmation_states_hard_guardrails_stay_on():
    chat = CHAT_INPUT.read_text(encoding="utf-8")
    composer = TASK_COMPOSER.read_text(encoding="utf-8")

    assert "已禁用工具、命令黑名单、越权访问仍然会被拦截" in chat
    assert "平台硬性禁止仍然拦截" in composer
