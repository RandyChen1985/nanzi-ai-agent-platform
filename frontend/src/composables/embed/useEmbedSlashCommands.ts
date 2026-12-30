import { computed, nextTick, onUnmounted, reactive, ref, type ComputedRef, type Ref } from "vue";
import axios from "@/utils/axios";
import { buildQuotaStatusMarkdown } from "@/utils/quotaDisplay";
import { normalizeAgentSwitchCommand } from "@/utils/agentSwitchCommands";
import {
  DATASET_PORTAL_SLASH_COMMAND,
  DATASET_PORTAL_SYSTEM_COMMAND_ID,
  isDatasetPortalSlashCommand,
  KNOWLEDGE_PORTAL_SLASH_COMMAND,
  KNOWLEDGE_PORTAL_SYSTEM_COMMAND_ID,
  isKnowledgePortalSlashCommand,
} from "@/constants/datasetPortalCommand";
import {
  WORKSPACE_SLASH_COMMAND,
  WORKSPACE_SYSTEM_COMMAND_ID,
  isWorkspaceSlashCommand,
} from "@/constants/workspaceCommand";
import {
  MY_ARTIFACTS_SLASH_COMMAND,
  MY_ARTIFACTS_SYSTEM_COMMAND_ID,
  isMyArtifactsSlashCommand,
} from "@/constants/artifactsCommand";
import type { Message } from "@/types/embedChat";
import type { ToastType } from "@/composables/useToast";

export const SYSTEM_SLASH_COMMANDS = [
  { id: "sys_clear", command: "/new", label: "新会话", sort_order: -40 },
  { id: "sys_project", command: "/project", label: "新建项目会话", sort_order: -39.5 },
  { id: "sys_history", command: "/history", label: "历史", sort_order: -39 },
  {
    id: DATASET_PORTAL_SYSTEM_COMMAND_ID,
    command: DATASET_PORTAL_SLASH_COMMAND,
    label: "数据门户",
    sort_order: -35,
  },
  {
    id: KNOWLEDGE_PORTAL_SYSTEM_COMMAND_ID,
    command: KNOWLEDGE_PORTAL_SLASH_COMMAND,
    label: "知识库中心",
    sort_order: -34.5,
  },
  {
    id: WORKSPACE_SYSTEM_COMMAND_ID,
    command: WORKSPACE_SLASH_COMMAND,
    label: "工作空间",
    sort_order: -34,
  },
  {
    id: MY_ARTIFACTS_SYSTEM_COMMAND_ID,
    command: MY_ARTIFACTS_SLASH_COMMAND,
    label: "我的产出",
    sort_order: -33.5,
  },
  { id: "sys_quota", command: "/quota", label: "我的额度", sort_order: -18 },
  { id: "sys_compact", command: "/compact", label: "压缩上下文", sort_order: -17 },
  { id: "sys_settings", command: "/settings", label: "设置", sort_order: -15 },
];

export interface UseEmbedSlashCommandsOptions {
  config: {
    token: string;
    showShortcuts: boolean;
    enableGrounding: boolean;
  };
  userInput: Ref<string>;
  messages: Ref<Message[]>;
  allowedAgents: Ref<any[]>;
  isRoutingSettingsLocked: ComputedRef<boolean>;
  agentHasCapability: (cap: string) => boolean;
  getCurrentUser: () => any;
  getConversationId: () => string;
  getIsMobile: () => boolean;
  getChatInputRef: () => any;
  isEmbedUnmounted: () => boolean;
  showToast: (msg: string, type?: ToastType) => void;
  saveRoutingSettings: () => void;
  switchToAuto: () => void;
  switchToExpert: (agentId: string) => void;
  getShowHistorySidebar: () => boolean;
  setShowHistorySidebar: (val: boolean) => void;
  setShowSettings: (val: boolean) => void;
  getShowPortalDrawer: () => boolean;
  openPortalDrawer: () => Promise<void> | void;
  closePortalDrawer: () => void;
  getShowKnowledgePortal: () => boolean;
  openKnowledgePortal: () => Promise<void> | void;
  closeKnowledgePortal: () => void;
  toggleWorkspaceDrawer: () => void;
  toggleMyArtifactsDrawer: () => void;
  refreshQuota: () => Promise<void>;
  getQuotaStatus: () => any;
  setAutoScrollEnabled: (val: boolean) => void;
  scrollToBottom: (force?: boolean) => void;
  manualCompactEmbedContext: () => Promise<void>;
  startNewConversation: () => void;
  resetConversationScopedState: () => void;
  generateNewConversation: () => void;
  settleInitialScroll: () => void;
  postMessageToHost: (payload: Record<string, any>) => void;
  openResourceScopeModal: () => void;
}

export function useEmbedSlashCommands(options: UseEmbedSlashCommandsOptions) {
  const showCommandMenu = ref(false);
  const isKnowledgeEnabled = ref(true);
  const slashCommands = ref<any[]>([...SYSTEM_SLASH_COMMANDS]);
  /** 快捷指令请求代次：身份切换或卸载时递增，丢弃旧用户的在途响应。 */
  let slashCommandsRequestSeq = 0;

  const effectiveSlashCommands = computed(() => {
    const list = slashCommands.value || [];
    if (!options.isRoutingSettingsLocked.value) return list;
    return list.filter((cmd: any) => {
      if (cmd.id === DATASET_PORTAL_SYSTEM_COMMAND_ID) {
        return options.agentHasCapability("data_query");
      }
      if (cmd.id === KNOWLEDGE_PORTAL_SYSTEM_COMMAND_ID) {
        return options.agentHasCapability("knowledge_base") && !cmd.disabled;
      }
      return true;
    });
  });

  const fetchSlashCommands = async () => {
    const requestSeq = ++slashCommandsRequestSeq;
    try {
      const headers: any = {};
      if (options.config.token) {
        headers["Authorization"] = `Bearer ${options.config.token}`;
        headers["X-API-Key"] = options.config.token;
      }
      // 并行获取 RAGFlow 配置和快捷指令
      const [configRes, res] = await Promise.all([
        axios.get("/api/portal/ragflow/config", { headers }).catch((e) => {
          console.warn("Failed to fetch ragflow config", e);
          return null;
        }),
        axios.get("/api/portal/slash-commands/", { headers }).catch((e) => {
          console.warn("Failed to fetch user slash-commands", e);
          return { data: null };
        }),
      ]);
      if (requestSeq !== slashCommandsRequestSeq) return;

      if (configRes && configRes.data?.data) {
        isKnowledgeEnabled.value = configRes.data.data.knowledge_base_enabled !== false;
      } else {
        isKnowledgeEnabled.value = true;
      }

      const sysCommands = SYSTEM_SLASH_COMMANDS.map((cmd) => {
        if (cmd.id === KNOWLEDGE_PORTAL_SYSTEM_COMMAND_ID) {
          return {
            ...cmd,
            disabled: !isKnowledgeEnabled.value,
          };
        }
        return cmd;
      });

      if (res.data) {
        // 获取用户命令
        const userCommands = Array.isArray(res.data) ? res.data : [];
        // 合并系统命令和用户命令，并按 sort_order 排序
        slashCommands.value = [...sysCommands, ...userCommands].sort(
          (a, b) => (a.sort_order || 999) - (b.sort_order || 999),
        );
      } else {
        slashCommands.value = [...sysCommands];
      }
    } catch (e) {
      if (requestSeq !== slashCommandsRequestSeq) return;
      console.warn("Slash commands fetch failed", e);
      const sysCommands = SYSTEM_SLASH_COMMANDS.map((cmd) => {
        if (cmd.id === KNOWLEDGE_PORTAL_SYSTEM_COMMAND_ID) {
          return {
            ...cmd,
            disabled: !isKnowledgeEnabled.value,
          };
        }
        return cmd;
      });
      slashCommands.value = [...sysCommands];
    }
  };

  /** 换身份/卸载时作废快捷指令在途响应，避免旧用户的自定义指令覆盖新身份的列表。 */
  const invalidateSlashCommandsRequests = () => {
    slashCommandsRequestSeq += 1;
  };

  // --- 添加 / 删除 / 排序快捷指令 ---
  const showAddModal = ref(false);
  const newCommand = reactive({
    label: "",
    command: "",
    sort_order: 10,
  });

  const addCommand = async () => {
    if (!newCommand.label || !newCommand.command) return;
    try {
      const username = options.getCurrentUser()?.user_name || "unknown";
      await axios.post("/api/portal/slash-commands/", {
        ...newCommand,
        created_by: username,
      });
      await fetchSlashCommands();
      showAddModal.value = false;
      newCommand.label = "";
      newCommand.command = "";
    } catch (e) {
      console.error("Failed to add command", e);
    }
  };

  const showDeleteCommandModal = ref(false);
  const commandToDelete = ref<any>(null);

  const confirmDeleteCommand = (cmd: any) => {
    commandToDelete.value = cmd;
    showDeleteCommandModal.value = true;
  };

  const executeDeleteCommand = async () => {
    if (!commandToDelete.value) return;
    try {
      await axios.delete(`/api/portal/slash-commands/${commandToDelete.value.id}`);
      await fetchSlashCommands();
      showDeleteCommandModal.value = false;
      commandToDelete.value = null;
    } catch (e) {
      console.error("Failed to delete command", e);
    }
  };

  const handleReorderCommands = async (reorderData: any[]) => {
    try {
      await axios.post("/api/portal/slash-commands/reorder", { items: reorderData });
      await fetchSlashCommands();
    } catch (e) {
      console.error("Failed to reorder commands", e);
    }
  };

  // --- 快捷指令栏显隐提示 ---
  const showShortcutsHint = ref(false);
  let shortcutsHintTimer: ReturnType<typeof setTimeout> | null = null;

  const dismissShortcutsHint = () => {
    showShortcutsHint.value = false;
    if (shortcutsHintTimer) {
      clearTimeout(shortcutsHintTimer);
      shortcutsHintTimer = null;
    }
  };

  const triggerShortcutsHint = () => {
    showShortcutsHint.value = true;
    if (shortcutsHintTimer) clearTimeout(shortcutsHintTimer);
    shortcutsHintTimer = setTimeout(() => {
      showShortcutsHint.value = false;
      shortcutsHintTimer = null;
    }, 4500);
  };

  const toggleShortcuts = () => {
    options.config.showShortcuts = !options.config.showShortcuts;
    options.saveRoutingSettings();
    if (options.config.showShortcuts) {
      dismissShortcutsHint();
      void fetchSlashCommands();
    } else {
      triggerShortcutsHint();
    }
  };

  const handleHeaderShortcutsClick = () => {
    dismissShortcutsHint();
    if (options.getIsMobile()) {
      void fetchSlashCommands();
      options.getChatInputRef()?.openCommandDrawer?.();
      return;
    }
    toggleShortcuts();
  };

  onUnmounted(() => {
    slashCommandsRequestSeq += 1;
    if (shortcutsHintTimer) {
      clearTimeout(shortcutsHintTimer);
      shortcutsHintTimer = null;
    }
  });

  // --- 系统指令分发与额度展示 ---
  const showQuotaStatusInChat = async () => {
    const targetConversationId = options.getConversationId();
    const isStillCurrent = () =>
      !options.isEmbedUnmounted() && options.getConversationId() === targetConversationId;
    if (!targetConversationId) return;
    options.messages.value.push({
      id: Date.now(),
      role: "user",
      content: "/quota",
      timestamp: new Date().toISOString(),
    });
    await options.refreshQuota();
    if (!isStillCurrent()) return;
    options.messages.value.push({
      id: Date.now() + 1,
      role: "agent",
      agentName: "sys_quota",
      agentDisplayName: "系统助手",
      content: buildQuotaStatusMarkdown(options.getQuotaStatus()),
      timestamp: new Date().toISOString(),
    });
    options.setAutoScrollEnabled(true);
    await nextTick();
    if (!isStillCurrent()) return;
    options.scrollToBottom(true);
  };

  const handleSystemCommand = async (cmd: string): Promise<boolean> => {
    const normalizedCmd = normalizeAgentSwitchCommand(cmd, options.allowedAgents.value);
    if (isDatasetPortalSlashCommand(normalizedCmd)) {
      options.userInput.value = "";
      if (options.isRoutingSettingsLocked.value && !options.agentHasCapability("data_query")) {
        options.showToast("当前智能体不支持数据查询，无法打开数据门户", "warning");
        return true;
      }
      if (options.getShowPortalDrawer()) {
        options.closePortalDrawer();
      } else {
        await options.openPortalDrawer();
      }
      return true;
    }
    if (isWorkspaceSlashCommand(normalizedCmd)) {
      options.userInput.value = "";
      options.toggleWorkspaceDrawer();
      return true;
    }
    if (isMyArtifactsSlashCommand(normalizedCmd)) {
      options.userInput.value = "";
      options.toggleMyArtifactsDrawer();
      return true;
    }
    if (isKnowledgePortalSlashCommand(normalizedCmd)) {
      options.userInput.value = "";
      if (
        options.isRoutingSettingsLocked.value &&
        !options.agentHasCapability("knowledge_base")
      ) {
        options.showToast("当前智能体不支持知识库能力，无法打开知识库中心", "warning");
        return true;
      }
      if (options.getShowKnowledgePortal()) {
        options.closeKnowledgePortal();
      } else {
        await options.openKnowledgePortal();
      }
      return true;
    }
    if (normalizedCmd === "/switch_to_auto" || normalizedCmd === "/switch_agent_auto") {
      options.userInput.value = "";
      if (options.isRoutingSettingsLocked.value) {
        options.showToast("当前链接已锁定指定智能体，无法切换到智能委派", "warning");
        return true;
      }
      options.switchToAuto();
      return true;
    }
    if (normalizedCmd.startsWith("/switch_agent_expert?agent_id=")) {
      options.userInput.value = "";
      const agentId = normalizedCmd.split("?agent_id=")[1];
      if (agentId) {
        if (options.isRoutingSettingsLocked.value) {
          options.showToast("当前链接已锁定指定智能体，无法切换其他专家", "warning");
          return true;
        }
        options.switchToExpert(agentId);
      }
      return true;
    }
    switch (normalizedCmd) {
      case "/history":
        options.userInput.value = "";
        options.setShowHistorySidebar(!options.getShowHistorySidebar());
        return true;
      case "/settings":
        options.userInput.value = "";
        options.setShowSettings(true);
        return true;
      case "/quota":
      case "/tokens":
        options.userInput.value = "";
        await showQuotaStatusInChat();
        return true;
      case "/compact":
        options.userInput.value = "";
        await options.manualCompactEmbedContext();
        return true;
      case "/new":
      case "/clear": // legacy alias
        options.userInput.value = "";
        void options.startNewConversation();
        return true;
      case "/project":
        options.userInput.value = "";
        // 与新会话一致：先清空当前对话内容并换新 conversation_id，再打开项目资源配置
        // （同样要停掉在途生成，否则新会话的输入框会被上一轮的 isProcessing 锁住）
        options.resetConversationScopedState();
        options.messages.value = [];
        options.config.enableGrounding = false;
        options.generateNewConversation();
        // 与新建会话一致：欢迎页停在顶部，不要沿用旧会话被夹出来的底部滚动位置。
        options.settleInitialScroll();
        options.postMessageToHost({
          type: "CONVERSATION_CHANGED",
          conversation_id: options.getConversationId(),
          clear_host_conversation_pin: true,
        });
        options.openResourceScopeModal();
        return true;
    }
    return false;
  };

  return {
    showCommandMenu,
    isKnowledgeEnabled,
    slashCommands,
    effectiveSlashCommands,
    fetchSlashCommands,
    invalidateSlashCommandsRequests,
    showAddModal,
    newCommand,
    addCommand,
    showDeleteCommandModal,
    commandToDelete,
    confirmDeleteCommand,
    executeDeleteCommand,
    handleReorderCommands,
    showShortcutsHint,
    dismissShortcutsHint,
    triggerShortcutsHint,
    toggleShortcuts,
    handleHeaderShortcutsClick,
    showQuotaStatusInChat,
    handleSystemCommand,
  };
}
