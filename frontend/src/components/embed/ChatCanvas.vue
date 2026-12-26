<script setup lang="ts">
import { ExclamationTriangleIcon,
  LightBulbIcon,
  BookOpenIcon,
  ChartBarIcon,
  DocumentIcon,
  DocumentTextIcon,
  GlobeAltIcon,
  PhotoIcon,
  TableCellsIcon,
} from "@heroicons/vue/24/outline";
import { ref, computed, watch, onMounted, onUnmounted, type Component } from 'vue';
import hljs from 'highlight.js';
import 'highlight.js/styles/github.css';
import MermaidRenderer from '@/components/MermaidRenderer.vue';
import CanvasMarkdownRenderer from '@/components/embed/CanvasMarkdownRenderer.vue';
import CanvasReaderShell from '@/components/embed/CanvasReaderShell.vue';
import WorkspaceDirectorySaveDialog from '@/components/embed/WorkspaceDirectorySaveDialog.vue';
import ShareFileDialog from '@/components/ShareFileDialog.vue';
import ConfirmModal from '@/components/ConfirmModal.vue';
import PivotTable from '@/components/embed/PivotTable.vue';
import { useToast } from '@/composables/useToast';
import { buildGeneratedWorkspaceFilename, canWriteWorkspaceFile, createWorkspaceEntry, downloadWorkspaceFile, isDirectRenderableUrl, relocateGeneratedArtifact, resolveHighlightLanguage, resolvePublicUploadsPreviewUrl, saveWorkspaceFileContent, shouldPreviewWithFileViewerInCanvas, uploadToWorkspaceDir } from '@/utils/workspaceFilePreview';
import { canShareOwnedItem } from '@/utils/workspaceActionEntries';
import { fetchPathPermission, type PathPermissionInfo } from '@/api/fsTeam';
import { extractArtifactId } from '@/utils/generatedArtifact';
import { buildArtifactDownloadUrl } from '@/utils/generatedFilePreviewPlan';
import { copyToClipboard } from '@/utils/clipboard';
import { highlightCsvCell } from '@/utils/csvHighlight';
import { decodeTextBytes, describeTextEncoding, isLegacyTextEncoding } from '@/utils/textEncoding';
import type { WorkspaceTextEncoding } from '@/utils/textEncoding';
import { useCodeExecution } from '@/composables/chat/useCodeExecution';
import DocumentViewer from '@/components/embed/DocumentViewer.vue';
import type { CanvasPanelData } from '@/types/canvas';
import { useDarkThemeFlag } from '@/composables/useDarkThemeFlag';

const pinned = defineModel<boolean>('pinned', { default: false });
const canvasWidth = defineModel<number>('canvasWidth', { default: 520 });

const props = withDefaults(
  defineProps<{
    visible: boolean;
    data: CanvasPanelData | null;
    /** 工作空间预览时靠左停靠，避免与右侧抽屉重叠 */
    dockSide?: 'left' | 'right';
    /** 叠放在父级聊天区域内，不挤压主布局 */
    overlay?: boolean;
    conversationId?: string | null;
    /** 右侧已占用宽度（如钉住的工作区），左侧钉住时用于铺满剩余空间 */
    adjacentDockWidth?: number;
    /** 本人私有工作区根：用于判定当前打开文件是否归属本人工作区（团队空间/他人工作区不可直接链接分享） */
    userWorkspaceRoot?: string | null;
    /** 宿主显式控制是否允许分享；传 false 时禁用分享入口 */
    canShare?: boolean;
  }>(),
  { dockSide: 'right', overlay: false, adjacentDockWidth: 0, userWorkspaceRoot: null, canShare: undefined },
);

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'analyze-diff', question: string): void;
  (e: 'analyze-output', question: string): void;
  (e: 'content-saved', payload: { path: string; content: string }): void;
}>();

const { showToast } = useToast();
const {
  isRunning: isCodeRunning,
  outputChunks: codeOutputChunks,
  stdout: codeStdout,
  stderr: codeStderr,
  status: codeExecutionStatus,
  errorMessage: codeExecutionError,
  executionBackend: codeExecutionBackend,
  runExecution,
  stopExecution,
  resetExecution,
} = useCodeExecution();
const showCodeRunConfirm = ref(false);
const codeExecutionTab = ref<'code' | 'output'>('code');
const isFullscreen = ref(false);
const copied = ref(false);
const outputCopied = ref(false);
const editorContent = ref('');
const savedContent = ref('');
const saving = ref(false);
/**
 * 覆盖确认。两种来源：
 * - `content`：写文本内容（代码/HTML/CSV/Markdown）；
 * - `artifactId`：产物迁址撞上同名文件，确认后重发一次带 overwrite 的移动。
 * 图片走迁址，绝不能落到「写文本」那条分支上——那会把图片文件写坏。
 */
const pendingOverwrite = ref<
  | { kind: 'content'; path: string; content: string }
  | { kind: 'relocate'; path: string; artifactId: string; parentPath: string; name: string }
  | null
>(null);
const effectiveSourcePath = ref('');
/**
 * 当前画布内容对应的生成产物 ID（从 download_url 里解析）。
 *
 * 产物已在 `<user_key>/generated/` 下，但路径从没出过后端：有这个 ID 就能分享，
 * 也能让「保存到目录」走移动而不是再复制一份。
 */
const artifactRef = ref('');
const showSaveDialog = ref(false);
/**
 * 顶栏「⋯」菜单状态。
 *
 * 原来顶栏是 6 个同级图标平铺（保存 / 复制 / 下载 / 钉住 / 全屏 / 关闭），
 * 再加分享就是 7 个，窄屏必然挤成一排小点。收敛规则：对文件做的事全进菜单，
 * 顶栏只留改「面板本身」的控制（钉住 / 全屏 / 关闭）。
 */
const moreMenuOpen = ref(false);
/**
 * 阅读偏好：字号倍率与限宽。存 localStorage 而不是每次打开重置——
 * 调过字号的人就是眼睛不舒服，每次重开都退回 100% 等于没做这个功能。
 */
const READER_SCALE_KEY = 'canvas:reader-scale';
const READER_NARROW_KEY = 'canvas:reader-narrow';
const readerScale = ref(1);
const readerNarrow = ref(false);

const loadReaderPrefs = () => {
  try {
    const scale = Number(localStorage.getItem(READER_SCALE_KEY));
    if (Number.isFinite(scale) && scale >= 0.9 && scale <= 1.4) readerScale.value = scale;
    readerNarrow.value = localStorage.getItem(READER_NARROW_KEY) === '1';
  } catch {
    /* 隐私模式下 localStorage 不可用：用默认值即可，不该因此报错 */
  }
};

const persistReaderPrefs = () => {
  try {
    localStorage.setItem(READER_SCALE_KEY, String(readerScale.value));
    localStorage.setItem(READER_NARROW_KEY, readerNarrow.value ? '1' : '0');
  } catch {
    /* 同上 */
  }
};

const zoomReader = (delta: number) => {
  const next = Math.min(1.4, Math.max(0.9, Number((readerScale.value + delta).toFixed(2))));
  readerScale.value = next;
  persistReaderPrefs();
};

const resetReaderScale = () => {
  readerScale.value = 1;
  persistReaderPrefs();
};

const toggleReaderNarrow = () => {
  readerNarrow.value = !readerNarrow.value;
  persistReaderPrefs();
};

const readerScalePercent = computed(() => `${Math.round(readerScale.value * 100)}%`);
/** 字号与限宽只对 Markdown 阅读有意义：代码、图片、Office 有自己的显示逻辑 */
const showReaderControls = computed(() => isMarkdownContent.value && activeTab.value === 'preview');
/** 分享目标：只有拿到工作区路径才能分享，所以这里是一个可空对象而不是 boolean */
const shareTarget = ref<null | {
  path: string;
  name: string;
  size: number;
  artifactId: string;
  relPath?: string;
  sourceScope?: 'personal' | 'team';
  teamSpaceId?: string;
  shareKind?: 'file' | 'directory';
}>(null);
const isMobile = ref(
  typeof window !== 'undefined' && window.matchMedia('(max-width: 639px)').matches,
);
let mobileMq: MediaQueryList | null = null;

const syncMobile = () => {
  isMobile.value = !!mobileMq?.matches;
};

const toggleFullscreen = () => {
  isFullscreen.value = !isFullscreen.value;
};

const handleClose = () => {
  isFullscreen.value = false;
  emit('close');
};

// 提取代码文件的默认后缀
const getFileExtension = (title: string): string => {
  const lower = title.toLowerCase();
  if (lower.includes('python')) return 'py';
  if (lower.includes('javascript') || lower.includes('js')) return 'js';
  if (lower.includes('typescript') || lower.includes('ts')) return 'ts';
  if (lower.includes('sql')) return 'sql';
  if (lower.includes('html')) return 'html';
  if (lower.includes('css')) return 'css';
  if (lower.includes('json')) return 'json';
  if (lower.includes('shell') || lower.includes('bash')) return 'sh';
  return 'txt';
};

// 复制代码内容
const copyContent = async () => {
  const text = codeTextContent.value;
  if (!text) return;
  const ok = await copyToClipboard(text);
  if (!ok) return;
  copied.value = true;
  setTimeout(() => {
    copied.value = false;
  }, 2000);
};

// 下载代码或 HTML
const downloadFile = () => {
  if (!props.data) return;
  const content = resolvedContent.value;

  // 文档类优先按工作区路径重新取 Blob 下载：
  // 其 content 是鉴权 URL（PDF 为 inline），直接 a.href 会退化成新窗口打开
  if (props.data.type === 'document' || props.data.type === 'pdf') {
    if (props.data.downloadPath) {
      downloadWorkspaceFile({
        path: props.data.downloadPath,
        name: props.data.documentMeta?.filename || props.data.title,
        conversationId: resolveConversationId(),
        showToast,
      });
      return;
    }
    // AI 产物预览（「我的产出」抽屉）没有工作区路径，content 是产物鉴权 URL。
    // 若不在这里拦下，会穿透到下面「把 content 当文本做 Blob」的兜底，
    // 用户拿到的将是一个内容为 URL 字符串的 .docx。
    // 产物地址不带扩展名（/api/v1/chat/generated-files/{32hex}），只能按 URL 形态判定。
    if (/^(https?:)?\/\//.test(content) || content.startsWith('/api/')) {
      const anchor = document.createElement('a');
      anchor.href = buildArtifactDownloadUrl(content);
      anchor.rel = 'noopener';
      document.body.appendChild(anchor);
      anchor.click();
      document.body.removeChild(anchor);
      return;
    }
  }

  if (props.data.type === 'image' || props.data.type === 'csv') {
    const a = document.createElement('a');
    a.href = content;
    a.download = props.data.title || 'download';
    a.target = '_blank';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    return;
  }

  const extension = props.data.type === 'html' ? 'html' : getFileExtension(props.data.title);
  const blob = new Blob([content], { type: 'text/plain;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `canvas_export.${extension}`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
};

/**
 * 当前预览文件的**原文件编码**与「解码是否发生过不可逆替换」。
 *
 * 前者决定保存时按什么编码写回（GBK 文件不能悄悄变 UTF-8）；后者为真说明原始字节
 * 已经丢了，任何写回都只会把乱码固化进文件，所以直接禁用保存按钮。
 * 两条都来自 `@/utils/textEncoding` 的探测，而不是响应头里的声明。
 */
const previewTextEncoding = ref<WorkspaceTextEncoding>('utf-8');
const previewDecodeLossy = ref(false);

// 使用 hljs 进行代码渲染（带行号）
const canSaveWorkspaceFile = computed(() => {
  if (!effectiveSourcePath.value) return false;
  // 解码时已经丢过字节（U+FFFD / 疑似二进制）：任何写回都只会把乱码固化进文件
  if (previewDecodeLossy.value) return false;
  // CSV 的正文是异步从 blob 里取出来的（`loadCSVData`）。还在加载或加载失败时，
  // `editorContent` 是空的、编码也还是上一个文件的值——此时放行保存，等于用空内容
  // 或错编码覆盖原文件。宁可让用户先看到失败提示。
  if (props.data?.type === 'csv' && (csvLoading.value || !!csvError.value)) return false;
  return canWriteWorkspaceFile(effectiveSourcePath.value);
});

/**
 * 会展示编码提示条的画布类型（可编辑的文本类）。
 *
 * 刻意不含 `compare`：对比视图没有单一 sourcePath、也不提供保存，提示里那句
 * 「保存时会保留原编码写入」对它来说是句空话，会让用户到处找保存按钮。
 */
const TEXT_ENCODING_NOTICE_TYPES: ReadonlySet<string> = new Set(['code', 'csv', 'html'])

/**
 * 编码提示条：非 UTF-8 文件必须让用户知道「现在看到的是转码后的样子」。
 *
 * 不提示的话，用户会以为文件本身坏了；而提示里带上「保存会保留原编码」，
 * 才能让他放心改动。
 */
const textEncodingNotice = computed<{ tone: 'error' | 'warning'; text: string } | null>(() => {
  // 只对文本类面板生效：从 GBK 文件切到图片/PDF 时，previewTextEncoding 会残留旧值
  if (!TEXT_ENCODING_NOTICE_TYPES.has(props.data?.type || '')) return null
  if (previewDecodeLossy.value) {
    return {
      tone: 'error',
      text: '该文件的文本编码无法识别，当前内容按 UTF-8 容错显示，原文可能存在乱码。为避免把乱码写回并覆盖原文件，已禁用保存；请下载后用原编码处理。',
    };
  }
  if (isLegacyTextEncoding(previewTextEncoding.value)) {
    // 文案只承诺「按探测结果解码」，不把探测结果说成「原文件的编码」——无 BOM 的纯中文
    // UTF-16 这类边缘情况会被判成 GBK（业界通病）。「保存会写回原编码」只在确实能保存时
    // 才说：URL 来源的 html 等面板没有 sourcePath，说了会让用户到处找保存按钮。
    const decodedAs = describeTextEncoding(previewTextEncoding.value)
    const saveHint = canSaveWorkspaceFile.value ? '保存时会按该编码写回原文件。' : ''
    return {
      tone: 'warning',
      text: `探测到该文件为 ${decodedAs} 编码，已按其解码显示。${saveHint}`,
    };
  }
  return null;
});

const isCodeEditing = computed(() => {
  if (!canSaveWorkspaceFile.value) return false;
  if (props.data?.type === 'code' && !isHtmlContent.value && !isMarkdownContent.value) return true;
  return activeTab.value === 'code';
});

/**
 * 文本内容安全归一化：兜底防止非字符串（如未关 JSON.parse 时被解析的对象/数字/布尔）
 * 导致 `.trim()` / `.split()` 抛 TypeError 或把编辑区误置空。
 */
const asTextContent = (raw: unknown): string => {
  if (typeof raw === 'string') return raw;
  if (raw === null || raw === undefined) return '';
  if (typeof raw === 'object') {
    try {
      return JSON.stringify(raw, null, 2);
    } catch {
      return String(raw);
    }
  }
  return String(raw);
};

const codeTextContent = computed(() => {
  if (isCodeEditing.value) return editorContent.value;
  return asTextContent(props.data?.content);
});

const isDirty = computed(() => canSaveWorkspaceFile.value && editorContent.value !== savedContent.value);

const highlightedCode = computed(() => {
  if (!props.data || (props.data.type !== 'code' && props.data.type !== 'html')) return '';
  const content = codeTextContent.value;

  // 高亮语言由扩展名决定（共享判定，见 documentPreviewFormats.resolveHighlightLanguage）。
  // 早期版本按文件名字串推断，导致 .json 含子串 js 被判成 javascript、assets.txt 含 ts
  // 被判成 typescript、crash.log 含 sh 被判成 bash，而 main.py 又因不含 "python" 丢成纯文本。
  const lang = props.data.type === 'html' ? 'xml' : resolveHighlightLanguage(props.data.title);

  try {
    if (hljs.getLanguage(lang)) {
      return hljs.highlight(content, { language: lang, ignoreIllegals: true }).value;
    }
  } catch (e) {
    console.error('Highlight failed, fallback to safe html escape', e);
  }

  // Safe fallback html escaping
  return content
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
});

// 计算行号数组
const lineCount = computed(() => {
  const content = codeTextContent.value;
  if (!content) return [];
  const lines = content.split('\n');
  // 保持与内容的行号一致，数组值为 1, 2, 3...
  return Array.from({ length: lines.length }, (_, i) => i + 1);
});

// ==========================================
// 1. Mermaid & Image Pan & Zoom 缩放拖动交互
// ==========================================
const isDragging = ref(false);
const startX = ref(0);
const startY = ref(0);
const translateX = ref(0);
const translateY = ref(0);
const scale = ref(1);

const isZoomable = computed(() => {
  return props.data?.type === 'mermaid' || props.data?.type === 'image';
});

const transformStyle = computed(() => {
  return {
    transform: `translate(${translateX.value}px, ${translateY.value}px) scale(${scale.value})`,
    transition: isDragging.value ? 'none' : 'transform 0.1s ease-out'
  };
});

const startDrag = (e: MouseEvent) => {
  if (!isZoomable.value) return;
  e.preventDefault();
  isDragging.value = true;
  startX.value = e.clientX - translateX.value;
  startY.value = e.clientY - translateY.value;

  window.addEventListener('mousemove', onDrag);
  window.addEventListener('mouseup', stopDrag);
};

const onDrag = (e: MouseEvent) => {
  if (!isDragging.value) return;
  translateX.value = e.clientX - startX.value;
  translateY.value = e.clientY - startY.value;
};

const stopDrag = () => {
  if (!isDragging.value) return;
  isDragging.value = false;
  window.removeEventListener('mousemove', onDrag);
  window.removeEventListener('mouseup', stopDrag);
};

const handleZoom = (e: WheelEvent) => {
  if (!isZoomable.value) return;
  e.preventDefault();
  const zoomFactor = 0.08;
  const delta = e.deltaY < 0 ? 1 : -1;
  const newScale = scale.value + delta * zoomFactor;
  scale.value = Math.max(0.2, Math.min(6, newScale));
};

const zoomIn = () => {
  if (!isZoomable.value) return;
  scale.value = Math.min(6, scale.value + 0.15);
};

const zoomOut = () => {
  if (!isZoomable.value) return;
  scale.value = Math.max(0.2, scale.value - 0.15);
};

const resetTransform = () => {
  scale.value = 1;
  translateX.value = 0;
  translateY.value = 0;
};

// ==========================================
// 2. CSV Parser & Local Search Filter
// ==========================================
const csvLoading = ref(false);
const csvError = ref('');
const csvHeaders = ref<string[]>([]);
const csvRows = ref<string[][]>([]);
const csvSearchQuery = ref('');
let csvLoadSeq = 0;

const loadCSVData = async () => {
  const seq = ++csvLoadSeq;
  if (!resolvedContent.value) {
    // 取不到内容时必须把状态标成「失败」：CSV 的 `content` 是 blob: URL，
    // `syncEditorFromData` 会先把 editorContent 置空，此时若允许保存就是把原文件清空。
    csvLoading.value = false;
    csvError.value = '未能取得 CSV 内容，已禁用保存以免覆盖原文件。';
    // 同时清掉上一份 CSV 的表格数据，避免界面上还挂着旧文件的内容
    csvHeaders.value = [];
    csvRows.value = [];
    return;
  }
  csvLoading.value = true;
  csvError.value = '';
  csvHeaders.value = [];
  csvRows.value = [];

  try {
    const response = await fetch(resolvedContent.value);
    if (seq !== csvLoadSeq) return;
    if (!response.ok) {
      throw new Error(`加载 CSV 数据失败: ${response.statusText}`);
    }
    // 必须取 arrayBuffer 再自行解码：`response.text()` 按规范固定走 UTF-8，Windows 中文
    // Excel 另存的 GBK CSV 会被解成一串 U+FFFD。而且 U+FFFD 不可逆——这份文本会被回填
    // 进下面的编辑器，用户一保存就把原文永久写坏（私有工作区没有 `.versions` 可回滚）。
    const decoded = decodeTextBytes(await response.arrayBuffer());
    if (seq !== csvLoadSeq) return;
    const text = decoded.text;
    previewTextEncoding.value = decoded.encoding;
    previewDecodeLossy.value = decoded.lossy;
    // 必须把取到的文本回填给编辑器：工作区 CSV 的 `content` 是 `blob:` URL，
    // `syncEditorFromData` 会把它当成「没有源码」把 `editorContent` 置空，于是点
    // 「编辑」看到的是空白框，用户敲一个字再保存就把原文件覆盖成那一行
    // （私有工作区没有 `.versions`，覆写后不可恢复）。
    // 只在用户还没改动时回填，避免把正在输入的内容冲掉。
    if (!isDirty.value) {
      editorContent.value = text;
      savedContent.value = text;
    }
    parseCSV(text);
  } catch (err: any) {
    if (seq !== csvLoadSeq) return;
    console.error('Fetch CSV error:', err);
    csvError.value = err.message || '加载失败，请尝试直接下载文件。';
  } finally {
    if (seq === csvLoadSeq) csvLoading.value = false;
  }
};

const parseCSV = (text: string) => {
  if (!text) return;
  const lines = text.split(/\r?\n/).filter(line => line.trim() !== '');
  if (lines.length === 0) return;

  const rawRows = lines.map(line => {
    const cells: string[] = [];
    let currentCell = '';
    let inQuotes = false;

    for (let i = 0; i < line.length; i++) {
      const char = line[i];
      if (char === '"') {
        inQuotes = !inQuotes;
      } else if (char === ',' && !inQuotes) {
        cells.push(currentCell.replace(/^"|"$/g, '').trim());
        currentCell = '';
      } else {
        currentCell += char;
      }
    }
    cells.push(currentCell.replace(/^"|"$/g, '').trim());
    return cells;
  });

  if (rawRows.length > 0) {
    csvHeaders.value = rawRows[0] || [];
    csvRows.value = rawRows.slice(1) || [];
  }
};

const filteredCsvRows = computed(() => {
  if (!csvSearchQuery.value) return csvRows.value;
  const q = csvSearchQuery.value.trim().toLowerCase();
  return csvRows.value.filter(row => {
    return row.some(cell => cell.toLowerCase().includes(q));
  });
});

/**
 * 单元格渲染：转义 + 命中高亮都在 `highlightCsvCell` 里（纯函数，有 Node 行为测试）。
 * 这里只做一层响应式包装，保持模板绑定不变。
 */
const highlightMatch = (text: string) => highlightCsvCell(text, csvSearchQuery.value);

// ==========================================
// CSV Pivot Table Integration
// ==========================================
const csvViewMode = ref<'table' | 'pivot'>('table');

const pivotFields = computed(() => {
  return csvHeaders.value.map((header) => {
    let type = "string";
    const firstRow = csvRows.value[0];
    if (firstRow) {
      const idx = csvHeaders.value.indexOf(header);
      if (idx !== -1) {
        const sampleVal = firstRow[idx];
        if (sampleVal && !isNaN(Number(sampleVal))) {
          type = "number";
        }
      }
    }
    return {
      name: header,
      label: header,
      type: type,
    };
  });
});

const pivotRows = computed(() => {
  return csvRows.value.map((row) => {
    const obj: Record<string, any> = {};
    csvHeaders.value.forEach((header, idx) => {
      const val = row[idx];
      const isNum = pivotFields.value[idx]?.type === "number";
      obj[header] = isNum && val !== "" ? Number(val) : val;
    });
    return obj;
  });
});

// ==========================================
// 3. HTML Preview & Code Tab Switcher
// ==========================================
const activeTab = ref<'preview' | 'code'>('preview');

const isMarkdownFile = computed(() => {
  if (!props.data) return false;
  if (props.data.type !== 'code' && props.data.type !== 'html') return false;
  const title = props.data.title.toLowerCase();
  return title.endsWith('.md') || title.includes('markdown');
});

const isMarkdownContent = computed(() => isMarkdownFile.value);

/** CSV 画布：默认是表格/透视预览，已落盘且有写权限时可切到源码编辑。 */
const isCsvContent = computed(() => props.data?.type === 'csv');

/**
 * CSV 是否提供「编辑」入口。
 *
 * 依赖 `canSaveWorkspaceFile`：AI 生成、尚未落盘的内容没有 `sourcePath`，给个能改但存不
 * 下去的编辑态只会让人白改一遍——此时保持只读表格 + 「保存到目录」。
 */
const isCsvEditable = computed(
  () => isCsvContent.value && canSaveWorkspaceFile.value,
);

/** 顶部「预览 / 源码」切换条是否显示（CSV 仅在可编辑时才出现）。 */
const showViewSwitcher = computed(
  () =>
    isHtmlContent.value
    || isMarkdownContent.value
    || isFileViewerTextPreview.value
    || isCsvEditable.value,
);

const isHtmlContent = computed(() => {
  if (!props.data) return false;
  if (isMarkdownFile.value) return false;
  if (props.data.type === 'html') return true;
  if (props.data.type === 'code') {
    const content = asTextContent(props.data.content).trim().toLowerCase();
    const title = props.data.title.toLowerCase();
    return (
      content.startsWith('<!doctype') ||
      content.startsWith('<html') ||
      content.includes('<div') ||
      content.includes('<img') ||
      content.includes('<iframe') ||
      title.includes('html') ||
      title.includes('xml')
    );
  }
  return false;
});

/**
 * 多文件 HTML 的目录级预览地址（由 `POST /chat/fs/serve-ticket` 换来）。
 *
 * 有它就走真实 URL iframe：iframe 里的 `./css/style.css`、`fetch("data/v.json")` 由浏览器
 * 按入口页所在目录解析，服务端按扩展名给真实 MIME —— 这是 `srcdoc` 永远做不到的
 * （base URL 是父页面，且文本预览一律 `text/plain`）。
 *
 * 没有它（AI 直出未落盘 / 换票失败）继续走 `srcdoc` + `src`/`href` 重写，单文件 HTML 不受影响。
 */
const htmlServeUrl = computed(() => {
  if (!props.data || props.data.type !== 'html') return '';
  return String(props.data.serveUrl || '').trim();
});

/**
 * 目录预览的重载计数。
 *
 * 保存后磁盘内容变了，但签名地址没变 —— 不放一个令牌，iframe 会继续显示保存前的页面。
 * 令牌同时用作 `:key`（**重建 iframe**，这是主要目的）与查询参数（让地址变化，
 * 顺带绕开任何中间层缓存）。签名只覆盖路径，查询参数不影响校验。
 * 注意别在注释里承诺「后端会回 304」：`/chat/fs/serve` 的 `Cache-Control` 是 `no-cache`，
 * 而 Starlette 的 `FileResponse` 并不处理 `If-None-Match`。
 */
const serveReloadToken = ref(0);
const serveIframeSrc = computed(() => {
  if (!htmlServeUrl.value) return '';
  const token = serveReloadToken.value;
  return token > 0 ? `${htmlServeUrl.value}?v=${token}` : htmlServeUrl.value;
});

/**
 * 对话里生成的内容能不能「保存到工作区」。
 *
 * 原来只放行 code / html，于是生成的表格（csv）和图表（mermaid）连手动保存都没有，
 * 分享自然也无从谈起——这不是分享带来的新问题，是本来缺的能力。
 * markdown 走的是 code 类型（靠标题识别），本就已覆盖。
 */
const SAVEABLE_GENERATED_TYPES: ReadonlySet<string> = new Set(['code', 'html', 'csv', 'mermaid', 'image']);

const canSaveGeneratedContent = computed(() => {
  if (!props.data || effectiveSourcePath.value) return false;
  if (!SAVEABLE_GENERATED_TYPES.has(props.data.type)) return false;
  return !!codeTextContent.value;
});

/** 图片内容不是文本（blob: / data: / http 地址），保存要走上传通道而不是写文本。 */
const isImageGeneratedContent = computed(() => props.data?.type === 'image' && !effectiveSourcePath.value);

/**
 * 把画布里的图片读成 Blob。
 *
 * 图片的 ``content`` 是一个地址而不是内容本身，所以要先 fetch 回来才能落盘；
 * 读不到就明确失败，不要落一个 0 字节文件让用户以为存好了。
 */
const resolveGeneratedImageBlob = async (): Promise<Blob | null> => {
  const src = String(props.data?.content || '').trim();
  if (!src) return null;
  try {
    const resp = await fetch(src);
    if (!resp.ok) return null;
    const blob = await resp.blob();
    return blob.size > 0 ? blob : null;
  } catch {
    return null;
  }
};

/**
 * 类型徽标的图标与文案。
 *
 * 原来这里是 8 套配色（蓝/绿/红/琥珀/靛/紫/青/天蓝）内联三元链，同一排里三套颜色语言，
 * 而用户并不会从「紫色 = 文件差异」学到任何东西。颜色应该留给真需要一眼看出的状态
 * （已保存 / 未保存），类型只用一个中性徽标 + 图标区分。
 */
const canvasTypeMeta = computed<{ icon: Component | null; glyph: string; label: string }>(() => {
  const type = props.data?.type;
  if (type === 'html') return { icon: GlobeAltIcon, glyph: '', label: 'Application' };
  if (isMarkdownFile.value) return { icon: DocumentTextIcon, glyph: '', label: 'Markdown' };
  if (type === 'image') return { icon: PhotoIcon, glyph: '', label: 'Image' };
  if (type === 'pdf') return { icon: BookOpenIcon, glyph: '', label: 'PDF' };
  if (type === 'csv') return { icon: TableCellsIcon, glyph: '', label: 'CSV' };
  if (type === 'mermaid') return { icon: ChartBarIcon, glyph: '', label: 'Diagram' };
  // 差异与代码用自带形状的文本标记：± 和 </> 本身就是最省地方的表意符号
  if (type === 'compare') return { icon: null, glyph: '±', label: 'Diff' };
  if (type === 'document') return { icon: DocumentIcon, glyph: '', label: 'Office' };
  return { icon: null, glyph: '</>', label: 'Code' };
});

/** 已保存徽标点一下就复制路径：路径本身不再占一整行，但「复制路径」这个需求还在。 */
const copySourcePath = async () => {
  if (!effectiveSourcePath.value) return;
  const ok = await copyToClipboard(effectiveSourcePath.value);
  showToast(ok ? '路径已复制' : '复制失败，请手动选中', ok ? 'success' : 'error');
};

const generatedFilename = computed(() => {
  const data = props.data;
  if (!data) return 'generated-file.txt';
  const type = isMarkdownContent.value ? 'markdown' : data.type;
  return buildGeneratedWorkspaceFilename(data.title, {
    language: data.langName,
    type,
  });
});

const isRunnableCode = computed(() =>
  props.data?.type === 'code' &&
  props.data.runnable === true &&
  !isHtmlContent.value,
);

const requestCodeRun = () => {
  if (!isRunnableCode.value || isCodeRunning.value) return;
  showCodeRunConfirm.value = true;
};

const confirmCodeRun = async () => {
  showCodeRunConfirm.value = false;
  if (!props.data || !isRunnableCode.value) return;
  codeExecutionTab.value = 'output';
  await runExecution({
    language: props.data.langName || 'python',
    code: codeTextContent.value,
    conversationId: props.conversationId,
  });
};

const cancelCodeRun = () => {
  showCodeRunConfirm.value = false;
};

const handleStopCodeRun = async () => {
  await stopExecution();
};

const codeExecutionStatusLabel = computed(() => {
  if (codeExecutionStatus.value === 'running') return '运行中';
  if (codeExecutionStatus.value === 'finished') return '已结束';
  if (codeExecutionStatus.value === 'stopped') return '已停止';
  if (codeExecutionStatus.value === 'timeout') return '已超时';
  if (codeExecutionStatus.value === 'error') return '执行失败';
  return '';
});

const codeExecutionBackendLabel = computed(() => {
  if (!codeExecutionBackend.value) return '';
  if (codeExecutionBackend.value === 'docker') return 'Docker 沙箱';
  if (codeExecutionBackend.value === 'k8s') return 'K8s 沙箱';
  return '本机';
});

const codeOutputText = computed(() => {
  const sections = [`执行状态：${codeExecutionStatusLabel.value || '未开始'}`];
  const stdoutText = codeStdout.value.map((item) => item.chunk).join('');
  const stderrText = codeStderr.value.map((item) => item.chunk).join('');
  if (stdoutText) sections.push(`[stdout]\n${stdoutText}`);
  if (stderrText) sections.push(`[stderr]\n${stderrText}`);
  if (codeExecutionError.value) sections.push(`[error]\n${codeExecutionError.value}`);
  return sections.join('\n\n');
});

const hasCodeOutput = computed(() =>
  codeOutputChunks.value.length > 0 || !!codeExecutionError.value,
);

const copyCodeOutput = async () => {
  if (!hasCodeOutput.value) return;
  const ok = await copyToClipboard(codeOutputText.value);
  if (!ok) return;
  outputCopied.value = true;
  showToast('运行输出已复制', 'success');
  setTimeout(() => {
    outputCopied.value = false;
  }, 2000);
};

const analyzeCodeOutput = () => {
  if (!hasCodeOutput.value || !props.data) return;
  const language = props.data.langName || '脚本';
  const question = [
    '请分析下面脚本的运行结果，判断是否存在错误、异常或潜在风险，并给出改进建议。',
    `语言：${language}`,
    `执行状态：${codeExecutionStatusLabel.value || '未知'}`,
    '',
    '脚本：',
    `\`\`\`${language}\n${codeTextContent.value}\n\`\`\``,
    '',
    '运行输出：',
    `\`\`\`text\n${codeOutputText.value}\n\`\`\``,
  ].join('\n');
  emit('analyze-output', question);
};

const resolveConversationId = () => props.conversationId || '';

const syncEditorFromData = () => {
  const normalized = asTextContent(props.data?.content);
  const text = normalized && !normalized.startsWith('blob:') ? normalized : '';
  editorContent.value = text;
  savedContent.value = text;
  // 编码跟着这份数据走。CSV 的 content 是 blob: URL、正文由 `loadCSVData` 解码后回填，
  // 所以这里只在数据自带编码信息时覆盖，避免把 `loadCSVData` 的探测结果冲掉。
  if (props.data?.textEncoding) {
    previewTextEncoding.value = props.data.textEncoding;
    previewDecodeLossy.value = !!props.data.textDecodeLossy;
  } else if (props.data?.type !== 'csv') {
    previewTextEncoding.value = 'utf-8';
    previewDecodeLossy.value = false;
  }
  effectiveSourcePath.value = props.data?.sourcePath || '';
  artifactRef.value = extractArtifactId(normalized);
  showSaveDialog.value = false;
};

const markContentSaved = (path: string, content: string) => {
  effectiveSourcePath.value = path;
  savedContent.value = content;
  emit('content-saved', { path, content });
  showToast('文件已保存', 'success');
};

const saveWorkspaceFile = async () => {
  if (!effectiveSourcePath.value || !canSaveWorkspaceFile.value || saving.value) return;
  saving.value = true;
  try {
    await saveWorkspaceFileContent({
      path: effectiveSourcePath.value,
      content: editorContent.value,
      conversationId: resolveConversationId(),
      // 按原文件的编码写回：GBK 文件保存后仍是 GBK，用户下载回 Excel 打开不乱码
      textEncoding: previewTextEncoding.value,
    });
    markContentSaved(effectiveSourcePath.value, editorContent.value);
    // 目录预览读的是磁盘上的真实文件：保存后必须重建 iframe，否则页面还是保存前那份
    // （srcdoc 模式下 `resolvedContent` 是响应式的，切过来会漏掉这一步）。
    if (htmlServeUrl.value) serveReloadToken.value += 1;
    // CSV 的表格视图吃的是 `parseCSV` 的解析结果，保存后不重新解析就会继续显示
    // 保存前的数据——用户切回「预览」看到旧表格，会以为没保存成功而反复保存。
    if (isCsvContent.value) parseCSV(editorContent.value);
  } catch (err: any) {
    const errMsg = err.response?.data?.detail || err.response?.data?.message || err.message || '保存失败';
    showToast(errMsg, 'error');
  } finally {
    saving.value = false;
  }
};

/**
 * 点击「⋯」之外的任何地方都要收起菜单。
 *
 * 用 document 上的捕获阶段监听而不是给遮罩层：画布本身可能钉在侧边、
 * 遮罩会把对话区吃掉，用户点了对话却关不掉菜单，比不收起更烦。
 */
const handleMoreMenuOutside = (event: MouseEvent) => {
  const el = event.target as HTMLElement | null;
  if (el?.closest('[data-canvas-more]')) return;
  moreMenuOpen.value = false;
};

const closeMoreMenu = () => {
  moreMenuOpen.value = false;
};

/**
 * 分享当前画布文件。
 *
 * 分享的对象是**工作区里的文件**，不是画布里的这段内容——后端按路径 + 指纹分享。
 * 所以没有 ``sourcePath`` 时（对话里刚生成、还没落盘的内容）不能分享，
 * 菜单项会置灰并说明原因，而不是点了以后报一个看不懂的错。
 */
/**
 * sourcePath 的当前用户内容级权限（画布只有路径，没有列表项的 my_permission）。
 *
 * 对**任何** sourcePath 都向 `/chat/fs/path-permission` 查：是否团队路径以服务端
 * `is_team` 为准，不再猜 `/agent_workspaces/` 或 `data/team/` 路径形态（自定义
 * workspace 根、管理员未授权空间都能正确判）。读 / 写可分享；查询未回 / 失败 → 不可分享。
 */
const pathPermissionInfo = ref<PathPermissionInfo | null>(null);
const pathPermissionState = ref<'idle' | 'loading' | 'loaded' | 'error'>('idle');
let pathPermissionSeq = 0;

async function refreshPathPermission(path = effectiveSourcePath.value): Promise<void> {
  const seq = ++pathPermissionSeq;
  pathPermissionInfo.value = null;
  if (!path) {
    pathPermissionState.value = 'idle';
    return;
  }
  pathPermissionState.value = 'loading';
  try {
    const info = await fetchPathPermission(path);
    if (seq !== pathPermissionSeq) return;
    pathPermissionInfo.value = info;
    pathPermissionState.value = 'loaded';
  } catch {
    if (seq === pathPermissionSeq) {
      pathPermissionInfo.value = null;
      pathPermissionState.value = 'error';
    }
  }
}

watch(
  effectiveSourcePath,
  (path) => {
    void refreshPathPermission(path);
  },
  { immediate: true },
);

// 网络瞬时失败后，用户再次打开「更多」菜单时自动重试一次权限查询，避免永久卡在失败态。
watch(moreMenuOpen, (open) => {
  if (open && effectiveSourcePath.value && pathPermissionState.value === 'error') {
    void refreshPathPermission(effectiveSourcePath.value);
  }
});

const isSharePathOwned = computed(() => {
  if (props.canShare === false) return false;
  const path = effectiveSourcePath.value;
  if (!path) return true;
  const info = pathPermissionInfo.value;
  if (!info) return false; // 没拿到权限结果不放开（后端仍会兜底）
  if (info.is_team) {
    return info.my_permission === 'read' || info.my_permission === 'write';
  }
  if (props.userWorkspaceRoot) {
    return canShareOwnedItem({ path }, props.userWorkspaceRoot);
  }
  return true;
});

const shareDisabledReason = computed(() => {
  if (!effectiveSourcePath.value && !artifactRef.value) {
    return '请先保存到工作区，再分享';
  }
  if (effectiveSourcePath.value && pathPermissionInfo.value?.is_team) {
    return '需要该团队文件的读权限，才能分享';
  }
  if (effectiveSourcePath.value && !pathPermissionInfo.value) {
    return pathPermissionState.value === 'error'
      ? '分享权限查询失败，请重新打开菜单重试'
      : '正在确认该文件的分享权限，请稍后再试';
  }
  return '只能分享本人工作区的文件；要分享他人或公共内容，先复制到我的工作区';
});

const shareDisabledBadge = computed(() => {
  if (!effectiveSourcePath.value && !artifactRef.value) return '需先保存';
  return '不可分享';
});

const openShare = () => {
  closeMoreMenu();
  const path = effectiveSourcePath.value;
  const artifactId = artifactRef.value;
  if (!path && !artifactId) {
    showToast('请先保存到工作区，再分享', 'info');
    return;
  }
  if (!canShareFile.value) {
    showToast(shareDisabledReason.value, 'warning');
    return;
  }
  const data = props.data;
  // Office / PDF / 图片 / CSV 的 content 是地址而不是内容，按它算出来的体积是假的
  // （会显示成一个几十字节的 xlsx）。这类文件交给分享弹窗留空，别显示错数字。
  const raw = asTextContent(data?.content);
  const contentIsUrl = /^(blob:|data:|https?:\/\/|\/api\/)/.test(raw);
  const permissionInfo = pathPermissionInfo.value;
  const teamInfo = permissionInfo?.is_team ? permissionInfo : null;
  shareTarget.value = {
    path,
    name: (data?.title || path.split('/').pop() || 'file').trim(),
    size: contentIsUrl ? 0 : new Blob([raw]).size,
    artifactId,
    relPath: teamInfo?.team_rel_path || '',
    sourceScope: teamInfo ? 'team' : 'personal',
    teamSpaceId: teamInfo?.team_space_id || '',
    shareKind: 'file',
  };
};

/**
 * 能分享的条件：拿到了本人工作区路径，或者拿到了产物 ID（团队空间与他人工作区文件不可直接链接分享）。
 *
 * 生成类产物落盘在 `generated/` 下，但前端只有 download_url——过去因此把它当成
 * 「未落盘」，分享一直置灰（提示「需先保存」，其实文件早就在工作区里了）。
 * 现在凭 ID 交给后端反查路径；而团队空间/他人私有文件即便带了 sourcePath 也要收紧。
 */
const canShareFile = computed(() => {
  if (props.canShare === false) return false;
  if (!!artifactRef.value) return true;
  return !!effectiveSourcePath.value && isSharePathOwned.value;
});

const handleShareCreated = () => {
  // 弹窗自己会展示结果态；这里只留一个轻提示，避免用户以为没成功
  showToast('分享链接已创建', 'success');
};

const requestSaveToDirectory = () => {
  if (!canSaveGeneratedContent.value || saving.value) return;
  showSaveDialog.value = true;
};

const handleDirectorySave = async (payload: { parentPath: string; name: string }) => {
  if (!canSaveGeneratedContent.value || saving.value) return;
  const content = codeTextContent.value;
  const parentPath = payload.parentPath.replace(/[\\/]+$/, '');
  const fullPath = `${parentPath}/${payload.name}`;
  saving.value = true;
  try {
    if (isImageGeneratedContent.value) {
      // 产物本来就在工作区 generated/ 里：移动即可，别再下载再上传白占一份磁盘
      if (artifactRef.value) {
        const response = await relocateGeneratedArtifact(
          artifactRef.value,
          parentPath,
          payload.name,
        );
        const savedPath = response.data?.data?.path || fullPath;
        markContentSaved(savedPath, '');
        showSaveDialog.value = false;
        return;
      }
      // 没有产物 ID 的图片（外部链接等）只能走上传：
      // create-entry 只收文本（后端按 TEXT_PREVIEW_EXTENSIONS 白名单拒绝二进制），
      // 直接写文本会把图片存成坏文件。
      const blob = await resolveGeneratedImageBlob();
      if (!blob) {
        showToast('图片内容读取失败，无法保存', 'error');
        return;
      }
      const file = new File([blob], payload.name, { type: blob.type || 'image/png' });
      const uploaded = await uploadToWorkspaceDir(parentPath, file);
      const savedPath = uploaded.data?.data?.path || fullPath;
      markContentSaved(savedPath, '');
      showSaveDialog.value = false;
      return;
    }
    const response = await createWorkspaceEntry({
      parentPath,
      name: payload.name,
      kind: 'file',
      content,
    });
    const savedPath = response.data?.data?.path || fullPath;
    markContentSaved(savedPath, content);
    showSaveDialog.value = false;
  } catch (err: any) {
    if (err.response?.status === 409) {
      pendingOverwrite.value =
        isImageGeneratedContent.value && artifactRef.value
          ? {
              kind: 'relocate',
              path: fullPath,
              artifactId: artifactRef.value,
              parentPath,
              name: payload.name,
            }
          : { kind: 'content', path: fullPath, content };
    } else if (err.response?.status !== 409) {
      const errMsg = err.response?.data?.detail || err.response?.data?.message || err.message || '保存失败';
      showToast(errMsg, 'error');
    }
  } finally {
    saving.value = false;
  }
};

const confirmOverwrite = async () => {
  const pending = pendingOverwrite.value;
  if (!pending || saving.value) return;
  pendingOverwrite.value = null;
  saving.value = true;
  try {
    if (pending.kind === 'relocate') {
      // 产物迁址的覆盖：重发一次移动，带上 overwrite
      const response = await relocateGeneratedArtifact(
        pending.artifactId,
        pending.parentPath,
        pending.name,
        { overwrite: true },
      );
      const savedPath = response.data?.data?.path || pending.path;
      markContentSaved(savedPath, '');
      showSaveDialog.value = false;
      return;
    }
    await saveWorkspaceFileContent({
      path: pending.path,
      content: pending.content,
      conversationId: resolveConversationId(),
    });
    markContentSaved(pending.path, pending.content);
    showSaveDialog.value = false;
  } catch (err: any) {
    const errMsg = err.response?.data?.detail || err.response?.data?.message || err.message || '保存失败';
    showToast(errMsg, 'error');
  } finally {
    saving.value = false;
  }
};

const resolveUrlPath = (val: string): string => {
  if (!val) return '';
  if (isDirectRenderableUrl(val)) {
    return val;
  }
  const publicUploadUrl = resolvePublicUploadsPreviewUrl(val);
  if (publicUploadUrl) return publicUploadUrl;
  // 兼容绝对路径与相对物理路径，只要它不属于静态路由与API接口路由，均通过后端预览API拉取
  if (!val.startsWith('/static/') &&
      !val.startsWith('/api/') &&
      !val.startsWith('/assets/')) {
    const convId = resolveConversationId();
    const convParam = convId ? `&conversation_id=${encodeURIComponent(convId)}` : "";
    return `/api/v1/chat/fs/preview?path=${encodeURIComponent(val)}${convParam}`;
  }
  return val;
};

const resolvedContent = computed(() => {
  const data = props.data;
  if ((data?.content === undefined || data?.content === null || data?.content === '') && !canSaveWorkspaceFile.value) return '';
  const val = canSaveWorkspaceFile.value && isHtmlContent.value
    ? editorContent.value
    : asTextContent(data?.content);

  if (isHtmlContent.value) {
    // 只要识别为可预览的 HTML 语法，就深度重写其内部的所有物理资源绝对路径引用
    return val.replace(/(src|href)=["']([^"']*)["']/gi, (_match, attr, pathVal) => {
      const newVal = resolveUrlPath(pathVal);
      return `${attr}="${newVal}"`;
    });
  }

  if (data && (data.type === 'image' || data.type === 'pdf' || data.type === 'csv' || data.type === 'document')) {
    return resolveUrlPath(val);
  }

  return val;
});

const isDarkTheme = useDarkThemeFlag();
/** file-viewer 的主题取值，跟随项目明暗主题 */
const canvasTheme = computed<'light' | 'dark'>(() => (isDarkTheme.value ? 'dark' : 'light'));

/** Office 文档与 PDF 由 DocumentViewer 统一渲染 */
const isDocumentPreview = computed(
  () => props.data?.type === 'document' || props.data?.type === 'pdf',
);

/**
 * 文本/代码格式是否默认交给 file-viewer 预览。
 * 判定是静态的（只看扩展名），.md/.html/.py/.sh 等画布专属格式被排除在外。
 */
const isFileViewerTextPreview = computed(() => {
  if (!props.data || props.data.type !== 'code') return false;
  return shouldPreviewWithFileViewerInCanvas(props.data.title);
});

/**
 * 当前是否由 file-viewer 承担渲染。
 * 用途：file-viewer 工具栏自带「下载」，此时隐藏画布顶部的下载图标避免重复。
 */
const isFileViewerRendered = computed(
  () => isDocumentPreview.value || (isFileViewerTextPreview.value && activeTab.value === 'preview'),
);

// ==========================================
// 4. Watchers & Lifecycles
// ==========================================
watch(() => props.data, () => {
  csvLoadSeq += 1;
  csvLoading.value = false;
  showCodeRunConfirm.value = false;
  codeExecutionTab.value = 'code';
  resetExecution();
  resetTransform();
  syncEditorFromData();
  if (props.data?.type === 'csv') {
    csvSearchQuery.value = '';
    csvViewMode.value = 'table';
    loadCSVData();
  }

  // 自动根据类型与内容初始化当前激活 Tab
  if (props.data) {
    if (
      props.data.type === 'html'
      || isMarkdownContent.value
      || isFileViewerTextPreview.value
      || isCsvContent.value
    ) {
      activeTab.value = 'preview';
    } else {
      activeTab.value = 'code';
    }
  }
}, { immediate: true });

// ==========================================
// 5. Diff & Analysis Logic (Compare Mode)
// ==========================================
const diffSegments = computed(() => {
  if (!props.data || props.data.type !== 'compare') return [];
  const left = asTextContent(props.data.content);
  const right = asTextContent(props.data.compareContent);

  const leftLines = left.split('\n');
  const rightLines = right.split('\n');

  const matrix: number[][] = Array(leftLines.length + 1)
    .fill(null)
    .map(() => Array(rightLines.length + 1).fill(0));

  for (let i = 1; i <= leftLines.length; i++) {
    for (let j = 1; j <= rightLines.length; j++) {
      if (leftLines[i - 1] === rightLines[j - 1]) {
        matrix[i]![j] = (matrix[i - 1]?.[j - 1] ?? 0) + 1;
      } else {
        matrix[i]![j] = Math.max(matrix[i - 1]?.[j] ?? 0, matrix[i]?.[j - 1] ?? 0);
      }
    }
  }

  let i = leftLines.length;
  let j = rightLines.length;
  const result: { type: 'equal' | 'delete' | 'insert'; leftLineNum?: number; rightLineNum?: number; leftVal?: string; rightVal?: string }[] = [];

  while (i > 0 || j > 0) {
    if (i > 0 && j > 0 && leftLines[i - 1] === rightLines[j - 1]) {
      result.unshift({
        type: 'equal',
        leftLineNum: i,
        rightLineNum: j,
        leftVal: leftLines[i - 1],
        rightVal: rightLines[j - 1]
      });
      i--;
      j--;
    } else if (j > 0 && (i === 0 || (matrix[i]?.[j - 1] ?? 0) >= (matrix[i - 1]?.[j] ?? 0))) {
      result.unshift({
        type: 'insert',
        rightLineNum: j,
        rightVal: rightLines[j - 1]
      });
      j--;
    } else {
      result.unshift({
        type: 'delete',
        leftLineNum: i,
        leftVal: leftLines[i - 1]
      });
      i--;
    }
  }
  return result;
});

const analyzeDiff = () => {
  if (!props.data) return;
  const leftTitle = props.data.title || '原文件';
  const rightTitle = props.data.compareTitle || '对比文件';
  const question = `请深度对比分析并总结这两个文件的核心差异：\n1. 【${leftTitle}】\n2. 【${rightTitle}】\n\n请列出关键的新增、删除与变更点。`;
  emit('analyze-diff', question);
  handleClose();
};

// ==========================================
// 6. Split-screen Resizer (双栏响应式拖拽调宽)
// ==========================================
const CANVAS_WIDTH_STORAGE_KEY = 'nanzi_canvas_preferred_width';
const customWidth = ref<number | null>(null);
const isResizing = ref(false);
/** 本次打开期间是否手动拖过宽度；未拖过则左侧钉住时自动铺满剩余空间 */
const widthManuallyAdjusted = ref(false);

const loadCustomWidth = () => {
  if (typeof window === 'undefined') return;
  const saved = localStorage.getItem(CANVAS_WIDTH_STORAGE_KEY);
  if (saved) {
    const parsed = parseInt(saved, 10);
    if (!isNaN(parsed) && parsed >= 320) {
      customWidth.value = parsed;
      canvasWidth.value = parsed;
    }
  }
};

const applyFillAvailableWidth = () => {
  if (typeof window === 'undefined') return;
  if (!props.visible || !pinned.value || props.dockSide !== 'left' || isMobile.value) return;
  if (widthManuallyAdjusted.value) return;
  const adjacent = Math.max(0, Number(props.adjacentDockWidth) || 0);
  // 右侧有钉住抽屉：铺满剩余；关闭后铺满整视口
  const fill = adjacent > 0
    ? Math.max(360, window.innerWidth - adjacent)
    : Math.max(360, window.innerWidth);
  customWidth.value = fill;
  canvasWidth.value = fill;
};

const startResize = (e: MouseEvent) => {
  // overlay 未钉住时铺满容器，不可拖宽；钉住后按侧栏停靠可调宽
  if (isFullscreen.value || isMobile.value || (props.overlay && !pinned.value)) return;
  e.preventDefault();
  isResizing.value = true;
  document.body.classList.add('select-none');
  window.addEventListener('mousemove', handleResizing);
  window.addEventListener('mouseup', stopResize);
};

const handleResizing = (e: MouseEvent) => {
  if (!isResizing.value) return;
  const viewportWidth = window.innerWidth;
  let newWidth = 520;

  if (props.dockSide === 'left') {
    newWidth = e.clientX;
  } else {
    newWidth = viewportWidth - e.clientX;
  }

  const minWidth = 320;
  const maxWidth = Math.max(minWidth, viewportWidth - 300);
  const clampedWidth = Math.min(maxWidth, Math.max(minWidth, newWidth));

  widthManuallyAdjusted.value = true;
  customWidth.value = clampedWidth;
  canvasWidth.value = clampedWidth;
};

const stopResize = () => {
  if (!isResizing.value) return;
  isResizing.value = false;
  document.body.classList.remove('select-none');
  window.removeEventListener('mousemove', handleResizing);
  window.removeEventListener('mouseup', stopResize);

  if (customWidth.value) {
    localStorage.setItem(CANVAS_WIDTH_STORAGE_KEY, String(customWidth.value));
  }
};

const resetWidth = () => {
  widthManuallyAdjusted.value = false;
  customWidth.value = null;
  canvasWidth.value = 520;
  localStorage.removeItem(CANVAS_WIDTH_STORAGE_KEY);
  applyFillAvailableWidth();
};

const panelStyle = computed(() => {
  // 钉住侧栏时应用自定义宽度；纯 overlay 铺满时不设宽
  if (isFullscreen.value || isMobile.value || (props.overlay && !pinned.value)) {
    return {};
  }
  if (pinned.value) {
    const width = customWidth.value ?? canvasWidth.value ?? 520;
    return {
      width: `${width}px`,
      maxWidth: '100vw',
    };
  }
  if (customWidth.value) {
    return {
      width: `${customWidth.value}px`,
      maxWidth: `calc(100vw - 300px)`,
    };
  }
  return {};
});

onMounted(() => {
  loadCustomWidth();
  loadReaderPrefs();
  mobileMq = window.matchMedia('(max-width: 639px)');
  syncMobile();
  mobileMq.addEventListener('change', syncMobile);
  applyFillAvailableWidth();
  window.addEventListener('resize', applyFillAvailableWidth);
  // 捕获阶段：菜单项自己也点了，必须在冒泡前判断，否则点菜单项会先被当成「外部点击」关掉
  document.addEventListener('click', handleMoreMenuOutside, true);
});

onUnmounted(() => {
  document.removeEventListener('click', handleMoreMenuOutside, true);
  void stopExecution();
  stopResize();
  mobileMq?.removeEventListener('change', syncMobile);
  window.removeEventListener('resize', applyFillAvailableWidth);
});

watch(
  () => [props.visible, pinned.value, props.dockSide, props.adjacentDockWidth, isMobile.value] as const,
  ([visible], previous) => {
    if (!visible) {
      moreMenuOpen.value = false;
      widthManuallyAdjusted.value = false;
      return;
    }
    // 右侧抽屉开合导致可用宽度变化时，强制重新铺满
    const prevAdjacent = previous?.[3];
    if (prevAdjacent !== undefined && prevAdjacent !== props.adjacentDockWidth) {
      widthManuallyAdjusted.value = false;
    }
    applyFillAvailableWidth();
  },
);

const slideTransitionName = computed(() =>
  props.overlay || props.dockSide === 'left' ? 'slide-left' : 'slide',
);

const useBodyTeleport = computed(() =>
  // 移动端始终 teleport 到 body，避免被工作区等抽屉盖住
  isMobile.value || (!pinned.value && (!props.overlay || isFullscreen.value)),
);

const panelFrameClass = computed(() => {
  // 移动端 / 全屏：铺满并压过工作区抽屉（z-125）
  if (isFullscreen.value || isMobile.value) {
    return 'fixed inset-0 z-[260] w-full max-w-none pointer-events-auto border-0';
  }
  // 钉住优先：工作区打开也会 auto-pin；必须用 fixed 才能压过工作区抽屉的层叠上下文
  if (pinned.value) {
    if (props.dockSide === 'left') {
      // 宽度由 panelStyle / applyFillAvailableWidth 控制，勿再限死 max-w-[28rem]
      return 'fixed left-0 right-auto top-0 bottom-0 z-[145] border-r border-l-0';
    }
    return 'fixed right-0 left-0 sm:left-auto top-0 bottom-0 z-[145] border-l border-r-0';
  }
  if (props.overlay) {
    return 'absolute inset-0 z-[140] w-full max-w-none pointer-events-auto border-0';
  }
  if (props.dockSide === 'left') {
    return 'fixed left-0 right-auto top-0 bottom-0 z-[140] border-r border-l-0';
  }
  return 'fixed right-0 left-0 sm:left-auto top-0 bottom-0 z-[140] w-full sm:w-[80%] sm:max-w-[520px] border-l border-r-0';
});

const overlayBackdropClass = computed(() =>
  isFullscreen.value || isMobile.value
    ? 'fixed inset-0 z-[259]'
    : 'absolute inset-0 z-[139]',
);
</script>

<template>
  <teleport to="body" :disabled="!useBodyTeleport">
    <Transition :name="slideTransitionName">
      <div
        v-if="visible && overlay && !pinned"
        class="pointer-events-none"
        :class="overlayBackdropClass"
        aria-hidden="true"
      >
        <div class="absolute inset-0 bg-gray-900/5 dark:bg-black/15" />
      </div>
    </Transition>
    <Transition :name="slideTransitionName">
      <div
        v-if="visible"
        class="bg-white/95 dark:bg-gray-800/95 backdrop-blur-md shadow-2xl flex flex-col border-gray-200 dark:border-gray-700"
        :class="[panelFrameClass, isResizing ? 'transition-none select-none' : 'transition-all duration-300']"
        :style="panelStyle"
      >
      <!-- Drag Overlay Guard during resizing -->
      <div v-if="isResizing" class="fixed inset-0 z-[300] cursor-col-resize select-none" />

      <!-- Resizer Handle Bar -->
      <div
        v-if="!isFullscreen && !isMobile && (!overlay || pinned)"
        class="absolute top-0 bottom-0 z-50 flex items-center justify-center cursor-col-resize group select-none touch-none transition-colors"
        :class="[
          dockSide === 'left' ? '-right-1.5 w-3' : '-left-1.5 w-3',
          isResizing ? 'bg-primary/30' : 'hover:bg-primary/20'
        ]"
        title="按住左右拖拽调整画布宽度（双击重置）"
        @mousedown="startResize"
        @dblclick="resetWidth"
      >
        <div
          class="w-1 h-8 rounded-full transition-all flex flex-col items-center justify-center gap-0.5"
          :class="isResizing ? 'bg-primary scale-110 shadow-sm' : 'bg-gray-300 dark:bg-gray-600 group-hover:bg-primary group-hover:scale-105'"
        >
          <div class="w-0.5 h-0.5 rounded-full bg-white dark:bg-gray-900" />
          <div class="w-0.5 h-0.5 rounded-full bg-white dark:bg-gray-900" />
          <div class="w-0.5 h-0.5 rounded-full bg-white dark:bg-gray-900" />
        </div>
      </div>
      <!-- Header -->
      <div class="p-4 border-b border-gray-100 dark:border-gray-700 flex justify-between items-center flex-shrink-0">
        <div class="min-w-0 flex-1">
          <!--
            标题独占一行，类型徽标与保存状态落到第二行。
            三者挤同一行时，标题会被两个徽标顶掉、只剩
            `generated-image-20261120-013808-1-d0c8…`，而标题恰恰是
            「我打开的是哪个文件」的唯一线索；徽标只是补充信息，让它先让位。
            标题也就此不再需要 max-w 硬截断——那个限制原本就是为了给徽标腾地方。
          -->
          <div class="flex min-w-0 flex-col gap-1">
            <!-- 标题被窄面板截断是常态，tooltip 里给全名，否则用户无从判断打开的是哪个文件 -->
            <span
              class="truncate text-sm font-bold text-gray-800 dark:text-gray-200"
              :title="data?.title || '画布'"
            >
              {{ data?.title || '画布' }}
            </span>
            <div class="flex min-w-0 items-center gap-1.5">
              <span
                class="inline-flex shrink-0 items-center gap-1 rounded px-1.5 py-0.5 text-[9px] font-bold bg-gray-100 text-gray-600 dark:bg-gray-700/60 dark:text-gray-300"
                :title="`类型：${canvasTypeMeta.label}`"
              >
                <component
                  :is="canvasTypeMeta.icon"
                  v-if="canvasTypeMeta.icon"
                  class="h-3 w-3"
                  aria-hidden="true"
                />
                <span v-else class="text-[10px] leading-none">{{ canvasTypeMeta.glyph }}</span>
                <span class="uppercase tracking-wide">{{ canvasTypeMeta.label }}</span>
              </span>
              <!--
                已保存状态不再占一整行路径（路径可复制，没必要常驻）。
                颜色留给它：绿=已保存、灰=未保存，这才是真需要一眼看出的信息。
              -->
              <button
                v-if="effectiveSourcePath"
                type="button"
                class="inline-flex shrink-0 items-center gap-1 rounded px-1.5 py-0.5 text-[9px] font-bold bg-emerald-50 text-emerald-600 hover:bg-emerald-100 dark:bg-emerald-900/30 dark:text-emerald-400 dark:hover:bg-emerald-900/50 transition-colors"
                :title="`已保存：${effectiveSourcePath}（点击复制路径）`"
                @click="copySourcePath"
              >
                <svg class="w-2.5 h-2.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="3">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M5 13l4 4L19 7" />
                </svg>
                已保存
              </button>
              <!-- 目录预览：同目录 css / js / json 随相对引用一起加载（srcdoc 模式下没有这个徽标） -->
              <span
                v-if="htmlServeUrl"
                class="inline-flex shrink-0 items-center gap-1 rounded px-1.5 py-0.5 text-[9px] font-bold bg-sky-50 text-sky-600 dark:bg-sky-900/30 dark:text-sky-300"
                title="目录预览：iframe 按入口页所在目录解析相对引用，同目录的 css / js / json 都能加载"
              >
                <svg class="w-2.5 h-2.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="3">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
                </svg>
                目录预览
              </span>
            </div>
          </div>
        </div>
        <div class="flex items-center space-x-1.5 shrink-0">
          <!--
            「⋯」收纳所有「对这份文件做的事」：分享 / 下载 / 保存到目录 / 复制 / AI 分析。
            顶栏只留改面板本身的三项（钉住 / 全屏 / 关闭）——加分享后原来那排图标是 7 个，
            窄屏必然挤成一片小点，且「分享」「下载」「复制」本就是一回事的不同出口。
          -->
          <div class="relative" data-canvas-more>
            <button
              type="button"
              @click.stop="moreMenuOpen = !moreMenuOpen"
              class="p-1.5 rounded-lg transition-colors"
              :class="moreMenuOpen
                ? 'text-primary bg-primary/10 dark:bg-primary/20'
                : 'text-gray-400 hover:text-gray-600 dark:hover:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-700'"
              :title="moreMenuOpen ? '收起操作菜单' : '更多操作（分享 / 下载 / 保存 / 复制）'"
              aria-haspopup="menu"
              :aria-expanded="moreMenuOpen"
            >
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <circle cx="5" cy="12" r="1.6" fill="currentColor" stroke="none" />
                <circle cx="12" cy="12" r="1.6" fill="currentColor" stroke="none" />
                <circle cx="19" cy="12" r="1.6" fill="currentColor" stroke="none" />
              </svg>
            </button>

            <Transition name="tp-fade">
              <div
                v-if="moreMenuOpen"
                class="absolute right-0 top-full z-50 mt-1 w-[178px] rounded-xl border border-gray-200 bg-white p-1 shadow-xl ring-1 ring-black/5 dark:border-gray-700 dark:bg-gray-800 dark:ring-white/10"
                role="menu"
                @click="closeMoreMenu"
              >
                <!-- 分享：只有本人工作区文件能分享，未落盘/团队/他人文件置灰并说明原因 -->
                <button
                  type="button"
                  role="menuitem"
                  :disabled="!canShareFile"
                  :title="canShareFile ? '生成分享链接' : shareDisabledReason"
                  @click="openShare"
                                class="w-full flex items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[12px] text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-700/60 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
                >
                  <svg class="w-3.5 h-3.5 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="2">
                    <circle cx="17" cy="6" r="2.6" /><circle cx="6.5" cy="12" r="2.6" /><circle cx="17" cy="18" r="2.6" />
                    <path stroke-linecap="round" d="M8.8 10.7l5.9-3.3M8.8 13.3l5.9 3.3" />
                  </svg>
                  <span>分享文件</span>
                  <span
                    v-if="!canShareFile"
                    class="ml-auto text-[10px] text-gray-400 dark:text-gray-500"
                  >{{ shareDisabledBadge }}</span>
                </button>

                <!-- 下载：file-viewer 自带下载时不重复 -->
                <button
                  v-if="!isFileViewerRendered"
                  type="button"
                  role="menuitem"
                  @click="downloadFile"
                                class="w-full flex items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[12px] text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-700/60 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
                >
                  <svg class="w-3.5 h-3.5 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="2">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M12 4v11m0 0l-4-4m4 4l4-4M5 19h14" />
                  </svg>
                  <span>{{ data?.type === 'image' || data?.type === 'pdf' || data?.type === 'document' ? '下载文件' : '下载数据' }}</span>
                </button>

                <!-- 保存到目录：仅生成型内容（还没有工作区路径） -->
                <button
                  v-if="canSaveGeneratedContent"
                  type="button"
                  role="menuitem"
                  :disabled="saving"
                  @click="requestSaveToDirectory"
                                class="w-full flex items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[12px] text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-700/60 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
                >
                  <svg class="w-3.5 h-3.5 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="2">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M12 4v16m8-8H4" />
                  </svg>
                  <span>{{ saving ? '保存中…' : '保存到目录' }}</span>
                </button>

                <button
                  type="button"
                  role="menuitem"
                  @click="copyContent"
                                class="w-full flex items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[12px] text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-700/60 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
                >
                  <svg class="w-3.5 h-3.5 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="2">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z" />
                  </svg>
                  <span>{{ copied ? '已复制' : (data?.type === 'image' || isDocumentPreview ? '复制链接' : '复制代码') }}</span>
                </button>

                <template v-if="data?.type === 'compare'">
                  <div class="my-1 h-px bg-gray-100 dark:bg-gray-700"></div>
                  <button
                    type="button"
                    role="menuitem"
                    @click="analyzeDiff"
                                  class="w-full flex items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[12px] text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-700/60 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
                  >
                    <LightBulbIcon class="h-4 w-4 shrink-0 text-amber-500" aria-hidden="true" />
                    <span>AI 分析差异</span>
                  </button>
                </template>
              </div>
            </Transition>
          </div>

          <span class="h-4 w-px bg-gray-200 dark:bg-gray-700"></span>

          <!-- Pin Button -->
          <button
            v-if="!isMobile"
            type="button"
            @click="pinned = !pinned"
            class="p-1.5 rounded-lg transition-colors"
            :class="
              pinned
                ? 'text-primary bg-primary/10 hover:bg-primary/20 dark:bg-primary/20 dark:hover:bg-primary/30'
                : 'text-gray-400 hover:text-gray-600 dark:hover:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-700'
            "
            :title="pinned ? '取消钉住' : '钉住画布（固定在侧边不遮挡对话）'"
            :aria-label="pinned ? '取消钉住' : '钉住画布'"
            :aria-pressed="pinned"
          >
            <svg
              class="w-4 h-4 transition-transform duration-200"
              :class="{ '-rotate-45': pinned }"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
            >
              <path d="M12 17v5" />
              <path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v3.76" />
            </svg>
          </button>

          <!-- Fullscreen Toggle Button -->
          <button
            @click="toggleFullscreen"
            class="p-1.5 text-gray-400 hover:text-gray-600 dark:hover:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-700 rounded-lg transition-colors"
            :title="isFullscreen ? '半屏展示' : '全屏展示'"
            :aria-pressed="isFullscreen"
          >
            <svg
              class="w-4 h-4"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
            >
              <path
                v-if="isFullscreen"
                stroke-linecap="round"
                stroke-linejoin="round"
                stroke-width="2"
                d="M4 14h6v6m10-6h-6v6M4 10h6V4m10 6h-6V4"
              />
              <path
                v-else
                stroke-linecap="round"
                stroke-linejoin="round"
                stroke-width="2"
                d="M4 8V4h4m12 4V4h-4M4 16v4h4m12-4v4h-4"
              />
            </svg>
          </button>

          <!-- Close Button -->
          <button
            @click="handleClose"
            class="p-1.5 text-gray-400 hover:text-gray-600 dark:hover:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-700 rounded-lg transition-colors"
            title="关闭画布"
          >
            <svg
              class="w-4 h-4"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
            >
              <path
                stroke-linecap="round"
                stroke-linejoin="round"
                stroke-width="2"
                d="M6 18L18 6M6 6l12 12"
              />
            </svg>
          </button>
        </div>
      </div>

      <!-- HTML / Markdown Preview/Code Tabs Selector
           布局：视图切换（预览 / 源码）靠左，字号 / 行宽与保存靠右。
           早先是「页签居中 + 缩放绝对定位到右侧」，中间留白随窗口宽度漂移，
           页签看起来忽左忽右；改成两端对齐后位置稳定。 -->
      <div v-if="showViewSwitcher" class="px-3 sm:px-4 py-2 border-b border-gray-100/50 dark:border-gray-700/50 bg-slate-50/50 dark:bg-gray-900/10 flex-shrink-0 flex flex-wrap items-center justify-between gap-2">
        <div class="bg-gray-100/80 dark:bg-gray-900 p-0.5 rounded-lg flex space-x-1 min-w-0 flex-1 max-w-[240px] border border-gray-200/20 shadow-inner">
          <button
            @click="activeTab = 'preview'"
            class="flex-1 py-1 px-2 text-[11px] font-bold rounded-md transition-all duration-200 flex items-center justify-center space-x-1 whitespace-nowrap"
            :class="activeTab === 'preview'
              ? 'bg-white dark:bg-gray-800 text-gray-800 dark:text-white shadow-xs border border-gray-200/10'
              : 'text-gray-400 hover:text-gray-600 dark:hover:text-gray-300'"
          >
            <svg class="w-3.5 h-3.5 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"/><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z"/></svg>
            <span>预览</span>
          </button>
          <button
            @click="activeTab = 'code'"
            class="flex-1 py-1 px-2 text-[11px] font-bold rounded-md transition-all duration-200 flex items-center justify-center space-x-1 whitespace-nowrap"
            :class="activeTab === 'code'
              ? 'bg-white dark:bg-gray-800 text-gray-800 dark:text-white shadow-xs border border-gray-200/10'
              : 'text-gray-400 hover:text-gray-600 dark:hover:text-gray-300'"
          >
            <svg class="w-3.5 h-3.5 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10 20l4-16m4 4l4 4-4 4M6 16l-4-4 4-4"/></svg>
            <span>源码</span>
          </button>
        </div>
        <div class="ml-auto flex shrink-0 items-center gap-2">
          <!-- 比「源码」页签更直白的入口：预览态右侧一个「编辑」按钮。
               页签文案保持不变——对 .txt/.json 来说是「看源码」，对 .md/.csv 才是「改内容」，
               统一改叫「编辑」会误导看源码的人；按钮只负责把人送到编辑态。 -->
          <button
            v-if="canSaveWorkspaceFile && activeTab === 'preview'"
            type="button"
            class="inline-flex items-center gap-1 rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-[11px] font-bold text-gray-700 transition-all hover:border-primary/40 hover:bg-primary/5 hover:text-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
            title="编辑内容（切到源码编辑态，保存后写回工作区）"
            data-testid="canvas-edit-button"
            @click="activeTab = 'code'"
          >
            <svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M16.862 4.487l1.687-1.688a1.875 1.875 0 112.652 2.652L10.582 16.07a4.5 4.5 0 01-1.897 1.13L6 18l.8-2.685a4.5 4.5 0 011.13-1.897l8.932-8.931z" />
            </svg>
            <span>编辑</span>
          </button>
          <button
            v-if="canSaveWorkspaceFile && activeTab === 'code'"
            type="button"
            class="px-3 py-1.5 text-[11px] font-bold rounded-lg transition-all whitespace-nowrap"
            :class="isDirty
              ? 'text-white bg-primary hover:bg-primary/90 shadow-sm'
              : 'text-gray-400 bg-gray-100 dark:bg-gray-800 cursor-default'"
            :disabled="saving || !isDirty"
            @click="saveWorkspaceFile"
          >
            {{ saving ? '保存中...' : (isDirty ? '保存' : '已保存') }}
          </button>
          <div
            v-if="showReaderControls"
            class="flex items-center gap-0.5 rounded-lg bg-white/70 p-0.5 shadow-xs ring-1 ring-gray-200/60 dark:bg-gray-800/70 dark:ring-gray-700/60"
          >
            <button
              type="button"
              class="h-6 min-w-6 rounded-md px-1 text-[11px] font-bold text-gray-500 transition-colors hover:bg-gray-100 hover:text-gray-700 disabled:opacity-40 dark:text-gray-400 dark:hover:bg-gray-700 dark:hover:text-gray-200"
              :disabled="readerScale <= 0.9"
              title="缩小字号"
              @click="zoomReader(-0.1)"
            >A−</button>
            <button
              type="button"
              class="h-6 min-w-9 rounded-md px-1 text-[10.5px] font-bold tabular-nums text-gray-600 transition-colors hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-700"
              title="点击重置为 100%"
              @click="resetReaderScale"
            >{{ readerScalePercent }}</button>
            <button
              type="button"
              class="h-6 min-w-6 rounded-md px-1 text-[11px] font-bold text-gray-500 transition-colors hover:bg-gray-100 hover:text-gray-700 disabled:opacity-40 dark:text-gray-400 dark:hover:bg-gray-700 dark:hover:text-gray-200"
              :disabled="readerScale >= 1.4"
              title="放大字号"
              @click="zoomReader(0.1)"
            >A+</button>
            <span class="mx-0.5 h-4 w-px bg-gray-200 dark:bg-gray-600"></span>
            <button
              type="button"
              class="h-6 rounded-md px-1.5 text-[11px] font-bold transition-colors"
              :class="readerNarrow
                ? 'bg-primary/10 text-primary dark:bg-primary/20'
                : 'text-gray-500 hover:bg-gray-100 hover:text-gray-700 dark:text-gray-400 dark:hover:bg-gray-700'"
              :title="readerNarrow ? '当前限宽 68 字符，点击恢复通栏' : '把正文限制在约 68 字符行宽'"
              :aria-pressed="readerNarrow"
              @click="toggleReaderNarrow"
            >↔</button>
          </div>
        </div>
      </div>

      <!-- Content Area -->
      <div class="flex-1 overflow-auto p-4 custom-scrollbar bg-slate-50/50 dark:bg-gray-900/10">
        <div
          v-if="showCodeRunConfirm"
          class="fixed inset-0 z-[320] flex items-center justify-center bg-black/30 p-4"
          @click.self="cancelCodeRun"
        >
          <div class="w-full max-w-lg rounded-xl bg-white p-5 shadow-2xl dark:bg-gray-800">
            <h3 class="text-sm font-bold text-gray-900 dark:text-gray-100">确认运行代码</h3>
            <p class="mt-2 text-xs leading-5 text-gray-500 dark:text-gray-400">
              这段 {{ data?.langName || '脚本' }} 将在当前会话工作区执行，最长 60 秒。是否继续？
            </p>
            <div class="mt-4 flex justify-end gap-2">
              <button type="button" class="rounded-lg px-3 py-1.5 text-xs text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-700" @click="cancelCodeRun">取消</button>
              <button type="button" class="rounded-lg bg-primary px-3 py-1.5 text-xs font-bold text-white hover:bg-primary/90" @click="confirmCodeRun">确认运行</button>
            </div>
          </div>
        </div>

        <!-- 编码提示：文件不是 UTF-8 时说明「看到的是转码结果」，并告知保存会保留原编码。
             没有这条提示，用户会以为文件本身坏了，或者（更糟）以为改一下就能修好。 -->
        <div
          v-if="textEncodingNotice"
          class="mb-3 flex items-start gap-2 rounded-xl border px-3 py-2 text-[11px] leading-5"
          :class="textEncodingNotice.tone === 'error'
            ? 'border-rose-200 bg-rose-50 text-rose-700 dark:border-rose-900/60 dark:bg-rose-950/30 dark:text-rose-300'
            : 'border-amber-200 bg-amber-50 text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200'"
          data-testid="canvas-text-encoding-notice"
        >
          <svg class="mt-0.5 h-3.5 w-3.5 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v4m0 4h.01M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z" />
          </svg>
          <span>{{ textEncodingNotice.text }}</span>
        </div>

        <!-- Office 文档 / PDF：由 DocumentViewer 统一渲染 -->
        <template v-if="isDocumentPreview">
          <DocumentViewer
            :url="resolvedContent"
            :filename="data?.documentMeta?.filename || data?.title || 'document'"
            :meta="data?.documentMeta"
            :theme="canvasTheme"
            @fallback-download="downloadFile"
          />
        </template>

        <!-- 文本格式：默认由 file-viewer 预览，可切到「源代码」编辑 -->
        <template v-else-if="isFileViewerTextPreview && activeTab === 'preview'">
          <DocumentViewer
            :content="canSaveWorkspaceFile ? editorContent : asTextContent(data?.content)"
            :filename="data?.documentMeta?.filename || data?.title || 'document'"
            :meta="data?.documentMeta"
            :theme="canvasTheme"
            @fallback-download="downloadFile"
          />
        </template>

        <!-- HTML Safe Sandbox Rendering / Code Switchable -->
        <template v-else-if="isHtmlContent">
          <!-- HTML Preview iframe -->
          <div v-if="activeTab === 'preview'" class="w-full h-full bg-white dark:bg-gray-950 rounded-xl overflow-hidden shadow-inner border border-gray-100 dark:border-gray-800 min-h-[500px]">
            <!--
              目录预览：iframe 直接用签名 URL 打开入口页。
              刻意**不给** allow-same-origin —— 保持与 srcdoc 一致的隔离级别：
              碰不到父页面 DOM、读不到 localStorage、也拿不到带 Cookie 的同源身份。
              相对引用与真实 MIME 由服务端 `/chat/fs/serve/*` 保障。
            -->
            <iframe
              v-if="htmlServeUrl"
              :key="serveReloadToken"
              :src="serveIframeSrc"
              :title="data?.title || '目录预览'"
              sandbox="allow-scripts allow-forms allow-modals allow-popups"
              class="w-full h-full border-none"
            ></iframe>
            <iframe
              v-else
              :srcdoc="resolvedContent"
              sandbox="allow-scripts"
              class="w-full h-full border-none"
            ></iframe>
          </div>
          <!-- HTML Source Code -->
          <div v-else class="w-full font-mono text-xs overflow-x-auto bg-white dark:bg-gray-900 rounded-xl border border-gray-100 dark:border-gray-850 shadow-inner flex leading-relaxed select-text min-h-[320px]">
            <template v-if="isCodeEditing">
              <div class="text-gray-300 dark:text-gray-600 text-right pr-3 py-4 select-none border-r border-gray-100 dark:border-gray-800 flex-shrink-0">
                <div v-for="num in lineCount" :key="num" class="h-5 leading-5">{{ num }}</div>
              </div>
              <textarea
                v-model="editorContent"
                class="flex-1 min-h-[300px] p-4 pl-3 border-0 bg-transparent outline-none focus:ring-0 resize-y text-gray-800 dark:text-gray-100 leading-5 custom-scrollbar"
                spellcheck="false"
              />
            </template>
            <template v-else>
              <div class="text-gray-300 dark:text-gray-600 text-right pr-4 py-4 select-none border-r border-gray-100 dark:border-gray-800 flex-shrink-0">
                <div v-for="num in lineCount" :key="num" class="h-5">{{ num }}</div>
              </div>
              <pre class="pl-4 flex-1 overflow-x-auto custom-scrollbar select-text py-4"><code class="hljs block whitespace-pre" v-html="highlightedCode"></code></pre>
            </template>
          </div>
        </template>

        <!-- Markdown Render Block / Code Switchable -->
        <template v-else-if="isMarkdownContent">
          <!-- Markdown Preview html -->
          <div v-if="activeTab === 'preview'" class="w-full h-full overflow-hidden bg-white dark:bg-gray-900 rounded-xl border border-gray-100 dark:border-gray-850 shadow-inner select-text">
            <CanvasReaderShell
              :content="canSaveWorkspaceFile ? editorContent : asTextContent(props.data?.content)"
              :scale="readerScale"
              :narrow="readerNarrow"
              class="h-full"
            >
              <CanvasMarkdownRenderer
                :content="canSaveWorkspaceFile ? editorContent : asTextContent(props.data?.content)"
              />
            </CanvasReaderShell>
          </div>
          <!-- Markdown Source Code -->
          <div v-else class="w-full font-mono text-xs overflow-x-auto bg-white dark:bg-gray-900 rounded-xl border border-gray-100 dark:border-gray-850 shadow-inner flex leading-relaxed select-text min-h-[320px]">
            <template v-if="isCodeEditing">
              <div class="text-gray-300 dark:text-gray-600 text-right pr-3 py-4 select-none border-r border-gray-100 dark:border-gray-800 flex-shrink-0">
                <div v-for="num in lineCount" :key="num" class="h-5 leading-5">{{ num }}</div>
              </div>
              <textarea
                v-model="editorContent"
                class="flex-1 min-h-[300px] p-4 pl-3 border-0 bg-transparent outline-none focus:ring-0 resize-y text-gray-800 dark:text-gray-100 leading-5 custom-scrollbar"
                spellcheck="false"
              />
            </template>
            <template v-else>
              <div class="text-gray-300 dark:text-gray-600 text-right pr-4 py-4 select-none border-r border-gray-100 dark:border-gray-800 flex-shrink-0">
                <div v-for="num in lineCount" :key="num" class="h-5">{{ num }}</div>
              </div>
              <pre class="pl-4 flex-1 overflow-x-auto custom-scrollbar select-text py-4"><code class="hljs block whitespace-pre" v-html="highlightedCode"></code></pre>
            </template>
          </div>
        </template>

        <!-- General Code Block (Not HTML) -->
        <template v-else-if="data?.type === 'code'">
          <div v-if="data && data.runnable" class="mb-3 flex items-center justify-between rounded-xl border border-primary/10 bg-primary/5 px-3 py-2 dark:border-primary-dark/50 dark:bg-primary-dark/20">
            <div class="flex items-center gap-2 text-[11px] text-primary-dark dark:text-primary-hover">
              <span class="h-2 w-2 rounded-full" :class="isCodeRunning ? 'animate-pulse bg-amber-500' : 'bg-primary'" />
              <span>{{ isCodeRunning ? '脚本正在执行，可实时查看输出' : (data.sourcePath ? '这是当前工作区的可执行脚本' : '这是当前 AI 生成的可执行脚本') }}</span>
            </div>
            <div class="flex items-center gap-2">
              <button
                v-if="!isCodeRunning"
                type="button"
                class="rounded-lg bg-primary px-3 py-1.5 text-[11px] font-bold text-white shadow-sm transition hover:bg-primary-dark"
                @click="requestCodeRun"
              >运行</button>
              <button
                v-else
                type="button"
                class="rounded-lg border border-rose-200 bg-white px-3 py-1.5 text-[11px] font-bold text-rose-600 transition hover:bg-rose-50 dark:border-rose-900/60 dark:bg-gray-800 dark:text-rose-300"
                @click="handleStopCodeRun"
              >停止运行</button>
            </div>
          </div>
          <div v-if="isRunnableCode" class="mb-3 flex items-center gap-1 rounded-xl border border-gray-200 bg-white p-1 dark:border-gray-700 dark:bg-gray-900">
            <button
              type="button"
              class="flex-1 rounded-lg px-3 py-1.5 text-[11px] font-bold transition"
              :class="codeExecutionTab === 'code' ? 'bg-gray-100 text-gray-800 dark:bg-gray-800 dark:text-gray-100' : 'text-gray-400 hover:text-gray-700 dark:hover:text-gray-200'"
              @click="codeExecutionTab = 'code'"
            >代码</button>
            <button
              type="button"
              class="flex-1 rounded-lg px-3 py-1.5 text-[11px] font-bold transition"
              :class="codeExecutionTab === 'output' ? 'bg-gray-100 text-gray-800 dark:bg-gray-800 dark:text-gray-100' : 'text-gray-400 hover:text-gray-700 dark:hover:text-gray-200'"
              @click="codeExecutionTab = 'output'"
            >运行输出</button>
          </div>
          <template v-if="!isRunnableCode || codeExecutionTab === 'code'">
          <div v-if="canSaveWorkspaceFile" class="mb-2 flex justify-end">
            <button
              type="button"
              class="px-3 py-1.5 text-[11px] font-bold rounded-lg transition-all"
              :class="isDirty
                ? 'text-white bg-primary hover:bg-primary/90 shadow-sm'
                : 'text-gray-400 bg-gray-100 dark:bg-gray-800 cursor-default'"
              :disabled="saving || !isDirty"
              @click="saveWorkspaceFile"
            >
              {{ saving ? '保存中...' : (isDirty ? '保存' : '已保存') }}
            </button>
          </div>
          <div class="w-full font-mono text-xs overflow-x-auto bg-white dark:bg-gray-900 rounded-xl border border-gray-100 dark:border-gray-850 shadow-inner flex leading-relaxed select-text min-h-[320px]">
            <template v-if="isCodeEditing">
              <div class="text-gray-300 dark:text-gray-600 text-right pr-3 py-4 select-none border-r border-gray-100 dark:border-gray-800 flex-shrink-0">
                <div v-for="num in lineCount" :key="num" class="h-5 leading-5">{{ num }}</div>
              </div>
              <textarea
                v-model="editorContent"
                class="flex-1 min-h-[300px] p-4 pl-3 border-0 bg-transparent outline-none focus:ring-0 resize-y text-gray-800 dark:text-gray-100 leading-5 custom-scrollbar"
                spellcheck="false"
              />
            </template>
            <template v-else>
              <div class="text-gray-300 dark:text-gray-600 text-right pr-4 py-4 select-none border-r border-gray-100 dark:border-gray-800 flex-shrink-0">
                <div v-for="num in lineCount" :key="num" class="h-5">{{ num }}</div>
              </div>
              <pre class="pl-4 flex-1 overflow-x-auto custom-scrollbar select-text py-4"><code class="hljs block whitespace-pre" v-html="highlightedCode"></code></pre>
            </template>
          </div>

          </template>

          <div v-if="isRunnableCode && codeExecutionTab === 'output'" class="relative rounded-xl border border-gray-200 bg-gray-950 p-3 pt-12 text-xs text-gray-100 shadow-inner dark:border-gray-700">
            <div class="absolute right-3 top-3 flex items-center gap-1.5">
              <button
                type="button"
                class="flex h-7 w-7 items-center justify-center rounded-full border border-gray-700 bg-gray-900 text-gray-300 shadow-sm transition hover:border-gray-500 hover:text-white disabled:cursor-not-allowed disabled:opacity-40"
                :title="outputCopied ? '已复制' : '复制运行输出'"
                aria-label="复制运行输出"
                :disabled="!hasCodeOutput"
                @click="copyCodeOutput"
              >
                <span>{{ outputCopied ? '✓' : '⧉' }}</span>
              </button>
              <button
                type="button"
                class="flex h-7 w-7 items-center justify-center rounded-full border border-primary/60 bg-primary text-white shadow-sm transition hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-40"
                title="发送到 AI 分析"
                aria-label="发送到 AI 分析"
                :disabled="!hasCodeOutput"
                @click="analyzeCodeOutput"
              >
                <span>✦</span>
              </button>
            </div>
            <div class="mb-2 flex items-center justify-between text-[10px] font-bold uppercase tracking-wider text-gray-400">
              <span>运行输出<span v-if="codeExecutionBackendLabel"> · {{ codeExecutionBackendLabel }}</span></span>
              <span>{{ codeExecutionStatusLabel }}</span>
            </div>
            <pre v-if="codeStdout.length" class="whitespace-pre-wrap break-words text-emerald-300"><template v-for="(item, index) in codeStdout" :key="`stdout-${index}`">{{ item.chunk }}</template></pre>
            <pre v-if="codeStderr.length" class="mt-2 whitespace-pre-wrap break-words text-rose-300"><template v-for="(item, index) in codeStderr" :key="`stderr-${index}`">{{ item.chunk }}</template></pre>
            <p v-if="codeExecutionError" class="mt-2 whitespace-pre-wrap break-words text-amber-300">{{ codeExecutionError }}</p>
            <p v-if="!codeOutputChunks.length && !codeExecutionError" class="text-gray-500">点击“运行”后，这里会显示实时输出。</p>
          </div>
        </template>

        <!-- Mermaid Diagram Viewer (with Drag & Zoom) -->
        <template v-else-if="data?.type === 'mermaid'">
          <div class="w-full h-full flex flex-col min-h-0 relative select-none">
            <div
              class="flex-1 relative w-full overflow-hidden cursor-grab active:cursor-grabbing border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 rounded-xl shadow-inner min-h-[480px]"
              @mousedown="startDrag"
              @wheel.prevent="handleZoom"
            >
              <div
                :style="transformStyle"
                class="w-full h-full flex items-center justify-center p-8 origin-center"
              >
                <MermaidRenderer :content="asTextContent(data.content)" />
              </div>

              <!-- Zoom Control overlay -->
              <div class="absolute bottom-4 right-4 flex items-center space-x-1 bg-white/90 dark:bg-gray-800/90 shadow border border-gray-100 dark:border-gray-700 rounded-lg p-1 z-10 backdrop-blur-xs select-none">
                <button @click="zoomIn" class="w-7 h-7 flex items-center justify-center text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-700 rounded transition-colors text-sm font-bold">+</button>
                <button @click="zoomOut" class="w-7 h-7 flex items-center justify-center text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-700 rounded transition-colors text-sm font-bold">-</button>
                <button @click="resetTransform" class="px-2 h-7 flex items-center justify-center text-[10px] font-bold text-gray-500 dark:text-gray-400 hover:bg-gray-100 dark:hover:bg-gray-700 rounded transition-colors whitespace-nowrap">复位</button>
              </div>
            </div>
            <p class="mt-2 text-[10px] text-gray-400 dark:text-gray-500 text-center select-none">
              提示：可以使用鼠标滚轮缩放图表，按住左键拖拽平移。
            </p>
          </div>
        </template>

        <!-- CSV Data Table Viewer (with Filter) -->
        <template v-else-if="data?.type === 'csv'">
          <!-- 预览：原始表格 / 数据透视（默认视图） -->
          <template v-if="activeTab === 'preview'">
          <!-- CSV View Mode Tabs -->
          <div v-if="!csvLoading && !csvError" class="mb-4 flex justify-center flex-shrink-0">
            <div class="bg-gray-100/80 dark:bg-gray-900 p-0.5 rounded-lg flex space-x-1 w-full max-w-[240px] border border-gray-200/20 shadow-inner">
              <button
                @click="csvViewMode = 'table'"
                class="flex-1 py-1 text-[11px] font-bold rounded-md transition-all duration-200 flex items-center justify-center space-x-1"
                :class="csvViewMode === 'table'
                  ? 'bg-white dark:bg-gray-800 text-gray-800 dark:text-white shadow-xs border border-gray-200/10'
                  : 'text-gray-400 hover:text-gray-600 dark:hover:text-gray-300'"
              >
                <span>原始表格</span>
              </button>
              <button
                @click="csvViewMode = 'pivot'"
                class="flex-1 py-1 text-[11px] font-bold rounded-md transition-all duration-200 flex items-center justify-center space-x-1"
                :class="csvViewMode === 'pivot'
                  ? 'bg-white dark:bg-gray-800 text-gray-800 dark:text-white shadow-xs border border-gray-200/10'
                  : 'text-gray-400 hover:text-gray-600 dark:hover:text-gray-300'"
              >
                <span>数据透视</span>
              </button>
            </div>
          </div>

          <div class="w-full h-full flex flex-col min-h-0">
            <!-- Search bar -->
            <div v-if="csvViewMode === 'table' && !csvLoading && !csvError" class="mb-3 flex-shrink-0">
              <div class="relative">
                <input
                  v-model="csvSearchQuery"
                  type="search"
                  placeholder="全局模糊搜索过滤数据..."
                  class="w-full text-xs bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-750 focus:border-primary focus:ring-1 focus:ring-primary rounded-lg pl-8 pr-3 py-2 outline-none text-gray-700 dark:text-gray-300 transition-all"
                />
                <div class="absolute left-2.5 top-2.5 text-gray-400">
                  <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"/></svg>
                </div>
              </div>
            </div>

            <!-- Loading & Error states -->
            <div v-if="csvLoading" class="flex-grow flex flex-col items-center justify-center py-12">
              <div class="animate-spin rounded-full h-6 w-6 border-b-2 border-primary mb-2"></div>
              <span class="text-xs text-gray-400">正在拉取并解析数据...</span>
            </div>
            <div v-else-if="csvError" class="flex-grow flex flex-col items-center justify-center py-12 px-4 text-center">
              <span class="text-xl mb-2"><ExclamationTriangleIcon class="h-5 w-5" aria-hidden="true" /></span>
              <span class="text-xs text-red-500 font-mono">{{ csvError }}</span>
            </div>

            <template v-else>
              <!-- Raw Table View -->
              <div v-if="csvViewMode === 'table'" class="flex-grow overflow-auto border border-gray-200 dark:border-gray-750 rounded-xl bg-white dark:bg-gray-900/50 shadow-inner custom-scrollbar min-h-[360px]">
                <table class="min-w-full divide-y divide-gray-200 dark:divide-gray-700 text-left border-collapse table-auto">
                  <thead class="bg-gray-50 dark:bg-gray-800/80 sticky top-0 z-10">
                    <tr>
                      <th
                        v-for="(header, hIdx) in csvHeaders"
                        :key="hIdx"
                        class="px-4 py-2.5 text-xs font-bold text-gray-500 dark:text-gray-400 border-b border-gray-200 dark:border-gray-750 whitespace-nowrap"
                      >
                        {{ header }}
                      </th>
                    </tr>
                  </thead>
                  <tbody class="divide-y divide-gray-200 dark:divide-gray-800 text-[11px] text-gray-700 dark:text-gray-300">
                    <tr
                      v-for="(row, rIdx) in filteredCsvRows"
                      :key="rIdx"
                      class="hover:bg-gray-50/60 dark:hover:bg-gray-800/20"
                    >
                      <td
                        v-for="(cell, cIdx) in row"
                        :key="cIdx"
                        class="px-4 py-2 border-b border-gray-100 dark:border-gray-800 break-words whitespace-normal"
                        v-html="highlightMatch(cell)"
                      >
                      </td>
                    </tr>
                    <tr v-if="filteredCsvRows.length === 0">
                      <td :colspan="csvHeaders.length" class="text-center py-10 text-xs text-gray-400 select-none">
                        无匹配结果
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>

              <!-- Pivot View -->
              <div v-else-if="csvViewMode === 'pivot'" class="flex-grow overflow-hidden rounded-xl border border-gray-200 dark:border-gray-750 bg-white dark:bg-gray-900 shadow-inner">
                <PivotTable
                  :data="pivotRows"
                  :fields="pivotFields"
                />
              </div>
            </template>
          </div>
          </template>

          <!-- 编辑：CSV 源码。仅当文件已落盘且有写权限时才出现（AI 生成态仍只读，避免死胡同）。
               复用代码分支的行号 + textarea，保存仍走 PUT /chat/fs/write。 -->
          <div v-else class="w-full font-mono text-xs overflow-x-auto bg-white dark:bg-gray-900 rounded-xl border border-gray-100 dark:border-gray-850 shadow-inner flex leading-relaxed select-text min-h-[320px]">
            <template v-if="isCodeEditing">
              <div class="text-gray-300 dark:text-gray-600 text-right pr-3 py-4 select-none border-r border-gray-100 dark:border-gray-800 flex-shrink-0">
                <div v-for="num in lineCount" :key="num" class="h-5 leading-5">{{ num }}</div>
              </div>
              <textarea
                v-model="editorContent"
                class="flex-1 min-h-[300px] p-4 pl-3 border-0 bg-transparent outline-none focus:ring-0 resize-y text-gray-800 dark:text-gray-100 leading-5 custom-scrollbar"
                spellcheck="false"
              />
            </template>
            <template v-else>
              <div class="text-gray-300 dark:text-gray-600 text-right pr-4 py-4 select-none border-r border-gray-100 dark:border-gray-800 flex-shrink-0">
                <div v-for="num in lineCount" :key="num" class="h-5">{{ num }}</div>
              </div>
              <pre class="pl-4 flex-1 overflow-x-auto custom-scrollbar select-text py-4"><code class="hljs block whitespace-pre">{{ codeTextContent }}</code></pre>
            </template>
          </div>
        </template>

        <!-- Image Viewer (with Drag & Zoom) -->
        <template v-else-if="data?.type === 'image'">
          <div class="w-full h-full flex flex-col min-h-0 relative select-none">
            <div
              class="flex-1 relative w-full overflow-hidden cursor-grab active:cursor-grabbing border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 rounded-xl shadow-inner min-h-[480px] flex items-center justify-center"
              @mousedown="startDrag"
              @wheel.prevent="handleZoom"
            >
              <div
                :style="transformStyle"
                class="max-w-full max-h-full flex items-center justify-center p-4 origin-center"
              >
                <img
                  :src="resolvedContent"
                  :alt="data.title"
                  class="max-w-full max-h-[80vh] object-contain pointer-events-none select-none rounded-lg"
                />
              </div>

              <!-- Zoom Control overlay -->
              <div class="absolute bottom-4 right-4 flex items-center space-x-1 bg-white/90 dark:bg-gray-800/90 shadow border border-gray-100 dark:border-gray-700 rounded-lg p-1 z-10 backdrop-blur-xs select-none">
                <button @click="zoomIn" class="w-7 h-7 flex items-center justify-center text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-700 rounded transition-colors text-sm font-bold">+</button>
                <button @click="zoomOut" class="w-7 h-7 flex items-center justify-center text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-700 rounded transition-colors text-sm font-bold">-</button>
                <button @click="resetTransform" class="px-2 h-7 flex items-center justify-center text-[10px] font-bold text-gray-500 dark:text-gray-400 hover:bg-gray-100 dark:hover:bg-gray-700 rounded transition-colors whitespace-nowrap">复位</button>
              </div>
            </div>
            <p class="mt-2 text-[10px] text-gray-400 dark:text-gray-500 text-center select-none">
              提示：可以使用鼠标滚轮缩放图片，按住左键拖拽平移。
            </p>
          </div>
        </template>

        <!-- Compare Viewer (Split View Diff) -->
        <template v-else-if="data?.type === 'compare'">
          <div class="flex flex-col h-full min-h-[500px] bg-white dark:bg-gray-950 rounded-xl border border-gray-200 dark:border-gray-800 overflow-hidden shadow-inner select-text">
            <!-- 对比头部文件名 -->
            <div class="grid grid-cols-2 divide-x divide-gray-200 dark:divide-gray-800 bg-gray-50 dark:bg-gray-900 border-b border-gray-200 dark:border-gray-800 text-[11px] font-bold text-gray-500 dark:text-gray-400 select-none">
              <div class="px-4 py-2.5 truncate flex items-center space-x-1">
                <span class="text-red-500">◀</span>
                <span>{{ data?.title || '原文件' }}</span>
              </div>
              <div class="px-4 py-2.5 truncate flex items-center space-x-1">
                <span class="text-green-500">▶</span>
                <span>{{ data?.compareTitle || '对比文件' }}</span>
              </div>
            </div>

            <!-- 对比行展示区域 -->
            <div class="flex-1 overflow-auto font-mono text-[11px] leading-relaxed custom-scrollbar divide-y divide-gray-100/30 dark:divide-gray-800/30">
              <div v-for="(seg, idx) in diffSegments" :key="idx" class="grid grid-cols-2 divide-x divide-gray-200 dark:divide-gray-800 min-w-[700px]">
                <!-- 左侧行 -->
                <div
                  class="flex items-stretch min-h-[22px]"
                  :class="{
                    'bg-red-50/40 dark:bg-red-950/15 text-red-700 dark:text-red-300': seg.type === 'delete',
                    'bg-gray-50/20 dark:bg-gray-900/10 text-gray-400 dark:text-gray-600 empty-line-placeholder': seg.type === 'insert'
                  }"
                >
                  <!-- 行号 -->
                  <div class="w-12 text-right pr-2 text-[10px] text-gray-400 dark:text-gray-500 select-none border-r border-gray-100 dark:border-gray-800/80 py-0.5 font-sans flex-shrink-0">
                    {{ seg.type !== 'insert' ? seg.leftLineNum : '' }}
                  </div>
                  <!-- 差异标志 -->
                  <div class="w-5 text-center text-red-500 dark:text-red-400 font-bold select-none py-0.5 text-[10px] flex-shrink-0">
                    {{ seg.type === 'delete' ? '-' : '' }}
                  </div>
                  <!-- 内容 -->
                  <pre class="flex-1 px-2 py-0.5 overflow-x-auto whitespace-pre custom-scrollbar select-text font-mono text-[11px]">{{ seg.type !== 'insert' ? seg.leftVal : '' }}</pre>
                </div>

                <!-- 右侧行 -->
                <div
                  class="flex items-stretch min-h-[22px]"
                  :class="{
                    'bg-green-50/40 dark:bg-green-950/15 text-green-700 dark:text-green-300': seg.type === 'insert',
                    'bg-gray-50/20 dark:bg-gray-900/10 text-gray-400 dark:text-gray-600 empty-line-placeholder': seg.type === 'delete'
                  }"
                >
                  <!-- 行号 -->
                  <div class="w-12 text-right pr-2 text-[10px] text-gray-400 dark:text-gray-500 select-none border-r border-gray-100 dark:border-gray-800/80 py-0.5 font-sans flex-shrink-0">
                    {{ seg.type !== 'delete' ? seg.rightLineNum : '' }}
                  </div>
                  <!-- 差异标志 -->
                  <div class="w-5 text-center text-green-500 dark:text-green-400 font-bold select-none py-0.5 text-[10px] flex-shrink-0">
                    {{ seg.type === 'insert' ? '+' : '' }}
                  </div>
                  <!-- 内容 -->
                  <pre class="flex-1 px-2 py-0.5 overflow-x-auto whitespace-pre custom-scrollbar select-text font-mono text-[11px]">{{ seg.type !== 'delete' ? seg.rightVal : '' }}</pre>
                </div>
              </div>
            </div>
          </div>
        </template>
      </div>

      <WorkspaceDirectorySaveDialog
        :visible="showSaveDialog"
        :conversation-id="conversationId"
        :default-filename="generatedFilename"
        :submitting="saving"
        :blocked-by-overlay="Boolean(pendingOverwrite)"
        @close="showSaveDialog = false"
        @save="handleDirectorySave"
      />

      </div>
    </Transition>
  </teleport>

  <!--
    分享弹窗放在 teleport 之外：它是 fixed 全屏遮罩，本身不参与画布布局；
    放进 teleport 内会被画布面板的层叠上下文限制，钉住时反而容易被侧栏压住。
  -->
  <ShareFileDialog
    :visible="!!shareTarget"
    :file-path="shareTarget?.path || ''"
    :rel-path="shareTarget?.relPath || ''"
    :artifact-id="shareTarget?.artifactId || ''"
    :file-name="shareTarget?.name || ''"
    :file-size="shareTarget?.size || 0"
    :source-scope="shareTarget?.sourceScope || 'personal'"
    :team-space-id="shareTarget?.teamSpaceId || ''"
    :share-kind="shareTarget?.shareKind || 'file'"
    @close="shareTarget = null"
    @created="handleShareCreated"
    @toast="showToast"
  />

  <ConfirmModal
    v-if="pendingOverwrite"
    title="确认覆盖文件"
    message="同名文件已存在，覆盖后将替换原文件内容。确定继续吗？"
    confirm-text="确认覆盖"
    @confirm="confirmOverwrite"
    @cancel="pendingOverwrite = null"
  />
</template>

<style scoped>
/* 顶栏「⋯」菜单：轻微下移淡入，避免硬切 */
.tp-fade-enter-active,
.tp-fade-leave-active {
  transition: opacity 0.12s ease, transform 0.12s ease;
}
.tp-fade-enter-from,
.tp-fade-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}

.slide-enter-active,
.slide-leave-active {
  transition: transform 0.3s cubic-bezier(0.16, 1, 0.3, 1), opacity 0.3s ease;
}
.slide-enter-from,
.slide-leave-to {
  transform: translateX(100%);
  opacity: 0;
}

.slide-left-enter-active,
.slide-left-leave-active {
  transition: transform 0.3s cubic-bezier(0.16, 1, 0.3, 1), opacity 0.3s ease;
}
.slide-left-enter-from,
.slide-left-leave-to {
  transform: translateX(-100%);
  opacity: 0;
}

/* Override hljs styles locally for consistency */
.hljs {
  background: transparent;
  padding: 0;
  color: #374151;
}
.dark .hljs {
  color: #d1d5db;
}
.dark .hljs :deep(.hljs-keyword),
.dark .hljs :deep(.hljs-selector-tag) {
  color: #f472b6;
}
.dark .hljs :deep(.hljs-string) {
  color: #34d399;
}
.dark .hljs :deep(.hljs-number),
.dark .hljs :deep(.hljs-literal) {
  color: #fb7185;
}
.dark .hljs :deep(.hljs-title),
.dark .hljs :deep(.hljs-section) {
  color: #60a5fa;
}
.dark .hljs :deep(.hljs-comment) {
  color: #9ca3af;
}

.empty-line-placeholder {
  background-image: repeating-linear-gradient(
    -45deg,
    rgba(156, 163, 175, 0.08) 0px,
    rgba(156, 163, 175, 0.08) 2px,
    transparent 2px,
    transparent 8px
  );
}
.dark .empty-line-placeholder {
  background-image: repeating-linear-gradient(
    -45deg,
    rgba(156, 163, 175, 0.05) 0px,
    rgba(156, 163, 175, 0.05) 2px,
    transparent 2px,
    transparent 8px
  );
}

.markdown-body :deep(p) {
  margin-bottom: 0.75em;
  line-height: 1.75;
}
.markdown-body :deep(p:last-child) {
  margin-bottom: 0;
}
.markdown-body :deep(h1),
.markdown-body :deep(h2),
.markdown-body :deep(h3) {
  font-weight: 600;
  margin-top: 1.25em;
  margin-bottom: 0.5em;
  color: var(--primary-color, #1677ff);
}
.markdown-body :deep(h1) { font-size: 1.5em; }
.markdown-body :deep(h2) { font-size: 1.25em; }
.markdown-body :deep(h3) { font-size: 1.1em; }
.markdown-body :deep(code) {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  background-color: rgba(175, 184, 193, 0.2);
  padding: 0.15em 0.35em;
  border-radius: 4px;
  font-size: 0.9em;
}
.markdown-body :deep(pre) {
  background: #f6f8fa;
  border-radius: 8px;
  padding: 1em;
  overflow-x: auto;
  margin: 0.75em 0;
}
.dark .markdown-body :deep(pre) {
  background: rgba(17, 24, 39, 0.6);
}
.markdown-body :deep(ul),
.markdown-body :deep(ol) {
  padding-left: 1.5em;
  margin-bottom: 0.75em;
}
.markdown-body :deep(blockquote) {
  border-left: 3px solid rgba(22, 119, 255, 0.35);
  padding-left: 1em;
  color: #64748b;
  margin: 0.75em 0;
}
.markdown-body :deep(a) {
  color: #2563eb;
  text-decoration: underline;
}
</style>
