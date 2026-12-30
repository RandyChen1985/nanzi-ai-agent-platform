import { computed, nextTick, ref, watch, type Ref } from "vue";
import axios from "@/utils/axios";
import {
  DEFAULT_HISTORY_FILTERS,
  buildHistoryFilterParams,
  isDefaultHistoryFilters,
  type ChatHistoryFilters,
} from "@/composables/chat/useHistoryFilters";
import {
  mergePendingHistoryItem,
  resolvePendingHistoryItem,
  splitHistoryByPin,
} from "@/composables/chat/useChatHistoryGroups";
import { usePinnedConversations } from "@/composables/chat/usePinnedConversations";
import { shouldRebindReplayOnConversationSwitch } from "@/utils/conversationStreamReplay";
import { downloadMarkdownFile } from "@/utils/chatSessionExport";
import type { ToastType } from "@/composables/useToast";
import type { Message } from "@/types/embedChat";

export interface UseEmbedHistoryOptions {
  config: {
    token: string;
    agentId: string;
  };
  messages: Ref<Message[]>;
  conversationId: Ref<string>;
  userInput: Ref<string>;
  showHistorySidebar: Ref<boolean>;
  allowedAgents: Ref<any[]>;
  pendingHistoryAnchor: Ref<Date>;
  urlPinnedAgentKey: Ref<string>;
  pinnedAgentId: Ref<string>;
  getHasPermission: () => boolean;
  getIsMobile: () => boolean;
  pinnedAgentScope: () => string;
  embedAuthHeaders: () => Record<string, string> | undefined;
  showToast: (message: string, type?: ToastType, duration?: number) => number;
  removeToast: (id: number) => void;
  scrollToBottom: (force?: boolean) => void;
  settleInitialScroll: () => void;
  discardClearUndo: () => void;
  checkConversationAdoption: (
    cid: string,
    signal?: AbortSignal,
  ) => Promise<"adoptable" | "foreign" | "unknown">;
  readStoredConversationId: () => string;
  clearStoredConversationId: () => void;
  finalizeConversationInBackground: (cid: string) => void;
  resetEmbedThinkingOverrides: () => void;
  getActiveStreamDraftConversationId: () => string | undefined;
  markSuppressRunTerminalSyncForConversationSwitch: () => void;
  resetConversationScopedState: () => void;
  persistConversationId: (cid: string) => void;
  updateActiveConversationOnServer: (cid: string) => void;
  loadConversationRouting: (cid: string) => Promise<void> | void;
  resetConversationHistoryPagination: () => void;
  beginThreadSkeleton: (options?: { force?: boolean }) => number;
  finishThreadSkeleton: (token: number) => void;
  fetchConversationHistory: (isLoadMore?: boolean) => Promise<"loaded" | "failed" | "superseded" | boolean | void>;
  restoreEmbedStreamSnapshot: () => Promise<void> | void;
  generateNewConversation: () => void;
  resetSession: () => Promise<void> | void;
}

export function useEmbedHistory(options: UseEmbedHistoryOptions) {
  const historyList = ref<any[]>([]);
  /**
   * 历史接口是否成功返回过至少一次。
   *
   * 「当前会话临时条目」必须挂在这个闸门后面：首屏还没拿到历史时插入，会先闪一条
   * 随后被接口数据替换的假条目。
   */
  const historyLoadedOnce = ref(false);
  const historyPage = ref(1);
  const historyHasMore = ref(true);
  const loadingHistory = ref(false);
  const loadingMoreHistory = ref(false);
  const historyKeyword = ref("");

  // --- History Filters ---
  const historyFilters = ref<ChatHistoryFilters>({ ...DEFAULT_HISTORY_FILTERS });
  let suppressHistoryFilterWatchSeq = 0;

  const resetHistoryFilters = (resetOptions?: { silent?: boolean }) => {
    clearHistoryFilterDebounce();
    if (resetOptions?.silent) {
      const suppressToken = ++suppressHistoryFilterWatchSeq;
      historyFilters.value = { ...DEFAULT_HISTORY_FILTERS };
      void nextTick(() => {
        if (suppressToken === suppressHistoryFilterWatchSeq) {
          suppressHistoryFilterWatchSeq = 0;
        }
      });
      return;
    }
    historyFilters.value = { ...DEFAULT_HISTORY_FILTERS };
  };

  // 集成锁定场景下历史已被限定为单一智能体，智能体筛选无意义（也不允许改）
  const showAgentFilter = computed(() => !options.pinnedAgentScope());

  const historyAgentOptions = computed(() =>
    (options.allowedAgents.value || []).map((agent: any) => ({
      id: String(agent.id),
      display_name: agent.display_name || agent.name || "未命名智能体",
      avatar_url: agent.avatar_url || "",
    })),
  );

  /**
   * 筛选变化 → 重新拉历史。
   *
   * 带 200ms 防抖：筛选面板里勾一个智能体、改一次排序都会各触发一次变更，不防抖时
   * 一次操作连发数个请求，响应乱序还会让列表回跳（`fetchHistory` 内部虽有 in-flight
   * 去重，但那是「加载更多」的守卫，刷新路径按顺序覆盖）。
   */
  let historyFilterDebounceTimer: ReturnType<typeof setTimeout> | null = null;
  const clearHistoryFilterDebounce = () => {
    if (historyFilterDebounceTimer) clearTimeout(historyFilterDebounceTimer);
    historyFilterDebounceTimer = null;
  };
  watch(
    historyFilters,
    () => {
      if (suppressHistoryFilterWatchSeq > 0) return;
      clearHistoryFilterDebounce();
      historyFilterDebounceTimer = setTimeout(() => {
        historyFilterDebounceTimer = null;
        void fetchHistory();
      }, 200);
    },
    { deep: true },
  );

  // --- Aggregated History Logic ---
  const aggregatedHistoryList = computed(() => {
    if (!historyList.value.length) return [];

    const groups: Record<string, any> = {};
    const orderedKeys: string[] = [];

    historyList.value.forEach((item) => {
      // 从根源上直接拦截并忽略没有 conversation_id 的旧垃圾测试脏数据，防止显示僵尸条目
      if (!item.conversation_id) return;

      const cid = item.conversation_id;
      if (!groups[cid]) {
        groups[cid] = item;
        orderedKeys.push(cid);
      }
    });

    return orderedKeys.map((key) => groups[key]);
  });

  /**
   * 「未落库的当前会话」临时条目：侧栏读的是 DB 历史（一行一个轮次，轮次收尾才落库），
   * 而用户消息在 ContextStep 就进了 Redis 会话记忆——新会话首轮结束前界面上有内容、
   * 侧栏里却没有条目。这里先补一条 `is_pending` 占位，落库后由接口数据自动接管
   * （该 cid 出现在 historyList 里时 `resolvePendingHistoryItem` 直接返回 null）。
   */
  const pendingHistoryItem = computed(() => {
    // 只看第一条用户消息：流式输出期间 agent 正文在变，但它的 role 不是 user，
    // `find` 在这里短路返回，不会把高频变化的 agent 内容收成依赖。
    const firstUserMessage = options.messages.value.find(
      (item) => item.role === "user" && String(item.content || "").trim(),
    );
    return resolvePendingHistoryItem({
      conversationId: options.conversationId.value,
      firstUserQuery: firstUserMessage ? firstUserMessage.content : "",
      history: historyList.value,
      historyLoaded: historyLoadedOnce.value,
      keyword: historyKeyword.value,
      isDefaultFilters: isDefaultHistoryFilters(historyFilters.value),
      now: options.pendingHistoryAnchor.value,
    });
  });

  const historyListWithPending = computed(() =>
    mergePendingHistoryItem(aggregatedHistoryList.value, pendingHistoryItem.value),
  );

  /** 会话置顶（账号级偏好）：加载失败只降级，不影响聊天。 */
  const {
    pinned: pinnedConversations,
    load: loadPinnedConversations,
    toggle: togglePinnedConversation,
    removeMany: removePinnedConversations,
  } = usePinnedConversations({ headers: options.embedAuthHeaders });

  const handleTogglePin = async (item: any) => {
    const result = await togglePinnedConversation(item);
    if (!result.ok) {
      options.showToast(result.message || "置顶失败，请稍后重试", "warning");
      return;
    }
    options.showToast(result.pinned ? "已置顶该会话" : "已取消置顶", "success");
  };

  const groupedHistoryList = computed(() => {
    const { pinnedGroup, dateGroups } = splitHistoryByPin(
      // 用合并后的列表分组：未落库的当前会话要先露一条，落库后自动由接口数据接替
      historyListWithPending.value,
      pinnedConversations.value,
      {
        // 搜索/筛选时不允许快照项凭空出现（会让人以为它命中了关键词）
        includeMissingPins:
          !historyKeyword.value.trim() && isDefaultHistoryFilters(historyFilters.value),
      },
    );
    return pinnedGroup ? [pinnedGroup, ...dateGroups] : dateGroups;
  });

  const buildHistoryQuerySignature = () =>
    JSON.stringify({
      keyword: historyKeyword.value,
      filters: buildHistoryFilterParams(historyFilters.value),
      agentId: options.config.agentId || "",
    });

  const fetchHistory = async (isLoadMore = false) => {
    if (!options.config.token && !options.getHasPermission()) return;
    // 深链锁定的智能体（URL ?agent_id=）还没解析出数据库 id 时先不查：历史表里存的是
    // 解析后的 id，用 URL 里的 slug 过滤必然为空，列表会先闪一次「暂无会话历史」。
    // 解析完成后由 initChat 末尾的补拉负责首屏数据。
    if (options.urlPinnedAgentKey.value && !options.pinnedAgentId.value) return;

    const querySignature = buildHistoryQuerySignature();
    const targetPage = isLoadMore ? historyPage.value : 1;
    if (isLoadMore) {
      if (!historyHasMore.value || loadingMoreHistory.value || loadingHistory.value) return;
      loadingMoreHistory.value = true;
    } else {
      // 相同查询条件的并发刷新要去重（开关面板是随手动作，避免并发乱序覆盖）；
      // 若关键词/筛选条件/锁定智能体变化，则继续走下方 abort + sequence 抢占旧请求，
      // 避免新的搜索或筛选变更被静默丢弃。
      if (loadingHistory.value && querySignature === activeHistoryQuerySignature) {
        return;
      }
      loadingHistory.value = true;
      activeHistoryQuerySignature = querySignature;
      // 刷新会抢占进行中的 load-more：旧 load-more 的请求序号随后失效，
      // 不能再让它把 loadingMoreHistory 永远卡在 true。
      loadingMoreHistory.value = false;
    }

    const requestSeq = ++historyFetchSequence;
    historyFetchAbortController?.abort();
    const abortController = new AbortController();
    historyFetchAbortController = abortController;

    try {
      const params: any = {
        page: targetPage,
        page_size: 20,
        group_by_conversation: true,
      };
      if (historyKeyword.value) params.keyword = historyKeyword.value;
      Object.assign(params, buildHistoryFilterParams(historyFilters.value));
      // 集成锁定的优先级最高，必须最后覆盖
      if (options.config.agentId) params.agent_id = options.config.agentId;

      const res = await axios.get("/api/v1/chat/history", {
        params,
        signal: abortController.signal,
      });
      if (requestSeq !== historyFetchSequence) return;
      if (res.data?.data) {
        historyLoadedOnce.value = true;
        const newItems = res.data.data.items || [];
        if (isLoadMore) {
          historyList.value = [...historyList.value, ...newItems];
        } else {
          historyList.value = newItems;
        }

        // 仅在响应成功后更新分页游标：刷新失败时保持原 historyPage/historyHasMore，
        // 避免保留旧列表的同时把下一页翻页游标污染回第 1 页导致重复拉取。
        historyHasMore.value = newItems.length >= 20;
        historyPage.value = newItems.length > 0 ? targetPage + 1 : targetPage;
      }
    } catch (e) {
      if (requestSeq === historyFetchSequence) console.error("Failed to fetch history", e);
    } finally {
      if (requestSeq === historyFetchSequence) {
        if (historyFetchAbortController === abortController) {
          historyFetchAbortController = null;
        }
        if (isLoadMore) {
          loadingMoreHistory.value = false;
        } else {
          loadingHistory.value = false;
          activeHistoryQuerySignature = "";
        }
      }
    }
  };

  /** 侧栏连续点击的采用序列：只让最后一次点击生效。 */
  let historyAdoptionSequence = 0;
  let historyAdoptionAbortController: AbortController | null = null;
  let historyFetchSequence = 0;
  let historyFetchAbortController: AbortController | null = null;
  let activeHistoryQuerySignature = "";

  const cancelHistoryAdoption = () => {
    // 只 abort 不会让 await 之后的代码自动退出：归属校验被 abort 时返回 unknown，
    // 旧点击仍会走到「归属无法确认」分支弹 toast，甚至继续采用旧会话。
    // 序号必须同步作废，让在途的 handleHistoryClick 静默退出。
    historyAdoptionSequence += 1;
    historyAdoptionAbortController?.abort();
    historyAdoptionAbortController = null;
  };

  /** 换身份时列表已被清空：加载标记必须归零，否则 pending 占位会按「已加载」错误渲染。 */
  const resetHistoryLoadedOnce = () => {
    historyLoadedOnce.value = false;
  };

  /** 换身份/卸载时作废在途的历史列表请求与筛选防抖：旧响应的会话标题与 query 属于上一位用户。 */
  const invalidateHistoryFetch = () => {
    clearHistoryFilterDebounce();
    historyFetchSequence += 1;
    historyFetchAbortController?.abort();
    historyFetchAbortController = null;
    activeHistoryQuerySignature = "";
    loadingHistory.value = false;
    loadingMoreHistory.value = false;
  };

  /** 强制刷新历史列表（删会话、本轮结束、用户手动点击刷新）：清空同签名去重，抢占在途过期请求。 */
  const forceRefreshHistory = () => {
    activeHistoryQuerySignature = "";
    return fetchHistory(false);
  };

  const handleHistoryClick = async (item: any) => {
    // 未落库的临时条目就是当前会话本身：它在 DB 里还没有行，归属校验只会返回
    // 「无法确认」，然后弹一个没有意义的警告。这里直接滚到底（移动端顺手收起侧栏）。
    if (item?.is_pending) {
      if (options.getIsMobile()) options.showHistorySidebar.value = false;
      options.scrollToBottom();
      return;
    }

    if (!item.conversation_id) {
      // 直接把上次提问填回输入框：这时再留着旧的「撤销清空」会互相覆盖
      options.discardClearUndo();
      if (item.query) options.userInput.value = item.query;
      return;
    }

    // 侧栏列表是「本人视角」的，但这份列表也可能是上一位用户留下的旧列表，或者里面
    // 混着历史遗留的串号会话。采用前仍要过一次归属校验：采用别人的会话，界面会切过去，
    // 但后续提问会被后端 403 拦住，变成一个说不清的僵局。
    const target = String(item.conversation_id);
    const adoptionSequence = ++historyAdoptionSequence;
    // 连续点击只保留最后一次校验：旧请求立即取消，避免它们占满浏览器同源连接数，
    // 把最后一次的归属校验/历史加载排到队列后面。
    historyAdoptionAbortController?.abort();
    const adoptionAbortController = new AbortController();
    historyAdoptionAbortController = adoptionAbortController;
    const adoption = await options.checkConversationAdoption(target, adoptionAbortController.signal);
    if (adoptionSequence !== historyAdoptionSequence) return;
    if (historyAdoptionAbortController === adoptionAbortController) {
      historyAdoptionAbortController = null;
    }
    if (adoption !== "adoptable") {
      options.showToast(
        adoption === "foreign"
          ? "该会话属于其他用户，已阻止在当前身份下打开"
          : "会话归属暂时无法确认，请稍后重试",
        "warning",
      );
      if (adoption === "foreign") {
        if (options.readStoredConversationId() === target) options.clearStoredConversationId();
        void fetchHistory();
      }
      return;
    }

    // 点自己当前会话：没有可切换的目标。不能走整会话复位——那会清掉资源范围，而
    // conversationId 未变又不会触发 watch 重新加载，后续保存就可能用空范围覆盖服务端。
    // 已有消息时只滚到底；消息仍为空（加载中/失败）时直接重拉历史，不做运行态复位。
    if (target === options.conversationId.value) {
      if (options.getIsMobile()) options.showHistorySidebar.value = false;
      options.scrollToBottom();
      if (options.messages.value.length === 0) {
        void options.fetchConversationHistory(false);
      }
      return;
    }

    const previousId = options.conversationId.value;
    if (previousId && previousId !== target) {
      options.finalizeConversationInBackground(previousId);
    }

    // Switch to this conversation
    options.resetEmbedThinkingOverrides();
    // 切到别的会话：上一轮的会话级运行时状态整体复位（唯一入口，见函数注释）。判定交给
    // 纯函数——点历史里的当前会话不该清掉在途进度；草稿已属于目标时也无需重绑。
    // 这次 `resetRunStatus` 会把 remoteRunActive 翻回 false，触发的「运行结束」是「换会话」
    // 而非「本轮结束」，所以要先立起抑制标志（watcher 异步 flush，仍能读到）。
    if (
      shouldRebindReplayOnConversationSwitch(
        options.getActiveStreamDraftConversationId(),
        target,
      )
    ) {
      options.markSuppressRunTerminalSyncForConversationSwitch();
      options.resetConversationScopedState();
    }
    options.conversationId.value = target;
    options.persistConversationId(target);
    options.updateActiveConversationOnServer(target);
    // 恢复该会话自己的专家选择；无记录时 loadConversationRouting 会保持账号默认。
    void options.loadConversationRouting(target);

    // Reset message list and history state
    options.messages.value = [];
    options.resetConversationHistoryPagination();
    // 与首屏同一条路径：清空后到历史落地之间 `messages` 是空的，不遮住就会闪一次欢迎页。
    // 这里强制显示骨架——按「是否已有消息」判断的话，清空后就没有消息了，会漏掉遮挡。
    const switchSkeletonToken = options.beginThreadSkeleton({ force: true });

    // Load the full history for this conversation
    // 顺序与初始化路径一致（先历史、后快照）：历史会整体替换消息列表，先恢复快照会被冲掉。
    // 仅当本次历史请求被快切抢占取消（"superseded"）时才跳过；500/抖动（"failed"）仍照常还原快照并触发自愈。
    void options
      .fetchConversationHistory(false)
      .then((status) => {
        if (status === "superseded" || options.conversationId.value !== target) return;
        return options.restoreEmbedStreamSnapshot();
      })
      .catch((e) => console.warn("[Switch] History load failed:", e))
      .finally(() => options.finishThreadSkeleton(switchSkeletonToken));

    // Auto-close sidebar on mobile
    if (options.getIsMobile()) {
      options.showHistorySidebar.value = false;
    }
  };

  const handleDeleteHistory = async (traceId: string) => {
    try {
      await axios.delete(`/api/v1/chat/history/${traceId}`);
      await forceRefreshHistory();
    } catch (e) {
      console.error("Failed to delete history", e);
    }
  };

  const showDeleteGroupModal = ref(false);
  const groupToDelete = ref<any>(null);

  const handleDeleteGroup = (group: any) => {
    // 临时条目（未落库的当前会话）不能进删除名单：它在 DB 里没有行，batch-delete 删完
    // 它仍然在列表里（只要它还是当前会话），而且确认弹窗里的「这 N 个会话」会多算一条。
    const deletableItems = (group?.items || []).filter(
      (item: any) => item && !item.is_pending && item.conversation_id,
    );
    if (!group || deletableItems.length === 0) return;
    groupToDelete.value = { ...group, items: deletableItems };
    showDeleteGroupModal.value = true;
  };

  const confirmDeleteGroup = async () => {
    const group = groupToDelete.value;
    if (!group || !group.items || group.items.length === 0) {
      showDeleteGroupModal.value = false;
      groupToDelete.value = null;
      return;
    }

    const convIds = group.items
      .map((item: any) => item.conversation_id)
      .filter(Boolean);

    if (convIds.length === 0) {
      showDeleteGroupModal.value = false;
      groupToDelete.value = null;
      return;
    }

    try {
      const headers: any = {};
      if (options.config.token) {
        headers["Authorization"] = `Bearer ${options.config.token}`;
        headers["X-API-Key"] = options.config.token;
      }

      await axios.post(
        "/api/v1/chat/history/batch-delete",
        { conversation_ids: convIds },
        { headers },
      );

      // 检查是否包含当前正在对话的会话 ID
      if (convIds.includes(options.conversationId.value)) {
        // 删掉当前会话等于丢掉它的界面：同样要停掉在途生成，否则输入框会留锁。
        options.resetConversationScopedState();
        options.messages.value = [];
        options.generateNewConversation();
        // 清空后模板切回欢迎页：容器节点复用会把旧 scrollTop 夹到新内容底部，回顶。
        options.settleInitialScroll();
      }

      // 被删掉的会话若在置顶里，同步移除（否则置顶区会留下点开为空的条目）。
      void removePinnedConversations(convIds);

      await forceRefreshHistory();
    } catch (e) {
      console.error("Failed to batch delete group history", e);
      options.showToast("批量删除失败，请稍后重试", "error");
    } finally {
      showDeleteGroupModal.value = false;
      groupToDelete.value = null;
    }
  };

  const handleNewChatFromSidebar = () => {
    void options.resetSession();
    if (options.getIsMobile()) {
      options.showHistorySidebar.value = false;
    }
  };

  const handleDeleteSingleHistory = async (item: any) => {
    const targetConvId = item.conversation_id;
    if (!targetConvId) {
      if (item.trace_id) {
        await handleDeleteHistory(item.trace_id);
      }
      return;
    }
    try {
      const headers: any = {};
      if (options.config.token) {
        headers["Authorization"] = `Bearer ${options.config.token}`;
        headers["X-API-Key"] = options.config.token;
      }
      await axios.post(
        "/api/v1/chat/history/batch-delete",
        { conversation_ids: [targetConvId] },
        { headers },
      );
      // 作废删除前可能仍在飞的旧 fetchHistory 请求，防止旧响应晚回把已删除会话复活回列表。
      invalidateHistoryFetch();
      historyList.value = historyList.value.filter((h) => h.conversation_id !== targetConvId);
      // 会话已不存在，置顶条目必须同步移除，否则会留下点击必然为空的僵尸置顶。
      void removePinnedConversations([targetConvId]);
      options.showToast("会话已删除", "success");
      if (options.conversationId.value === targetConvId) {
        void options.resetSession();
      }
    } catch (e) {
      console.error("Failed to delete conversation", e);
      options.showToast("删除会话失败", "error");
    }
  };

  const handleExportChatFromSidebar = async (item: any) => {
    const targetConvId = String(item?.conversation_id || "");
    if (!targetConvId) {
      // 按单轮 trace 聚合的条目没有会话 ID：没有可枚举的完整会话，明确告知而不是静默失败。
      options.showToast("该记录没有会话 ID，暂不支持导出", "warning");
      return;
    }
    // 导出可能分页拉取多页，先给一个不自动消失的进度 toast；
    // 完成/失败时先移除它，避免和结果 toast 同屏出现两个。
    const loadingToastId = options.showToast("正在导出对话记录...", "info", 0);
    try {
      const headers: any = {};
      if (options.config.token) {
        headers["Authorization"] = `Bearer ${options.config.token}`;
        headers["X-API-Key"] = options.config.token;
      }

      // 取数必须走 `/chat/history`：后端没有 `/chat/conversation/{id}/history`
      // 这个路由（会话详情是 `/chat/conversation/{id}`，且以 Redis 为主、默认只回
      // 50 条），沿用旧路径会稳定 404，于是「导出对话失败」。
      // 这里按 conversation_id 分页拉全，保证导出的轮次与界面历史一致。
      const pageSize = 100;
      const turns: Array<{ role: "user" | "agent"; content: string; createdAt?: string }> = [];
      let page = 1;
      let collected = 0;
      let total = 0;
      do {
        const res = await axios.get("/api/v1/chat/history", {
          params: { conversation_id: targetConvId, page, page_size: pageSize },
          headers,
        });
        const batch: any[] = res.data?.data?.items || [];
        total = Number(res.data?.data?.total ?? batch.length) || 0;
        collected += batch.length;
        // 接口按时间倒序返回，逐页 reverse 后即与页面渲染顺序（旧 → 新）一致。
        [...batch].reverse().forEach((turn: any) => {
          const question = String(turn?.query || "").trim();
          if (question) {
            turns.push({ role: "user", content: question, createdAt: turn?.created_at });
          }
          const answer = String(turn?.summary || "").trim();
          if (answer) {
            turns.push({ role: "agent", content: answer, createdAt: turn?.created_at });
          }
        });
        if (batch.length < pageSize || collected >= total) break;
        page += 1;
      } while (page <= 50);

      // 服务端还没有落库（例如刚发出、仍在流式输出）时，退回当前界面的消息，
      // 避免「文件里什么都没有」。
      if (turns.length === 0 && targetConvId === options.conversationId.value) {
        options.messages.value.forEach((m: any) => {
          if (m.role !== "user" && m.role !== "agent" && m.role !== "assistant") return;
          const content = String(m.content || "").trim();
          if (!content) return;
          turns.push({
            role: m.role === "user" ? "user" : "agent",
            content,
            createdAt: m.timestamp,
          });
        });
      }

      if (turns.length === 0) {
        options.removeToast(loadingToastId);
        options.showToast("该会话暂无可导出的消息", "warning");
        return;
      }

      let md = `# 会话导出记录\n\n- **会话 ID**: \`${targetConvId}\`\n- **导出时间**: ${new Date().toLocaleString()}\n- **消息条数**: ${turns.length}\n\n---\n\n`;
      turns.forEach((turn) => {
        const role = turn.role === "user" ? "**用户**" : "**AI 助手**";
        const time = turn.createdAt ? ` _(${new Date(turn.createdAt).toLocaleString()})_` : "";
        md += `### ${role}${time}\n\n${turn.content}\n\n---\n\n`;
      });
      const filename = `chat_session_${targetConvId.slice(0, 8)}_${Date.now()}.md`;
      downloadMarkdownFile(filename, md);
      options.removeToast(loadingToastId);
      options.showToast(`导出成功（${turns.length} 条消息）`, "success");
    } catch (e) {
      options.removeToast(loadingToastId);
      console.error("Export conversation failed", e);
      options.showToast("导出对话失败", "error");
    }
  };

  return {
    historyList,
    historyLoadedOnce,
    historyPage,
    historyHasMore,
    loadingHistory,
    loadingMoreHistory,
    historyKeyword,
    historyFilters,
    resetHistoryFilters,
    showAgentFilter,
    historyAgentOptions,
    clearHistoryFilterDebounce,
    aggregatedHistoryList,
    pendingHistoryItem,
    historyListWithPending,
    pinnedConversations,
    loadPinnedConversations,
    togglePinnedConversation,
    removePinnedConversations,
    handleTogglePin,
    groupedHistoryList,
    fetchHistory,
    forceRefreshHistory,
    cancelHistoryAdoption,
    handleHistoryClick,
    handleDeleteHistory,
    showDeleteGroupModal,
    groupToDelete,
    handleDeleteGroup,
    confirmDeleteGroup,
    handleNewChatFromSidebar,
    handleDeleteSingleHistory,
    handleExportChatFromSidebar,
    resetHistoryLoadedOnce,
    invalidateHistoryFetch,
  };
}
