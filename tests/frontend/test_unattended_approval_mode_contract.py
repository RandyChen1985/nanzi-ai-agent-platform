"""Contract: 「无人值守」审批模式的前后端入口与安全边界。"""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CHAT_INPUT = ROOT / "frontend/src/components/embed/ChatInput.vue"
CONFIRM_MODAL = ROOT / "frontend/src/components/ConfirmModal.vue"
TASK_COMPOSER = ROOT / "frontend/src/components/task/TaskPromptComposer.vue"
TASK_CENTER = ROOT / "frontend/src/views/TaskCenter.vue"
EMBED_CHAT = ROOT / "frontend/src/views/EmbedChat.vue"
AGENT_DEBUG = ROOT / "frontend/src/views/AgentDebug.vue"
APPROVAL_MODE_UTIL = ROOT / "frontend/src/utils/approvalMode.ts"
SESSION_CLEANUP = ROOT / "frontend/src/utils/sessionCleanup.ts"


def test_chat_input_exposes_unattended_with_confirmation():
    text = CHAT_INPUT.read_text(encoding="utf-8")

    assert 'import { needsUnattendedConfirmation, isApprovalModeWidening, type ApprovalMode } from "@/utils/approvalMode";' in text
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


def test_chat_surfaces_do_not_persist_or_auto_restore_unattended_mode():
    embed = EMBED_CHAT.read_text(encoding="utf-8")
    embed_routing = (ROOT / "frontend/src/composables/embed/useEmbedRoutingAndAgents.ts").read_text(encoding="utf-8")
    debug = AGENT_DEBUG.read_text(encoding="utf-8")
    cleanup = SESSION_CLEANUP.read_text(encoding="utf-8")

    assert "useEmbedRoutingAndAgents(" in embed
    assert '"ask" | "allow" | "deny" | "unattended"' in embed
    assert '"ask" | "allow" | "deny" | "unattended"' in debug
    # 写入 localStorage 时不能持久化 unattended，避免刷新/换号绕过二次确认
    assert 'config.approvalMode === "unattended" ? "ask"' in embed_routing
    # onMounted 读到历史缓存中的 unattended 必须回退 ask，不自动恢复
    assert 'if (savedApprovalMode === "ask" || savedApprovalMode === "allow" || savedApprovalMode === "deny")' in embed
    assert 'else if (savedApprovalMode === "unattended")' in embed
    # 身份切换复位为 ask，并清理实例及全局 localStorage 中的审批模式键
    reset_idx = embed.index("const resetSessionForIdentityChange")
    reset_block = embed[reset_idx : reset_idx + 4500]
    assert 'config.approvalMode = "ask";' in reset_block
    assert 'localStorage.removeItem(configStorageKey("yovole_approval_mode"));' in reset_block
    assert 'localStorage.removeItem("yovole_approval_mode");' in reset_block
    # 登出清理覆盖 yovole_approval_mode 前缀
    assert "'yovole_approval_mode'" in cleanup


def test_unattended_confirmation_states_hard_guardrails_stay_on():
    chat = CHAT_INPUT.read_text(encoding="utf-8")
    composer = TASK_COMPOSER.read_text(encoding="utf-8")

    assert "已禁用工具、命令黑名单、越权访问仍然会被拦截" in chat
    assert "平台硬性禁止仍然拦截" in composer
    assert "无法静态解析目标的删除命令仍会被拦截" in chat
    assert "无法静态解析目标的删除命令仍会被拦截" in composer
    assert "无法静态解析目标的删除会被直接拒绝" in composer


def test_unattended_ui_and_docs_hardening_contracts():
    confirm_modal = CONFIRM_MODAL.read_text(encoding="utf-8")
    chat = CHAT_INPUT.read_text(encoding="utf-8")
    composer = TASK_COMPOSER.read_text(encoding="utf-8")
    task_center = TASK_CENTER.read_text(encoding="utf-8")

    # ConfirmModal 风险明细不截断
    assert 'class="break-words leading-relaxed"' in confirm_modal
    assert 'class="truncate" :title="detail"' not in confirm_modal

    # ChatInput：「新」徽标与标签合并在同一 flex 容器；交互锁关闭弹窗并拦截确认
    assert '<span class="inline-flex items-center gap-1.5">' in chat
    lock_watch_idx = chat.index("watch(isInteractionLocked, (processing)")
    lock_watch_block = chat[lock_watch_idx : lock_watch_idx + 500]
    assert "pendingUnattendedApproval.value = false;" in lock_watch_block
    # 生成中也可以把审批模式切到无人值守：二次确认弹窗仍保留，但不再被生成锁拦截
    confirm_fn_idx = chat.index("const confirmUnattendedApproval")
    confirm_fn_block = chat[confirm_fn_idx : confirm_fn_idx + 320]
    assert "if (isInteractionLocked.value) return;" not in confirm_fn_block
    assert "pendingUnattendedApproval.value = false;" in confirm_fn_block

    # TaskPromptComposer：fallback 回退「请求批准」，unattended 使用盾牌+感叹号图标
    assert "APPROVAL_OPTIONS.find((item) => item.value === props.approvalMode)?.label || '请求批准'" in composer
    assert "v-if=\"approvalMode === 'unattended'\"" in composer
    assert "M12 9v3.75m0-10.036A11.959" in composer

    # TaskCenter 规格说明书补齐 Unattended 并对齐 Allow 文案
    assert "Unattended 模式（无人值守，默认）" in task_center
    assert "Allow 模式（自动批准）" in task_center
    assert "无法静态解析目标的删除会被直接拒绝" in task_center
