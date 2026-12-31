<script setup lang="ts">
import { computed, getCurrentInstance, onBeforeUnmount, ref, watch } from 'vue';
import { linkifyGeneratedFileUrls, resolveGeneratedFileHref } from '@/utils/generatedFileUrl';
import { buildArtifactDownloadUrl, resolveGeneratedPreviewPlan } from '@/utils/generatedFilePreviewPlan';
import { resolveDocumentViewerMime } from '@/utils/documentPreviewFormats';
import { appendBrowserOpenActions, appendBrowserOpenActionsToCode, isBrowserOpenableUrl } from '@/utils/messageBrowserLinks';
import { extractCandidateFilePathsFromHtml, injectOpenLinksForPaths } from '@/utils/messageFilePathLinks';
import { checkWorkspacePathsExist, getCachedWorkspacePathExists, isWorkspacePathCheckFailed } from '@/utils/workspacePathExists';
import { renderMarkdown } from '@/utils/markdown';
import { enhanceMarkdownTablesForMobile } from '@/utils/markdownTableResponsive';
import { splitStableMarkdownBlocks } from '@/utils/markdownStreaming';
import { maskFenceInnerBackticks, unmaskFenceInnerBackticks } from '@/utils/markdownFenceMask';
import { decodeQuickTarget, isQuickHref, parseQuickButtons, postProcessQuickButtonHtml, stripQuickButtons } from '@/utils/quickButtons';
import { applyChartDarkTheme, applyChartViewMode, buildChartTableRows, getAvailableChartViewModes, getChartViewModeLabel, mergeChartDefaults, parseChartOptions, resolveActiveChartViewMode, type ChartViewMode } from '@/utils/chartRenderer';
import { useDarkThemeFlag } from '@/composables/useDarkThemeFlag';
import { dedupeSqlPlanPayload, parseSqlPlan, type SqlPlanData } from '@/utils/sqlPlan';
import { copyToClipboard } from '@/utils/clipboard';
import type { CanvasPanelData } from '@/types/canvas';
import type { MarkdownTheme } from '@/types/markdownTheme';
import MermaidRenderer from './MermaidRenderer.vue';
import SqlPlanCard from './SqlPlanCard.vue';
import QuickActionTooltip from './QuickActionTooltip.vue';

// Dynamically import ECharts
import VChart from 'vue-echarts';
import { use } from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import { PieChart, BarChart, LineChart, ScatterChart, GaugeChart, RadarChart, FunnelChart, HeatmapChart, TreemapChart, CandlestickChart } from 'echarts/charts';
import {
  TitleComponent,
  TooltipComponent,
  LegendComponent,
  LegendScrollComponent,
  GridComponent,
  DataZoomComponent,
  DatasetComponent,
  VisualMapComponent,
  ToolboxComponent,
  PolarComponent
} from 'echarts/components';

use([
  CanvasRenderer,
  PieChart,
  BarChart,
  LineChart,
  ScatterChart,
  GaugeChart,
  RadarChart,
  FunnelChart,
  HeatmapChart,
  TreemapChart,
  CandlestickChart,
  TitleComponent,
  TooltipComponent,
  LegendComponent,
  LegendScrollComponent,
  GridComponent,
  DataZoomComponent,
  DatasetComponent,
  VisualMapComponent,
  ToolboxComponent,
  PolarComponent
]);

const props = withDefaults(defineProps<{
  content: string;
  theme?: MarkdownTheme;
  /** EmbedChat 传入当前会话，避免文件预览回退到其他实例的 legacy 会话。 */
  conversationId?: string;
  /** 为 true 时不渲染 quick 按钮（例如同条消息已有业务确认卡） */
  hideQuickButtons?: boolean;
  /** 为 true 时为 HTTP(S) 链接追加在右侧浏览器打开的操作按钮 */
  enableBrowserOpen?: boolean;
  /**
   * 只读快照模式（公开分享页）：不做依赖登录态或宿主画布的增强——
   * fs/preview 重映射、产物下载按钮、citation 角标、canvas 卡片按钮。
   */
  readonly?: boolean;
  /**
   * 在只读模式下单独放行「文档路径后追加 [打开] 按钮」（仅给已登录的聊天日志 / 历史弹窗使用）。
   * 公开分享页不得开启：未登录访客没有工作区访问权限，不该展示指向服务器路径的打开入口。
   */
  enablePathOpen?: boolean;
  /** 当前消息是否仍在流式输出中：从 true 切回 false 时复查尚未点亮的候选路径（覆盖工具滞后落盘） */
  isStreaming?: boolean;
  /** 当前消息若有已验证的 ChatBI 结果，quick 链接会携带仅供路由使用的隐藏上下文 */
  quickContext?: {
    source: 'chatbi_result';
    result_id?: string;
    requires_fresh_data: boolean;
  };
}>(), {
  theme: 'default',
  hideQuickButtons: false,
  enableBrowserOpen: false,
  readonly: false,
  enablePathOpen: false,
  isStreaming: false,
});

const emit = defineEmits<{
  (e: 'quick-question', payload: string | {
    question: string;
    quick_context: NonNullable<typeof props.quickContext>;
  }): void;
  (e: 'show-citation', payload: { id: string; anchor: HTMLElement }): void;
  (e: 'open-browser-url', url: string): void;
  (e: 'open-canvas', payload: Omit<CanvasPanelData, 'sourcePath'> & { sourcePath?: string }): void;
  (e: 'preview-generated-file', payload: { url: string; name: string }): void;
}>();

/** 供 QuickActionTooltip 做事件委托：只响应本消息正文内的 quick: 链接。 */
const rootEl = ref<HTMLElement | null>(null);
/** 只读预览 / 日志等未监听 quick-question 的宿主，不显示「点击后发送」的气泡。 */
const canSendQuickQuestion = Boolean(getCurrentInstance()?.vnode.props?.onQuickQuestion);

/**
 * 宿主是否接了产物预览。
 *
 * 未接线时（例如只用于展示回答摘要的 MessageRenderer）必须退回浏览器默认行为（下载），
 * 否则链接点了没反应 —— 比"点了会下载"更糟。
 */
const canPreviewGeneratedFile = Boolean(
  getCurrentInstance()?.vnode.props?.onPreviewGeneratedFile,
);

/**
 * 宿主是否接了画布预览（`@open-canvas`）。
 *
 * 与 `canPreviewGeneratedFile` 同一个道理：**未接线时必须退回浏览器默认行为**。
 * 只读宿主（聊天日志、公开分享会话、智能体历史弹窗）不挂 CanvasPanel，却仍会
 * 走到下面的 PDF / Office / 图片链接分支——那里先 `emit` 再 `preventDefault()`，
 * 于是链接点上去「什么都没发生」：既没画布、也没浏览器打开。这就是用户反馈的
 * 「聊天里能打开、日志里打不开文件」。
 */
const canOpenCanvas = Boolean(
  getCurrentInstance()?.vnode.props?.onOpenCanvas,
);

const RUNNABLE_CODE_LANGUAGES = new Set(['python', 'python3', 'shell', 'sh', 'bash']);

const localChartTypes = ref<Record<number, string>>({});

/** 主题是直接改 `<html>` 的 class，Vue 感知不到；图表必须显式跟随。 */
const isDarkTheme = useDarkThemeFlag();

const getChartOption = (segment: ContentSegment, idx: number) => {
  const mode = resolveActiveChartViewMode(segment.chartData || {}, localChartTypes.value[idx]);
  const base = mode === 'table' ? (segment.chartData || {}) : applyChartViewMode(segment.chartData || {}, mode);
  // ECharts 画在 canvas 上，Tailwind 的 dark: 变体管不到它：深色下必须换一套
  // 文字/轴线配色，否则「深底 + 深字」等于什么都看不见。
  return isDarkTheme.value ? applyChartDarkTheme(base) : base;
};

const getChartTable = (segment: ContentSegment) => buildChartTableRows(segment.chartData || {});
const getChartModes = (segment: ContentSegment): ChartViewMode[] =>
  getAvailableChartViewModes(segment.chartData || {});
const getActiveChartMode = (segment: ContentSegment, idx: number): ChartViewMode =>
  resolveActiveChartViewMode(segment.chartData || {}, localChartTypes.value[idx]);
const chartModeTitle: Record<ChartViewMode, string> = {
  candlestick: '切换为K线图',
  line: '切换为折线图',
  bar: '切换为柱状图',
  pie: '切换为饼图',
  table: '切换为表格视图',
};

interface ContentSegment {
  type: 'text' | 'chart' | 'mermaid' | 'thought' | 'analysis' | 'clarification' | 'sql_plan' | 'canvas_html' | 'canvas_code';
  content: string;
  chartData?: any;
  title?: string;
  sqlPlan?: SqlPlanData;
  langName?: string;
  runnable?: boolean;
}

  /** 将 [ID:n] 转为可点击徽章（Markdown 渲染前保护，避免被解析器吞掉） */
  const protectCitationsInMarkdown = (text: string) => {
    if (!text) return '';
    // 只读快照不生成角标：点击要回调宿主打开引用面板，分享页没有那个面板。
    if (props.readonly) return text;
    return text.replace(/(?:[\[【]ID:(\w+)[\]】])|(?:Fig\.\s*(\d+))/gi, (match, id, figNum) => {
      const finalId = id || figNum;
      return `<span class="citation-badge" data-cite-id="${finalId}">${match}</span>`;
    });
  };

  const isInsideCitationBadge = (html: string, offset: number) => {
    const before = html.slice(0, offset);
    const lastBadge = before.lastIndexOf('citation-badge');
    if (lastBadge === -1) return false;
    const lastOpen = before.lastIndexOf('<span', lastBadge);
    const lastClose = before.lastIndexOf('</span>');
    return lastOpen > lastClose;
  };

  // 本地文件路径 →「打开」链接的识别（扩展名白名单 + 结束边界）已抽到
  // `utils/messageFilePathLinks.ts`：那里能用 node 直接跑行为测试，避免再出现
  // 「.json 被截成 .js、'on' 漏在正文里」这类只在真实渲染时才暴露的回归（#272）。
  //
  // 存在性校验：只有宿主接了 `@open-canvas` 且处于允许展示路径链接的模式（非公开分享页），
  // 并且经后端 `/api/v1/chat/fs/check-exists` 确认真实存在的路径才渲染 `[打开]` 按钮，
  // 避免代码仓库路径、技术示例路径或无画布宿主产生无效的 `canvas://file` 死链与多余请求。
  const shouldCheckPathLinks = computed(() => canOpenCanvas && (!props.readonly || props.enablePathOpen));
  const verifiedOpenPaths = ref<Set<string>>(new Set());
  const verifiedOpenPathsVersion = ref(0);
  const inFlightCandidatePaths = new Set<string>();
  const queuedCandidatePaths = new Set<string>();
  let pendingStreamEndRecheck = false;
  let pathCheckTimer: ReturnType<typeof setTimeout> | null = null;
  let pathCheckGeneration = 0;
  let isComponentUnmounted = false;

  const isVerifiedOpenPath = (pathVal: string): boolean => {
    if (!shouldCheckPathLinks.value) return false;
    if (verifiedOpenPaths.value.has(pathVal)) return true;
    return getCachedWorkspacePathExists(pathVal, props.conversationId) === true;
  };

  /**
   * 产物能力链接（/api/v1/chat/generated-files/{32hex}?token=...）
   *
   * token 未必是第一个 query 参数（例如带 `download=1` 的地址），所以显式允许它前面还有
   * 若干 `参数&`。中间那段字符类刻意排除引号/空白/`<>`/`&`：既不会跨过标签边界，也不会
   * 像 `\?.*&token=` 那样（`.*` 贪婪）一路吃到**别的**链接上的 token。
   */
  const GENERATED_FILE_HREF_PATTERN = /\/api\/v1\/chat\/generated-files\/[0-9a-f]{32}\?(?:[^"'\s<>&]+&)*token=[A-Za-z0-9_-]+/i;

  /**
   * 给产物链接追加「下载」小按钮。
   *
   * 地址放在 `data-generated-download` 上而不是 href：链接本体的点击由下面的
   * 画布预览分支接管，href 会被截走，无法再表达「下载」这一动作。
   */
  const appendGeneratedFileDownloadActions = (html: string) =>
    html.replace(/<a\b[^>]*href=["']([^"']+)["'][^>]*>([\s\S]*?)<\/a>/gi, (match, href, _inner, offset) => {
      if (!GENERATED_FILE_HREF_PATTERN.test(href)) return match;
      // 幂等：按钮在 </a> 之后，因此必须看「这段链接之后紧邻的内容」，
      // 而不能看 <a> 自身的 match（那样永远为假，重复处理会叠加第二个按钮）。
      const following = String(html).slice(Number(offset) + match.length);
      if (following.startsWith('<button') && following.includes('data-generated-download')) return match;
      const escaped = String(href).replace(/"/g, '&quot;');
      return `${match}<button type="button" class="generated-file-download-btn" data-generated-download="${escaped}" title="下载原文件">下载</button>`;
    });

  /**
   * 后处理：修复被 Markdown 引擎“误杀”转义的 HTML
   */
  const postProcessHtml = (html: string) => {
    if (!html) return '';
    let res = props.hideQuickButtons ? html : postProcessQuickButtonHtml(html);
    if (props.hideQuickButtons) {
      res = res.replace(
        /<a\s+[^>]*class=["'][^"']*quick-action-btn[^"']*["'][^>]*>[\s\S]*?<\/a>/gi,
        '',
      );
      res = res.replace(
        /&lt;a\s+[\s\S]*?href=(?:&quot;|")quick:([\s\S]*?)(?:&quot;|")[\s\S]*?&gt;([\s\S]*?)&lt;\/a&gt;/gi,
        '',
      );
    }

    const isHttpUrl = (val: string) => /^https?:\/\//i.test(String(val || '').trim());

    /**
     * `uploads/…` → `/static/uploads/…`：该目录由 `app/main.py` 无鉴权静态托管，
     * 公开分享页的图片必须走这一步才能显示。
     *
     * 只读分支里单独放行这一条转换，其余重映射（`fs/preview` 要登录态）仍然跳过。
     */
    const remapUploadsToStatic = (html: string) =>
      html.replace(/(src|href)=["']([^"']*)["']/gi, (match, attr, val) => {
        if (!val.includes('uploads/') || isHttpUrl(val) || val.startsWith('data:')) {
          return match;
        }
        const parts = val.split('uploads/');
        const tail = parts[parts.length - 1];
        // split 后末尾为空说明是 `uploads/` 结尾的目录引用，交给浏览器原样处理
        if (!tail) return match;
        return `${attr}="/static/uploads/${tail}"`;
      });

    /**
     * 表格由外层容器负责横向滚动，并按列数注入移动端紧凑/卡片响应式类。
     * 这是纯排版增强（不依赖登录态），只读模式与常规模式必须共用，否则聊天日志、
     * 对话历史与公开分享页里的裸 `<table>` 在移动端会被 `min-width: 680px` 撑破屏幕。
     */
    const wrapResponsiveTables = (html: string) =>
      html.replace(/<table\b[^>]*>[\s\S]*?<\/table>/gi, (table) => {
        const responsiveTable = enhanceMarkdownTablesForMobile(table);
        const hasMobileCardView = responsiveTable.includes('markdown-table-mobile-cards');
        const toolbar = hasMobileCardView
          ? '<div class="markdown-table-toolbar"><button type="button" class="markdown-table-view-toggle" aria-label="切换到卡片视图" aria-pressed="true" title="切换到卡片视图">卡片</button></div>'
          : '';
        const viewClass = hasMobileCardView ? ' markdown-table-view-table' : '';
        return `<div class="markdown-table-scroll${viewClass}">${toolbar}${responsiveTable}</div>`;
      });

    /**
     * 只读但已登录宿主（聊天日志 / 智能体历史弹窗）单独放行路径 `[打开]` 按钮：
     * 用占位符保护 `<a>` 与 HTML 标签后只跑 `injectOpenLinksForPaths`，并对 `<code>`
     * 兜底一次（与下方常规分支同一套口径，但不引入 citation 角标与画布编辑能力）。
     */
    const injectPathOpenLinksOnly = (html: string) => {
      const protectedLinks: string[] = [];
      let masked = html.replace(/<a\b[^>]*>[\s\S]*?<\/a>/gi, (match) => {
        protectedLinks.push(match);
        return `###HTML_LINK_PLACEHOLDER_${protectedLinks.length - 1}###`;
      });
      const protectedTags: string[] = [];
      masked = masked.replace(/<[^>]+>/g, (match) => {
        protectedTags.push(match);
        return `###HTML_TAG_PLACEHOLDER_${protectedTags.length - 1}###`;
      });
      masked = injectOpenLinksForPaths(masked, isVerifiedOpenPath);
      let restored = masked.replace(
        /###HTML_TAG_PLACEHOLDER_(\d+)###/g,
        (_match, idx) => protectedTags[parseInt(idx, 10)] ?? "",
      );
      // 先在保护已有 <a> 的前提下对 <code> 做兜底，避免 [`docs/a.md`](url) 被还原后再往 <a> 内嵌套 <a>
      restored = restored.replace(
        /<code>([^<]*)<\/code>/gi,
        (_match, inner) => `<code>${injectOpenLinksForPaths(inner, isVerifiedOpenPath)}</code>`,
      );
      return restored.replace(
        /###HTML_LINK_PLACEHOLDER_(\d+)###/g,
        (_match, idx) => protectedLinks[parseInt(idx, 10)] ?? "",
      );
    };

    // 只读快照到此为止：后面的路径重映射（fs 预览要登录态）、产物下载按钮、
    // citation 角标兜底、路径「打开」链接，一律不能出现在公开页。
    // 已登录的只读宿主（聊天日志 / 智能体历史弹窗）可通过 enablePathOpen 单独放行路径「打开」按钮。
    if (props.readonly) {
      let readonlyHtml = remapUploadsToStatic(res);
      if (props.enablePathOpen) {
        readonlyHtml = injectPathOpenLinksOnly(readonlyHtml);
      }
      return wrapResponsiveTables(readonlyHtml);
    }

    // 智能将服务器物理绝对路径重映射为可加载的网络相对路径（uploads 转静态托管，其他绝对路径转 fs 预览 API）
    res = res.replace(/(src|href)=["']([^"']*)["']/gi, (match, attr, val) => {
      const resolvedGeneratedFileHref = resolveGeneratedFileHref(val);
      if (resolvedGeneratedFileHref !== val) {
        return `${attr}="${resolvedGeneratedFileHref}"`;
      }
      if (isHttpUrl(val) || val.startsWith('data:')) {
        return match;
      }
      if (val.includes('uploads/')) {
        const parts = val.split('uploads/');
        const newVal = '/static/uploads/' + parts[parts.length - 1];
        return `${attr}="${newVal}"`;
      }
      if (!isHttpUrl(val) &&
          !val.startsWith('data:') &&
          !isQuickHref(val) &&
          !val.startsWith('canvas:') &&
          !val.startsWith('/static/') &&
          !val.startsWith('/api/') &&
          !val.startsWith('/assets/')) {
        // 只认调用方传入的会话 ID：不再回退读 `yovole_embed_conv_id`（那是没有用户维度的
        // 旧键，已按「只清理、不读取」处理；读到的是上一位使用者的会话 ID）。
        const convId = props.conversationId || "";
        const convParam = convId ? `&conversation_id=${encodeURIComponent(convId)}` : "";
        const newVal = `/api/v1/chat/fs/preview?path=${encodeURIComponent(val)}${convParam}`;
        return `${attr}="${newVal}"`;
      }
      return match;
    });

    // 兜底：仅包裹尚未在 citation-badge 内的裸 [ID:n]，避免双层徽章
    res = res.replace(
      /(?:[\[【]ID:(\w+)[\]】])|(?:Fig\.\s*(\d+))/gi,
      (match, id, figNum, offset) => {
        if (typeof offset === 'number' && isInsideCitationBadge(res, offset)) {
          return match;
        }
        const finalId = id || figNum;
        return `<span class="citation-badge" data-cite-id="${finalId}">${match}</span>`;
      },
    );

    // 安全识别本地绝对或相对路径（排除标签内部属性，如 href, src），并在后方渲染一键在画布打开的 [打开] 链接
    const links: string[] = [];
    let textWithPlaceholders = res.replace(/<a\b[^>]*>[\s\S]*?<\/a>/gi, (match) => {
      links.push(match);
      return `###HTML_LINK_PLACEHOLDER_${links.length - 1}###`;
    });
    const tags: string[] = [];
    textWithPlaceholders = textWithPlaceholders.replace(/<[^>]+>/g, (match) => {
      tags.push(match);
      return `###HTML_TAG_PLACEHOLDER_${tags.length - 1}###`;
    });

    textWithPlaceholders = linkifyGeneratedFileUrls(textWithPlaceholders);
    textWithPlaceholders = injectOpenLinksForPaths(textWithPlaceholders, isVerifiedOpenPath);

    res = textWithPlaceholders.replace(/###HTML_TAG_PLACEHOLDER_(\d+)###/g, (_match, idx) => {
      return tags[parseInt(idx, 10)] ?? "";
    });
    // 兜底：Markdown 反引号会把路径包进 <code>；放在还原 <a> 占位符之前，避免 [`docs/a.md`](url) 内嵌套 <a>
    res = res.replace(
      /<code>([^<]*)<\/code>/gi,
      (_match, inner) => `<code>${injectOpenLinksForPaths(inner, isVerifiedOpenPath)}</code>`,
    );
    res = res.replace(/###HTML_LINK_PLACEHOLDER_(\d+)###/g, (_match, idx) => {
      return links[parseInt(idx, 10)] ?? "";
    });

    // 产物链接后追加「下载」按钮。必须放在占位符还原**之后**：markdown 链接在上面
    // 被抽成了 ###HTML_LINK_PLACEHOLDER_n###，过早处理会漏掉它们（只剩裸 URL 那条路径）。
    res = appendGeneratedFileDownloadActions(res);

    if (props.enableBrowserOpen) {
      res = appendBrowserOpenActionsToCode(res);
      res = appendBrowserOpenActions(res);
    }

    // 表格由外层容器负责横向滚动，避免 table 自身 display:block 后出现右侧空白
    res = wrapResponsiveTables(res);

    return res;
  };

  // 逐块渲染 + 缓存：长回答流式时，已完成的块直接复用 HTML，每帧只重算尾块，
  // 不再是「每追加几个字就把整篇重新解析 + 高亮 + DOMParser 清洗」。
  // 缓存是组件实例级的：渲染结果还依赖 readonly / conversationId 等 props。
  const markdownBlockHtmlCache = new Map<string, string>();
  const MARKDOWN_BLOCK_CACHE_LIMIT = 400;

  const renderMarkdownBlock = (block: string) => {
    const cached = markdownBlockHtmlCache.get(block);
    if (cached !== undefined) return cached;
    const html = postProcessHtml(renderMarkdown(protectCitationsInMarkdown(block)));
    if (markdownBlockHtmlCache.size >= MARKDOWN_BLOCK_CACHE_LIMIT) {
      markdownBlockHtmlCache.clear();
    }
    markdownBlockHtmlCache.set(block, html);
    return html;
  };

  const renderMarkdownSegment = (text: string) => {
    const blocks = splitStableMarkdownBlocks(text);
    if (blocks.length <= 1) return renderMarkdownBlock(text);
    return blocks.map(renderMarkdownBlock).join("");
  };

  watch(
    () => [props.readonly, props.enablePathOpen, props.hideQuickButtons, props.conversationId, props.enableBrowserOpen],
    () => markdownBlockHtmlCache.clear(),
  );

const handleContentClick = (event: MouseEvent) => {
  const target = event.target as HTMLElement;
  const tableToggle = target.closest<HTMLButtonElement>('.markdown-table-view-toggle');
  if (tableToggle) {
    const tableWrapper = tableToggle.closest('.markdown-table-scroll');
    const table = tableWrapper?.querySelector('table.markdown-table-mobile-cards');
    if (tableWrapper && table) {
      const tableViewEnabled = tableWrapper.classList.toggle('markdown-table-view-table');
      tableWrapper.classList.toggle('markdown-table-view-cards', !tableViewEnabled);
      const nextLabel = tableViewEnabled ? '卡片' : '表格';
      const nextTitle = tableViewEnabled ? '切换到卡片视图' : '切换到表格视图';
      tableToggle.textContent = nextLabel;
      tableToggle.title = nextTitle;
      tableToggle.setAttribute('aria-label', nextTitle);
      tableToggle.setAttribute('aria-pressed', String(tableViewEnabled));
      event.preventDefault();
      event.stopPropagation();
      return;
    }
  }
  const citeEl = target.closest('[data-cite-id]');
  if (citeEl) {
    const citeId = citeEl.getAttribute('data-cite-id');
    if (citeId) {
      emit('show-citation', { id: citeId, anchor: citeEl as HTMLElement });
      event.preventDefault();
      event.stopPropagation();
      return;
    }
  }

  const browserOpenButton = target.closest<HTMLButtonElement>('[data-open-browser-url]');
  if (browserOpenButton && props.enableBrowserOpen) {
    const href = browserOpenButton.getAttribute('data-open-browser-url') || '';
    if (isBrowserOpenableUrl(href)) emit('open-browser-url', href);
    event.preventDefault();
    event.stopPropagation();
    return;
  }

  // 产物链接后的「下载」按钮：显式下载，与链接本体的「预览」互补。
  // 必须放在 <a> 分支之前处理，否则会被下面的预览逻辑截走。
  const generatedDownloadBtn = target.closest<HTMLElement>('[data-generated-download]');
  if (generatedDownloadBtn) {
    const downloadUrl = generatedDownloadBtn.getAttribute('data-generated-download') || '';
    if (downloadUrl) {
      const anchor = document.createElement('a');
      anchor.href = buildArtifactDownloadUrl(downloadUrl);
      anchor.rel = 'noopener';
      document.body.appendChild(anchor);
      anchor.click();
      document.body.removeChild(anchor);
    }
    event.preventDefault();
    event.stopPropagation();
    return;
  }

  const linkEl = target.closest('a');
  if (linkEl) {
    const href = linkEl.getAttribute('href');
    if (href) {
      if (isQuickHref(href)) {
        event.preventDefault();
        event.stopPropagation();
        // 气泡展示与点击发送共用同一份解码结果，避免「气泡写一个、点下去发另一个」。
        const question = decodeQuickTarget(href);
        if (question) {
          const normalizedQuestion = question.trim();
          emit(
            'quick-question',
            props.quickContext
              ? { question: normalizedQuestion, quick_context: props.quickContext }
              : normalizedQuestion,
          );
        }
        return;
      } else {
        const lowerHref = ((href.toLowerCase().split('?')[0] ?? '').split('#')[0] ?? '');
        const linkText = linkEl.textContent?.trim().toLowerCase() || '';
        const isPdf = lowerHref.endsWith('.pdf') || linkText.endsWith('.pdf');
        const isCsv = lowerHref.endsWith('.csv') || linkText.endsWith('.csv');
        const isHtml = lowerHref.endsWith('.html') || lowerHref.endsWith('.htm') || linkText.endsWith('.html') || linkText.endsWith('.htm');
        const isImage = lowerHref.endsWith('.jpg') || lowerHref.endsWith('.jpeg') || lowerHref.endsWith('.png') || lowerHref.endsWith('.gif') || lowerHref.endsWith('.webp');
        const isCompare = href.startsWith('canvas://compare');
        const isCanvasFile = href.startsWith('canvas://file');
        // 产物地址本身不带扩展名（/api/v1/chat/generated-files/{32hex}），
        // 只能靠链接文字里的文件名后缀识别，故 href 与 linkText 都要看。
        const isOfficeDoc = ['.docx', '.doc', '.xlsx', '.xls', '.xlsm', '.pptx']
          .some((ext) => lowerHref.endsWith(ext) || linkText.endsWith(ext));

        // 产物链接（/api/v1/chat/generated-files/{32hex}?token=…）本身不带扩展名，
        // 上面这份扩展名清单只覆盖了常见类型；`.md`/`.txt`/`.json`/代码等文本类此前
        // 没有任何分支，点击直接落到浏览器默认行为（下载），而同样的文件在
        // 「我的产出」抽屉里却能预览 —— 两边判定必须一致。这里复用抽屉同一套分派器。
        if (
          GENERATED_FILE_HREF_PATTERN.test(href)
          && !(isPdf || isCsv || isHtml || isImage || isOfficeDoc)
        ) {
          const artifactName = linkEl.textContent?.trim() || '';
          const plan = resolveGeneratedPreviewPlan(artifactName);
          if (plan.kind !== 'download-only' && canPreviewGeneratedFile) {
            emit('preview-generated-file', { url: href, name: artifactName });
            event.preventDefault();
            event.stopPropagation();
            return;
          }
          // 不可预览（.ppt/.zip/无扩展名）或宿主未接线：保持浏览器默认下载
          return;
        }

        if (isPdf || isCsv || isHtml || isImage || isCompare || isCanvasFile || isOfficeDoc) {
          let type: 'html' | 'code' | 'mermaid' | 'pdf' | 'csv' | 'image' | 'compare' | 'document' = 'code';
          let filename = '预览';

          if (isCompare) {
            type = 'compare';
            filename = linkEl.textContent?.trim() || '数据对比';
          } else if (isCanvasFile) {
            try {
              const urlObj = new URL(href.replace('canvas://', 'http://localhost/'));
              const filePath = urlObj.searchParams.get('path') || '';
              const lowerPath = filePath.toLowerCase();
              filename = filePath.split('/').pop() || '文件预览';

              if (lowerPath.endsWith('.csv')) type = 'csv';
              else if (lowerPath.endsWith('.pdf')) type = 'pdf';
              else if (['.docx', '.doc', '.xlsx', '.xls', '.xlsm', '.pptx'].some((ext) => lowerPath.endsWith(ext))) type = 'document';
              else if (lowerPath.endsWith('.jpg') || lowerPath.endsWith('.jpeg') || lowerPath.endsWith('.png') || lowerPath.endsWith('.gif') || lowerPath.endsWith('.webp')) type = 'image';
              else if (lowerPath.endsWith('.html') || lowerPath.endsWith('.htm')) type = 'html';
              else type = 'code';
            } catch {
              type = 'code';
            }
          } else if (isOfficeDoc) {
            // Office 此前没有任何分支，点击会落到浏览器默认行为（即直接下载），
            // 现在交给画布的 file-viewer 渲染（DocumentViewer 用 axios 取 Blob，attachment 不拦）。
            type = 'document';
            filename = linkEl.textContent?.trim() || 'Office 文档';
          } else if (isHtml) {
            type = 'html';
            filename = linkEl.textContent?.trim() || 'HTML 交互应用';
          } else {
            type = isPdf ? 'pdf' : (isCsv ? 'csv' : 'image');
            filename = linkEl.textContent?.trim() || (isPdf ? 'PDF 文档' : isCsv ? 'CSV 数据表' : '图片预览');
          }

          // 宿主没接画布（历史日志 / 公开分享）：不拦截默认行为，让浏览器直接打开或下载，
          // 总好过点了没反应。
          if (!canOpenCanvas) return;

          emit('open-canvas', {
            type,
            title: filename,
            content: href,
            documentMeta: type === 'document'
              ? { filename, mime: resolveDocumentViewerMime(filename) }
              : undefined,
          });
          event.preventDefault();
          event.stopPropagation();
          return;
        }
      }
    }
  }

  const imgEl = target.closest('img');
  if (imgEl && canOpenCanvas) {
    const src = imgEl.getAttribute('src');
    if (src) {
      emit('open-canvas', { type: 'image', title: '图片预览', content: src });
      event.preventDefault();
      event.stopPropagation();
      return;
    }
  }

  const copyBtn = target.closest('.code-copy-btn');
  if (copyBtn) {
    const wrapper = copyBtn.closest('.code-block-wrapper');
    const codeEl = wrapper?.querySelector('pre code');
    if (codeEl) {
      void copyToClipboard(codeEl.textContent || '').then((ok) => {
        if (!ok) return;
        copyBtn.classList.add('copied');
        setTimeout(() => copyBtn.classList.remove('copied'), 2000);
      });
      event.preventDefault(); event.stopPropagation();
    }
  }
};

const segments = computed<ContentSegment[]>(() => {
  // 显式追踪后端存在性校验版本：有新确认存在的工作区路径时清缓存并重算正文 HTML。
  void verifiedOpenPathsVersion.value;
  if (!props.content) return [];

  let cleanContent = props.content;
  // 1. 隐藏函数调用
  cleanContent = cleanContent.replace(/<function_calls>[\s\S]*?<\/function_calls>/gi, '\n> [!NOTE]\n> 🔄 *System: Internal processing steps hidden.*\n\n');

  // 2. 预处理 Quick 按钮（有业务确认卡等场景可隐藏）
  cleanContent = props.hideQuickButtons
    ? stripQuickButtons(cleanContent)
    : parseQuickButtons(cleanContent);

  // 代码内容里可能出现 ```（例如演示「如何包裹含反引号的代码」），非贪婪正则会把内容里的
  // 三反引号当成闭合围栏，导致代码卡片被腰斩、后续段落错位。先**等长**屏蔽围栏内的反引号，
  // 匹配到的捕获组再还原（等长保证 match.index 仍对应 cleanContent）。
  const maskedContent = maskFenceInnerBackticks(cleanContent);
  const regex = /(?:<sql_plan>([\s\S]*?)<\/sql_plan>)|(?:<thought>([\s\S]*?)<\/thought>)|(?:<chart>([\s\S]*?)<\/chart>)|(?:```\s*(?:chart|echarts)\s*([\s\S]*?)```)|(?:```\s*mermaid\s*([\s\S]*?)```)|(?::::analysis\s*([^\n]*)\n([\s\S]*?)\n:::)|(?::::clarification\s*([^\n]*)\n([\s\S]*?)\n:::)|(?:```\s*([a-zA-Z0-9_\-]+)?\s*\n([\s\S]*?)```)/gi;
  const result: ContentSegment[] = [];
  let lastIndex = 0;
  let match;
  const seenSqlPlans = new Set<string>();

  while ((match = regex.exec(maskedContent)) !== null) {
    if (match.index > lastIndex) {
      result.push({ type: 'text', content: renderMarkdownSegment(cleanContent.slice(lastIndex, match.index)) });
    }
    if (match[1]) {
      const rawSqlPlan = unmaskFenceInnerBackticks(match[1]).trim();
      const dedupeKey = dedupeSqlPlanPayload(rawSqlPlan);
      if (!seenSqlPlans.has(dedupeKey)) {
        seenSqlPlans.add(dedupeKey);
        const parsed = parseSqlPlan(rawSqlPlan);
        if (parsed.ok) {
          result.push({ type: 'sql_plan', content: rawSqlPlan, sqlPlan: parsed.data });
        } else {
          result.push({
            type: 'text',
            content: renderMarkdown(`> ⚠ **SQL Plan 解析失败**\n\n\`\`\`json\n${rawSqlPlan}\n\`\`\``),
          });
        }
      }
    } else if (match[2]) result.push({ type: 'thought', content: renderMarkdown(unmaskFenceInnerBackticks(match[2]).trim()) });
    else if (match[5]) result.push({ type: 'mermaid', content: unmaskFenceInnerBackticks(match[5]).trim() });
    else if (match[6] || match[7]) {
      result.push({
        type: 'analysis',
        title: 'AI分析推理过程 ...',
        content: renderMarkdown(unmaskFenceInnerBackticks(match[7]?.trim() || ''))
      });
    }
    else if (match[8] || match[9]) {
      result.push({
        type: 'clarification',
        title: (match[8] || '需要再确认一下').trim() || '需要再确认一下',
        content: renderMarkdownSegment(
          props.hideQuickButtons
            ? stripQuickButtons(unmaskFenceInnerBackticks(match[9]?.trim() || ''))
            : parseQuickButtons(unmaskFenceInnerBackticks(match[9]?.trim() || '')),
        ),
      });
    }
    else if (match[3] || match[4]) {
      const rawJson = unmaskFenceInnerBackticks((match[3] || match[4]) as string);
      const jsonStr = rawJson.trim().replace(/^(json|javascript|js|xml|chart)\s+/i, '');
      const parsed = parseChartOptions(jsonStr);
      if (parsed.ok) {
        result.push({ type: 'chart', content: jsonStr, chartData: mergeChartDefaults(parsed.option) });
      } else {
        console.error('Failed to parse chart options:', parsed.error);
        const errorCode = parsed.error.code;
        result.push({
          type: 'text',
          content: renderMarkdown(`> ⚠ **图表配置解析失败**\n> 原因：${parsed.error.message}（${errorCode}）\n\n\`\`\`json\n${jsonStr}\n\`\`\``),
        });
      }
    }
    else if (match[11] !== undefined) {
      const lang = unmaskFenceInnerBackticks(match[10] || '').trim().toLowerCase();
      const codeContent = unmaskFenceInnerBackticks(match[11]);
      const isHtmlApp = lang === 'html' && (/<html/i.test(codeContent) || /<body/i.test(codeContent) || /<!doctype html/i.test(codeContent));

      if (isHtmlApp) {
        result.push({
          type: 'canvas_html',
          content: codeContent,
          title: 'HTML 交互应用'
        });
      } else {
        const lines = codeContent.split('\n').length;
        if (lang && lines > 15) {
          result.push({
            type: 'canvas_code',
            content: codeContent,
            title: `${lang.toUpperCase()} 源代码`,
            langName: lang,
            runnable: RUNNABLE_CODE_LANGUAGES.has(lang),
          });
        } else {
          const langPrefix = unmaskFenceInnerBackticks(match[10] || '');
          const rawMarkdownCode = `\`\`\`${langPrefix}\n${codeContent}\`\`\``;
          result.push({
            type: 'text',
            content: renderMarkdownSegment(rawMarkdownCode)
          });
        }
      }
    }
    lastIndex = regex.lastIndex;
  }

  if (lastIndex < cleanContent.length) {
    result.push({ type: 'text', content: renderMarkdownSegment(cleanContent.slice(lastIndex)) });
  }
  return result;
});

const resetPathCheckState = () => {
  pathCheckGeneration += 1;
  pendingStreamEndRecheck = false;
  if (pathCheckTimer) {
    clearTimeout(pathCheckTimer);
    pathCheckTimer = null;
  }
  inFlightCandidatePaths.clear();
  queuedCandidatePaths.clear();
  if (verifiedOpenPaths.value.size > 0) {
    verifiedOpenPaths.value = new Set();
    markdownBlockHtmlCache.clear();
    verifiedOpenPathsVersion.value += 1;
  }
};

const flushQueuedPathChecks = (convId: string | undefined, generation: number) => {
  pathCheckTimer = null;
  if (isComponentUnmounted || generation !== pathCheckGeneration || !shouldCheckPathLinks.value) {
    queuedCandidatePaths.clear();
    return;
  }
  const batch = Array.from(queuedCandidatePaths);
  queuedCandidatePaths.clear();
  if (!batch.length) return;

  for (const path of batch) inFlightCandidatePaths.add(path);

  void checkWorkspacePathsExist(batch, convId).then((existsMap) => {
    if (isComponentUnmounted || generation !== pathCheckGeneration) return;
    let changed = false;
    const nextVerified = new Set(verifiedOpenPaths.value);
    for (const path of batch) {
      inFlightCandidatePaths.delete(path);
      if (existsMap[path] === true) {
        if (!nextVerified.has(path)) {
          nextVerified.add(path);
          changed = true;
        }
      } else if (
        existsMap[path] === false
        && nextVerified.has(path)
        && getCachedWorkspacePathExists(path, convId) === false
        && !isWorkspacePathCheckFailed(path, convId)
      ) {
        // 仅后端明确判定不存在时才移除；网络/超时/401 抖动的短冷却不撤掉已显示的按钮
        nextVerified.delete(path);
        changed = true;
      }
    }
    if (changed) {
      verifiedOpenPaths.value = nextVerified;
      markdownBlockHtmlCache.clear();
      verifiedOpenPathsVersion.value += 1;
    }
    if (pendingStreamEndRecheck && inFlightCandidatePaths.size === 0 && !props.isStreaming) {
      pendingStreamEndRecheck = false;
      recheckUnverifiedPathsAfterStream();
    }
  });
};

const collectSegmentCandidatePaths = (currentSegments: ContentSegment[]): Set<string> => {
  const candidates = new Set<string>();
  for (const seg of currentSegments) {
    if (seg.type !== 'text' && seg.type !== 'clarification') continue;
    for (const candidate of extractCandidateFilePathsFromHtml(seg.content)) {
      candidates.add(candidate);
    }
  }
  return candidates;
};

const scheduleCandidatePathChecks = (currentSegments: ContentSegment[], immediateFlush: boolean) => {
  if (isComponentUnmounted || !shouldCheckPathLinks.value) return;
  const convId = props.conversationId;
  const candidates = collectSegmentCandidatePaths(currentSegments);
  if (!candidates.size) return;

  let cachedChanged = false;
  const nextVerified = new Set(verifiedOpenPaths.value);
  let hasNewQueued = false;

  for (const path of candidates) {
    const cached = getCachedWorkspacePathExists(path, convId);
    if (cached !== undefined) {
      if (cached && !nextVerified.has(path)) {
        nextVerified.add(path);
        cachedChanged = true;
      } else if (
        !cached
        && nextVerified.has(path)
        && !isWorkspacePathCheckFailed(path, convId)
      ) {
        nextVerified.delete(path);
        cachedChanged = true;
      }
      continue;
    }
    if (inFlightCandidatePaths.has(path) || queuedCandidatePaths.has(path)) {
      continue;
    }
    queuedCandidatePaths.add(path);
    hasNewQueued = true;
  }

  if (cachedChanged) {
    verifiedOpenPaths.value = nextVerified;
    markdownBlockHtmlCache.clear();
    verifiedOpenPathsVersion.value += 1;
  }

  if (!hasNewQueued) return;

  const generation = pathCheckGeneration;
  if (pathCheckTimer) clearTimeout(pathCheckTimer);
  if (immediateFlush) {
    flushQueuedPathChecks(convId, generation);
  } else {
    pathCheckTimer = setTimeout(() => flushQueuedPathChecks(convId, generation), 140);
  }
};

const recheckUnverifiedPathsAfterStream = () => {
  if (isComponentUnmounted || !shouldCheckPathLinks.value) return;
  const convId = props.conversationId;
  const candidates = collectSegmentCandidatePaths(segments.value);
  let hasInFlightUnverified = false;
  const unverified: string[] = [];
  for (const path of candidates) {
    if (verifiedOpenPaths.value.has(path)) continue;
    if (inFlightCandidatePaths.has(path)) {
      hasInFlightUnverified = true;
      continue;
    }
    unverified.push(path);
  }
  if (hasInFlightUnverified) {
    // 若流式结束瞬间仍有工具落盘前发出的在途校验，待其落袋后再补查一次最新磁盘状态
    pendingStreamEndRecheck = true;
  }
  if (!unverified.length) return;

  const generation = pathCheckGeneration;
  for (const path of unverified) {
    queuedCandidatePaths.delete(path);
    inFlightCandidatePaths.add(path);
  }
  if (!queuedCandidatePaths.size && pathCheckTimer) {
    clearTimeout(pathCheckTimer);
    pathCheckTimer = null;
  }

  void checkWorkspacePathsExist(unverified, convId, { bypassNegativeCache: true }).then((existsMap) => {
    if (isComponentUnmounted || generation !== pathCheckGeneration) return;
    let changed = false;
    const nextVerified = new Set(verifiedOpenPaths.value);
    for (const path of unverified) {
      inFlightCandidatePaths.delete(path);
      if (existsMap[path] === true && !nextVerified.has(path)) {
        nextVerified.add(path);
        changed = true;
      }
    }
    if (changed) {
      verifiedOpenPaths.value = nextVerified;
      markdownBlockHtmlCache.clear();
      verifiedOpenPathsVersion.value += 1;
    }
    if (pendingStreamEndRecheck && inFlightCandidatePaths.size === 0 && !props.isStreaming) {
      pendingStreamEndRecheck = false;
      recheckUnverifiedPathsAfterStream();
    }
  });
};

let hasMountedPathCheck = false;
watch(
  () => [props.conversationId, shouldCheckPathLinks.value] as const,
  () => {
    resetPathCheckState();
    scheduleCandidatePathChecks(segments.value, true);
  },
);

watch(
  () => props.isStreaming,
  (streaming, wasStreaming) => {
    if (wasStreaming && !streaming) {
      recheckUnverifiedPathsAfterStream();
    }
  },
);

watch(
  segments,
  (nextSegments) => {
    const isInitial = !hasMountedPathCheck;
    hasMountedPathCheck = true;
    scheduleCandidatePathChecks(nextSegments, isInitial);
  },
  { immediate: true },
);

onBeforeUnmount(() => {
  isComponentUnmounted = true;
  pathCheckGeneration += 1;
  if (pathCheckTimer) {
    clearTimeout(pathCheckTimer);
    pathCheckTimer = null;
  }
});

</script>

<template>
  <div ref="rootEl" :class="['message-renderer', `theme-${theme}`, 'space-y-4 min-w-0 max-w-full']" @click="handleContentClick">
    <div v-for="(segment, idx) in segments" :key="idx" class="min-w-0 max-w-full">
      <div v-if="segment.type === 'thought'" class="thought-block group mb-6">
        <div class="flex items-center space-x-2 mb-2 text-slate-400">
          <div class="p-1 bg-slate-100 rounded"><svg class="w-3.5 h-3.5 animate-pulse" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9.663 17h4.673M12 3v1m6.364 1.636l-.707.707M21 12h-1M4 12H3m3.343-5.657l-.707-.707m2.828 9.9a5 5 0 117.072 0l-.548.547A3.374 3.374 0 0014 18.469V19a2 2 0 11-4 0v-.531c0-.895-.356-1.754-.988-2.386l-.548-.547z"/></svg></div>
          <span class="text-[11px] font-bold uppercase tracking-[0.2em]">Deep Reasoning</span>
        </div>
        <div class="markdown-body thought-content pl-4 py-1 border-l-2 border-slate-200 text-slate-500/80 italic text-sm" v-html="segment.content"></div>
      </div>
      <div v-if="segment.type === 'text'" class="markdown-body" v-html="segment.content"></div>
      <div v-else-if="segment.type === 'mermaid'" class="w-full my-4 relative group/mermaid">
        <!-- 只读快照没有画布宿主，按钮点了不会有反应：干脆不渲染 -->
        <button
          v-if="!readonly"
          @click="emit('open-canvas', { type: 'mermaid', title: '架构流程图预览', content: segment.content })"
          class="absolute top-2 right-2 p-1.5 bg-white/90 dark:bg-gray-800/90 text-gray-500 hover:text-primary rounded-lg shadow border border-gray-200 dark:border-gray-700 opacity-0 group-hover/mermaid:opacity-100 transition-all z-10 text-xs flex items-center space-x-1"
          title="在画布中放大缩小平移"
        >
          <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0zM10 7v6m3-3H7"/></svg>
          <span>放大查看</span>
        </button>
        <MermaidRenderer :content="segment.content" />
      </div>
      <div v-else-if="segment.type === 'chart'" class="w-full h-72 bg-white dark:bg-gray-800 rounded-lg border border-gray-100 dark:border-gray-700 p-2 shadow-sm relative group/chart">
        <!-- Chart type switcher buttons overlay -->
        <div class="absolute top-2 right-2 flex items-center space-x-1 bg-white/90 dark:bg-gray-800/90 shadow-sm border border-gray-100 dark:border-gray-700 rounded-lg p-1 z-10 opacity-0 group-hover/chart:opacity-100 transition-opacity">
          <button
            v-for="mode in getChartModes(segment)"
            :key="mode"
            @click="localChartTypes[idx] = mode"
            class="px-2 py-0.5 hover:bg-gray-100 dark:hover:bg-gray-700 rounded text-[10px] font-bold transition-colors"
            :class="getActiveChartMode(segment, idx) === mode ? 'text-primary dark:text-primary bg-primary/5 dark:bg-primary-dark/20' : 'text-gray-400'"
            :title="chartModeTitle[mode]"
          >
            {{ getChartViewModeLabel(mode) }}
          </button>
        </div>
        <div v-if="getActiveChartMode(segment, idx) === 'table'" class="h-full overflow-auto pt-10 px-1 pb-1 custom-scrollbar">
          <table
            v-if="getChartTable(segment).columns.length"
            class="min-w-full border-separate border-spacing-0 text-xs text-gray-700 dark:text-gray-200"
          >
            <thead>
              <tr>
                <th
                  v-for="(column, columnIndex) in getChartTable(segment).columns"
                  :key="`${column}-${columnIndex}`"
                  class="sticky top-0 bg-gray-50 dark:bg-gray-800 px-3 py-2 text-left font-bold text-gray-500 dark:text-gray-400 border-b border-gray-100 dark:border-gray-700 whitespace-nowrap"
                >
                  {{ column }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="(row, rowIndex) in getChartTable(segment).rows"
                :key="rowIndex"
                class="odd:bg-white even:bg-gray-50/70 dark:odd:bg-gray-900 dark:even:bg-gray-800/60"
              >
                <td
                  v-for="(cell, cellIndex) in row"
                  :key="`${rowIndex}-${cellIndex}`"
                  class="px-3 py-2 border-b border-gray-100 dark:border-gray-800 whitespace-nowrap"
                >
                  {{ cell ?? '-' }}
                </td>
              </tr>
            </tbody>
          </table>
          <div v-else class="h-full flex items-center justify-center text-xs font-bold text-gray-400">
            暂无可展示的表格数据
          </div>
        </div>
        <!-- notMerge：切换主题时颜色是整组替换的，默认 merge 会让旧主题的颜色残留 -->
        <v-chart
          v-else
          class="chart"
          :option="getChartOption(segment, idx)"
          :update-options="{ notMerge: true }"
          autoresize
        />
      </div>

      <!-- Canvas HTML：只读快照不提供「运行应用」，直接给出源码 -->
      <div v-else-if="segment.type === 'canvas_html'" class="my-3">
        <pre
          v-if="readonly"
          class="max-h-[420px] overflow-auto rounded-xl border border-gray-200 bg-gray-50 p-3 text-[11.5px] leading-relaxed text-gray-700 dark:border-gray-700 dark:bg-gray-800/40 dark:text-gray-300"
        ><code>{{ segment.content }}</code></pre>
        <div v-else class="p-4 rounded-xl border border-primary/20 dark:border-primary-dark bg-primary/5 dark:bg-primary-dark/10 flex items-center justify-between shadow-sm">
          <div class="flex items-center space-x-3">
            <div class="p-2 bg-primary/10 dark:bg-primary-dark/30 rounded-lg text-primary dark:text-primary">
              <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9.75 17L9 20l-1 1h8l-1-1-.75-3M3 13h18M5 17h14a2 2 0 002-2V5a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z"/></svg>
            </div>
            <div>
              <h4 class="text-xs font-bold text-gray-800 dark:text-gray-200">{{ segment.title }}</h4>
              <p class="text-[10px] text-gray-400 dark:text-gray-500">已为您生成可交互原型页面</p>
            </div>
          </div>
          <button
            @click="emit('open-canvas', { type: 'html', title: segment.title || '', content: segment.content })"
            class="px-3 py-1.5 text-xs font-bold text-white bg-primary hover:bg-primary-dark active:scale-95 rounded-lg shadow-sm transition-all"
          >
            运行应用
          </button>
        </div>
      </div>

      <!-- Canvas Code：只读快照不提供「运行 / 查看代码」抽屉，直接给出源码 -->
      <div v-else-if="segment.type === 'canvas_code'" class="my-3">
        <pre
          v-if="readonly"
          class="max-h-[420px] overflow-auto rounded-xl border border-gray-200 bg-gray-50 p-3 text-[11.5px] leading-relaxed text-gray-700 dark:border-gray-700 dark:bg-gray-800/40 dark:text-gray-300"
        ><code>{{ segment.content }}</code></pre>
        <div v-else class="p-4 rounded-xl border border-gray-200 dark:border-gray-700 bg-gray-50 dark:bg-gray-800/30 flex items-center justify-between shadow-sm">
          <div class="flex items-center space-x-3">
            <div class="p-2 bg-gray-100 dark:bg-gray-700 rounded-lg text-gray-600 dark:text-gray-400">
              <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10 20l4-16m4 4l4 4-4 4M6 16l-4-4 4-4"/></svg>
            </div>
            <div>
              <h4 class="text-xs font-bold text-gray-800 dark:text-gray-200">{{ segment.title }}</h4>
              <p class="text-[10px] text-gray-400 dark:text-gray-500">包含大段 {{ segment.langName }} 源代码</p>
            </div>
          </div>
          <button
            @click="emit('open-canvas', { type: 'code', title: segment.title || '', content: segment.content, langName: segment.langName, runnable: segment.runnable })"
            class="px-3 py-1.5 text-xs font-bold text-gray-700 dark:text-gray-300 bg-white dark:bg-gray-800 hover:bg-gray-100 dark:hover:bg-gray-700 active:scale-95 border border-gray-200 dark:border-gray-700 rounded-lg shadow-sm transition-all"
          >
            {{ segment.runnable ? '运行' : '查看代码' }}
          </button>
        </div>
      </div>

      <div v-else-if="segment.type === 'sql_plan' && segment.sqlPlan" class="w-full">
        <SqlPlanCard :plan="segment.sqlPlan" />
      </div>

      <div v-else-if="segment.type === 'analysis'" class="analysis-block mb-6">
        <details class="analysis-details group" open>
          <summary class="analysis-summary">
            <div class="flex items-center justify-between w-full">
              <div class="flex items-center space-x-2">
                <div class="p-1 bg-primary rounded text-white shadow-sm shadow-primary/20">
                  <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M9.663 17h4.673M12 3v1m6.364 1.636l-.707.707M21 12h-1M4 12H3m3.343-5.657l-.707-.707m2.828 9.9a5 5 0 117.072 0l-.548.547A3.374 3.374 0 0014 18.469V19a2 2 0 11-4 0v-.531c0-.895-.356-1.754-.988-2.386l-.548-.547z"/>
                  </svg>
                </div>
                <span class="text-xs font-bold text-gray-800 dark:text-gray-100 uppercase tracking-tight">{{ segment.title }}</span>
              </div>
              <div class="flex items-center space-x-2">
                <span class="text-[10px] font-bold text-gray-400 group-hover:text-primary transition-colors">思维链路</span>
                <svg class="w-4 h-4 text-gray-400 transform transition-transform duration-300 group-open:rotate-180" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M19 9l-7 7-7-7"/>
                </svg>
              </div>
            </div>
          </summary>
          <div class="analysis-content">
            <div class="markdown-body text-sm text-gray-600 dark:text-gray-300 leading-relaxed" v-html="segment.content"></div>
          </div>
        </details>
      </div>

      <div v-else-if="segment.type === 'clarification'" class="clarification-card my-3">
        <div class="clarification-card__header">
          <div class="clarification-card__icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.4" d="M8.228 9c.549-1.165 1.956-2 3.772-2 2.21 0 4 1.343 4 3 0 1.4-1.278 2.575-3.006 2.907-.542.104-.994.54-.994 1.093m0 3h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/>
            </svg>
          </div>
          <div class="clarification-card__heading">
            <span class="clarification-card__badge">需要你确认</span>
            <h4 class="clarification-card__title">{{ segment.title }}</h4>
          </div>
        </div>
        <div class="clarification-card__body markdown-body text-sm text-gray-700 dark:text-gray-200 leading-relaxed" v-html="segment.content"></div>
      </div>
    </div>
    <QuickActionTooltip v-if="!hideQuickButtons && canSendQuickQuestion" :root="rootEl" />
  </div>
</template>

<style scoped>
.chart { height: 100%; width: 100%; }
.markdown-body :deep(a[href^="http"]),
.markdown-body :deep(a[href^="/api/"]),
.markdown-body :deep(a.generated-file-link) { color: #2563eb !important; text-decoration: underline !important; cursor: pointer !important; }
/* 产物链接后的「下载」按钮（v-html 注入，故必须走 :deep） */
.markdown-body :deep(.generated-file-download-btn) {
  display: inline-flex !important;
  flex: 0 0 auto !important;
  align-items: center !important;
  white-space: nowrap !important;
  margin-left: 6px !important;
  padding: 1px 6px !important;
  border: 1px solid #bfdbfe !important;
  border-radius: 5px !important;
  background: #eff6ff !important;
  color: #2563eb !important;
  font-size: 11px !important;
  font-weight: 700 !important;
  line-height: 1.5 !important;
  cursor: pointer !important;
  vertical-align: middle !important;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease !important;
}
.markdown-body :deep(.generated-file-download-btn:hover) {
  background: #dbeafe !important;
  border-color: #93c5fd !important;
}
.markdown-body :deep(.message-link-open) {
  display: inline-flex !important;
  flex: 0 0 auto !important;
  align-items: center !important;
  white-space: nowrap !important;
  margin-left: 6px !important;
  padding: 1px 6px !important;
  border: 1px solid #bfdbfe !important;
  border-radius: 5px !important;
  background: #eff6ff !important;
  color: #2563eb !important;
  font-size: 11px !important;
  line-height: 1.5 !important;
  cursor: pointer !important;
  vertical-align: middle !important;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease !important;
}
.markdown-body :deep(.message-link-open:hover) {
  border-color: #93c5fd !important;
  background: #dbeafe !important;
  color: #1d4ed8 !important;
}

/* Quick Action Buttons (Universal Styling) */
.markdown-body :deep(.quick-action-btn),
.markdown-body :deep(a[href^="quick:"]) {
  display: inline-flex !important;
  align-items: center !important;
  margin: 6px 8px 6px 0 !important;
  padding: 6px 16px !important;
  background-color: var(--primary-color, #1677ff) !important;
  border: 1px solid rgba(255, 255, 255, 0.15) !important;
  border-radius: 12px !important;
  color: white !important;
  font-size: 13px !important;
  font-weight: 800 !important;
  text-decoration: none !important;
  box-shadow: 0 4px 14px -2px var(--primary-color-alpha, rgba(22, 119, 255, 0.3)) !important;
  transition: filter 0.2s ease, box-shadow 0.2s ease, transform 0.2s ease !important;
  cursor: pointer !important;
  position: relative !important;
  line-height: 1.2 !important;
  -webkit-tap-highlight-color: transparent !important;
  touch-action: manipulation !important;
}

.markdown-body :deep(.quick-action-btn::before),
.markdown-body :deep(a[href^="quick:"]::before) {
  content: "⚡️" !important;
  margin-right: 6px !important;
  font-size: 11px !important;
}

/* 仅精细指针设备使用 hover，避免移动端首次触摸被 sticky :hover 吃掉 */
@media (hover: hover) and (pointer: fine) {
  .markdown-body :deep(.quick-action-btn:hover),
  .markdown-body :deep(a[href^="quick:"]:hover) {
    filter: brightness(1.05) !important;
    transform: translateY(-2px) scale(1.03) !important;
    box-shadow: 0 8px 20px -4px var(--primary-color-alpha, rgba(22, 119, 255, 0.45)) !important;
  }
}

.markdown-body :deep(.quick-action-btn:active),
.markdown-body :deep(a[href^="quick:"]:active) {
  filter: brightness(0.96) !important;
  transform: scale(0.98) !important;
}

.markdown-body :deep(.quick-action-btn:focus-visible),
.markdown-body :deep(a[href^="quick:"]:focus-visible) {
  outline: 2px solid var(--primary-color, #1677ff) !important;
  outline-offset: 3px !important;
}

.markdown-body :deep(.citation-badge) { display: inline-flex; align-items: center; justify-content: center; font-size: 10px; font-weight: 700; color: #3b82f6; background-color: #eff6ff; border: 1px solid #dbeafe; border-radius: 4px; padding: 0 4px; margin: 0 2px; cursor: pointer; vertical-align: super; transition: all 0.2s ease; }
.markdown-body :deep(.citation-badge:hover) { background-color: #3b82f6; color: white; transform: scale(1.1); }
.markdown-body { overflow-wrap: break-word; min-width: 0; max-width: 100%; }
/* 低特异性兜底：未引入 messageMarkdownHost.css 的只读宿主（如公开分享页）也能横向滚动表格且不露出无样式切换按钮 */
:where(.markdown-body) :deep(:where(.markdown-table-scroll)) {
  max-width: 100%;
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
}
:where(.markdown-body) :deep(:where(.markdown-table-toolbar)) {
  display: none;
}
@media print {
  :where(.markdown-body) :deep(:where(.markdown-table-scroll)) {
    overflow: visible;
  }
}
.markdown-body :deep(ol) { list-style-type: decimal; padding-left: 1.5em; margin-bottom: 1em; }
.markdown-body :deep(ul) { list-style-type: disc; padding-left: 1.5em; margin-bottom: 1em; }
.markdown-body :deep(li) { margin-bottom: 0.35em; }

.markdown-body :deep(pre) {
  white-space: pre-wrap;
  overflow-x: auto;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace !important;
  color: #0f172a !important;
  background-color: #f8fafc;
  line-height: 1.6 !important;
}
.dark .markdown-body :deep(pre) {
  color: #f1f5f9 !important;
  background-color: #0f172a;
}
.markdown-body :deep(pre code) {
  white-space: pre-wrap;
  overflow-x: auto;
  font-family: inherit !important;
  color: inherit !important;
  background-color: transparent !important;
  font-size: 13px !important;
  line-height: 1.6 !important;
}

/* Analysis Block Styling - Refined for clarity and "thinking" vibe */
.analysis-block {
  margin: 1.5rem 0;
}

.clarification-card {
  position: relative;
  border: 1.5px solid #f6d48a;
  border-radius: 14px;
  background: linear-gradient(180deg, #fffbeb 0%, #fff7ed 100%);
  padding: 14px 16px 12px 16px;
  box-shadow: 0 2px 8px rgba(180, 83, 9, 0.08);
  overflow: hidden;
}

.clarification-card::before {
  content: "";
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 4px;
  background: linear-gradient(180deg, #f59e0b 0%, #ea580c 100%);
}

.dark .clarification-card {
  border-color: #92400e;
  background: linear-gradient(180deg, #1c1410 0%, #1a1510 100%);
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.25);
}

.dark .clarification-card::before {
  background: linear-gradient(180deg, #fbbf24 0%, #f59e0b 100%);
}

.clarification-card__header {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-bottom: 10px;
  padding-left: 2px;
}

.clarification-card__icon {
  flex-shrink: 0;
  width: 28px;
  height: 28px;
  border-radius: 9px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: #fff;
  background: linear-gradient(135deg, #f59e0b 0%, #ea580c 100%);
  box-shadow: 0 2px 6px rgba(234, 88, 12, 0.28);
}

.clarification-card__icon svg {
  width: 15px;
  height: 15px;
}

.clarification-card__heading {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
  padding-top: 1px;
}

.clarification-card__badge {
  display: inline-flex;
  align-self: flex-start;
  align-items: center;
  padding: 3px 9px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.02em;
  color: #9a3412;
  background: #ffedd5;
  border: 1px solid #fdba74;
}

.dark .clarification-card__badge {
  color: #fed7aa;
  background: rgba(234, 88, 12, 0.22);
  border-color: rgba(251, 146, 60, 0.45);
}

.clarification-card__title {
  margin: 0;
  font-size: 15px;
  font-weight: 800;
  line-height: 1.35;
  color: #7c2d12;
}

.dark .clarification-card__title {
  color: #ffedd5;
}

.clarification-card__body {
  padding-left: 2px;
}

.clarification-card__body :deep(h3) {
  margin-top: 0.85rem !important;
  margin-bottom: 0.4rem !important;
  font-size: 12px !important;
  font-weight: 800 !important;
  color: #9a3412 !important;
}

.dark .clarification-card__body :deep(h3) {
  color: #fdba74 !important;
}

.analysis-details {
  border: 1.5px solid #e2e8f0;
  border-radius: 16px;
  background-color: #f8fafc; /* Slate 50 - Solid backgound */
  box-shadow: 0 1px 3px rgba(0,0,0,0.02);
  transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1);
  overflow: hidden;
}

.dark .analysis-details {
  background-color: #0f172a; /* Slate 900 */
  border-color: #1e293b;
}

.analysis-details:hover {
  border-color: #cbd5e1;
  box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.05);
}

.analysis-summary {
  list-style: none;
  padding: 12px 16px;
  cursor: pointer;
  user-select: none;
  outline: none;
  background-color: rgba(241, 245, 249, 0.5);
  border-bottom: 1px solid transparent;
  transition: all 0.2s ease;
}

.dark .analysis-summary {
  background-color: rgba(30, 41, 59, 0.3);
}

.analysis-details[open] .analysis-summary {
  border-bottom-color: #f1f5f9;
}

.dark .analysis-details[open] .analysis-summary {
  border-bottom-color: #1e293b;
}

.analysis-summary::-webkit-details-marker {
  display: none;
}

.analysis-content {
  padding: 16px;
  background-color: #ffffff;
  border-top: 1px solid #f1f5f9;
  animation: slideDown 0.4s cubic-bezier(0.16, 1, 0.3, 1);
}

.dark .analysis-content {
  background-color: #1e293b;
  border-top-color: #334155;
}

@keyframes slideDown {
  from {
    opacity: 0;
    transform: translateY(-8px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

/* ==================== 极简排版样式 (Minimal Theme) ==================== */
.theme-minimal :deep(.markdown-body pre):before {
  display: none !important; /* 隐藏 Mac 控制台圆点 */
}
.theme-minimal :deep(.markdown-body pre) {
  margin-top: 0.75em !important;
  margin-bottom: 0.75em !important;
  padding: 0.75em 1em !important;
  background-color: #f8fafc !important; /* 浅淡灰蓝背景 */
  border: 1px solid #e2e8f0 !important;  /* 柔和边框 */
  border-radius: 6px !important;
  box-shadow: none !important;
  color: #0f172a !important;
}
.dark .theme-minimal :deep(.markdown-body pre) {
  background-color: #0f172a !important;
  border-color: #1e293b !important;
  color: #f1f5f9 !important;
}
.theme-minimal :deep(.markdown-body code) {
  background-color: rgba(15, 23, 42, 0.06) !important;
  color: #334155 !important;
}
.dark .theme-minimal :deep(.markdown-body code) {
  background-color: rgba(255, 255, 255, 0.1) !important;
  color: #e2e8f0 !important;
}
.theme-minimal :deep(.markdown-body pre code) {
  background-color: transparent !important;
  color: inherit !important;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace !important;
}
.theme-minimal :deep(.markdown-body p) {
  margin-bottom: 0.75em !important;
  line-height: 1.6 !important;
}
.theme-minimal :deep(.markdown-body h1, .markdown-body h2, .markdown-body h3) {
  margin-top: 1em !important;
  margin-bottom: 0.4em !important;
}

/* ==================== 学术排版样式 (Academic Theme) ==================== */
.theme-academic :deep(.markdown-body) {
  font-family: Georgia, Cambria, "Times New Roman", Times, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", serif !important;
  line-height: 1.8 !important;
  font-size: 14.5px !important;
  letter-spacing: 0.03em !important;
}
.theme-academic :deep(.markdown-body p) {
  text-indent: 2em !important; /* 普通段落首行缩进 2 字符 */
  margin-bottom: 1.2em !important;
  text-align: justify !important; /* 两端对齐 */
}
/* 防止首行缩进影响到代码块、引用、列表、表格和按钮等特殊元素中的段落 */
.theme-academic :deep(.markdown-body pre p),
.theme-academic :deep(.markdown-body blockquote p),
.theme-academic :deep(.markdown-body li p),
.theme-academic :deep(.markdown-body td p),
.theme-academic :deep(.markdown-body th p),
.theme-academic :deep(.markdown-body .quick-action-btn) {
  text-indent: 0 !important;
}
.theme-academic :deep(.markdown-body h1, .markdown-body h2, .markdown-body h3) {
  font-family: inherit !important;
  text-align: center !important; /* 标题居中 */
  margin-top: 1.8em !important;
  margin-bottom: 0.6em !important;
  border-bottom: none !important;
}
.theme-academic :deep(.markdown-body h1) {
  font-size: 1.5em !important;
}
.theme-academic :deep(.markdown-body h2) {
  font-size: 1.3em !important;
}
.theme-academic :deep(.markdown-body h3) {
  font-size: 1.15em !important;
}
.theme-academic :deep(.markdown-body pre) {
  background-color: #fafafa !important;
  border: 1px dashed #d1d5db !important; /* 虚线框 */
  border-radius: 4px !important;
  box-shadow: none !important;
  padding: 1em !important;
}
.theme-academic :deep(.markdown-body pre):before {
  display: none !important; /* 学术排版中不需要 Mac 圆点控制栏 */
}
.theme-academic :deep(.markdown-body blockquote) {
  border-left: 3px double #9ca3af !important; /* 双线边框 */
  background-color: #f9fafb !important;
  padding: 0.75em 1.25em !important;
  margin: 1.2em 0 !important;
  font-style: normal !important;
}

/* ==================== 苹果极简样式 (Apple Theme) ==================== */
.theme-apple :deep(.markdown-body) {
  font-family: -apple-system, BlinkMacSystemFont, "SF Pro", "SF Pro Display", "SF Pro Text", "Helvetica Neue", Helvetica, Arial, sans-serif !important;
  color: #1d1d1f !important; /* 苹果深黑色字 */
  line-height: 1.65 !important;
  font-size: 14.5px !important;
  letter-spacing: -0.011em !important; /* 苹果系统字体的紧凑字间距 */
}
.dark .theme-apple :deep(.markdown-body) {
  color: #f5f5f7 !important; /* 苹果暗色明亮文字 */
}
.theme-apple :deep(.markdown-body a:not(.quick-action-btn):not([href^="quick:"])) {
  color: #0066cc !important; /* 苹果经典蓝色链接 */
  text-decoration: none !important;
  font-weight: 500 !important;
}
.dark .theme-apple :deep(.markdown-body a:not(.quick-action-btn):not([href^="quick:"])) {
  color: #2997ff !important;
}
.theme-apple :deep(.markdown-body a:hover) {
  text-decoration: underline !important;
}
.theme-apple :deep(.markdown-body p) {
  margin-bottom: 1em !important;
}
.theme-apple :deep(.markdown-body h1, .markdown-body h2, .markdown-body h3) {
  color: #1d1d1f !important;
  font-family: inherit !important;
  font-weight: 700 !important;
  letter-spacing: -0.022em !important; /* 标题更紧凑的字距 */
  border-bottom: none !important;
}
.dark .theme-apple :deep(.markdown-body h1, .markdown-body h2, .markdown-body h3) {
  color: #f5f5f7 !important;
}
.theme-apple :deep(.markdown-body h1) {
  font-size: 1.6em !important;
  margin-top: 1.2em !important;
  margin-bottom: 0.4em !important;
}
.theme-apple :deep(.markdown-body h2) {
  font-size: 1.35em !important;
  margin-top: 1.1em !important;
  margin-bottom: 0.4em !important;
}
.theme-apple :deep(.markdown-body h3) {
  font-size: 1.18em !important;
  margin-top: 1em !important;
  margin-bottom: 0.3em !important;
}
.theme-apple :deep(.markdown-body pre) {
  background-color: #1d1d1f !important; /* 苹果官方开发者代码块底色 */
  border: 1px solid rgba(255, 255, 255, 0.1) !important;
  border-radius: 12px !important;
  padding: 1.25em 1em 1em 1em !important;
  box-shadow: 0 4px 20px rgba(0, 0, 0, 0.15) !important;
}
.theme-apple :deep(.markdown-body pre):before {
  content: "" !important; /* 确保 Mac 三色圆点完美显示 */
  position: absolute !important;
  top: 10px !important;
  left: 12px !important;
  width: 8px !important;
  height: 8px !important;
  border-radius: 50% !important;
  background-color: #ff5f56 !important;
  box-shadow: 16px 0 0 #ffbd2e, 32px 0 0 #27c93f !important;
  display: block !important;
  z-index: 1 !important;
}
.theme-apple :deep(.markdown-body code) {
  background-color: rgba(0, 0, 0, 0.05) !important;
  color: #1d1d1f !important;
  font-family: SFMono-Regular, Consolas, Monaco, monospace !important;
}
.dark .theme-apple :deep(.markdown-body code) {
  background-color: rgba(255, 255, 255, 0.1) !important;
  color: #f5f5f7 !important;
}
.theme-apple :deep(.markdown-body pre code) {
  background-color: transparent !important;
  color: #f5f5f7 !important; /* 代码文本亮白 */
}
.theme-apple :deep(.markdown-body blockquote) {
  border-left: 3px solid #86868b !important; /* 苹果经典灰色边线 */
  background-color: rgba(0, 0, 0, 0.02) !important;
  color: #86868b !important;
  padding: 0.8em 1.2em !important;
  border-radius: 0 8px 8px 0 !important;
}
.dark .theme-apple :deep(.markdown-body blockquote) {
  background-color: rgba(255, 255, 255, 0.02) !important;
}

/* ==================== 护眼书香样式 (Warm Theme) ==================== */
.theme-warm :deep(.markdown-body) {
  font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Georgia", serif !important;
  color: #586e75 !important; /* 深褐茶色字 */
  line-height: 1.85 !important;
  font-size: 14.5px !important;
}
.theme-warm :deep(.markdown-body p) {
  margin-bottom: 1.1em !important;
}
.theme-warm :deep(.markdown-body h1, .markdown-body h2, .markdown-body h3) {
  color: #b58900 !important; /* 暖棕黄色标题 */
  border-bottom-color: #eee8d5 !important;
}
.theme-warm :deep(.markdown-body pre) {
  background-color: #f5ece2 !important; /* 温暖浅灰底色 */
  border: 1px solid #e4dcd3 !important;
  box-shadow: none !important;
}
.theme-warm :deep(.markdown-body pre):before {
  opacity: 0.7 !important; /* 使圆点半透明融入背景 */
}
.theme-warm :deep(.markdown-body code) {
  background-color: rgba(238, 232, 213, 0.8) !important;
  color: #b58900 !important;
}
.theme-warm :deep(.markdown-body blockquote) {
  border-left-color: #93a1a1 !important;
  background-color: rgba(238, 232, 213, 0.3) !important;
  color: #657b83 !important;
}

/* ==================== 高密度紧凑样式 (Compact Theme) ==================== */
.theme-compact :deep(.markdown-body) {
  font-size: 12.5px !important;
  line-height: 1.45 !important;
}
.theme-compact :deep(.markdown-body p) {
  margin-bottom: 0.5em !important;
}
.theme-compact :deep(.markdown-body h1, .markdown-body h2, .markdown-body h3) {
  margin-top: 0.8em !important;
  margin-bottom: 0.3em !important;
}
.theme-compact :deep(.markdown-body pre) {
  margin-top: 0.5em !important;
  margin-bottom: 0.5em !important;
  padding: 0.75em 0.5em 0.5em 0.5em !important;
}
.theme-compact :deep(.markdown-body pre):before {
  top: 6px !important;
  left: 8px !important;
  scale: 0.85 !important;
}
.theme-compact :deep(.markdown-body ul, .markdown-body ol) {
  margin-bottom: 0.5em !important;
}
.theme-compact :deep(.markdown-body li) {
  margin-bottom: 0.2em !important;
}
.theme-compact :deep(.markdown-body blockquote) {
  margin: 0.6em 0 !important;
  padding-top: 0.25em !important;
  padding-bottom: 0.25em !important;
}

/* ==================== 瑞士包豪斯样式 (Bauhaus Theme) ==================== */
.theme-bauhaus :deep(.markdown-body) {
  font-family: "Helvetica Neue", Helvetica, Arial, "PingFang SC", sans-serif !important;
  color: #111111 !important;
  line-height: 1.6 !important;
  font-size: 14px !important;
  border-radius: 0px !important;
}
.dark .theme-bauhaus :deep(.markdown-body) {
  color: #eeeeee !important;
}
.theme-bauhaus :deep(.markdown-body a:not(.quick-action-btn):not([href^="quick:"])) {
  color: #002fa7 !important; /* 克莱因蓝 */
  text-decoration: none !important;
  font-weight: bold !important;
  border-bottom: 2px solid #002fa7 !important;
}
.dark .theme-bauhaus :deep(.markdown-body a:not(.quick-action-btn):not([href^="quick:"])) {
  color: #38bdf8 !important;
  border-bottom-color: #38bdf8 !important;
}
.theme-bauhaus :deep(.markdown-body a:hover) {
  background-color: #002fa7 !important;
  color: #ffffff !important;
}
.theme-bauhaus :deep(.markdown-body h1, .markdown-body h2, .markdown-body h3) {
  font-family: inherit !important;
  font-weight: 900 !important;
  color: #000000 !important;
  border-radius: 0px !important;
  text-transform: uppercase !important;
  border-bottom: 2px solid #111111 !important;
  padding-bottom: 4px !important;
}
.dark .theme-bauhaus :deep(.markdown-body h1, .markdown-body h2, .markdown-body h3) {
  color: #ffffff !important;
  border-bottom-color: #eeeeee !important;
}
.theme-bauhaus :deep(.markdown-body h1) { font-size: 1.6em !important; margin-top: 1.2em !important; }
.theme-bauhaus :deep(.markdown-body h2) { font-size: 1.35em !important; margin-top: 1.1em !important; }
.theme-bauhaus :deep(.markdown-body h3) { font-size: 1.18em !important; margin-top: 1em !important; }
.theme-bauhaus :deep(.markdown-body pre) {
  background-color: #f3f4f6 !important;
  border: 1px solid #111111 !important;
  border-radius: 0px !important;
  box-shadow: 4px 4px 0px #002fa7 !important; /* 克莱因蓝几何阴影 */
  padding: 1em !important;
  position: relative !important;
}
.dark .theme-bauhaus :deep(.markdown-body pre) {
  background-color: #111827 !important;
  border-color: #eeeeee !important;
  box-shadow: 4px 4px 0px #38bdf8 !important;
}
.theme-bauhaus :deep(.markdown-body pre):before {
  display: none !important; /* 包豪斯不需要 Mac 控制点 */
}
.theme-bauhaus :deep(.markdown-body code) {
  background-color: #f3f4f6 !important;
  color: #e60012 !important; /* 包豪斯红单点高亮 */
  border-radius: 0px !important;
  border: 1px solid #e5e7eb !important;
  padding: 2px 4px !important;
}
.dark .theme-bauhaus :deep(.markdown-body code) {
  background-color: #1f2937 !important;
  color: #f87171 !important;
  border-color: #374151 !important;
}
.theme-bauhaus :deep(.markdown-body pre code) {
  border: none !important;
  padding: 0 !important;
  color: #111111 !important;
}
.dark .theme-bauhaus :deep(.markdown-body pre code) {
  color: #eeeeee !important;
}
.theme-bauhaus :deep(.markdown-body blockquote) {
  border-left: 4px solid #000000 !important;
  background-color: #f9fafb !important;
  color: #111111 !important;
  border-radius: 0px !important;
  padding: 0.8em 1.2em !important;
}
.dark .theme-bauhaus :deep(.markdown-body blockquote) {
  border-left-color: #eeeeee !important;
  background-color: #1f2937 !important;
  color: #eeeeee !important;
}

/* ==================== 复古日报样式 (Editorial Theme) ==================== */
.theme-editorial :deep(.markdown-body) {
  font-family: "Georgia", "Nimbus Roman No9 L", "Songti SC", "Noto Serif SC", serif !important;
  color: #2c2520 !important; /* 经典油墨棕黑 */
  line-height: 1.8 !important;
  font-size: 14.5px !important;
}
.dark .theme-editorial :deep(.markdown-body) {
  color: #e5dcd3 !important;
}
.theme-editorial :deep(.markdown-body p) {
  margin-bottom: 1.2em !important;
  text-align: justify !important;
}
.theme-editorial :deep(.markdown-body p:first-of-type):first-letter {
  float: left !important;
  font-size: 2.8em !important;
  line-height: 0.9 !important;
  margin-right: 6px !important;
  font-weight: bold !important;
  color: #8c2d19 !important; /* 复古报刊红首字下沉 */
}
.theme-editorial :deep(.markdown-body pre p:first-of-type):first-letter,
.theme-editorial :deep(.markdown-body blockquote p:first-of-type):first-letter,
.theme-editorial :deep(.markdown-body li p:first-of-type):first-letter {
  float: none !important;
  font-size: inherit !important;
  line-height: inherit !important;
  margin-right: 0 !important;
  font-weight: inherit !important;
  color: inherit !important;
}
.theme-editorial :deep(.markdown-body h1, .markdown-body h2, .markdown-body h3) {
  font-family: inherit !important;
  font-weight: 700 !important;
  color: #8c2d19 !important; /* 报刊红标题 */
  border-bottom: 1px solid #dcd1c4 !important;
  padding-bottom: 6px !important;
}
.dark .theme-editorial :deep(.markdown-body h1, .markdown-body h2, .markdown-body h3) {
  color: #fca5a5 !important;
  border-bottom-color: #4b3e34 !important;
}
.theme-editorial :deep(.markdown-body h1) { font-size: 1.55em !important; margin-top: 1.4em !important; text-align: center !important; }
.theme-editorial :deep(.markdown-body h2) { font-size: 1.3em !important; margin-top: 1.3em !important; }
.theme-editorial :deep(.markdown-body h3) { font-size: 1.15em !important; margin-top: 1.1em !important; }
.theme-editorial :deep(.markdown-body pre) {
  background-color: #f7f3ed !important; /* 泛黄纸张背景 */
  border: 1px solid #e2d7c9 !important;
  border-radius: 4px !important;
  padding: 1em !important;
}
.dark .theme-editorial :deep(.markdown-body pre) {
  background-color: #2c2520 !important;
  border-color: #4b3e34 !important;
}
.theme-editorial :deep(.markdown-body pre):before {
  display: none !important;
}
.theme-editorial :deep(.markdown-body code) {
  background-color: rgba(140, 45, 25, 0.06) !important;
  color: #8c2d19 !important;
  font-family: inherit !important;
  font-weight: bold !important;
}
.dark .theme-editorial :deep(.markdown-body code) {
  background-color: rgba(252, 165, 165, 0.1) !important;
  color: #fca5a5 !important;
}
.theme-editorial :deep(.markdown-body pre code) {
  background-color: transparent !important;
  font-family: Monaco, monospace !important;
  font-weight: normal !important;
  color: #2c2520 !important;
}
.dark .theme-editorial :deep(.markdown-body pre code) {
  color: #e5dcd3 !important;
}
.theme-editorial :deep(.markdown-body blockquote) {
  border-left: 2px solid #8c2d19 !important;
  background-color: #fcf9f5 !important;
  font-style: italic !important;
  color: #61554d !important;
  padding: 0.8em 1.2em !important;
  margin: 1.2em 0 !important;
}
.dark .theme-editorial :deep(.markdown-body blockquote) {
  border-left-color: #fca5a5 !important;
  background-color: #352d27 !important;
  color: #c4b5a9 !important;
}

/* ==================== 北欧禅意样式 (Zen Theme) ==================== */
.theme-zen :deep(.markdown-body) {
  font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", sans-serif !important;
  color: #4a5568 !important; /* 柔和无锋芒中灰 */
  line-height: 1.75 !important;
  font-size: 14.5px !important;
  font-weight: 300 !important; /* 偏轻的字重 */
  letter-spacing: 0.02em !important;
}
.dark .theme-zen :deep(.markdown-body) {
  color: #cbd5e1 !important;
}
.theme-zen :deep(.markdown-body p) {
  margin-bottom: 1em !important;
}
.theme-zen :deep(.markdown-body h1, .markdown-body h2, .markdown-body h3) {
  font-family: inherit !important;
  font-weight: 600 !important;
  color: #2f4f4f !important; /* 森林绿标题 */
  border-bottom: none !important;
}
.dark .theme-zen :deep(.markdown-body h1, .markdown-body h2, .markdown-body h3) {
  color: #a3e635 !important; /* 柔光绿 */
}
.theme-zen :deep(.markdown-body h1) { font-size: 1.5em !important; margin-top: 1.3em !important; }
.theme-zen :deep(.markdown-body h2) { font-size: 1.28em !important; margin-top: 1.2em !important; }
.theme-zen :deep(.markdown-body h3) { font-size: 1.15em !important; margin-top: 1.1em !important; }
.theme-zen :deep(.markdown-body pre) {
  background-color: #f4f6f4 !important; /* 治愈柔绿底 */
  border: none !important;
  border-radius: 18px !important; /* 超圆润大圆角 */
  padding: 1.2em !important;
  box-shadow: inset 0 2px 4px rgba(0, 0, 0, 0.02) !important;
}
.dark .theme-zen :deep(.markdown-body pre) {
  background-color: #1e2920 !important;
}
.theme-zen :deep(.markdown-body pre):before {
  display: none !important;
}
.theme-zen :deep(.markdown-body code) {
  background-color: #e8eee8 !important;
  color: #2f4f4f !important;
  border-radius: 6px !important;
  padding: 2px 5px !important;
}
.dark .theme-zen :deep(.markdown-body code) {
  background-color: #2a3a2d !important;
  color: #a3e635 !important;
}
.theme-zen :deep(.markdown-body pre code) {
  background-color: transparent !important;
  color: #4a5568 !important;
}
.dark .theme-zen :deep(.markdown-body pre code) {
  color: #cbd5e1 !important;
}
.theme-zen :deep(.markdown-body blockquote) {
  border-left: 3px solid #8fbc8f !important; /* 治愈系浅灰绿线 */
  background-color: rgba(143, 188, 143, 0.05) !important;
  color: #6b8e23 !important;
  padding: 0.8em 1.2em !important;
  border-radius: 0 12px 12px 0 !important;
}
.dark .theme-zen :deep(.markdown-body blockquote) {
  background-color: rgba(163, 230, 53, 0.02) !important;
  color: #a3e635 !important;
}

/* ==================== 快捷按钮文字颜色强制兜底 (Quick Buttons Contrast Fix) ==================== */
:deep(.markdown-body .quick-action-btn),
:deep(.markdown-body a[href^="quick:"]) {
  color: #ffffff !important;
}
</style>
