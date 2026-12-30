import { computed, nextTick, onUnmounted, ref, watch } from "vue";
import axios from "@/utils/axios";
import { useWorkspaceCanvas } from "@/composables/chat/useWorkspaceCanvas";
import {
  isDirectRenderableUrl,
  resolvePublicUploadsPreviewUrl,
} from "@/utils/workspaceFilePreview";
import type { ToastType } from "@/composables/useToast";
import type { Message } from "@/types/embedChat";

export interface UseEmbedCitationsAndPreviewOptions {
  getConversationId: () => string;
  getIsMobile: () => boolean;
  showToast: (message: string, type?: ToastType, duration?: number) => number;
  sendMessage: (overrides?: { content?: string }) => Promise<void>;
}

/**
 * 审计载荷预览文本解码：后端 bound_audit_payload 对超 64KB 载荷使用 ensure_ascii=True 序列化，
 * 这里还原合法转义以便用户阅读。
 */
export const decodeAuditPreviewText = (rawPreview: string): string => {
  const preview = String(rawPreview || "");
  const rawPrefixMatch = preview.match(/^\{\s*"raw"\s*:\s*"/);
  if (!rawPrefixMatch) {
    // 非 {"raw": ...} 的 dict/list 截断预览也还原安全字符范围的 \uXXXX（跳过控制字符、引号与反斜杠），
    // 让中文可直接阅读且不破坏 JSON 骨架。
    return preview.replace(/\\u([0-9a-fA-F]{4})/g, (match, hex: string) => {
      const code = parseInt(hex, 16);
      if (code < 0x20 || code === 0x22 || code === 0x5c) return match;
      return String.fromCharCode(code);
    });
  }
  const body = preview.slice(rawPrefixMatch[0].length);
  // 还原合法的 JSON 字符串转义（\uXXXX、\n、\r、\t、\"、\\），末尾不完整转义保持原样不报错
  return body.replace(/\\(u[0-9a-fA-F]{4}|["\\/bfnrt])/g, (match, esc: string) => {
    if (esc.startsWith("u")) {
      return String.fromCharCode(parseInt(esc.slice(1), 16));
    }
    switch (esc) {
      case "n":
        return "\n";
      case "r":
        return "\r";
      case "t":
        return "\t";
      case "b":
        return "\b";
      case "f":
        return "\f";
      case '"':
        return '"';
      case "\\":
        return "\\";
      case "/":
        return "/";
      default:
        return match;
    }
  });
};

export function useEmbedCitationsAndPreview(options: UseEmbedCitationsAndPreviewOptions) {
  // --- Trace 抽屉与工具完整输出抽屉 ---
  const embedTraceId = ref("");
  const showEmbedTrace = ref(false);

  const openEmbedTrace = (traceId: string) => {
    embedTraceId.value = traceId;
    showEmbedTrace.value = true;
  };

  /**
   * 「查看完整输出」抽屉的状态与取数。
   *
   * 时间线里的工具输出受 `tool_log_display_max_chars` 限制（默认 4000 字符），超出的部分
   * 只存在于审计轨迹（`/api/v1/chat/logs/{trace_id}` 的 step.tool_output，上限 64KB）。
   * 匹配策略：优先在全量 steps 中按 `meta_info.tool_call_id` 精确匹配；老数据无该字段时
   * 再按 `tool_name` 过滤，有 `fullChars` 按长度差值最小挑，无 `fullChars` 降序取最长。
   */
  const toolOutputDrawer = ref<{
    show: boolean;
    toolName: string;
    toolCallId: string;
    content: string;
    fullChars: number;
    loading: boolean;
    auditTruncated: boolean;
  }>({
    show: false,
    toolName: "",
    toolCallId: "",
    content: "",
    fullChars: 0,
    loading: false,
    auditTruncated: false,
  });

  /**
   * 请求代次：连续点开两个工具时，先发的请求可能后到。只让最后一次点击的响应落地，
   * 否则会出现「点了 B 却显示 A 的输出」——比加载失败更难察觉。
   */
  let toolOutputRequestSeq = 0;

  const closeToolOutputDrawer = () => {
    toolOutputRequestSeq += 1;
    toolOutputDrawer.value = { ...toolOutputDrawer.value, show: false };
  };

  const openToolOutputDrawer = async (
    msg: any,
    payload: { toolName: string; toolCallId: string; fullChars: number },
  ) => {
    toolOutputDrawer.value = {
      show: true,
      toolName: payload?.toolName || "",
      toolCallId: payload?.toolCallId || "",
      content: "",
      fullChars: Number(payload?.fullChars || 0),
      loading: true,
      auditTruncated: false,
    };
    toolOutputRequestSeq += 1;
    const requestSeq = toolOutputRequestSeq;
    const traceId = String(msg?.trace_id || msg?.traceId || "").trim();
    if (!traceId) {
      toolOutputDrawer.value = { ...toolOutputDrawer.value, loading: false };
      return;
    }
    try {
      const res = await axios.get(`/api/v1/chat/logs/${encodeURIComponent(traceId)}`);
      const steps: any[] = res.data?.data?.steps || [];
      const wanted = String(payload?.toolName || "").trim();
      const wantedCallId = String(payload?.toolCallId || "").trim();
      const targetFullChars = Number(payload?.fullChars || 0);
      // 1. 先在全量带输出的步骤里按 tool_call_id 精确匹配（不被 tool_name 缺失卡死）；
      const exactMatch = wantedCallId
        ? steps.find(
            (step) =>
              step?.tool_output &&
              String(step?.meta_info?.tool_call_id || "") === wantedCallId,
          )
        : undefined;
      // 2. 老数据无 tool_call_id 时按 tool_name 过滤：
      //    有 fullChars 按与原文字符数最接近排；无 fullChars（0）时降序取最长，避免挑出最短的成功回执。
      const candidates = exactMatch
        ? []
        : steps.filter(
            (step) =>
              Boolean(wanted) &&
              String(step?.tool_name || "") === wanted &&
              step?.tool_output,
          );
      const pick =
        exactMatch ??
        (targetFullChars > 0
          ? [...candidates].sort(
              (a, b) =>
                Math.abs(JSON.stringify(a.tool_output).length - targetFullChars) -
                Math.abs(JSON.stringify(b.tool_output).length - targetFullChars),
            )[0]
          : [...candidates].sort(
              (a, b) => JSON.stringify(b.tool_output).length - JSON.stringify(a.tool_output).length,
            )[0]);
      let content = "";
      let auditTruncated = false;
      if (pick) {
        const out: any = pick.tool_output;
        // 审计载荷有两种形态（见 audit_payload.bound_audit_payload）：
        //   未被裁剪 → 原样的字符串/对象；被裁剪 → {__audit_trace, preview}。
        // 后者的 preview 是被切过的 JSON 文本，对 {"raw": "..."} 形态做轻量还原并如实标注截断。
        if (out && typeof out === "object" && out.__audit_trace) {
          content = decodeAuditPreviewText(String(out.preview || ""));
          auditTruncated = Boolean(out.__audit_trace.truncated);
        } else if (typeof out === "string") {
          content = out;
        } else if (out && typeof out.raw === "string") {
          // 后端落库时把字符串输出统一包成 {"raw": "..."}（便于审计列保持 JSON 类型）：
          // 不解包的话用户看到的是转义后的 {"raw": "line1\nline2"}，换行全成字面量。
          content = out.raw;
        } else if (out && typeof out.text === "string") {
          content = out.text;
        } else if (out !== undefined && out !== null) {
          content = JSON.stringify(out, null, 2);
        }
      }
      if (requestSeq !== toolOutputRequestSeq) return;
      toolOutputDrawer.value = {
        ...toolOutputDrawer.value,
        toolName: toolOutputDrawer.value.toolName || String(pick?.tool_name || ""),
        content,
        auditTruncated,
        loading: false,
      };
    } catch (err) {
      // 取不到就如实说明（抽屉里有兜底文案），不要假装完整
      console.warn("Failed to load full tool output", err);
      if (requestSeq !== toolOutputRequestSeq) return;
      toolOutputDrawer.value = { ...toolOutputDrawer.value, loading: false };
    }
  };

  // --- 画布、工作区路径解析与文件/图片预览 ---
  const resolveFileUrl = (rawUrl: string): string => {
    if (!rawUrl) return "";
    let url = rawUrl;
    if (url.includes("###HTML_TAG_PLACEHOLDER_")) {
      url = url.replace(/###HTML_TAG_PLACEHOLDER_\d+###/g, "").trim();
    }
    if (isDirectRenderableUrl(url)) {
      return url;
    }
    const publicUploadUrl = resolvePublicUploadsPreviewUrl(url);
    if (publicUploadUrl) return publicUploadUrl;
    // 兼容绝对路径与相对物理路径，只要它不属于静态路由与API接口路由，均通过后端预览API拉取
    if (
      !url.startsWith("/static/") &&
      !url.startsWith("/api/") &&
      !url.startsWith("/assets/")
    ) {
      const cid = options.getConversationId();
      const convParam = cid ? `&conversation_id=${encodeURIComponent(cid)}` : "";
      return `/api/v1/chat/fs/preview?path=${encodeURIComponent(url)}${convParam}`;
    }
    return url;
  };

  const {
    canvasVisible,
    canvasPinned,
    canvasFromWorkspace,
    canvasData,
    handleWorkspaceFilePreview,
    handleGeneratedFilePreview,
    handleOpenCanvas,
    closeCanvas,
    revokeActiveBlobUrl,
  } = useWorkspaceCanvas({
    getConversationId: options.getConversationId,
    resolveFileUrl,
    showToast: options.showToast,
    isMobile: options.getIsMobile,
  });

  onUnmounted(() => {
    toolOutputRequestSeq += 1;
    revokeActiveBlobUrl();
  });

  const userWorkspaceRoot = ref<string>("");
  const handleWorkspaceRootChange = (root: string) => {
    if (root) userWorkspaceRoot.value = root;
  };
  let userWorkspaceRootLoading = false;
  let userWorkspaceRootRequestSeq = 0;
  const ensureUserWorkspaceRoot = async () => {
    if (userWorkspaceRoot.value || userWorkspaceRootLoading) return;
    const requestSeq = ++userWorkspaceRootRequestSeq;
    userWorkspaceRootLoading = true;
    try {
      const res = await axios.get("/api/v1/chat/fs/list");
      if (requestSeq !== userWorkspaceRootRequestSeq) return;
      const root = res.data?.data?.user_workspace_root;
      if (typeof root === "string" && root) {
        userWorkspaceRoot.value = root;
      }
    } catch {
      /* 静默失败，不影响画布预览 */
    } finally {
      if (requestSeq === userWorkspaceRootRequestSeq) userWorkspaceRootLoading = false;
    }
  };
  watch(
    () => canvasVisible.value && Boolean(canvasData.value?.sourcePath),
    (needRoot) => {
      if (needRoot && !userWorkspaceRoot.value) {
        void ensureUserWorkspaceRoot();
      }
    },
  );

  const handleAnalyzeDiff = async (question: string) => {
    canvasVisible.value = false;
    await options.sendMessage({ content: question });
  };

  const handleAnalyzeCodeOutput = async (question: string) => {
    canvasVisible.value = false;
    await options.sendMessage({ content: question });
  };

  const handlePreviewImageUrl = (url: string, filename: string) => {
    handleOpenCanvas({
      type: "image",
      title: filename || "图片预览",
      content: url,
    });
  };

  const canPreviewFile = (file: any) => {
    const ext = (file.ext || "").toLowerCase();
    return (
      ext === 'html' || ext === 'htm' ||
      ext === "pdf" ||
      ext === "csv" ||
      ext === "jpg" ||
      ext === "jpeg" ||
      ext === "png" ||
      ext === "webp" ||
      ext === "gif"
    );
  };

  const handlePreviewFile = (file: any) => {
    const ext = (file.ext || "").toLowerCase();
    let type: "html" | "pdf" | "csv" | "image" = "image";
    if (ext === "html" || ext === "htm") type = "html";
    else if (ext === "pdf") type = "pdf";
    else if (ext === "csv") type = "csv";

    handleOpenCanvas({
      type,
      title: file.filename,
      content: file.url,
    });
  };

  // --- 知识库引用弹窗与 RAG 原文预览 ---
  const citationPopover = ref<{
    visible: boolean;
    citation: any;
    anchorRect: DOMRect | null;
    anchorEl: HTMLElement | null;
  }>({
    visible: false,
    citation: null,
    anchorRect: null,
    anchorEl: null,
  });

  const closeCitationPopover = () => {
    citationPopover.value.visible = false;
    citationPopover.value.citation = null;
    citationPopover.value.anchorRect = null;
    citationPopover.value.anchorEl = null;
  };

  const openCitationPopover = (citation: any, event: MouseEvent | HTMLElement) => {
    const anchor = event instanceof HTMLElement ? event : (event.currentTarget as HTMLElement);
    if (!anchor) return;

    if (citationPopover.value.visible && citationPopover.value.citation === citation) {
      closeCitationPopover();
      return;
    }

    const rect = anchor.getBoundingClientRect();
    citationPopover.value = {
      visible: true,
      citation,
      anchorRect: new DOMRect(rect.x, rect.y, rect.width, rect.height),
      anchorEl: anchor,
    };
  };

  const resolveCitation = (msg: Message, citeId: string) => {
    if (!msg.citations || msg.citations.length === 0) return null;

    let target = msg.citations.find(
      (c) =>
        String(c.id) === String(citeId) ||
        String(c.chunk_id) === String(citeId) ||
        String(c.chunk_id)?.endsWith(String(citeId)),
    );

    if (!target && /^\d+$/.test(citeId)) {
      const idx = parseInt(citeId);
      target = msg.citations[idx - 1] || msg.citations[idx];
    }

    return target || null;
  };

  /** Fig. n 只是 Markdown 渲染器的兼容匹配面，并非知识库引用，不能据此提示「已过期」 */
  const isKnowledgeCitationBadge = (text: string) => /^\s*[\[【]\s*ID\s*:/i.test(text);

  const handleShowCitation = async (msg: Message, citeId: string, anchor?: HTMLElement) => {
    const anchorEl =
      anchor || (document.querySelector(`[data-cite-id="${citeId}"]`) as HTMLElement | null);

    const target = resolveCitation(msg, citeId);
    if (!target) {
      // 引用详情走 Redis 旁路存储且有 TTL：历史消息解析不到即已过期，
      // 流式进行中则可能只是事件还没到，两种状态必须区分。
      if (!isKnowledgeCitationBadge(anchorEl?.textContent || "")) return;
      options.showToast(
        msg.isHistory ? "引用详情已过期，正文中的引用标记已无法展开" : "引用详情加载中，请稍候",
        msg.isHistory ? "warning" : "info",
      );
      return;
    }

    msg.isCitationsExpanded = true;
    await nextTick();
    if (anchorEl) {
      anchorEl.scrollIntoView({ block: "nearest", behavior: "smooth" });
      openCitationPopover(target, anchorEl);
    }
  };

  const ragPreviewVisible = ref(false);
  const ragPreviewDatasetId = ref("");
  const ragPreviewDocId = ref("");
  const ragPreviewDocName = ref("");
  const ragPreviewPageNo = ref<string | number>(1);
  const ragPreviewContent = ref("");

  const ragPreviewFileUrl = computed(() => {
    if (!ragPreviewDatasetId.value || !ragPreviewDocId.value) return "";
    const datasetId = encodeURIComponent(ragPreviewDatasetId.value);
    const docId = encodeURIComponent(ragPreviewDocId.value);
    return `/api/portal/ragflow/datasets/${datasetId}/documents/${docId}/file`;
  });

  const handleViewOriginal = (citation: any) => {
    closeCitationPopover();
    if (citation.source_type === "web") {
      if (citation.link) {
        window.open(citation.link, "_blank");
      }
    } else {
      ragPreviewDatasetId.value = citation.dataset_id || "";
      ragPreviewDocId.value = citation.doc_id || "";
      ragPreviewDocName.value = citation.doc_name || "文件预览";
      ragPreviewPageNo.value = citation.page_no || 1;
      ragPreviewContent.value = citation.content || "";
      ragPreviewVisible.value = Boolean(ragPreviewDatasetId.value && ragPreviewDocId.value);
    }
  };

  /**
   * 换身份时立即收起并清空属于上一位用户的预览现场：
   * 工具完整输出/引用弹层/RAG 原文预览/画布。
   * 同时作废在途的工具输出读取，防止旧响应晚到重新填回。
   */
  const resetEmbedCitationsForIdentityChange = () => {
    toolOutputRequestSeq += 1;
    toolOutputDrawer.value = {
      show: false,
      toolName: "",
      toolCallId: "",
      content: "",
      fullChars: 0,
      loading: false,
      auditTruncated: false,
    };
    closeCitationPopover();
    ragPreviewVisible.value = false;
    ragPreviewDatasetId.value = "";
    ragPreviewDocId.value = "";
    ragPreviewDocName.value = "";
    ragPreviewPageNo.value = 1;
    ragPreviewContent.value = "";
    embedTraceId.value = "";
    showEmbedTrace.value = false;
    closeCanvas();
    userWorkspaceRootRequestSeq += 1;
    userWorkspaceRootLoading = false;
    userWorkspaceRoot.value = "";
  };

  return {
    embedTraceId,
    showEmbedTrace,
    openEmbedTrace,
    toolOutputDrawer,
    closeToolOutputDrawer,
    openToolOutputDrawer,
    resolveFileUrl,
    canvasVisible,
    canvasPinned,
    canvasFromWorkspace,
    canvasData,
    handleWorkspaceFilePreview,
    handleGeneratedFilePreview,
    handleOpenCanvas,
    closeCanvas,
    revokeActiveBlobUrl,
    userWorkspaceRoot,
    handleWorkspaceRootChange,
    handleAnalyzeDiff,
    handleAnalyzeCodeOutput,
    handlePreviewImageUrl,
    canPreviewFile,
    handlePreviewFile,
    citationPopover,
    closeCitationPopover,
    openCitationPopover,
    resolveCitation,
    isKnowledgeCitationBadge,
    handleShowCitation,
    ragPreviewVisible,
    ragPreviewDatasetId,
    ragPreviewDocId,
    ragPreviewDocName,
    ragPreviewPageNo,
    ragPreviewContent,
    ragPreviewFileUrl,
    handleViewOriginal,
    resetEmbedCitationsForIdentityChange,
  };
}
