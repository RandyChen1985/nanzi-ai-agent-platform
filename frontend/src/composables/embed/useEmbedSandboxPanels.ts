import { computed, onUnmounted, reactive, ref, watch, type Ref } from "vue";
import { artifactApi } from "@/api/artifact";
import { useMySandboxes } from "@/composables/chat/useMySandboxes";
import { resolveGeneratedFileHref } from "@/utils/generatedFileUrl";
import type { SkillCreatedInfo } from "@/utils/skillCreated";
import type { MessageImageUsage } from "@/utils/tokenFormat";
import type { ToastType } from "@/composables/useToast";
import type { Message } from "@/types/embedChat";

const readStoredBoolean = (key: string, defaultWhenUnset: boolean) => {
  const stored = localStorage.getItem(key);
  if (stored === "1") return true;
  if (stored === "0") return false;
  return defaultWhenUnset;
};

export interface UseEmbedSandboxPanelsOptions {
  config: {
    instanceId: string;
  };
  messages: Ref<Message[]>;
  conversationId: Ref<string>;
  chatInputRef: Ref<any>;
  isProcessing: Ref<boolean>;
  remoteRunBusy: Ref<boolean>;
  sandboxBackend: Ref<any>;
  sandboxWorkspaceInstanceId: Ref<string | null>;
  sandboxWorkspaceStatus: Ref<string>;
  isSandboxWorkspacePolicy: Ref<boolean>;
  getSkillCreatedInfo: () => SkillCreatedInfo | null;
  clearSkillCreatedInfo: () => void;
  embedAuthHeaders: () => Record<string, string> | undefined;
  showToast: (message: string, type?: ToastType, duration?: number) => number;
  handleGeneratedFilePreview: (payload: { url: string; name: string }) => Promise<boolean>;
  openDockerTerminal: () => void;
  sendSandboxHealthReport: () => void;
  restartSandboxWorkspace: () => void;
}

export function useEmbedSandboxPanels(options: UseEmbedSandboxPanelsOptions) {
  // --- 工作区、我的产物、可复用结果抽屉 ---
  const showWorkspaceDrawer = ref(false);
  const showMyArtifactsDrawer = ref(false);
  const myArtifactsInitialTab = ref<"files" | "reusable">("files");
  const selectedReusableResultId = ref<string | null>(null);
  const focusedReusableResultId = ref<string | null>(null);
  const focusedOutputTraceId = ref<string | null>(null);
  const reusedReusableResultId = ref<string | null>(null);

  const workspaceKeepOpenOnSelect = ref(
    readStoredBoolean(
      "embed_workspace_keep_open",
      typeof window !== "undefined" && !window.matchMedia("(max-width: 639px)").matches,
    ),
  );
  watch(workspaceKeepOpenOnSelect, (val) => {
    localStorage.setItem("embed_workspace_keep_open", val ? "1" : "0");
  });

  const workspacePinned = ref(
    typeof window !== "undefined" &&
      !window.matchMedia("(max-width: 639px)").matches &&
      readStoredBoolean("embed_workspace_pinned", true),
  );
  watch(workspacePinned, (val) => {
    // 窄屏下抽屉会强制取消钉住，属于临时状态，不覆盖桌面端的钉住偏好
    if (window.matchMedia("(max-width: 639px)").matches) return;
    localStorage.setItem("embed_workspace_pinned", val ? "1" : "0");
  });

  /** 桌面端打开工作空间时强制钉住；用户仍可手动取消钉住 */
  const openWorkspaceDrawer = () => {
    if (!window.matchMedia("(max-width: 639px)").matches) {
      workspacePinned.value = true;
    }
    showWorkspaceDrawer.value = true;
  };

  const toggleWorkspaceDrawer = () => {
    if (showWorkspaceDrawer.value) {
      showWorkspaceDrawer.value = false;
      return;
    }
    openWorkspaceDrawer();
  };

  const toggleMyArtifactsDrawer = () => {
    if (!showMyArtifactsDrawer.value) {
      myArtifactsInitialTab.value = "files";
      focusedReusableResultId.value = null;
      focusedOutputTraceId.value = null;
    }
    showMyArtifactsDrawer.value = !showMyArtifactsDrawer.value;
  };

  const openReusableResults = (
    resultId?: string | null,
    traceId?: string | null,
    status?: string | null,
  ) => {
    myArtifactsInitialTab.value = "reusable";
    focusedReusableResultId.value = resultId || null;
    focusedOutputTraceId.value = traceId || null;
    reusedReusableResultId.value = status === "reused" && resultId ? resultId : null;
    showMyArtifactsDrawer.value = true;
  };

  const openMessageArtifacts = (traceId?: string | null) => {
    myArtifactsInitialTab.value = "files";
    focusedReusableResultId.value = null;
    focusedOutputTraceId.value = traceId || null;
    reusedReusableResultId.value = null;
    showMyArtifactsDrawer.value = true;
  };

  /**
   * 「我的产出」抽屉里的预览动作。
   *
   * 产物地址必须先用 resolveGeneratedFileHref 绑到当前页面 Host：跨站嵌入时
   * download_url 里是配置的 APP_PUBLIC_URL，当相对路径用会打到宿主域而 404。
   * 画布状态归 useWorkspaceCanvas，抽屉只 emit 意图。
   *
   * 画布是右侧钉住，所以预览成功后要收起抽屉（否则两者在同一侧互挤）；
   * 但**失败时不收**——取内容 404 或网络错误时保住抽屉，用户还能改点「下载」。
   */
  const previewArtifactInCanvas = async (item: { download_url: string; filename: string }) => {
    const opened = await options.handleGeneratedFilePreview({
      url: resolveGeneratedFileHref(item.download_url),
      name: item.filename,
    });
    if (opened) showMyArtifactsDrawer.value = false;
  };

  /**
   * 消息正文里的产物链接预览。
   *
   * 与抽屉走**同一条链路**（`handleGeneratedFilePreview`：绑当前 Host → 按扩展名取内容或
   * 直接用 URL → 右侧钉住画布），差别只在于正文点击时抽屉没开，不需要收起。
   */
  const previewGeneratedFileInCanvas = (payload: { url: string; name: string }) => {
    void options.handleGeneratedFilePreview({
      url: resolveGeneratedFileHref(payload.url),
      name: payload.name,
    });
  };

  const selectReusableResult = (result: { result_id: string; origin_name?: string }) => {
    selectedReusableResultId.value = result.result_id;
    focusedReusableResultId.value = result.result_id;
    showMyArtifactsDrawer.value = false;
    options.showToast(
      `已选择${result.origin_name ? `「${result.origin_name}」` : "该结果"}，下一轮将优先复用`,
      "success",
    );
  };

  // --- 记忆抽屉与技能挂载 ---
  const showMemoryDrawer = ref(false);

  const memoryKeepOpenOnSelect = ref(
    readStoredBoolean(
      "embed_memory_keep_open",
      typeof window !== "undefined" && !window.matchMedia("(max-width: 639px)").matches,
    ),
  );
  watch(memoryKeepOpenOnSelect, (val) => {
    localStorage.setItem("embed_memory_keep_open", val ? "1" : "0");
  });

  const memoryPinned = ref(
    typeof window !== "undefined" &&
      !window.matchMedia("(max-width: 639px)").matches &&
      readStoredBoolean("embed_memory_pinned", false),
  );
  watch(memoryPinned, (val) => {
    localStorage.setItem("embed_memory_pinned", val ? "1" : "0");
  });

  const attachedMemoryConversationIds = computed(() => {
    const memFile = options.chatInputRef.value?.uploadedFiles?.find((f: any) => f.type === "memory");
    return memFile?.url ? String(memFile.url) : "";
  });

  const handleSelectSkill = (skill: any) => {
    if (!options.chatInputRef.value) return;
    const scope = skill.scope === "personal" ? "personal" : "global";
    options.chatInputRef.value.uploadedFiles.push({
      type: "skill",
      url: skill.id,
      filename: `${skill.name} (技能)`,
      size: 0,
      ext: "skill",
      scope,
      skillMeta: {
        id: skill.id,
        name: skill.name,
        description: skill.description || "",
        scope,
      },
    });
  };

  const mountCreatedSkill = () => {
    const info = options.getSkillCreatedInfo();
    if (!info) return;
    handleSelectSkill({
      id: info.skill_id,
      name: info.name,
      description: "",
      scope: info.scope,
    });
    options.clearSkillCreatedInfo();
  };

  const openMemorySelector = () => {
    showMemoryDrawer.value = true;
  };

  const handleMemoryMount = (memory: {
    conversation_id: string;
    summary: string;
    last_active?: number;
  }) => {
    if (!options.chatInputRef.value) return;
    const files = options.chatInputRef.value.uploadedFiles || [];
    const memFile = files.find((f: any) => f.type === "memory");
    const existingIds = memFile?.url
      ? String(memFile.url)
          .split(",")
          .map((id) => id.trim())
          .filter(Boolean)
      : [];
    if (existingIds.includes(memory.conversation_id)) return;
    const existingMeta = memFile?.memoryMeta || [];
    const newIds = [...existingIds, memory.conversation_id];
    const newMeta = [
      ...existingMeta,
      {
        conversation_id: memory.conversation_id,
        summary: memory.summary,
        last_active: memory.last_active,
      },
    ];
    options.chatInputRef.value.uploadedFiles = files.filter((f: any) => f.type !== "memory");
    options.chatInputRef.value.uploadedFiles.push({
      type: "memory",
      url: newIds.join(","),
      filename: `已选择 ${newIds.length} 条记忆记录`,
      size: 0,
      ext: "memory",
      memoryMeta: newMeta,
    });
  };

  const handleMemoryCleared = (payload: { conversationIds: string[]; all?: boolean }) => {
    if (!options.chatInputRef.value) return;
    const files = options.chatInputRef.value.uploadedFiles || [];
    const memFile = files.find((f: any) => f.type === "memory");
    if (!memFile?.url) return;
    if (payload.all) {
      options.chatInputRef.value.uploadedFiles = files.filter((f: any) => f.type !== "memory");
      return;
    }
    const remainingIds = String(memFile.url)
      .split(",")
      .map((id) => id.trim())
      .filter((id) => id && !payload.conversationIds.includes(id));
    const remainingMeta = (memFile.memoryMeta || []).filter(
      (m: { conversation_id: string }) => !payload.conversationIds.includes(m.conversation_id),
    );
    options.chatInputRef.value.uploadedFiles = files.filter((f: any) => f.type !== "memory");
    if (remainingIds.length > 0) {
      options.chatInputRef.value.uploadedFiles.push({
        ...memFile,
        url: remainingIds.join(","),
        filename: `已选择 ${remainingIds.length} 条记忆记录`,
        memoryMeta: remainingMeta,
      });
    }
  };

  // --- 模型调用统计弹窗状态 ---
  const showStatsModal = ref(false);
  const loadingStats = ref(false);
  const currentStats = ref<any[]>([]);
  /** 打开明细弹窗时对应消息的图片消耗，随 currentStats 一起切换。 */
  const currentImageUsage = ref<MessageImageUsage | null>(null);
  const expandedStats = ref<Record<string, boolean>>({});

  const toggleStatExpand = (callIndex: number) => {
    expandedStats.value[callIndex] = !expandedStats.value[callIndex];
  };

  watch(showStatsModal, (newVal) => {
    if (!newVal) {
      expandedStats.value = {};
    }
  });

  // --- 可复用结果、产物计数与空会话短路缓存 ---
  const reusableResultCountByTrace = ref<Record<string, number>>({});
  const currentMessageReusableCount = (msg: Message): number => {
    const status = msg.reusableResultStatus?.status;
    const traceResultCount = msg.trace_id ? reusableResultCountByTrace.value[msg.trace_id] || 0 : 0;
    return Math.max(traceResultCount, msg.hasDataOutput || (Boolean(msg.reusableResultStatus?.resultId) && (status === "saved" || status === "reused")) ? 1 : 0);
  };

  const artifactCountByTrace = ref<Record<string, number>>({});
  const artifactCount = (traceId: string): number => artifactCountByTrace.value[traceId] || 0;
  const conversationReusableResultCount = ref(0);

  /**
   * 已知空会话集合：新建会话或归属校验确认尚无轮次与记忆时，其可复用结果与
   * 产物数量必然为 0，直接跳过 /reusable-results 与 /artifacts/counts 无效查询，避免竞态 404。
   */
  const knownEmptyConversationIds = reactive(new Set<string>());
  const markKnownEmptyConversation = (cid?: string | null) => {
    const normalized = String(cid || "").trim();
    if (!normalized) return;
    if (knownEmptyConversationIds.size >= 32) {
      for (const id of Array.from(knownEmptyConversationIds)) {
        if (id !== options.conversationId.value) knownEmptyConversationIds.delete(id);
      }
    }
    knownEmptyConversationIds.add(normalized);
  };
  const clearKnownEmptyConversation = (cid?: string | null) => {
    const normalized = String(cid || "").trim();
    if (normalized) knownEmptyConversationIds.delete(normalized);
  };
  const isKnownEmptyConversation = (cid?: string | null): boolean => {
    const normalized = String(cid || "").trim();
    return Boolean(
      normalized &&
        knownEmptyConversationIds.has(normalized) &&
        options.messages.value.length === 0,
    );
  };

  /** 会话内是否存在可复用结果；只用于入口可用性，不改变当前消息角标口径。 */
  const hasConversationReusableResult = computed(() =>
    Boolean(
      conversationReusableResultCount.value > 0 ||
        options.messages.value.some((msg) => currentMessageReusableCount(msg) > 0),
    ),
  );
  /** 会话内是否存在文件产物；只用于入口可用性，不改变当前消息角标口径。 */
  const hasConversationArtifact = computed(() =>
    Object.values(artifactCountByTrace.value).some((count) => count > 0),
  );
  /** 会话内文件产物总数；用于弹出菜单右侧的会话总数，不改变当前消息角标口径。 */
  const conversationArtifactCount = computed(() =>
    Object.values(artifactCountByTrace.value).reduce((total, count) => total + count, 0),
  );
  /** “数据 / 文件”入口按整个会话的产出物判断是否可用。 */
  const hasConversationDataFile = computed(() =>
    Boolean(
      hasConversationReusableResult.value ||
        hasConversationArtifact.value ||
        options.messages.value.some((msg) => Boolean(msg.hasDataOutput)),
    ),
  );

  let reusableLoadSeq = 0;
  let artifactLoadSeq = 0;

  /** 拉取本会话可复用结果数量，保证刷新后入口仍能展示正确的查看项。 */
  const loadReusableResultAvailability = async () => {
    const seq = ++reusableLoadSeq;
    const cid = options.conversationId.value;
    if (!cid || isKnownEmptyConversation(cid)) {
      conversationReusableResultCount.value = 0;
      reusableResultCountByTrace.value = {};
      return;
    }
    try {
      const res = await artifactApi.reusableResults(cid, options.config.instanceId);
      if (seq !== reusableLoadSeq || options.conversationId.value !== cid) return;
      const items = res.data?.data?.items ?? [];
      const counts: Record<string, number> = {};
      for (const item of items) {
        const traceId = String(item.trace_id || "").trim();
        if (traceId) counts[traceId] = (counts[traceId] || 0) + 1;
      }
      conversationReusableResultCount.value = items.length;
      reusableResultCountByTrace.value = counts;
    } catch (e) {
      console.warn("[ReusableResults] 拉取会话结果数量失败", e);
      if (seq === reusableLoadSeq && options.conversationId.value === cid) {
        conversationReusableResultCount.value = 0;
        reusableResultCountByTrace.value = {};
      }
    }
  };

  /** 拉取本会话各 trace_id 的产物数量（新会话/切会话/流式结束有新增产物时调用） */
  const loadArtifactCounts = async () => {
    const seq = ++artifactLoadSeq;
    const cid = options.conversationId.value;
    if (!cid || isKnownEmptyConversation(cid)) {
      artifactCountByTrace.value = {};
      return;
    }
    try {
      const res = await artifactApi.countsByTrace(cid);
      // 仅在请求仍为最新且会话未切换时写入，避免旧响应覆盖新计数
      if (seq !== artifactLoadSeq || options.conversationId.value !== cid) return;
      artifactCountByTrace.value = res.data?.data?.counts ?? {};
    } catch (e) {
      console.warn("[Artifacts] 拉取产物数量失败", e);
      if (seq === artifactLoadSeq && options.conversationId.value === cid) {
        artifactCountByTrace.value = {};
      }
    }
  };

  // 会话切换 / 首次挂载 → 刷新产物数量
  watch(options.conversationId, () => {
    reusableLoadSeq += 1;
    artifactLoadSeq += 1;
    selectedReusableResultId.value = null;
    focusedReusableResultId.value = null;
    focusedOutputTraceId.value = null;
    reusedReusableResultId.value = null;
    artifactCountByTrace.value = {};
    reusableResultCountByTrace.value = {};
    conversationReusableResultCount.value = 0;
    void loadReusableResultAvailability();
    void loadArtifactCounts();
  });

  onUnmounted(() => {
    reusableLoadSeq += 1;
    artifactLoadSeq += 1;
  });

  // --- 我的沙箱（用户侧多沙箱治理） ---
  const showMySandboxes = ref(false);
  const {
    count: mySandboxCount,
    snapshot: mySandboxesSnapshot,
    refreshCount: refreshMySandboxCountRaw,
    applyCount: applyMySandboxCount,
    resetMySandboxes,
  } = useMySandboxes({
    authHeaders: options.embedAuthHeaders,
    showToast: options.showToast,
  });

  const refreshMySandboxCount = () => {
    void refreshMySandboxCountRaw({
      backend: options.sandboxBackend.value,
      currentInstanceId: options.sandboxWorkspaceInstanceId.value,
    });
  };

  // 换会话就等于换了「当前那台」，旧计数与旧列表都不再成立
  watch(options.conversationId, () => {
    resetMySandboxes();
    showMySandboxes.value = false;
  });

  // 沙箱状态一变（拉起 / 被停止关机 / 失败），入口胶囊上的台数就不再可信。
  watch(options.sandboxWorkspaceStatus, (status) => {
    if (!options.isSandboxWorkspacePolicy.value) return;
    if (status !== "running" && status !== "idle" && status !== "error") return;
    // 还没查过台数时不必为「可能存在入口」先扫一遍容器列表：等用户真的展开面板再拉
    if (!mySandboxesSnapshot.value) return;
    void refreshMySandboxCountRaw({
      backend: options.sandboxBackend.value,
      currentInstanceId: options.sandboxWorkspaceInstanceId.value,
      force: true,
    });
  });

  /**
   * 弹层里「当前会话那台」的动作交给既有链路：终端 / 体检 / 重启都在
   * useSandboxWorkspace 里，弹层不重复实现（它只管其余沙箱的停止与重启）。
   */
  const handleMySandboxCurrentAction = (action: "terminal" | "health" | "restart") => {
    // 「体检」本质是发一条消息，生成中会被 sendSandboxHealthReport 静默 return；
    // 弹层已经关了、什么都没发生会让人以为按钮坏了，所以先在这里挡住并说明原因
    if (action === "health" && (options.isProcessing.value || options.remoteRunBusy.value)) {
      options.showToast("当前正在生成回复，等这一轮结束再做沙箱体检", "warning");
      return;
    }
    showMySandboxes.value = false;
    if (action === "terminal") options.openDockerTerminal();
    else if (action === "health") options.sendSandboxHealthReport();
    else options.restartSandboxWorkspace();
  };

  /** 换身份时关闭属于上一位用户的抽屉并清空统计/沙箱/空会话缓存。 */
  const resetSandboxPanelsForIdentityChange = () => {
    reusableLoadSeq += 1;
    artifactLoadSeq += 1;
    showWorkspaceDrawer.value = false;
    showMyArtifactsDrawer.value = false;
    showMemoryDrawer.value = false;
    showStatsModal.value = false;
    showMySandboxes.value = false;
    currentStats.value = [];
    currentImageUsage.value = null;
    expandedStats.value = {};
    selectedReusableResultId.value = null;
    focusedReusableResultId.value = null;
    focusedOutputTraceId.value = null;
    reusedReusableResultId.value = null;
    knownEmptyConversationIds.clear();
    conversationReusableResultCount.value = 0;
    reusableResultCountByTrace.value = {};
    artifactCountByTrace.value = {};
    resetMySandboxes();
  };

  return {
    showWorkspaceDrawer,
    showMyArtifactsDrawer,
    myArtifactsInitialTab,
    selectedReusableResultId,
    focusedReusableResultId,
    focusedOutputTraceId,
    reusedReusableResultId,
    workspaceKeepOpenOnSelect,
    workspacePinned,
    openWorkspaceDrawer,
    toggleWorkspaceDrawer,
    toggleMyArtifactsDrawer,
    openReusableResults,
    openMessageArtifacts,
    previewArtifactInCanvas,
    previewGeneratedFileInCanvas,
    selectReusableResult,
    showMemoryDrawer,
    memoryKeepOpenOnSelect,
    memoryPinned,
    attachedMemoryConversationIds,
    handleSelectSkill,
    mountCreatedSkill,
    openMemorySelector,
    handleMemoryMount,
    handleMemoryCleared,
    showStatsModal,
    loadingStats,
    currentStats,
    currentImageUsage,
    expandedStats,
    toggleStatExpand,
    reusableResultCountByTrace,
    currentMessageReusableCount,
    artifactCountByTrace,
    artifactCount,
    conversationReusableResultCount,
    markKnownEmptyConversation,
    clearKnownEmptyConversation,
    isKnownEmptyConversation,
    hasConversationReusableResult,
    hasConversationArtifact,
    conversationArtifactCount,
    hasConversationDataFile,
    loadReusableResultAvailability,
    loadArtifactCounts,
    showMySandboxes,
    mySandboxCount,
    mySandboxesSnapshot,
    refreshMySandboxCount,
    applyMySandboxCount,
    resetMySandboxes,
    resetSandboxPanelsForIdentityChange,
    handleMySandboxCurrentAction,
  };
}
