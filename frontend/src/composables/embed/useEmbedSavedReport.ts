import { nextTick, onUnmounted, ref, watch, type Ref } from "vue";
import axios from "@/utils/axios";
import type { ToastType } from "@/composables/useToast";
import {
  buildSavedReportRunParams,
  composeSavedReportExecuteMarkdown,
  detectSavedReportDateTemplate,
  extractColumnMetaFromAgentMessage,
  extractSavedReportExecuteErrorMessage,
  mergeSavedReportAnalysisIntoResult,
  todayDateString,
  todayMonthString,
} from "@/composables/chat/useSavedReportWorkflow";
import {
  deriveSavedReportDescription,
  deriveSavedReportTagsInput,
  deriveSavedReportTitle,
  parseRequirementAnalysisFromMessage,
  resolveSavedReportSourceContext,
} from "@/utils/savedReportDefaults";
import type { Message, SavedReportPayload } from "@/types/embedChat";

export interface UseEmbedSavedReportOptions {
  messages: Ref<Message[]>;
  conversationId: Ref<string>;
  isEmbedUnmounted: () => boolean;
  isProcessing: Ref<boolean>;
  remoteRunBusy: Ref<boolean>;
  recoveryLocking: Ref<boolean>;
  pendingPermissionLocking: Ref<boolean>;
  sendLocked: Ref<boolean | undefined>;
  autoScrollEnabled: Ref<boolean>;
  getShowPortalDrawer: () => boolean;
  getPortalKeepOpenOnQuestion: () => boolean;
  closePortalDrawer: () => void;
  generateNewConversation: () => void;
  clearKnownEmptyConversation: (cid: string) => void;
  cancelPendingHistorySync?: () => void;
  scrollToBottom: (force?: boolean) => void;
  showToast: (message: string, type?: ToastType) => void;
}

export function useEmbedSavedReport(options: UseEmbedSavedReportOptions) {
  /** 每次执行固化报表持有这一轮的序号；切会话/换身份会让旧轮次失效。 */
  let savedReportRunSeq = 0;
  /** 是否有固化报表正在执行：恢复器据此避让，防止上一轮对话落库或可见性同步把正在跑的报表杀掉。 */
  const isSavedReportRunning = ref(false);
  const invalidateSavedReportRuns = () => {
    savedReportRunSeq += 1;
    isSavedReportRunning.value = false;
  };
  // 固化报表暂存状态
  const showSaveReportModal = ref(false);
  const isEditingReport = ref(false);
  const editingReportId = ref<string | null>(null);
  const saveReportForm = ref({
    id: null as number | string | null,
    title: "",
    description: "",
    sql_content: "",
    dataset_id: null as number | null,
    dataset_name: "",
    data_source: "default_clickhouse",
    original_query: "",
    mode: "static_sql",
    sql_template: "",
    params_schema: [] as any[],
    default_params: {} as Record<string, any>,
    column_meta: null as Record<string, any> | null,
    analysis_mode: "auto",
    tags_input: "",
  });

  const showReportRunModal = ref(false);
  const pendingSavedReport = ref<SavedReportPayload | null>(null);
  const isPreviewingSavedReport = ref(false);
  const reportRunPreview = ref<any | null>(null);
  const reportRunForm = ref({
    dateRange: "month_start_to_today",
    startDate: "",
    endDate: "",
    monthRange: "last_6_completed_months",
    startMonth: "",
    endMonth: "",
    customParams: {} as Record<string, any>,
    autoAnalyze: true,
  });

  const openSaveReportModal = (sql: string, agentMessage: any) => {
    isEditingReport.value = false;
    editingReportId.value = null;
    let originalQuery = "";
    if (agentMessage && options.messages.value) {
      const idx = options.messages.value.findIndex((m: any) => m.id === agentMessage.id);
      if (idx > 0) {
        for (let i = idx - 1; i >= 0; i--) {
          const previousMessage = options.messages.value[i];
          if (previousMessage?.role === "user") {
            const content = previousMessage.content || "";
            if (content.includes("---")) {
              originalQuery = (content.split("---")[0] || "").trim();
            } else {
              originalQuery = content.trim();
            }
            break;
          }
        }
      }
    }

    let cleanSql = sql || "";
    if (cleanSql.includes("[Executed SQL]:")) {
      cleanSql = cleanSql.replace(/\[Executed\s+SQL\]:\s*/i, "").trim();
    }

    if (!originalQuery && cleanSql) {
      const fromMatch = cleanSql.match(/from\s+([a-zA-Z0-9_]+)/i);
      if (fromMatch && fromMatch[1]) {
        originalQuery = `${fromMatch[1]}数据查询`;
      }
    }

    const detectedTemplate = detectSavedReportDateTemplate(cleanSql);
    const requirementIntent = parseRequirementAnalysisFromMessage(agentMessage);
    const sourceContext = resolveSavedReportSourceContext(agentMessage);

    saveReportForm.value = {
      id: null,
      title: deriveSavedReportTitle(requirementIntent, originalQuery),
      description: deriveSavedReportDescription(requirementIntent, originalQuery),
      sql_content: cleanSql,
      dataset_id: sourceContext.dataset_id,
      dataset_name: sourceContext.dataset_name,
      data_source: sourceContext.data_source,
      original_query: originalQuery,
      mode: detectedTemplate ? "param_sql" : "static_sql",
      sql_template: detectedTemplate?.sql_template || "",
      params_schema: detectedTemplate?.params_schema || [],
      default_params: detectedTemplate?.default_params || {},
      column_meta: extractColumnMetaFromAgentMessage(agentMessage),
      analysis_mode: "auto",
      tags_input: deriveSavedReportTagsInput(requirementIntent, originalQuery),
    };
    showSaveReportModal.value = true;
  };

  const openEditReportModal = (report: any) => {
    isEditingReport.value = true;
    editingReportId.value = report.id;
    saveReportForm.value = {
      id: report.id,
      title: report.title || "",
      description: report.description || "",
      sql_content: report.sql_content || "",
      dataset_id: report.dataset_id ?? null,
      dataset_name: report.dataset_name || "",
      data_source: report.data_source || "default_clickhouse",
      original_query: report.original_query || "",
      mode: report.mode || "static_sql",
      sql_template: report.sql_template || "",
      params_schema: report.params_schema || [],
      default_params: report.default_params || {},
      column_meta: report.column_meta || null,
      analysis_mode: "auto",
      tags_input: Array.isArray(report.tags) ? report.tags.join(", ") : "",
    };
    showSaveReportModal.value = true;
  };

  const closeSavedReportEditor = () => {
    showSaveReportModal.value = false;
    isEditingReport.value = false;
    editingReportId.value = null;
  };

  const handleSavedReportEditorCreated = () => {
    closeSavedReportEditor();
  };

  const savedReportNeedsRunOptions = (report: SavedReportPayload) => {
    return (
      report.mode === "param_sql" &&
      Array.isArray(report.params_schema) &&
      report.params_schema.length > 0
    );
  };

  const savedReportUsesMonthRange = (report?: SavedReportPayload | null) => {
    return Boolean(
      report?.params_schema?.some(
        (item: any) => item?.type === "month_range" || item?.name === "month_range"
      )
    );
  };

  const savedReportUsesDateRange = (report?: SavedReportPayload | null) => {
    return Boolean(
      report?.params_schema?.some(
        (item: any) => item?.type === "date_range" || item?.name === "date_range"
      )
    );
  };

  let suppressSavedReportRunPreviewWatch = false;

  const prepareSavedReportRunForm = (report: SavedReportPayload) => {
    suppressSavedReportRunPreviewWatch = true;
    const defaults = report.default_params || {};
    const customParams: Record<string, any> = {};
    for (const item of report.params_schema || []) {
      const type = String(item?.type || "");
      const name = String(item?.name || "");
      if (
        !name ||
        type === "date_range" ||
        type === "month_range" ||
        name === "date_range" ||
        name === "month_range"
      ) {
        continue;
      }
      customParams[name] =
        defaults[name] ?? item.default ?? (type === "select" ? item.options?.[0] ?? "" : "");
    }
    reportRunForm.value = {
      dateRange: String(defaults.date_range || "month_start_to_today"),
      startDate: String(defaults.start_date || todayDateString()),
      endDate: String(defaults.end_date || todayDateString()),
      monthRange: String(defaults.month_range || "last_6_completed_months"),
      startMonth: String(defaults.start_month || todayMonthString()),
      endMonth: String(defaults.end_month || todayMonthString()),
      customParams,
      autoAnalyze: true,
    };
    nextTick(() => {
      suppressSavedReportRunPreviewWatch = false;
    });
  };

  let savedReportPreviewSeq = 0;
  let savedReportPreviewAbort: AbortController | null = null;

  const previewSavedReportRun = async () => {
    const report = pendingSavedReport.value;
    if (!report) return;
    const seq = ++savedReportPreviewSeq;
    savedReportPreviewAbort?.abort();
    const controller = new AbortController();
    savedReportPreviewAbort = controller;
    isPreviewingSavedReport.value = true;
    reportRunPreview.value = null;
    try {
      const res = await axios.post(
        `/api/portal/saved-reports/${report.id}/preview`,
        {
          params: buildSavedReportRunParams(pendingSavedReport.value, reportRunForm.value),
          analysis_mode: "auto",
        },
        { signal: controller.signal }
      );
      if (seq !== savedReportPreviewSeq) return;
      reportRunPreview.value = res.data?.data || null;
    } catch (error: any) {
      if (controller.signal.aborted || seq !== savedReportPreviewSeq) return;
      console.error("Failed to preview saved report:", error);
      reportRunPreview.value = {
        rendered_sql: report.sql_content,
        permission_status: "unknown",
        permission_message: extractSavedReportExecuteErrorMessage(error),
        can_run: true,
      };
    } finally {
      if (seq === savedReportPreviewSeq) {
        isPreviewingSavedReport.value = false;
      }
    }
  };

  let savedReportPreviewTimer: ReturnType<typeof setTimeout> | null = null;

  const scheduleSavedReportPreview = (immediate = false) => {
    if (!showReportRunModal.value || !pendingSavedReport.value) return;
    if (!immediate && suppressSavedReportRunPreviewWatch) return;
    if (savedReportPreviewTimer) clearTimeout(savedReportPreviewTimer);
    if (immediate) {
      void previewSavedReportRun();
      return;
    }
    // 参数变更后立即清空旧预览，防止 250ms 防抖窗内直接点执行绕过权限校验。
    reportRunPreview.value = null;
    savedReportPreviewTimer = setTimeout(() => {
      savedReportPreviewTimer = null;
      void previewSavedReportRun();
    }, 250);
  };

  watch(showReportRunModal, (visible) => {
    if (!visible) {
      if (savedReportPreviewTimer) {
        clearTimeout(savedReportPreviewTimer);
        savedReportPreviewTimer = null;
      }
      savedReportPreviewAbort?.abort();
      savedReportPreviewAbort = null;
    }
  });

  watch(
    () => [
      reportRunForm.value.dateRange,
      reportRunForm.value.startDate,
      reportRunForm.value.endDate,
      reportRunForm.value.monthRange,
      reportRunForm.value.startMonth,
      reportRunForm.value.endMonth,
      JSON.stringify(reportRunForm.value.customParams),
    ],
    () => scheduleSavedReportPreview(false),
    { flush: "post" }
  );

  onUnmounted(() => {
    savedReportPreviewAbort?.abort();
    if (savedReportPreviewTimer) clearTimeout(savedReportPreviewTimer);
  });

  const isReportExecutionBlocked = () =>
    Boolean(
      options.isProcessing.value
      || options.remoteRunBusy.value
      || options.recoveryLocking.value
      || options.pendingPermissionLocking.value
      || options.sendLocked.value,
    );

  const handleExecuteSavedReport = async (report: SavedReportPayload) => {
    if (!savedReportNeedsRunOptions(report)) {
      // 无参报表直接执行：忙态下先拦截，避免覆写正在运行或已打开弹窗的 pendingSavedReport。
      if (isReportExecutionBlocked()) return;
      pendingSavedReport.value = report;
      reportRunPreview.value = null;
      await executeSavedReportWithOptions(report);
      return;
    }
    pendingSavedReport.value = report;
    reportRunPreview.value = null;
    showReportRunModal.value = true;
    prepareSavedReportRunForm(report);
    scheduleSavedReportPreview(true);
  };

  const executeSavedReportWithOptions = async (reportArg?: SavedReportPayload | null) => {
    const report = reportArg || pendingSavedReport.value;
    if (!report) return;
    if (
      options.isProcessing.value
      || options.remoteRunBusy.value
      || options.recoveryLocking.value
      || options.pendingPermissionLocking.value
      || options.sendLocked.value
    ) {
      return;
    }
    if (
      savedReportNeedsRunOptions(report) &&
      (isPreviewingSavedReport.value || !reportRunPreview.value)
    ) {
      options.showToast("请等待运行预览完成后再执行。", "error");
      return;
    }
    if (reportRunPreview.value?.can_run === false) {
      options.showToast("暂无该报表所需数据权限，无法运行。", "error");
      return;
    }

    // 冻结本轮报表的运行参数快照：后续 await nextTick 期间即使弹窗被重新打开，
    // 也不会拿另一张报表的定义去拼接当前报表的执行参数。
    const frozenRunParams = buildSavedReportRunParams(report, reportRunForm.value);
    showReportRunModal.value = false;

    if (options.getShowPortalDrawer() && !options.getPortalKeepOpenOnQuestion()) {
      options.closePortalDrawer();
    }

    // 保证有会话 ID，否则 Redis last_data_result 无法写入，后续「可视化分析」会丢上下文
    if (!options.conversationId.value) {
      options.generateNewConversation();
    }
    options.clearKnownEmptyConversation(options.conversationId.value);

    const reportConversationId = options.conversationId.value;
    if (!reportConversationId) return;
    // 取消挂起中的历史收敛轮询，防止重试耗尽兜底误判当前固化报表为僵尸锁。
    options.cancelPendingHistorySync?.();
    const savedReportRunToken = ++savedReportRunSeq;
    const isConversationGone = () =>
      options.isEmbedUnmounted() || options.conversationId.value !== reportConversationId;
    const isReportRunCurrent = () => savedReportRunToken === savedReportRunSeq;

    isSavedReportRunning.value = true;
    options.isProcessing.value = true;
    const agentMsg = ref<Message>({
      id: Date.now() + 1,
      role: "agent",
      agentName: "chat-bi",
      agentDisplayName: "数据智能助手",
      isSavedReportResult: true,
      content: "",
      isThinking: true,
      thinkingText: "正在执行固化报表，请稍候...",
      logs: [],
      thoughtStartTime: Date.now(),
      thoughtDuration: "0.0",
      isThoughtExpanded: false,
      isCitationsExpanded: false,
      timestamp: new Date().toISOString(),
    });
    // 不能用“messages 数组引用是否相同”判断气泡是否失效：加载更多历史会整体替换数组，
    // 但原有消息对象（包括本报表气泡）仍在列表里。按对象是否仍属于当前列表判断，才不会
    // 把正常加载更多的报表误判成 stale 并丢弃结果。
    const isReportBubbleStale = () =>
      !isReportRunCurrent()
      || isConversationGone()
      || !options.messages.value.includes(agentMsg.value);

    try {
      options.messages.value.push({
        id: Date.now(),
        role: "user",
        content: `执行固化 SQL 报表: ${report.title}`,
        timestamp: new Date().toISOString(),
      });
      options.messages.value.push(agentMsg.value);
      options.autoScrollEnabled.value = true;
      await nextTick();
      if (isReportBubbleStale()) return;
      options.scrollToBottom(true);

      const res = await axios.post(
        `/api/portal/saved-reports/${report.id}/execute`,
        {
          params: frozenRunParams,
          analysis_mode: "auto",
          defer_analysis: true,
        },
        {
          params: { conversation_id: reportConversationId },
          timeout: 60000,
        }
      );
      if (isReportBubbleStale()) return;

      agentMsg.value.isThinking = false;
      agentMsg.value.thinkingText = "";

      let detailsText = "";
      let execResult: any = null;

      if (res.data && res.data.data !== undefined) {
        execResult = {
          ...res.data.data,
          analysis_status: res.data.data?.analysis_status || "deferred",
        };
        agentMsg.value.content = composeSavedReportExecuteMarkdown(report.title, execResult);
        detailsText = `${report.sql_content}\n--- 结果 ---\n${
          typeof execResult === "object" ? JSON.stringify(execResult, null, 2) : String(execResult)
        }`;
        agentMsg.value.permissionNotice = execResult?.permission_notice;
        if (execResult?.chatbi_insight?.actions?.length) {
          agentMsg.value.chatbiInsight = execResult.chatbi_insight;
        }
      } else {
        agentMsg.value.content = composeSavedReportExecuteMarkdown(report.title, null);
        detailsText = `${report.sql_content}\n--- 结果 ---\n无`;
      }

      agentMsg.value.logs = [
        {
          id: `log_${Date.now()}`,
          name: "execute_sql_query",
          title: "工具完成: execute_sql_query",
          category: "sql",
          status: "success",
          isExpanded: false,
          details: detailsText,
        },
      ];
      if (pendingSavedReport.value === report) {
        pendingSavedReport.value = null;
      }

      if (execResult) {
        try {
          agentMsg.value.isThinking = true;
          agentMsg.value.thinkingText = "正在生成业务解读…";
          const analyzeRes = await axios.post(
            `/api/portal/saved-reports/${report.id}/analyze`,
            {
              conversation_id: reportConversationId,
              run_id: execResult.run_id,
            },
            {
              params: { conversation_id: reportConversationId },
              timeout: 120000,
            }
          );
          if (isReportBubbleStale()) return;
          const merged = mergeSavedReportAnalysisIntoResult(
            execResult,
            analyzeRes.data?.data || {}
          );
          agentMsg.value.content = composeSavedReportExecuteMarkdown(report.title, merged);
        } catch (analyzeError) {
          if (isReportBubbleStale()) return;
          console.warn("Failed to analyze saved report:", analyzeError);
          agentMsg.value.content = composeSavedReportExecuteMarkdown(report.title, {
            ...execResult,
            analysis_status: "error",
          });
        } finally {
          if (!isReportBubbleStale()) {
            agentMsg.value.isThinking = false;
            agentMsg.value.thinkingText = "";
          }
        }
      }
    } catch (error: any) {
      if (isReportBubbleStale()) return;
      console.error("Failed to execute saved report:", error);
      agentMsg.value.isThinking = false;
      agentMsg.value.thinkingText = "";

      const errorMsg = extractSavedReportExecuteErrorMessage(error);

      agentMsg.value.content = `### 报表执行失败\n\n在直连执行 SQL 报表时遇到错误：\n\n\`\`\`\n${errorMsg}\n\`\`\``;
      agentMsg.value.logs = [
        {
          id: `log_${Date.now()}`,
          name: "execute_sql_query",
          title: "工具完成: execute_sql_query",
          category: "sql",
          status: "error",
          isExpanded: false,
          details: `${report.sql_content}\n--- 错误 ---\n${errorMsg}`,
        },
      ];
    } finally {
      if (isReportRunCurrent()) {
        isSavedReportRunning.value = false;
      }
      // 清锁只校验“这一轮报表是否仍是当前持锁者”和会话归属；同一会话内刷新历史会替换
      // messages 数组，但报表仍持有这把输入锁，不能因此让它永远不释放。
      if (isReportRunCurrent() && !isConversationGone()) {
        options.isProcessing.value = false;
        await nextTick();
        options.scrollToBottom(true);
      }
    }
  };

  return {
    showSaveReportModal,
    isEditingReport,
    editingReportId,
    saveReportForm,
    showReportRunModal,
    pendingSavedReport,
    isPreviewingSavedReport,
    reportRunPreview,
    reportRunForm,
    isSavedReportRunning,
    openSaveReportModal,
    openEditReportModal,
    closeSavedReportEditor,
    handleSavedReportEditorCreated,
    savedReportNeedsRunOptions,
    savedReportUsesMonthRange,
    savedReportUsesDateRange,
    handleExecuteSavedReport,
    executeSavedReportWithOptions,
    invalidateSavedReportRuns,
  };
}
