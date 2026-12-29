import { computed, onUnmounted, ref } from "vue";
import axios from "@/utils/axios";

export interface UseEmbedTraceModalOptions {
  getHistoryList: () => any[];
  getAggregatedHistoryList: () => any[];
  onContinueChat: (item: any) => void;
}

export function useEmbedTraceModal(options: UseEmbedTraceModalOptions) {
  const showTraceModal = ref(false);
  const traceLogData = ref<any>(null);
  const activeHistoryItem = ref<any>(null);
  const activeHistoryIndex = computed(() => {
    if (!activeHistoryItem.value || !activeHistoryItem.value.trace_id) return -1;
    return options
      .getAggregatedHistoryList()
      .findIndex((h: any) => h.trace_id === activeHistoryItem.value.trace_id);
  });
  const conversationTurns = ref<any[]>([]);
  const loadingTrace = ref(false);
  const expandedTraceSteps = ref<Record<string, boolean>>({});
  const showThinkingProcess = ref(false);
  let traceRequestSeq = 0;
  let closeTraceTimer: ReturnType<typeof setTimeout> | null = null;
  const turnStepsRequestSeq = new WeakMap<object, number>();

  const openTraceLogs = async (traceIdOrItem: string | any) => {
    const isString = typeof traceIdOrItem === "string";
    const traceId = isString ? traceIdOrItem : traceIdOrItem?.trace_id;
    let convId = isString ? null : traceIdOrItem?.conversation_id;

    if (isString) {
      const found = options.getHistoryList().find((h) => h.trace_id === traceId);
      if (found) {
        activeHistoryItem.value = found;
        convId = found.conversation_id;
      } else {
        activeHistoryItem.value = null;
      }
    } else {
      activeHistoryItem.value = traceIdOrItem;
    }

    if (!traceId) return;

    traceRequestSeq += 1;
    const requestSeq = traceRequestSeq;
    if (closeTraceTimer !== null) {
      clearTimeout(closeTraceTimer);
      closeTraceTimer = null;
    }
    showTraceModal.value = true;
    loadingTrace.value = true;
    traceLogData.value = null;
    conversationTurns.value = [];
    expandedTraceSteps.value = {};
    showThinkingProcess.value = false;

    try {
      // 1. 先获取基础信息，特别是如果是从 trace_id 进来的，需要拿到它的 convId
      const res = await axios.get(`/api/v1/chat/logs/${traceId}`);
      if (requestSeq !== traceRequestSeq) return;
      if (res.data?.data) {
        traceLogData.value = res.data.data;
      }

      // 2. 获取整个会话的所有回合
      const cid = convId || traceLogData.value?.history?.conversation_id;
      if (cid) {
        const historyRes = await axios.get(`/api/v1/chat/history`, {
          params: { conversation_id: cid, page_size: 100 },
        });
        if (requestSeq !== traceRequestSeq) return;
        if (historyRes.data?.data?.items) {
          // 结果按时间正序排列（后端返回的是倒序，所以这里反转一下）
          const sortedItems = [...historyRes.data.data.items].reverse();

          // 初始化每个回合的状态：全部默认折叠
          conversationTurns.value = sortedItems.map((item: any) => ({
            ...item,
            steps: item.trace_id === traceId ? traceLogData.value?.steps || [] : [],
            loading: false,
            isExpanded: false,
          }));
        }
      } else if (traceLogData.value?.history) {
        conversationTurns.value = [
          {
            ...traceLogData.value.history,
            steps: traceLogData.value.steps || [],
            isExpanded: true,
          },
        ];
      }
    } catch (e) {
      console.error("Failed to load trace logs", e);
    } finally {
      if (requestSeq === traceRequestSeq) loadingTrace.value = false;
    }
  };

  const toggleTurnSteps = async (turn: any) => {
    turn.isExpanded = !turn.isExpanded;
    // 如果展开且没有数据，则去加载
    if (turn.isExpanded && (!turn.steps || turn.steps.length === 0)) {
      const requestSeq = (turnStepsRequestSeq.get(turn) || 0) + 1;
      turnStepsRequestSeq.set(turn, requestSeq);
      const modalRequestSeq = traceRequestSeq;
      turn.loading = true;
      try {
        const res = await axios.get(`/api/v1/chat/logs/${turn.trace_id}`);
        if (modalRequestSeq !== traceRequestSeq || turnStepsRequestSeq.get(turn) !== requestSeq) {
          return;
        }
        if (res.data?.data?.steps) {
          turn.steps = res.data.data.steps;
        }
      } catch (e) {
        console.error("Failed to fetch steps for turn", e);
      } finally {
        if (modalRequestSeq === traceRequestSeq && turnStepsRequestSeq.get(turn) === requestSeq) {
          turn.loading = false;
        }
      }
    }
  };

  const continueChatFromTrace = () => {
    const itemToLoad = activeHistoryItem.value || traceLogData.value?.history;
    if (itemToLoad) {
      traceRequestSeq += 1;
      loadingTrace.value = false;
      if (closeTraceTimer !== null) {
        clearTimeout(closeTraceTimer);
        closeTraceTimer = null;
      }
      options.onContinueChat(itemToLoad);
      showTraceModal.value = false;
    }
  };

  // Fix for mobile ghost clicks
  const closeTraceModal = () => {
    traceRequestSeq += 1;
    loadingTrace.value = false;
    if (closeTraceTimer !== null) clearTimeout(closeTraceTimer);
    // Small delay to let the click event finish on the modal before it disappears,
    // preventing it from falling through to the history sidebar backdrop.
    closeTraceTimer = setTimeout(() => {
      closeTraceTimer = null;
      showTraceModal.value = false;
    }, 100);
  };

  const resetTraceModalState = () => {
    traceRequestSeq += 1;
    if (closeTraceTimer !== null) {
      clearTimeout(closeTraceTimer);
      closeTraceTimer = null;
    }
    showTraceModal.value = false;
    loadingTrace.value = false;
    traceLogData.value = null;
    activeHistoryItem.value = null;
    conversationTurns.value = [];
    expandedTraceSteps.value = {};
  };

  onUnmounted(() => {
    traceRequestSeq += 1;
    if (closeTraceTimer !== null) {
      clearTimeout(closeTraceTimer);
      closeTraceTimer = null;
    }
  });

  return {
    showTraceModal,
    traceLogData,
    activeHistoryItem,
    activeHistoryIndex,
    conversationTurns,
    loadingTrace,
    expandedTraceSteps,
    showThinkingProcess,
    openTraceLogs,
    toggleTurnSteps,
    continueChatFromTrace,
    closeTraceModal,
    resetTraceModalState,
  };
}
