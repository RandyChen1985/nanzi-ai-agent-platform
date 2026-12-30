import { computed, onUnmounted, ref, watch, type Ref } from "vue";
import axios from "@/utils/axios";
import { modelApi, type AIModel, type ReasoningEffort } from "@/api/model";
import { resolveChatModelSwitch } from "@/utils/modelSelect";
import { buildAgentAvatarIndex, resolveChatAgentAvatar } from "@/utils/agentAvatar";
import type { Message, UrlAgentAccessErrorView } from "@/types/embedChat";
import type { MarkdownTheme } from "@/types/markdownTheme";
import type { ToastType } from "@/composables/useToast";

export type RoutingMode = "auto" | "expert";

export interface RoutingPreference {
  routing_mode: RoutingMode;
  expert_agent_id: string;
  routing_configured: boolean;
}

export interface EmbedRoutingConfig {
  token: string;
  agentId: string;
  instanceId: string;
  theme: string;
  overrideModel: string;
  approvalMode: "ask" | "allow" | "deny" | "unattended";
  overrideAgentId: string;
  agentAvatar: string;
  routingMode: string;
  expertAgentId: string;
  enableMultiAgent: boolean;
  showShortcuts: boolean;
  enableSqlPlan: boolean;
  groundingBlockMode: "strict_buffer" | "stream_with_retraction";
  expandThoughts: boolean;
  reasoningDensity: "detailed" | "standard" | "compact" | "off";
  markdownTheme: MarkdownTheme;
  hideMessageBorder: boolean;
  hideChatAvatar: boolean;
  showGeneratingAnimation: boolean;
}

export interface UseEmbedRoutingAndAgentsOptions {
  config: EmbedRoutingConfig;
  messages: Ref<Message[]>;
  getConversationId: () => string;
  getResourceScope: () => {
    datasets?: any[];
    knowledge_bases?: any[];
    skills?: any[];
  };
  embedAuthHeaders: () => Record<string, string> | undefined;
  normalizeEmbedInstanceId: (value: unknown) => string;
  showToast: (msg: string, type?: ToastType) => void;
  router: { push: (to: any) => any };
  getHistorySidebarRestored: () => boolean;
  setHistorySidebarRestored: (val: boolean) => void;
  restoreHistorySidebarPreference: () => void;
  loadWelcomeCards: (agentId?: string) => void | Promise<void>;
  loadWorkbenchHome: () => void | Promise<void>;
  fetchSlashCommands: () => void | Promise<void>;
  invalidateResourceOptionsOnAgentChange: () => void;
  prefetchPortalNavigationIfEligible: () => void | Promise<void>;
  onQuickQuestion: (query: string) => void | Promise<void>;
}

const AGENT_SCOPED_STORAGE_SEGMENT = "a";

export function useEmbedRoutingAndAgents(options: UseEmbedRoutingAndAgentsOptions) {
  const { config } = options;

  const thinkingEnableOverride = ref<boolean | null>(null);
  const reasoningEffortOverride = ref<ReasoningEffort | null>(null);
  const temperatureOverride = ref<number | null>(null);
  /** 输入框「图像参数」里选的出图尺寸（白名单原值）。它不进正文，随 execution_options 下发，
   *  由 generate_image 在调用时锁定尺寸；null = 不指定，用后台默认尺寸。 */
  const imageSizeOverride = ref<string | null>(null);

  /** URL ?agent_id= 深链锁定：禁止切换专家 / 自动路由 / @提及 */
  const urlPinnedAgentKey = ref("");
  /** 集成方指定的 agent_id：URL、INIT_CONFIG、Ticket 均使用同一实例锁定状态。 */
  const integrationAgentLockId = ref("");
  const pinnedAgent = ref<any | null>(null);
  const pinnedAgentId = ref("");
  const pinnedAgentCapabilities = ref<string[]>([]);
  const urlAgentAccessError = ref<UrlAgentAccessErrorView | null>(null);

  const isUrlAgentPinned = computed(
    () =>
      Boolean(urlPinnedAgentKey.value) &&
      !urlAgentAccessError.value &&
      Boolean(pinnedAgentId.value),
  );
  const isRoutingSettingsLocked = computed(
    () => Boolean(integrationAgentLockId.value) && !urlAgentAccessError.value,
  );

  /** 会话级专家读取序号：连续切会话或手动切换专家时递增，作废在途的旧读取响应。 */
  let conversationRoutingLoadSequence = 0;
  /** 智能体目录/账号偏好请求代次：身份切换或卸载时递增，作废在途的旧用户响应。 */
  let allowedAgentsRequestSeq = 0;
  let userPortalPreferencesRequestSeq = 0;
  let fetchModelsSeq = 0;

  /**
   * 是否已按「该会话自己的记录」恢复过专家。
   *
   * 初始化里 `fetchAllowedAgents()` 与 `loadConversationRouting()` 是两条并发链路：
   * 前者拿到列表后会把 config 覆盖成账号默认，后者恢复会话自己的专家。谁先到不确定，
   * 若账号默认后到就会把刚恢复的会话专家盖掉。立起这个标志后，账号默认只做兜底。
   */
  const conversationRoutingRestored = ref(false);

  const applyIntegrationAgentLock = (agentId: string) => {
    const normalizedAgentId = String(agentId || "").trim();
    if (!normalizedAgentId) return;
    conversationRoutingLoadSequence += 1;
    integrationAgentLockId.value = normalizedAgentId;
    config.agentId = normalizedAgentId;
    config.expertAgentId = normalizedAgentId;
    config.routingMode = "expert";
    config.overrideAgentId = "";
  };

  const pinnedAgentLabel = computed(() => {
    const agent = pinnedAgent.value;
    return String(agent?.display_name || agent?.name || urlPinnedAgentKey.value || "").trim();
  });

  /**
   * 本次页面会话锁定的智能体维度；未指定时返回空串。
   *
   * 判定依据是 `integrationAgentLockId`——URL `agent_id` 与宿主下发都会走
   * `applyIntegrationAgentLock`，用户手动切专家（switchToExpert）不会，因此它正好
   * 对应「这条页面链接/这个嵌入实例指定了谁」。
   */
  const pinnedAgentScope = (): string => {
    const agentId = String(integrationAgentLockId.value || "").trim();
    return agentId ? `${AGENT_SCOPED_STORAGE_SEGMENT}:${encodeURIComponent(agentId)}` : "";
  };

  const allowedAgents = ref<any[]>([]);
  // 智能体头像索引：吐出的候选只有「配了头像的智能体」，查不到就回落全局官方形象。
  const agentAvatarIndex = computed(() => buildAgentAvatarIndex(allowedAgents.value));

  /**
   * 气泡头像三层继承：消息自带头像（历史接口下发）→ 智能体索引 → 全局官方形象。
   * 空串由模板侧兜底为内置默认资源。
   */
  const msgAvatarSrc = (msg: Message): string =>
    resolveChatAgentAvatar(
      { agentName: msg.agentName, agentAvatarUrl: msg.agentAvatarUrl },
      agentAvatarIndex.value,
      config.agentAvatar,
    );

  const isGeneralAgentMessage = (msg: Message): boolean => {
    if (msg.agentType) return msg.agentType === "GENERAL";
    const agent = allowedAgents.value.find(
      (item: any) => item.name === msg.agentName || item.id === msg.agentName,
    );
    return agent?.agent_type === "GENERAL";
  };

  const currentExpertAgent = computed(() => {
    if (config.routingMode === "expert" && config.expertAgentId) {
      return (
        allowedAgents.value.find((a) => a.id === config.expertAgentId) ||
        (pinnedAgentId.value === config.expertAgentId ? pinnedAgent.value : null) ||
        null
      );
    }
    return null;
  });

  /** 与发消息时 agent_id 一致；用于判断是否托管引擎（RAGFlow / OpenClaw）以隐藏点赞踩 */
  const effectiveEmbedChatAgentId = computed(() => {
    if (config.routingMode === "expert" && config.expertAgentId) {
      return config.expertAgentId;
    }
    return config.overrideAgentId || config.agentId || "";
  });

  const hideEmbedLikeDislike = computed(() => {
    const id = effectiveEmbedChatAgentId.value;
    if (!id) return false;
    const ag = allowedAgents.value.find((a) => a.id === id);
    const t = ag?.engine_type;
    return t === "RAGFLOW" || t === "OPENCLAW";
  });

  /**
   * 当前生效智能体对象：模型切换开关与「已发布版本编排模型名」共用同一次查找，
   * 避免两处选中不同智能体（pinnedAgent 是 URL 深链锁定时的兜底来源）。
   */
  const effectiveChatAgent = computed(() => {
    const id = String(effectiveEmbedChatAgentId.value || "");
    if (!id) return null;
    return (
      allowedAgents.value.find((item: any) => String(item.id) === id) ||
      (pinnedAgent.value && String(pinnedAgent.value.id) === id ? pinnedAgent.value : null)
    );
  });

  const handleManageModelIssue = (issue: { code?: string } | null | undefined) => {
    const targetPath =
      issue?.code === "missing" ? "/dashboard/agent-management" : "/dashboard/system";
    if (typeof window !== "undefined" && window.self !== window.top) {
      window.open(targetPath, "_blank", "noopener");
      return;
    }
    void options.router.push({ path: targetPath });
  };

  /**
   * 当前智能体是否把检索范围钉死在绑定库上。
   *
   * 这时用户在输入框里选别的库、挂别的库附件都不会改变检索范围，
   * 需要在输入框上方常驻说明，否则用户会以为是功能坏了。
   */
  const scopeBoundOnlyAgent = computed(() => {
    const agent: any = effectiveChatAgent.value;
    if (!agent) return null;
    const mode = String(agent?.engine_config?.scope_gate || "").trim().toLowerCase();
    return mode === "bound_only" ? agent : null;
  });
  const scopeBoundAgentId = computed(() => String((scopeBoundOnlyAgent.value as any)?.id || ""));
  const scopeBoundAgentName = computed(() => {
    const agent: any = scopeBoundOnlyAgent.value;
    return String(agent?.display_name || agent?.name || "");
  });
  const scopeBoundBoundCount = computed(() => {
    const agent: any = scopeBoundOnlyAgent.value;
    if (!agent) return 0;
    const ids = agent?.agent_dataset_ids || agent?.engine_config?.dataset_ids || [];
    return Array.isArray(ids) ? ids.length : 0;
  });
  // 关闭状态按智能体记：换一个智能体重新提示，避免「关过一次就再也看不到」。
  const scopeBoundDismissedAgentId = ref<string>("");
  const showScopeBoundBanner = computed(() => {
    const agent: any = scopeBoundOnlyAgent.value;
    if (!agent) return false;
    return scopeBoundAgentId.value !== scopeBoundDismissedAgentId.value;
  });

  /**
   * 团主专家在输入框上方的说明条。
   *
   * 用户选中的智能体是团主专家时，他其实是在跟「一个团」对话：主专家会把子任务派给
   * 已发布版本调度范围里的子专家。这件事在页头和列表里只有一个小徽标，进对话后很容易
   * 忘，所以在输入框上方补一条可关闭的说明（骨架与「仅检索已绑定的知识库」一致）。
   *
   * 关闭状态按智能体记：换一个团要重新提示，避免「关过一次就再也看不到」。
   * 只在 web 端显示——移动端输入区本就窄，横幅会把消息区挤掉，顶部 TEAM 徽标已经够用。
   */
  const teamLeadAgent = computed(() => {
    const agent: any = effectiveChatAgent.value;
    if (!agent) return null;
    return agent.is_expert_team_lead === true ? agent : null;
  });
  const teamLeadAgentId = computed(() => String((teamLeadAgent.value as any)?.id || ""));
  const teamLeadName = computed(() => {
    const agent: any = teamLeadAgent.value;
    return String(agent?.team_name || agent?.display_name || agent?.name || "");
  });
  const teamLeadMemberCount = computed<number | null>(() => {
    const agent: any = teamLeadAgent.value;
    if (!agent) return null;
    const raw = agent?.team_member_count;
    // null = 未配置调度范围（全部可委派都能调），0 = 显式清空——两者语义不同，不能混成一个数
    return raw === null || raw === undefined ? null : Number(raw);
  });
  const teamLeadBannerDismissedAgentId = ref<string>("");
  const showTeamLeadBanner = computed(() => {
    if (!teamLeadAgent.value) return false;
    return teamLeadAgentId.value !== teamLeadBannerDismissedAgentId.value;
  });

  /**
   * 当前智能体是否绑定了数据集（get_dataset_schema 的 metadata_dataset_ids）。
   *
   * 与上面知识库的 scope_gate 不同：这里没有「超出即拒绝」的开关，绑定只是可见范围的
   * 上限，所以只做信息提示，关闭状态仍按智能体记。
   */
  const datasetScopeBoundCount = computed(() => {
    const count = (effectiveChatAgent.value as any)?.metadata_dataset_count;
    return typeof count === "number" && count > 0 ? count : 0;
  });

  /** 按需收集输入框「优化表达」的轻量上下文（稳定函数引用，流式生成期零重渲染）。 */
  const getEmbedPolishContext = () => {
    const agent: any = effectiveChatAgent.value;
    const recent = (options.messages.value || [])
      .filter(
        (msg: any) =>
          (msg?.role === "user" || msg?.role === "agent" || msg?.role === "assistant") &&
          !msg?.isGreeting &&
          !msg?.errorDetail &&
          String(msg?.content || "").trim(),
      )
      .slice(-6)
      .map((msg: any) => ({
        role: msg.role === "agent" ? "assistant" : msg.role,
        content: String(msg.content || ""),
      }));
    const boundOnly = datasetScopeBoundCount.value > 0;
    const scope = options.getResourceScope();
    return {
      messages: recent,
      agentName: agent?.display_name || agent?.name || "",
      agentDescription: agent?.description || "",
      // 智能体已绑定数据集时，不把会被覆盖的会话手选数据集传进优化上下文
      datasets: boundOnly
        ? []
        : (scope.datasets || [])
            .map((item: any) => item?.display_name || item?.name || "")
            .filter(Boolean),
      knowledgeBases: (scope.knowledge_bases || [])
        .map((item: any) => item?.name || "")
        .filter(Boolean),
      skills: (scope.skills || []).map((item: any) => item?.name || "").filter(Boolean),
      ignoreUnboundDatasets: boundOnly,
    };
  };
  const datasetScopeAgentId = computed(() => String((effectiveChatAgent.value as any)?.id || ""));
  const datasetScopeAgentName = computed(() => {
    const agent: any = effectiveChatAgent.value;
    return String(agent?.display_name || agent?.name || "");
  });
  const datasetScopeDismissedAgentId = ref<string>("");
  const showDatasetScopeBanner = computed(() => {
    if (datasetScopeBoundCount.value <= 0) return false;
    return datasetScopeAgentId.value !== datasetScopeDismissedAgentId.value;
  });

  /**
   * 当前生效智能体的已发布版本是否允许在输入框手动切换模型。
   * 未选择智能体、无已发布版本或历史数据未配置该字段时一律按「允许」处理。
   */
  const manualModelSwitchAllowed = computed(
    () => effectiveChatAgent.value?.allow_model_switch !== false,
  );
  /** 实际生效的模型覆盖：智能体版本禁止手动切换时忽略输入框遗留的覆盖值 */
  const effectiveOverrideModel = computed(() =>
    manualModelSwitchAllowed.value ? config.overrideModel || "" : "",
  );

  /** 专家模式（URL 锁定或手动选定）时左上角展示名 */
  const headerExpertLabel = computed(() => {
    if (isUrlAgentPinned.value && pinnedAgentLabel.value) {
      return pinnedAgentLabel.value;
    }
    if (config.routingMode === "expert" && config.expertAgentId) {
      const agent = currentExpertAgent.value;
      return String(agent?.display_name || agent?.name || config.expertAgentId || "").trim();
    }
    return "";
  });

  /**
   * 历史侧栏顶部「已锁定智能体」提示用的名称。
   *
   * 锁定后历史列表被后端按该智能体限定，侧栏必须把这件事说出来，否则用户会以为
   * 「历史怎么少了」；同时筛选面板里的智能体选择会被隐藏。
   */
  const historyPinnedAgentName = computed(() => {
    if (!pinnedAgentScope()) return "";
    const label = String(pinnedAgentLabel.value || "").trim();
    // resolveUrlPinnedAgent 成功后 pinnedAgentLabel 就是 display_name；只剩 URL slug 时
    // 说明宿主场景（没有 pinnedAgent 对象），从已加载的智能体列表按锁定 id 反查。
    if (label && label !== String(urlPinnedAgentKey.value || "").trim()) return label;
    const locked = (allowedAgents.value || []).find(
      (agent: any) => String(agent?.id || "") === integrationAgentLockId.value,
    );
    return String(
      locked?.display_name || locked?.name || label || integrationAgentLockId.value || "",
    ).trim();
  });

  const agentHasCapability = (cap: string) => {
    const lockedAgent = allowedAgents.value.find(
      (agent: any) => String(agent?.id || "") === integrationAgentLockId.value,
    );
    const caps = pinnedAgentCapabilities.value.length
      ? pinnedAgentCapabilities.value
      : Array.isArray(lockedAgent?.capabilities)
        ? lockedAgent.capabilities
        : [];
    if (!Array.isArray(caps) || caps.length === 0) return false;
    return caps.includes(cap);
  };

  const resolveUrlPinnedAgent = async (): Promise<boolean> => {
    const key = String(urlPinnedAgentKey.value || "").trim();
    if (!key) {
      urlAgentAccessError.value = null;
      pinnedAgent.value = null;
      pinnedAgentId.value = "";
      pinnedAgentCapabilities.value = [];
      return true;
    }
    try {
      const res = await axios.get(`/api/portal/agents/${encodeURIComponent(key)}/embed-access`);
      const agent = res.data;
      pinnedAgent.value = agent;
      pinnedAgentId.value = String(agent?.id || "");
      pinnedAgentCapabilities.value = Array.isArray(agent?.capabilities) ? agent.capabilities : [];
      urlAgentAccessError.value = null;
      config.agentId = pinnedAgentId.value || key;
      void options.loadWelcomeCards(config.agentId);
      applyIntegrationAgentLock(pinnedAgentId.value || key);
      return true;
    } catch (e: any) {
      const status = e?.response?.status;
      const body = e?.response?.data || {};
      const detailObj =
        body.data && typeof body.data === "object"
          ? body.data
          : body.detail && typeof body.detail === "object"
            ? body.detail
            : null;
      const code =
        detailObj?.code === "AGENT_FORBIDDEN" || status === 403
          ? "AGENT_FORBIDDEN"
          : "AGENT_NOT_FOUND";
      urlAgentAccessError.value = {
        code,
        message: String(
          detailObj?.message ||
            body.message ||
            (code === "AGENT_FORBIDDEN" ? "无权使用该智能体" : "智能体不存在或已停用"),
        ),
        agentKey: key,
        displayName: detailObj?.display_name || detailObj?.agent_name || undefined,
      };
      pinnedAgent.value = null;
      pinnedAgentId.value = "";
      pinnedAgentCapabilities.value = [];
      integrationAgentLockId.value = "";
      return false;
    }
  };

  /**
   * 外观/行为偏好的存储键。
   *
   * 这些键此前是**全局**的（`yovole_embed_theme` 等），而平台明确支持「一页嵌入多个
   * 挂件」（`instance_id` 正是为此而生）：同 tab 内的多个同源 iframe 共享 localStorage，
   * 于是 A 实例改成深色，B 实例跟着变；换一个宿主站点也继承上一个宿主的偏好。
   * 会话 ID 早就按实例分桶了，配置却漏了——这里补齐，读取时回退旧键（不丢存量偏好），
   * 写入只写新键。
   */
  const configStorageKey = (name: string): string => {
    const instanceId = options.normalizeEmbedInstanceId(config.instanceId);
    return instanceId ? `${name}:${encodeURIComponent(instanceId)}` : name;
  };

  /** 读配置项：实例键优先，未命中回退到无实例维度的历史键。 */
  const readConfigValue = (name: string): string | null => {
    try {
      const scoped = configStorageKey(name);
      const value = localStorage.getItem(scoped);
      if (value !== null) return value;
      return scoped === name ? null : localStorage.getItem(name);
    } catch {
      return null;
    }
  };

  /** 写配置项：只写实例键（读取侧已有旧键回退，不需要双写）。 */
  const writeConfigValue = (name: string, value: string): void => {
    try {
      localStorage.setItem(configStorageKey(name), value);
    } catch {
      // 隐私模式/存储被禁：偏好丢失不影响本次会话
    }
  };

  const saveRoutingSettings = () => {
    writeConfigValue("yovole_enable_multi_agent", config.enableMultiAgent ? "1" : "0");
    writeConfigValue("yovole_show_shortcuts", config.showShortcuts ? "1" : "0");
    writeConfigValue("yovole_enable_sql_plan", config.enableSqlPlan ? "1" : "0");
    writeConfigValue("yovole_override_model", config.overrideModel || "");
    // 「无人值守」仅当前会话生效，不持久化到 localStorage，
    // 防止刷新或换号后绕过二次确认直接处于无人值守模式。
    const persistedApprovalMode =
      config.approvalMode === "unattended" ? "ask" : config.approvalMode || "ask";
    writeConfigValue("yovole_approval_mode", persistedApprovalMode);
    writeConfigValue("yovole_embed_theme", config.theme || "light");
    writeConfigValue("yovole_expand_thoughts", config.expandThoughts ? "1" : "0");
    writeConfigValue("yovole_reasoning_density", config.reasoningDensity || "standard");
    writeConfigValue("yovole_grounding_block_mode", config.groundingBlockMode || "strict_buffer");
    writeConfigValue("yovole_markdown_theme", config.markdownTheme || "default");
    writeConfigValue("yovole_hide_message_border", config.hideMessageBorder ? "1" : "0");
    writeConfigValue("yovole_hide_chat_avatar", config.hideChatAvatar ? "1" : "0");
    writeConfigValue("yovole_show_generating_animation", config.showGeneratingAnimation ? "1" : "0");
  };

  const savedRoutingPreference = ref<RoutingPreference>({
    routing_mode: "auto",
    expert_agent_id: "",
    routing_configured: false,
  });

  const saveRoutingPreference = async (mode: RoutingMode, agentId = "") => {
    if (isRoutingSettingsLocked.value) return;
    const normalizedAgentId = mode === "expert" ? String(agentId || "").trim() : "";
    // 新建会话要沿用账号默认，本地缓存必须先同步，否则会拿到上一次的旧值。
    savedRoutingPreference.value = {
      routing_mode: mode,
      expert_agent_id: normalizedAgentId,
      routing_configured: true,
    };
    try {
      await axios.put("/api/portal/portal-prefs/routing", {
        routing_mode: mode,
        expert_agent_id: normalizedAgentId,
      });
    } catch (error) {
      console.error("Failed to save routing preference to Redis", error);
      options.showToast("路由偏好保存失败，请稍后重试", "error");
    }
  };

  /** 聊天作用域候选（GET /api/portal/models?scope=chat，后端已按白名单收窄；未配置白名单 = 全量） */
  const chatScopedModels = ref<AIModel[]>([]);
  /** 是否已至少成功拉取过一次模型列表（区分「加载中」与「全部停用后为空」） */
  const chatModelsLoaded = ref(false);
  /** 既有 UI 使用的候选：只保留可聊天的 llm / multimodal */
  const availableModels = ref<AIModel[]>([]);
  /** 版本开关 × 白名单候选 → 切换器可见性、候选与空态提示（设计 §4.8） */
  const chatModelSwitch = computed(() =>
    resolveChatModelSwitch({
      versionAllowsSwitch: manualModelSwitchAllowed.value,
      chatModels: availableModels.value,
    }),
  );
  /**
   * 传给 ChatInput 的候选：字段名以组件 props 的 ModelOption 为准（model_id / name / type …）。
   * 以完整 AIModel 为基底，保留思考、温度等配置。
   */
  const chatInputModelOptions = computed(() =>
    chatModelSwitch.value.options.map((option) => {
      const matched = availableModels.value.find((model) => model.model_id === option.value);
      return {
        ...(matched || { model_id: option.value, type: "" }),
        model_id: option.value,
        name: matched?.name || option.label,
      };
    }),
  );

  /** 清掉本机模型覆盖，回落到智能体默认模型（越权被拒 / 覆盖已不在候选里时调用） */
  const clearLocalModelOverride = () => {
    config.overrideModel = "";
    try {
      const scopedKey = configStorageKey("yovole_override_model");
      if (scopedKey === "yovole_override_model") {
        localStorage.removeItem("yovole_override_model");
      } else {
        // 删除实例键会回退命中无实例的历史键；写空串明确表示当前实例没有覆盖。
        writeConfigValue("yovole_override_model", "");
      }
    } catch {
      // 存储不可用时内存覆盖已清空，刷新后回落到智能体默认模型。
    }
  };

  /** 候选是否已可用于判断「残留覆盖」：模型列表与智能体信息都已到位，避免误清用户的选择 */
  const chatModelCandidatesReady = computed(() => {
    if (!chatModelsLoaded.value) return false;
    const id = String(effectiveEmbedChatAgentId.value || "");
    if (id && !effectiveChatAgent.value) return false;
    return true;
  });

  // 设计 §4.8 第 3 条：当前覆盖已不在候选里（白名单收窄、智能体切换、模型被停用）时，
  // 清掉本机覆盖并回落到智能体默认模型。只在候选就绪且切换器可见时判断：
  // 「候选 ≤1」与「并集为空」两种隐藏态交给 403 兜底，避免无声撤销用户的唯一选择。
  watch([chatModelSwitch, chatModelCandidatesReady], () => {
    if (!chatModelCandidatesReady.value || !manualModelSwitchAllowed.value) return;
    if (!chatModelSwitch.value.visible) return;
    const current = String(config.overrideModel || "");
    if (current && !chatModelSwitch.value.options.some((option) => option.value === current)) {
      clearLocalModelOverride();
    }
  });

  const handleEmbedModelSelection = (model: string) => {
    const previousModel = config.overrideModel;
    if (previousModel === model) {
      return;
    }
    config.overrideModel = model;
    thinkingEnableOverride.value = null;
    reasoningEffortOverride.value = null;
    temperatureOverride.value = null;
    saveRoutingSettings();
    if (model) {
      // 用输入框实际候选取展示名：智能体默认模型可能不在白名单候选里，但同样要显示名称
      const found = chatInputModelOptions.value.find((m) => m.model_id === model);
      const displayName = found?.name || model;
      options.showToast(`已切换模型为: ${displayName}`, "success");
    } else {
      options.showToast("已恢复为默认模型", "info");
    }
  };

  const resetEmbedThinkingOverrides = () => {
    thinkingEnableOverride.value = null;
    reasoningEffortOverride.value = null;
    temperatureOverride.value = null;
  };

  /** 读取会话自己的专家选择；无记录（data=null）时保持当前值，即账号默认。 */
  const loadConversationRouting = async (cid: string) => {
    const normalized = String(cid || "").trim();
    if (!normalized || isRoutingSettingsLocked.value) return;
    const sequence = ++conversationRoutingLoadSequence;
    try {
      const res = await axios.get(
        `/api/v1/chat/conversation/${encodeURIComponent(normalized)}/routing`,
        { headers: options.embedAuthHeaders() },
      );
      if (sequence !== conversationRoutingLoadSequence) return;
      if (options.getConversationId() !== normalized) return;
      const routing = res.data?.data;
      if (!routing) {
        // 该会话没有任何记录：按「智能委派」处理，绝不回落账号默认。
        // 账号默认会被「另一个会话里的切换」改写，回落它等于让本会话被动跟随别人。
        config.routingMode = "auto";
        config.expertAgentId = "";
      } else if (routing.routing_mode === "expert" && routing.expert_agent_id) {
        config.routingMode = "expert";
        config.expertAgentId = String(routing.expert_agent_id);
      } else {
        config.routingMode = "auto";
        config.expertAgentId = "";
      }
      // 列表已就绪时当场校正：会话记录的专家可能已被停用或收回权限，
      // 不校正就会在标题上显示一串裸 ID。
      if (
        allowedAgents.value.length > 0 &&
        config.routingMode === "expert" &&
        config.expertAgentId &&
        !allowedAgents.value.some((a: any) => a.id === config.expertAgentId)
      ) {
        config.routingMode = "auto";
        config.expertAgentId = "";
      }
      // 恢复成功：此后账号默认只做兜底，不能再覆盖该会话自己的选择。
      conversationRoutingRestored.value = true;
    } catch (e) {
      console.warn("[Routing] Failed to load conversation routing:", e);
    }
  };

  /** 写入会话自己的专家选择；失败只告警——本地切换已经生效，不打断用户。 */
  const saveConversationRouting = async (
    cid: string,
    mode: RoutingMode,
    agentId = "",
  ) => {
    const normalized = String(cid || "").trim();
    if (!normalized || isRoutingSettingsLocked.value) return;
    try {
      await axios.put(
        `/api/v1/chat/conversation/${encodeURIComponent(normalized)}/routing`,
        {
          routing_mode: mode,
          expert_agent_id: mode === "expert" ? String(agentId || "").trim() : "",
        },
        { headers: options.embedAuthHeaders() },
      );
    } catch (e) {
      console.warn("[Routing] Failed to save conversation routing:", e);
    }
  };

  const switchToAuto = () => {
    if (isRoutingSettingsLocked.value) {
      options.showToast("当前链接已锁定指定智能体，无法切换到智能委派", "warning");
      return;
    }
    conversationRoutingLoadSequence += 1;
    conversationRoutingRestored.value = true;
    config.routingMode = "auto";
    config.expertAgentId = "";
    void saveRoutingPreference("auto");
    void saveConversationRouting(options.getConversationId(), "auto");
    options.showToast("已切换为智能委派模式", "success");
  };

  const switchToExpert = (agentId: string) => {
    if (isRoutingSettingsLocked.value) {
      options.showToast("当前链接已锁定指定智能体，无法切换其他专家", "warning");
      return;
    }
    const normalizedAgentId = String(agentId || "").trim();
    if (!normalizedAgentId) return;
    conversationRoutingLoadSequence += 1;
    conversationRoutingRestored.value = true;
    config.expertAgentId = normalizedAgentId;
    config.routingMode = "expert";
    void saveRoutingPreference("expert", normalizedAgentId);
    void saveConversationRouting(options.getConversationId(), "expert", normalizedAgentId);
    // URL 深链锁定初始化时不提示，避免首屏弹出
    if (!isRoutingSettingsLocked.value) {
      const agent =
        allowedAgents.value.find((a: any) => a.id === normalizedAgentId) || pinnedAgent.value;
      const name = agent?.display_name || agent?.name || "专家";
      options.showToast(`已切换至专家：${name}`, "success");
    }
  };

  const onModeChange = (mode: string) => {
    saveRoutingSettings();
    if (mode === "auto") {
      options.showToast("已切换为智能委派模式", "success");
    }
  };

  const fetchUserPortalPreferences = async () => {
    const requestSeq = ++userPortalPreferencesRequestSeq;
    // 侧栏开关只存本机：与账号偏好无关，也不受这个请求成败影响，初始化时读一次即可。
    if (!options.getHistorySidebarRestored()) {
      options.setHistorySidebarRestored(true);
      options.restoreHistorySidebarPreference();
    }
    try {
      const res = await axios.get("/api/portal/portal-prefs");
      if (requestSeq !== userPortalPreferencesRequestSeq) return;
      const prefs = res.data?.data || {};
      if (prefs.markdown_theme) {
        config.markdownTheme = prefs.markdown_theme;
        localStorage.setItem("user_has_custom_theme", "true");
      } else {
        localStorage.removeItem("user_has_custom_theme");
      }
      if (prefs.agent_avatar) {
        config.agentAvatar = prefs.agent_avatar;
      } else {
        config.agentAvatar = "";
      }
      localStorage.removeItem("yovole_embed_agent_avatar");
      const routingMode: RoutingMode = prefs.routing_mode === "expert" ? "expert" : "auto";
      savedRoutingPreference.value = {
        routing_mode: routingMode,
        expert_agent_id: String(prefs.expert_agent_id || "").trim(),
        routing_configured: prefs.routing_configured === true,
      };
    } catch (error) {
      if (requestSeq !== userPortalPreferencesRequestSeq) return;
      console.warn("Failed to fetch user portal preferences from Redis", error);
      savedRoutingPreference.value = {
        routing_mode: "auto",
        expert_agent_id: "",
        routing_configured: false,
      };
    }
  };

  const hasCustomMessageBorderPreference = () =>
    localStorage.getItem("user_has_custom_border_preference") === "true";

  const hasFetchedAgents = ref(false);
  const isLoadingAgents = ref(false);

  const fetchAllowedAgents = async (force = false) => {
    if (hasFetchedAgents.value && !force) return;
    const requestSeq = ++allowedAgentsRequestSeq;
    isLoadingAgents.value = true;
    try {
      // 先获取用户在后端 Redis 持久化的排版与路由偏好
      await fetchUserPortalPreferences();
      if (requestSeq !== allowedAgentsRequestSeq) return;

      const res = await axios.get("/api/portal/agents/allowed");
      if (requestSeq !== allowedAgentsRequestSeq) return;
      if (res.data) {
        allowedAgents.value = res.data; // Already filtered by backend
        hasFetchedAgents.value = true;

        // 集成锁定优先于用户 Redis 偏好；普通 Embed 只应用当前用户有权限的默认智能体。
        if (!isRoutingSettingsLocked.value) {
          if (conversationRoutingRestored.value) {
            // 已按该会话自己的记录恢复过专家：账号默认只能兜底，不能反过来覆盖。
            if (config.routingMode === "expert" && config.expertAgentId) {
              // 该专家可能随后被停用/收权：列表就绪时校正一次，
              // 否则标题会显示一串裸 ID。
              const usable = res.data.some(
                (agent: any) => String(agent.id) === config.expertAgentId,
              );
              if (!usable) {
                config.routingMode = "auto";
                config.expertAgentId = "";
              }
            }
          } else {
            const saved = savedRoutingPreference.value;
            const savedAgentAllowed =
              saved.expert_agent_id &&
              res.data.some((agent: any) => String(agent.id) === saved.expert_agent_id);
            if (saved.routing_configured && saved.routing_mode === "expert" && savedAgentAllowed) {
              config.routingMode = "expert";
              config.expertAgentId = saved.expert_agent_id;
            } else {
              config.routingMode = "auto";
              config.expertAgentId = "";
            }
          }
        }

        // 自动应用当前激活智能体推荐的排版风格
        if (config.expertAgentId) {
          const currentAgent = res.data.find((a: any) => a.id === config.expertAgentId);
          const hasCustomTheme = localStorage.getItem("user_has_custom_theme") === "true";
          if (!hasCustomTheme) {
            const recommendedTheme = currentAgent?.engine_config?.default_markdown_theme;
            if (recommendedTheme) {
              config.markdownTheme = recommendedTheme;
            }
          }
          if (!hasCustomMessageBorderPreference()) {
            config.hideMessageBorder = currentAgent?.engine_config?.hide_message_border ?? true;
          }
        }

        console.log(`[LifeCycle] Successfully fetched ${res.data.length} allowed agents.`);
        void options.prefetchPortalNavigationIfEligible();
      }
    } catch (e) {
      if (requestSeq !== allowedAgentsRequestSeq) return;
      console.warn("Mention feature disabled: Cannot fetch allowed agents", e);
      hasFetchedAgents.value = false;
    } finally {
      if (requestSeq === allowedAgentsRequestSeq) isLoadingAgents.value = false;
    }
  };

  /**
   * 换身份时作废智能体目录、账号偏好、会话路由与模型列表的在途请求，
   * 并清空上一用户的模型候选；旧身份晚到的响应不能再覆盖新身份数据。
   */
  const invalidateAgentDirectoryRequests = () => {
    allowedAgentsRequestSeq += 1;
    userPortalPreferencesRequestSeq += 1;
    conversationRoutingLoadSequence += 1;
    fetchModelsSeq += 1;
    chatScopedModels.value = [];
    availableModels.value = [];
    chatModelsLoaded.value = false;
    isLoadingAgents.value = false;
  };

  /**
   * 绑定依赖后续 Composable（welcome / resourceScope / slashCommands）的 immediate watchers。
   * 必须在 EmbedChat.vue 完成对应依赖初始化后调用，避免 setup 同步期 TDZ。
   */
  const bindRoutingAgentWatchers = () => {
    // Auto-fetch agents and commands when token becomes available
    watch(
      () => config.token,
      (newToken) => {
        if (newToken) {
          console.log("[LifeCycle] Token detected/changed, re-fetching context...");
          void fetchAllowedAgents(true);
          void options.fetchSlashCommands();
          // 刷新后专家选择会先从本地恢复，此时需要在 token 到位后再读取其欢迎卡片。
          void options.loadWelcomeCards(effectiveEmbedChatAgentId.value);
          void options.loadWorkbenchHome();
        }
      },
      { immediate: true },
    );

    // 非 URL 深链的专家切换也需要同步刷新版本级欢迎卡片。
    watch(
      effectiveEmbedChatAgentId,
      (agentId) => {
        // 门户 iframe 走 Cookie 时 config.token 可能为空；欢迎页的“继续”和
        // 版本欢迎卡不能只等 token 分支，否则会一直不加载。无鉴权时请求会失败，
        // 后续 token 到位仍会由上面的 token watch 再补一次。
        void options.loadWelcomeCards(agentId);
        // 技能清单的 forbidden 标记是按 agent 作用域计算的。切专家后旧清单已失效：
        // 重置 loaded 标记，下次打开资源范围弹窗（或此刻正开着）必须按新 agent 重拉，
        // 否则会出现「A 专家禁用的技能在 B 专家里仍灰着 / A 可用的在 B 被禁却可选」。
        // 弹窗关闭时旧请求仍在飞：必须同时作废序号，否则旧响应回来还会把 loaded 置真，
        // 下次打开 B 的弹窗会误以为已加载而继续显示 A 的禁用态。
        options.invalidateResourceOptionsOnAgentChange();
      },
      { immediate: true },
    );

    // 监听当前激活的智能体变更，自动应用其配置的推荐排版风格
    watch(
      () => config.expertAgentId,
      (newAgentId) => {
        if (newAgentId && allowedAgents.value.length > 0) {
          const currentAgent = allowedAgents.value.find((a) => a.id === newAgentId);
          const hasCustomTheme = localStorage.getItem("user_has_custom_theme") === "true";
          if (!hasCustomTheme) {
            const recommendedTheme = currentAgent?.engine_config?.default_markdown_theme;
            if (recommendedTheme) {
              config.markdownTheme = recommendedTheme;
            } else {
              config.markdownTheme = "default";
            }
          }
          if (!hasCustomMessageBorderPreference()) {
            config.hideMessageBorder = currentAgent?.engine_config?.hide_message_border ?? true;
          }
        }
      },
      { immediate: true },
    );
  };

  const handleSwitchMode = (agent: any) => {
    if (isRoutingSettingsLocked.value) {
      options.showToast("当前链接已锁定指定智能体，无法切换其他专家", "warning");
      return;
    }
    config.overrideAgentId = "";
    switchToExpert(agent.id);
  };

  const listDataQueryAgents = () => {
    return allowedAgents.value.filter((agent: any) => {
      const capabilities = Array.isArray(agent?.capabilities) ? agent.capabilities : [];
      if (capabilities.includes("data_query")) return true;
      const label = `${agent?.name || ""} ${agent?.display_name || ""} ${agent?.description || ""}`;
      return /数据查询|ChatBI|DataQuery/i.test(label);
    });
  };

  /** 仅当恰好 1 个查数智能体时返回，多个则不自动锁定 */
  const findUniqueDataQueryAgent = () => {
    const matches = listDataQueryAgents();
    return matches.length === 1 ? matches[0] : undefined;
  };

  const hasDataQueryAgent = () => listDataQueryAgents().length > 0;

  /** ChatBI「继续分析」等追问：本轮强制走查数智能体，避免自动路由到主助手 */
  const forceDataQueryAgentOnce = ref(false);
  const resolvePreferredDataQueryAgentId = () => {
    const unique = findUniqueDataQueryAgent();
    if (unique?.id) return String(unique.id);
    const first = listDataQueryAgents()[0];
    return first?.id ? String(first.id) : "";
  };

  const armDataQueryAgentForFollowup = () => {
    if (isRoutingSettingsLocked.value) return false;
    const agentId = resolvePreferredDataQueryAgentId();
    if (!agentId) {
      options.showToast("未找到可用的数据查询智能体，无法继续可视化分析", "warning");
      return false;
    }
    forceDataQueryAgentOnce.value = true;
    return true;
  };

  const handleChatBIContinueSelect = (query: string) => {
    if (!armDataQueryAgentForFollowup()) return;
    void options.onQuickQuestion(query);
  };

  /** 知识库问答专家候选（capability 或名称命中） */
  const listKnowledgeExpertAgents = () => {
    return allowedAgents.value.filter((a: any) => {
      const capabilities = Array.isArray(a?.capabilities) ? a.capabilities : [];
      if (capabilities.includes("knowledge_base")) return true;
      const name = String(a?.name || "").toLowerCase();
      const label = String(a?.display_name || "");
      return (
        name === "knowledge-base" ||
        name.includes("knowledge") ||
        label.includes("知识库")
      );
    });
  };

  /** 仅当恰好 1 个知识库智能体时返回，多个则不自动锁定 */
  const resolveKnowledgeExpertAgent = () => {
    const matches = listKnowledgeExpertAgents();
    return matches.length === 1 ? matches[0] : undefined;
  };

  const buildKnowledgeBaseAttachmentHint = (datasetIdLine: string) => {
    const expert = resolveKnowledgeExpertAgent();
    const expertHint = expert
      ? `本次为知识库查询，须优先由知识库专家「${expert.display_name || expert.name}」处理（agent_name: ${expert.name}，agent_id: ${expert.id}）；自动路由时必须选择该专家，不得分发给 ChatBI、运维或其他专家。`
      : `本次为知识库查询，须优先选择知识库专家（agent_name: knowledge-base）；自动路由时不得分发给 ChatBI、运维或其他专家。`;

    return `${expertHint}\n\n【必须执行】${datasetIdLine}`;
  };

  const buildDatasetAttachmentHint = (datasetIdLine: string) => {
    const expert = findUniqueDataQueryAgent();
    const expertHint = expert
      ? `本次为数据查询与分析，须优先由数据查询专家「${expert.display_name || expert.name}」（agent_name: ${expert.name}，agent_id: ${expert.id}）处理；自动路由时必须选择该专家，不得分发给主助手或其他专家。`
      : `本次为数据查询与分析，须优先选择具有数据查询能力的专家智能体处理；自动路由时不得分发给其他无关专家。`;

    return `${expertHint}\n\n【必须执行】${datasetIdLine}`;
  };

  const fetchModels = async () => {
    const seq = ++fetchModelsSeq;
    try {
      // 聊天场景走 scope=chat：非管理员按模型白名单收窄（未配置白名单 = 全量，行为与今天一致）
      const res = await modelApi.listAvailableForChat();
      if (seq !== fetchModelsSeq) return;
      if (res.data) {
        const prevOverride = String(config.overrideModel || "").trim();
        chatScopedModels.value = res.data.filter((m) => m.is_active);
        availableModels.value = chatScopedModels.value.filter(
          (m) => m.type === "llm" || m.type === "multimodal",
        );
        chatModelsLoaded.value = true;
        // 实时刷新时若此前选中的覆盖模型刚刚被停用/移除，立即清理或提醒用户，避免继续展示失效选择
        if (
          prevOverride &&
          manualModelSwitchAllowed.value &&
          !availableModels.value.some((m) => m.model_id === prevOverride)
        ) {
          if (availableModels.value.length > 0) {
            clearLocalModelOverride();
            options.showToast(
              `已选模型「${prevOverride}」已停用或不可用，已恢复为默认模型`,
              "warning",
            );
          }
        }
      }
    } catch (e) {
      console.error("Failed to fetch models", e);
    }
  };

  let lastHealthRefreshAt = 0;
  const refreshPinnedAgentHealth = async () => {
    const key = String(urlPinnedAgentKey.value || "").trim();
    if (!key) return;
    try {
      const res = await axios.get(`/api/portal/agents/${encodeURIComponent(key)}/embed-access`);
      if (res.data) {
        pinnedAgent.value = res.data;
      }
    } catch {
      // 静默忽略，避免打断当前会话
    }
  };

  /** 点开模型下拉或切回页面时，实时同步模型启用状态与智能体模型健康态 */
  const refreshChatModelAndAgentHealth = (force = false) => {
    const now = Date.now();
    if (!force && now - lastHealthRefreshAt < 3000) return;
    lastHealthRefreshAt = now;
    void fetchModels();
    void fetchAllowedAgents(true);
    if (urlPinnedAgentKey.value) {
      void refreshPinnedAgentHealth();
    }
  };

  onUnmounted(() => {
    conversationRoutingLoadSequence += 1;
    fetchModelsSeq += 1;
    allowedAgentsRequestSeq += 1;
    userPortalPreferencesRequestSeq += 1;
  });

  return {
    thinkingEnableOverride,
    reasoningEffortOverride,
    temperatureOverride,
    imageSizeOverride,
    urlPinnedAgentKey,
    integrationAgentLockId,
    pinnedAgent,
    pinnedAgentId,
    pinnedAgentCapabilities,
    urlAgentAccessError,
    isUrlAgentPinned,
    isRoutingSettingsLocked,
    applyIntegrationAgentLock,
    pinnedAgentLabel,
    pinnedAgentScope,
    allowedAgents,
    agentAvatarIndex,
    msgAvatarSrc,
    isGeneralAgentMessage,
    currentExpertAgent,
    effectiveEmbedChatAgentId,
    hideEmbedLikeDislike,
    effectiveChatAgent,
    handleManageModelIssue,
    scopeBoundOnlyAgent,
    scopeBoundAgentId,
    scopeBoundAgentName,
    scopeBoundBoundCount,
    scopeBoundDismissedAgentId,
    showScopeBoundBanner,
    teamLeadAgent,
    teamLeadAgentId,
    teamLeadName,
    teamLeadMemberCount,
    teamLeadBannerDismissedAgentId,
    showTeamLeadBanner,
    datasetScopeBoundCount,
    getEmbedPolishContext,
    datasetScopeAgentId,
    datasetScopeAgentName,
    datasetScopeDismissedAgentId,
    showDatasetScopeBanner,
    manualModelSwitchAllowed,
    effectiveOverrideModel,
    headerExpertLabel,
    historyPinnedAgentName,
    agentHasCapability,
    resolveUrlPinnedAgent,
    configStorageKey,
    readConfigValue,
    writeConfigValue,
    saveRoutingSettings,
    savedRoutingPreference,
    saveRoutingPreference,
    chatScopedModels,
    chatModelsLoaded,
    availableModels,
    chatModelSwitch,
    chatInputModelOptions,
    clearLocalModelOverride,
    chatModelCandidatesReady,
    handleEmbedModelSelection,
    resetEmbedThinkingOverrides,
    conversationRoutingRestored,
    loadConversationRouting,
    saveConversationRouting,
    switchToAuto,
    switchToExpert,
    onModeChange,
    fetchUserPortalPreferences,
    hasCustomMessageBorderPreference,
    hasFetchedAgents,
    isLoadingAgents,
    fetchAllowedAgents,
    invalidateAgentDirectoryRequests,
    bindRoutingAgentWatchers,
    handleSwitchMode,
    listDataQueryAgents,
    findUniqueDataQueryAgent,
    hasDataQueryAgent,
    forceDataQueryAgentOnce,
    resolvePreferredDataQueryAgentId,
    armDataQueryAgentForFollowup,
    handleChatBIContinueSelect,
    listKnowledgeExpertAgents,
    resolveKnowledgeExpertAgent,
    buildKnowledgeBaseAttachmentHint,
    buildDatasetAttachmentHint,
    fetchModels,
    refreshPinnedAgentHealth,
    refreshChatModelAndAgentHealth,
  };
}
