import { onUnmounted, ref, watch } from "vue";
import axios from "@/utils/axios";
import { openGeneratedFileInCanvas } from "@/utils/generatedFilePreview";
import { readErrorDetail } from "@/utils/httpErrorDetail";
import {
  openWorkspaceFileInCanvas,
  isSameWorkspacePreviewPath,
  isWorkspaceHtmlPreview,
  computeServeRenewalDelay,
  requestWorkspaceServeTicket,
  resolveWorkspaceScriptLanguage,
  resolveWorkspaceCanvasType,
  resolveDocumentViewerMime,
  shouldAttachWorkspaceSourcePath,
  getWorkspaceFileExtension,
  OFFICE_PREVIEW_EXTENSIONS,
  shouldDownloadInsteadOfPreview,
  downloadWorkspaceFile,
} from "@/utils/workspaceFilePreview";
import { decodeAxiosTextData } from "@/utils/textEncoding";
import type { WorkspaceTextEncoding } from "@/utils/textEncoding";
import type { CanvasPanelData } from "@/types/canvas";

export type { WorkspaceCanvasType } from "@/types/canvas";

/** 打开画布的输入负载：与画布面板数据同构 */
export type WorkspaceCanvasPayload = CanvasPanelData;

export interface UseWorkspaceCanvasOptions {
  getConversationId: () => string;
  resolveFileUrl: (url: string) => string;
  showToast: (message: string, type?: "success" | "error" | "warning" | "info") => void;
  normalizeDirectPayloadTitle?: boolean;
  /** 窄屏：画布全屏置顶遮罩，不自动钉住侧栏（工作区可保持打开） */
  isMobile?: () => boolean;
  /** `handleOpenCanvas` 默认是否钉住侧栏：聊天页默认 true，独立工作空间页传 false 以浮层打开 */
  defaultPinned?: boolean;
}

export function useWorkspaceCanvas(options: UseWorkspaceCanvasOptions) {
  const canvasVisible = ref(false);
  const canvasFromWorkspace = ref(false);
  const workspaceCanvasPreviewPath = ref<string | null>(null);
  const canvasData = ref<WorkspaceCanvasPayload | null>(null);
  const canvasPinned = ref(false);
  const activeBlobUrl = ref("");
  let previewSeq = 0;
  let serveRenewalTimer: ReturnType<typeof setTimeout> | null = null;
  /** 当前排期对应的票据上下文：画布被隐藏时定时器会清掉，重新显示要能续上。 */
  let serveRenewalContext: {
    path?: string;
    artifactId?: string;
    filename: string;
    serveUrl: string;
    expiresAt: number;
  } | null = null;

  /** 只清定时器、保留上下文：画布暂时隐藏时用，重新显示可以续上。 */
  const clearServeRenewalTimer = () => {
    if (serveRenewalTimer === null) return;
    clearTimeout(serveRenewalTimer);
    serveRenewalTimer = null;
  };

  /** 连上下文一起清：画布关闭/组件卸载时用。 */
  const clearServeRenewal = () => {
    serveRenewalContext = null;
    clearServeRenewalTimer();
  };

  /** 画布重新显示时把续签续上：定时器在隐藏时被清掉了，不补回来就回到「10 分钟后全是 403」。 */
  const resumeServeRenewal = () => {
    if (serveRenewalTimer !== null) return;
    const context = serveRenewalContext;
    if (!context || !canvasData.value) return;
    if (String(canvasData.value.serveUrl || "") !== context.serveUrl) return;
    scheduleServeRenewal(context);
  };

  /**
   * 目录预览票据到期前自动续签。
   *
   * 签名在路径段里，续签等于换一个 iframe 地址 —— 页面会重载一次，这是「换票」的必然
   * 代价（不像 Cookie 那样能悄悄续）。不续的话，画布停留超过 10 分钟后，iframe 内任何
   * 相对链接、翻页、懒加载都会撞 403 JSON，而用户没有任何恢复入口。
   */
  const scheduleServeRenewal = (params: {
    path?: string;
    artifactId?: string;
    filename: string;
    serveUrl: string;
    expiresAt: number;
  }) => {
    clearServeRenewalTimer();
    const delay = computeServeRenewalDelay(params.expiresAt);
    // 桩数据/已过期（行为测试常用）不排期，避免留下一个永不过期的定时器
    if (delay <= 0) return;
    const stillShowing = () =>
      canvasVisible.value &&
      !!canvasData.value &&
      String(canvasData.value.serveUrl || "") === params.serveUrl;
    const timer = setTimeout(async () => {
      serveRenewalTimer = null;
      if (!stillShowing()) return;
      const ticket = await requestWorkspaceServeTicket({
        ...(params.path ? { path: params.path } : {}),
        ...(params.artifactId ? { artifactId: params.artifactId } : {}),
        name: params.filename,
        conversationId: options.getConversationId(),
      });
      if (!ticket || !stillShowing()) return;
      canvasData.value = {
        ...(canvasData.value as WorkspaceCanvasPayload),
        serveUrl: ticket.entryUrl,
        serveExpiresAt: ticket.expiresAt,
      };
      scheduleServeRenewal({ ...params, serveUrl: ticket.entryUrl, expiresAt: ticket.expiresAt });
    }, delay);
    // node 环境（行为测试）里别让待续签的定时器把进程挂住
    (timer as unknown as { unref?: () => void })?.unref?.();
    serveRenewalTimer = timer;
    serveRenewalContext = params;
  };

  /**
   * 取后端错误文案。
   *
   * 文本预览的 `transformResponse` 会原样透传响应体，图片/CSV 的 `responseType: "blob"`
   * 则会把错误 JSON 包在 Blob 里。统一复用 `readErrorDetail` 异步解包，避免后端写好的
   * 「文件不存在或已过期」「安全拦截」退化成通用提示。
   */
  const errorDetailFrom = async (error: any): Promise<string | undefined> => {
    return readErrorDetail(error?.response?.data);
  };

  /**
   * 文本预览一律取**原始字节**再自行解码。
   *
   * 不能用 `responseType: "text"`：那就是让浏览器按 UTF-8 解，GBK 的中文会变成一串
   * U+FFFD，而且这份结果一旦被画布编辑器保存回去，原文就永久没了（U+FFFD 不可逆）。
   * 判码见 `@/utils/textEncoding`。
   */
  const TEXT_PREVIEW_REQUEST_CONFIG = {
    responseType: "arraybuffer" as const,
    // 关闭 axios 的 JSON.parse：.json / 纯数字文本被解析成对象后就没法再当字节探编码了
    transformResponse: [(data: unknown) => data],
  };

  /**
   * 把响应体解码成文本，并带出探测到的原文件编码。
   *
   * `lossy` 为真表示原始字节已不可还原（解码失败后只能替换成 U+FFFD），此时禁止写回。
   */
  const decodePreviewText = (
    data: unknown,
  ): { text: string; encoding: WorkspaceTextEncoding; lossy: boolean } => {
    // 只走一处实现：自己再写一套「字符串化兜底」会让口径漂移——非字节输入在那边被当成
    // 不可信内容（lossy），这边却会 String(...) 出 "[object Object]" 并放行保存。
    return decodeAxiosTextData(data as ArrayBuffer | ArrayBufferView | string | null | undefined);
  };

  const revokeBlobUrlSafely = (url: string) => {
    if (!url) return;
    try {
      URL.revokeObjectURL(url);
    } catch (error) {
      console.warn("Revoke blob URL error:", error);
    }
  };

  const revokeActiveBlobUrl = () => {
    if (!activeBlobUrl.value) return;
    const prev = activeBlobUrl.value;
    activeBlobUrl.value = "";
    revokeBlobUrlSafely(prev);
  };

  const replaceActiveBlobUrl = (nextUrl: string) => {
    const prev = activeBlobUrl.value;
    activeBlobUrl.value = nextUrl;
    if (prev && prev !== nextUrl) {
      revokeBlobUrlSafely(prev);
    }
  };

  /** 有票据（serveUrl + 过期时间）才需要排续签；单文件 srcdoc 不需要。 */
  const scheduleServeRenewalFor = (
    data: WorkspaceCanvasPayload,
    path: string,
    filename: string,
    artifactId = "",
  ) => {
    if (!data.serveUrl || !data.serveExpiresAt) return;
    if (!path && !artifactId) return;
    scheduleServeRenewal({
      ...(path ? { path } : {}),
      ...(artifactId ? { artifactId } : {}),
      filename,
      serveUrl: data.serveUrl,
      expiresAt: data.serveExpiresAt,
    });
  };

  const closeCanvas = () => {
    previewSeq += 1;
    clearServeRenewal();
    canvasVisible.value = false;
    revokeActiveBlobUrl();
  };

  /**
   * 打开画布。
   *
   * @param pinByDefault 桌面端是否默认钉住。
   *   - 对话消息里打开（工具调用、对比、远程 HTML、直传 payload）：默认 `true`，
   *     钉住侧栏与对话并排，方便一边聊一边看画布；
   *   - 工作空间里打开文件预览：传 `false`，避免预览文件时把对话区占满。
   *   移动端一律不钉住（全屏置顶，压过工作区 z-125，关画布后工作区仍在）。
   */
  const showCanvas = (pinByDefault = true) => {
    const mobile = options.isMobile?.() ?? false;
    const allowDefaultPin = options.defaultPinned ?? true;
    canvasPinned.value = pinByDefault && !mobile && allowDefaultPin;
    canvasVisible.value = true;
  };

  watch(canvasVisible, (visible) => {
    if (visible) {
      resumeServeRenewal();
      return;
    }
    // 只停表、**不清上下文**：抽屉/浮层折叠再展开时还要靠它续签
    clearServeRenewalTimer();
    canvasFromWorkspace.value = false;
    workspaceCanvasPreviewPath.value = null;
    revokeActiveBlobUrl();
  });

  onUnmounted(() => {
    clearServeRenewal();
    revokeActiveBlobUrl();
  });

  const handleWorkspaceFilePreview = async (payload: { path: string; name: string }) => {
    if (
      canvasVisible.value &&
      canvasFromWorkspace.value &&
      isSameWorkspacePreviewPath(workspaceCanvasPreviewPath.value, payload.path)
    ) {
      closeCanvas();
      workspaceCanvasPreviewPath.value = null;
      return;
    }
    const seq = ++previewSeq;
    await openWorkspaceFileInCanvas({
      path: payload.path,
      name: payload.name,
      conversationId: options.getConversationId(),
      showToast: options.showToast,
      activeBlobUrlRef: activeBlobUrl,
      isStale: () => seq !== previewSeq,
      onOpen: (data) => {
        if (seq !== previewSeq) return;
        canvasFromWorkspace.value = true;
        workspaceCanvasPreviewPath.value = payload.path;
        canvasData.value = data as WorkspaceCanvasPayload;
        scheduleServeRenewalFor(canvasData.value, payload.path, payload.name);
        // 工作空间侧不默认钉住：预览文件时不该把对话区占满（对话侧仍默认钉住）
        showCanvas(false);
      },
    });
  };

  /**
   * 打开 AI 产物（「我的产出」抽屉里的预览动作）。
   *
   * **右侧钉住**（`canvasFromWorkspace = false` + `showCanvas(true)`），与消息正文里点
   * 产物链接的行为一致：一边聊一边看产出物。因此调用方（EmbedChat）要在**预览成功后
   * 收起产物抽屉** —— 否则右侧抽屉（z-125）与画布（z-145）会挤在同一侧。
   * 显式把 `canvasFromWorkspace` 置回 false 是必要的：上一次可能是工作区预览。
   *
   * 传入的 url 必须已绑定当前页面 Host（utils/generatedFileUrl.resolveGeneratedFileHref）：
   * 跨站嵌入时产物地址里是配置的 APP_PUBLIC_URL，当相对路径用会打到宿主域。
   */
  const handleGeneratedFilePreview = async (payload: { url: string; name: string }) => {
    const seq = ++previewSeq;
    const localBlobUrl = { value: "" };
    return openGeneratedFileInCanvas({
      url: payload.url,
      name: payload.name,
      showToast: options.showToast,
      activeBlobUrlRef: localBlobUrl,
      isStale: () => seq !== previewSeq,
      onOpen: (data) => {
        if (seq !== previewSeq) {
          revokeBlobUrlSafely(localBlobUrl.value);
          return;
        }
        replaceActiveBlobUrl(localBlobUrl.value);
        canvasFromWorkspace.value = false;
        canvasData.value = data;
        // 多文件 HTML 产物带 serveUrl 时按产物 ID 排续签，避免停留超过 10 分钟后相对资源全 403
        const artifactMatch = String(payload.url || "").match(
          /\/generated-files\/([0-9a-f]{32})(?:[?#/]|$)/i,
        );
        scheduleServeRenewalFor(
          canvasData.value,
          "",
          payload.name,
          artifactMatch ? artifactMatch[1] : "",
        );
        // 钉住：桌面端与对话并排，移动端由 showCanvas 内部自动降级为全屏
        showCanvas(true);
      },
    });
  };

  const handleOpenCanvas = async (payload: WorkspaceCanvasPayload) => {
    const seq = ++previewSeq;
    if (payload.type === "compare") {
      try {
        const url = new URL(payload.content.replace("canvas://", "http://localhost/"));
        const leftPath = url.searchParams.get("left") || "";
        const rightPath = url.searchParams.get("right") || "";
        const [leftDecoded, rightDecoded] = await Promise.all([
          axios
            .get(options.resolveFileUrl(leftPath), TEXT_PREVIEW_REQUEST_CONFIG)
            .then((response) => decodePreviewText(response.data)),
          axios
            .get(options.resolveFileUrl(rightPath), TEXT_PREVIEW_REQUEST_CONFIG)
            .then((response) => decodePreviewText(response.data)),
        ]);
        if (seq !== previewSeq) return;
        replaceActiveBlobUrl("");
        canvasData.value = {
          type: "compare",
          title: payload.title || "数据对比",
          content: leftDecoded.text,
          compareContent: rightDecoded.text,
          compareTitle: rightPath.split("/").pop() || "对比文件",
          // 对比视图不提供写回（没有单一 sourcePath 语义），编码只用于后续扩展；
          // 画布的编码提示条刻意不覆盖 compare（提示里「保存会保留原编码」对它不成立）
          textEncoding: leftDecoded.encoding,
          textDecodeLossy: leftDecoded.lossy || rightDecoded.lossy,
        };
        showCanvas();
      } catch (error: any) {
        if (seq !== previewSeq) return;
        console.error("加载对比文件失败:", error);
        let message = "加载对比文件失败";
        const detail = await errorDetailFrom(error);
        if (seq !== previewSeq) return;
        if (detail) message = detail;
        else if (error.response?.status === 404) message = "对比的文件不存在，可能已被删除或尚未生成。";
        else if (error.response?.status === 403) message = "权限拦截：无权访问该对比文件。";
        else message = error.message || String(error);
        options.showToast(message, "error");
      }
      return;
    }

    if (payload.content.startsWith("canvas://file")) {
      try {
        const url = new URL(payload.content.replace("canvas://", "http://localhost/"));
        let filePath = url.searchParams.get("path") || "";
        if (filePath.includes("###HTML_TAG_PLACEHOLDER_")) {
          filePath = filePath.replace(/###HTML_TAG_PLACEHOLDER_\d+###/g, "").trim();
        }
        const resolvedUrl = options.resolveFileUrl(filePath);
        const filename = payload.title || filePath.split("/").pop() || "文件预览";
        const canvasType = resolveWorkspaceCanvasType(filename);
        let nextData: WorkspaceCanvasPayload | null = null;
        let nextBlobUrl = "";
        // 画布只把 Office 当「文档预览」；文本格式留在 'code'，保住 markdown 渲染与代码编辑
        if (OFFICE_PREVIEW_EXTENSIONS.has(getWorkspaceFileExtension(filename)) || canvasType === "pdf") {
          // Office 与 PDF 只传鉴权 URL，Blob 交给 DocumentViewer 获取
          nextData = {
            type: canvasType === "pdf" ? "pdf" : "document",
            title: filename,
            content: resolvedUrl,
            documentMeta: {
              filename,
              mime:
                canvasType === "pdf"
                  ? "application/pdf"
                  : resolveDocumentViewerMime(filename),
            },
            downloadPath: filePath,
          };
        } else if (shouldDownloadInsteadOfPreview(filename)) {
          // 旧版二进制 .ppt：可识别但不预览，复用共享下载逻辑
          // （不要在此内联 link.download —— 见 test_workspace_document_preview_contract.py 的守卫）
          await downloadWorkspaceFile({
            path: filePath,
            name: filename,
            conversationId: options.getConversationId(),
            showToast: options.showToast,
          });
          return;
        } else if (canvasType === "image" || canvasType === "csv") {
          const response = await axios.get(resolvedUrl, { responseType: "blob" });
          if (seq !== previewSeq) return;
          nextBlobUrl = URL.createObjectURL(response.data);
          nextData = { type: canvasType, title: filename, content: nextBlobUrl };
        } else {
          const decoded = await axios
            .get(resolvedUrl, TEXT_PREVIEW_REQUEST_CONFIG)
            .then((response) => decodePreviewText(response.data));
          if (seq !== previewSeq) return;
          const scriptLanguage = resolveWorkspaceScriptLanguage(filename);
          // 多文件 HTML：换目录级签名票据，让 iframe 用真实 URL 渲染。
          // 失败只告警并回退 srcdoc —— 单文件 HTML 仍能看，不该因为一次换票失败就报错。
          const serveTicket = isWorkspaceHtmlPreview(filename)
            ? await requestWorkspaceServeTicket({
                path: filePath,
                name: filename,
                conversationId: options.getConversationId(),
              })
            : null;
          if (seq !== previewSeq) return;
          nextData = {
            type: canvasType,
            title: filename,
            content: decoded.text,
            langName: scriptLanguage || undefined,
            runnable: !!scriptLanguage,
            // 带上原文件编码：保存时要按它写回，否则 GBK 文件会被悄悄转成 UTF-8
            textEncoding: decoded.encoding,
            textDecodeLossy: decoded.lossy,
            // 必须带上过期时间：`scheduleServeRenewalFor` 靠它排续签，漏了就 10 分钟后全 403
            ...(serveTicket
              ? { serveUrl: serveTicket.entryUrl, serveExpiresAt: serveTicket.expiresAt }
              : {}),
          };
        }
        if (seq !== previewSeq) {
          revokeBlobUrlSafely(nextBlobUrl);
          return;
        }
        replaceActiveBlobUrl(nextBlobUrl);
        canvasData.value = nextData;
        // 统一兜底注入工作区路径，不要每条分支各写一遍。
        // 此前只有上面这条文本分支带了 sourcePath，Office / PDF / 图片 / CSV
        // 四条分支全部缺失——于是它们在画布里显示「需先保存，无法分享」，
        // 可文件明明就在用户自己的工作区里。分享入口与「已保存」徽标都依赖它。
        if (
          canvasData.value &&
          !canvasData.value.sourcePath &&
          shouldAttachWorkspaceSourcePath(filePath, filename)
        ) {
          canvasData.value = { ...canvasData.value, sourcePath: filePath };
        }
        showCanvas();
        if (canvasData.value) scheduleServeRenewalFor(canvasData.value, filePath, filename);
      } catch (error: any) {
        if (seq !== previewSeq) return;
        console.error("加载本地文件失败:", error);
        let message = "加载本地文件失败";
        const detail = await errorDetailFrom(error);
        if (seq !== previewSeq) return;
        if (detail) message = detail;
        else if (error.response?.status === 404) message = "预览的文件不存在，请确认路径是否正确。";
        else if (error.response?.status === 403) message = "安全拦截：无权访问该服务器文件。";
        else message = error.message || String(error);
        options.showToast(message, "error");
      }
      return;
    }

    if (
      payload.type === "html" &&
      (payload.content.startsWith("http://") ||
        payload.content.startsWith("https://") ||
        payload.content.startsWith("/api/"))
    ) {
      try {
        const resolvedUrl = options.resolveFileUrl(payload.content);
        const response = await axios.get(resolvedUrl, TEXT_PREVIEW_REQUEST_CONFIG);
        if (seq !== previewSeq) return;
        const decodedHtml = decodePreviewText(response.data);
        replaceActiveBlobUrl("");
        canvasData.value = {
          type: "html",
          title: payload.title || "HTML 交互应用",
          content: decodedHtml.text,
          textEncoding: decodedHtml.encoding,
          textDecodeLossy: decodedHtml.lossy,
        };
        showCanvas();
      } catch (error: any) {
        if (seq !== previewSeq) return;
        console.error("加载 HTML 文件失败:", error);
        options.showToast("加载 HTML 在线预览失败", "error");
      }
      return;
    }

    // 这里刻意保留「白名单」语义：画布只接收它认识的字段，不把 sourcePath 之类的上下文
    // 夹带进去（test_workspace_canvas_keeps_workspace_toggle_and_debug_title_normalization
    // 固化了这一点）。但白名单里曾经漏掉 documentMeta —— AgentDebug 配了
    // normalizeDirectPayloadTitle，于是调试页点 Office 文档时画布拿不到 filename/mime，
    // Office 预览因此选不出渲染链路。payload 没带 documentMeta 时保持对象形状不变。
    replaceActiveBlobUrl("");
    canvasData.value = options.normalizeDirectPayloadTitle
      ? {
          type: payload.type,
          title: payload.title || "文件预览",
          content: payload.content,
          langName: payload.langName,
          runnable: payload.runnable,
          ...(payload.documentMeta ? { documentMeta: payload.documentMeta } : {}),
        }
      : payload;
    showCanvas();
  };

  return {
    canvasVisible,
    canvasPinned,
    canvasFromWorkspace,
    canvasData,
    handleWorkspaceFilePreview,
    handleGeneratedFilePreview,
    handleOpenCanvas,
    closeCanvas,
    revokeActiveBlobUrl,
  };
}
