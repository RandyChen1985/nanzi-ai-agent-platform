import { computed, ref, type Ref } from "vue";
import axios from "@/utils/axios";
import { useWorkbenchHome } from "@/composables/useWorkbenchHome";
import {
  filterEmbedWelcomePersonalResources,
  isInboxPersonalResource,
  personalResourceFallbackItems,
  personalResourcePlaceholderItems,
  type PersonalResourceTab,
} from "@/constants/personalResources";
import type { SavedReportOpenRequest } from "@/utils/savedReportOpenProtocol";

export interface WelcomeRecentConversation {
  conversation_id: string;
  title: string;
  subtitle?: string;
  occurred_at?: string;
  agent_id?: string;
}

export interface WelcomeRecommendationCard {
  icon: string;
  title: string;
  subtitle: string;
  prompt: string;
  source?: string;
}

export interface UseEmbedWelcomeOptions {
  portalInboxRef: Ref<{ open: () => void | Promise<void> } | null>;
  getToken: () => string;
  onOpenSavedReportFromHost: (request: any) => void;
  onOpenConversation: (conversationId: string) => void;
  onQuickQuestion: (question: string, mode?: "send" | "fill") => void | Promise<void>;
}

export function useEmbedWelcome(options: UseEmbedWelcomeOptions) {
  const welcomeCards = ref<
    Array<{ icon: string; title: string; subtitle: string; prompt: string }>
  >([]);
  const welcomeRecentConversations = ref<WelcomeRecentConversation[]>([]);
  const welcomeRecommendations = ref<WelcomeRecommendationCard[]>([]);
  const welcomeRecommendationsLoading = ref(false);
  const welcomeRecommendationSource = ref("");
  const welcomeRecommendationsError = ref("");
  const showPersonalResources = ref(false);
  const personalResourcesTab = ref<PersonalResourceTab>("tokens");

  const {
    payload: workbenchHome,
    load: loadWorkbenchHome,
    refresh: refreshWorkbenchHome,
    refreshing: workbenchHomeRefreshing,
    error: workbenchHomeError,
  } = useWorkbenchHome();

  const welcomePersonalResources = computed(() => {
    const items = workbenchHome.value?.personal_resources;
    const source =
      Array.isArray(items) && items.length
        ? items
        : workbenchHomeError.value
          ? personalResourceFallbackItems()
          : personalResourcePlaceholderItems();
    return filterEmbedWelcomePersonalResources(source);
  });

  const refreshWelcomePersonalResources = () => {
    void refreshWorkbenchHome();
  };

  const openPersonalResources = (tab: string) => {
    if (isInboxPersonalResource({ tab })) {
      void options.portalInboxRef.value?.open();
      return;
    }
    personalResourcesTab.value = (tab as PersonalResourceTab) || "tokens";
    showPersonalResources.value = true;
  };

  const handleInboxOpenSavedReport = (request: SavedReportOpenRequest) => {
    options.onOpenSavedReportFromHost(request);
  };

  const handlePersonalResourceOpenReport = (payload: any) => {
    showPersonalResources.value = false;
    options.onOpenSavedReportFromHost({
      report_id: payload?.report_id,
      run_id: payload?.run_id,
      detail_tab: payload?.detail_tab,
      run_now: payload?.run_now,
    });
  };

  const handlePersonalResourceOpenConversation = (payload: any) => {
    showPersonalResources.value = false;
    const targetId = typeof payload === "string" ? payload : payload?.conversation_id;
    if (targetId) {
      options.onOpenConversation(targetId);
    }
  };

  const handlePersonalResourceOpenQuestion = (payload: {
    query: string;
    action: "send" | "fill";
  }) => {
    showPersonalResources.value = false;
    void options.onQuickQuestion(payload?.query, payload?.action === "fill" ? "fill" : "send");
  };

  const resetWelcomeRecommendations = () => {
    welcomeRecommendations.value = [];
    welcomeRecommendationSource.value = "";
    welcomeRecommendationsError.value = "";
  };

  // `config.token` 在 setup 早期就可能到位，而 `embedAuthHeaders` 声明得更靠后；
  // 欢迎页上下文 watch 的 immediate 调用不能碰后者，否则会踩 TDZ。
  const welcomeApiHeaders = (): Record<string, string> | undefined => {
    const token = options.getToken();
    if (!token) return undefined;
    return {
      Authorization: `Bearer ${token}`,
      "X-API-Key": token,
    };
  };

  const loadWelcomeHomeContext = async () => {
    try {
      const response = await axios.get("/api/v1/chat/home-context", {
        params: { limit: 1 },
        headers: welcomeApiHeaders(),
      });
      const items = response.data?.items;
      welcomeRecentConversations.value = Array.isArray(items)
        ? items.filter((item: any) => item?.conversation_id && item?.title).slice(0, 1)
        : [];
    } catch (error) {
      // 欢迎页的“继续”是增强信息，失败时静默隐藏，不阻断首屏。
      console.warn("Failed to load welcome recent conversations", error);
      welcomeRecentConversations.value = [];
    }
  };

  const generateWelcomeRecommendations = async () => {
    if (welcomeRecommendationsLoading.value) return;
    welcomeRecommendationsLoading.value = true;
    welcomeRecommendationsError.value = "";
    try {
      const response = await axios.post(
        "/api/v1/chat/home-recommendations",
        {
          variation: String(Date.now()),
          days: 3,
        },
        { headers: welcomeApiHeaders() }
      );
      const cards = response.data?.cards;
      const normalized = Array.isArray(cards)
        ? cards.filter((card: any) => card?.title && card?.subtitle && card?.prompt).slice(0, 3)
        : [];
      if (normalized.length !== 3) {
        resetWelcomeRecommendations();
        welcomeRecommendationsError.value = "最近 3 天还没有可参考的会话";
        return;
      }
      welcomeRecommendations.value = normalized;
      welcomeRecommendationSource.value = `已读取近 3 天 · ${Number(response.data?.source_count || 0)} 段会话`;
    } catch (error: any) {
      // 生成失败只在卡片下方就地提示，不弹 toast，避免打断首页浏览。
      welcomeRecommendationsError.value = String(
        error?.response?.data?.detail || "生成推荐失败，请稍后重试"
      );
    } finally {
      welcomeRecommendationsLoading.value = false;
    }
  };

  const openWelcomeRecentConversation = (targetId: string) => {
    if (!targetId) return;
    options.onOpenConversation(targetId);
  };

  const loadWelcomeCards = async (agentId?: string) => {
    const id = String(agentId || "").trim();
    resetWelcomeRecommendations();
    void loadWelcomeHomeContext();
    if (!id) {
      welcomeCards.value = [];
      return;
    }
    try {
      const response = await axios.get(`/api/portal/agents/${encodeURIComponent(id)}/welcome-cards`);
      const cards = response.data?.cards;
      welcomeCards.value = Array.isArray(cards)
        ? cards.filter((card: any) => card?.title && card?.subtitle && card?.prompt).slice(0, 3)
        : [];
    } catch (error) {
      console.warn("Failed to load agent welcome cards", error);
      welcomeCards.value = [];
    }
  };

  return {
    welcomeCards,
    welcomeRecentConversations,
    welcomeRecommendations,
    welcomeRecommendationsLoading,
    welcomeRecommendationSource,
    welcomeRecommendationsError,
    showPersonalResources,
    personalResourcesTab,
    workbenchHome,
    loadWorkbenchHome,
    workbenchHomeRefreshing,
    welcomePersonalResources,
    refreshWelcomePersonalResources,
    openPersonalResources,
    handleInboxOpenSavedReport,
    handlePersonalResourceOpenReport,
    handlePersonalResourceOpenConversation,
    handlePersonalResourceOpenQuestion,
    resetWelcomeRecommendations,
    loadWelcomeHomeContext,
    generateWelcomeRecommendations,
    openWelcomeRecentConversation,
    loadWelcomeCards,
  };
}
