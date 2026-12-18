/**
 * 消息正文里的本地文件路径 → 画布「打开」链接（纯字符串处理，零依赖）。
 *
 * 这段逻辑原内联在 `MessageRenderer.vue` 里，只能靠「源码里有没有某个字符串」的契约测试
 * 守着，于是 `.json` 被截成 `.js` 的线上问题（#272）一路漏到了用户眼前。抽成独立模块后，
 * 行为测试可以用 `node --experimental-strip-types` 直接加载本文件、跑真实正则。
 *
 * 改扩展名白名单前先读这两条约束：
 *
 * 1) 扩展名之后必须有**结束边界** `(?![A-Za-z0-9_-]|\.[A-Za-z0-9])`。
 *    少了它，`.../result.json` 会被 `js` 分支吃掉前两个字符，剩下的 `on` 漏在正文里，
 *    渲染成 `result.js[打开]on`——点「打开」请求的是一个不存在的 `.js` 路径（404）。
 *    边界里带上 `\.[A-Za-z0-9]` 是为 `report.json.bak` 这类多段后缀：宁可不出链接，也
 *    不要给出一个必然 404 的假路径（句末的英文句号仍然放行）。
 *
 * 2) 扩展名按**长 → 短**排列。有边界时引擎本来就会回溯到更长的分支，排序只是第二道保险、
 *    并让枚举本身可读；但 `.jsonl` / `.jsx` / `.tsx` 早先根本不在名单里，只加边界会把它们
 *    从「错的链接」变成「完全不出链接」，所以一并补齐。
 */

/** 已知文件扩展名，长 → 短。`docx?` 这类可选后缀同时覆盖 `.doc` 与 `.docx`。 */
const FILE_PATH_EXTENSIONS =
  'jsonl|json|html|yaml|docx?|xlsm|xlsx?|pptx?|csv|txt|sql|pdf|css|yml|log|env|md|jsx|js|tsx|ts|sh|py';

/**
 * 单级路径片段：不允许 `/`（切分目录）、`#`（`###HTML_TAG_PLACEHOLDER_n###` 占位符）、
 * 空白与引号/中英文标点（避免跨过属性值或句子边界）。
 */
const FILE_PATH_SEGMENT = String.raw`[^/#\s<>"'，。；：！？、]+`;

/**
 * 「至少一级目录 + 文件名 + 已知扩展名」的本地路径。
 *
 * 只认带目录的路径：`result.json` 这种裸文件名不在这里加「打开」链接（没有目录信息，
 * 后端无从解析；裸文件名另有 markdown 侧的处理，见 `markdownBareFilename.ts`）。
 */
const filePathRegex = new RegExp(
  String.raw`(?:\./|/)?(?:${FILE_PATH_SEGMENT}/)+${FILE_PATH_SEGMENT}\.(?:${FILE_PATH_EXTENSIONS})(?![A-Za-z0-9_-]|\.[A-Za-z0-9])`,
  'giu',
);

/** 平台内部地址（API / 静态资源）本来就能直接打开，不追加画布链接。 */
const INTERNAL_PATH_PATTERN = /^\/?(?:api|static|assets)\//i;

/** 校验函数或允许集合：用于限定仅对后端确认存在的路径注入 `[打开]`。 */
export type AllowedFilePathsFilter =
  | ReadonlySet<string>
  | ((path: string) => boolean);

/** 将 HTML 文本中的 `&amp;` 实体还原为 `&`（如 `reports/R&amp;D.md` → `reports/R&D.md`）。 */
const decodeHtmlPathEntities = (raw: string): string =>
  raw.replace(/&amp;/gi, '&');

const normalizeMatchedPath = (rawPathVal: string): string => {
  // 占位符理论上进不来（片段类排除了 `#`），保留兜底：历史版本曾把标签吃掉后残留。
  const cleaned = rawPathVal.replace(/###HTML_TAG_PLACEHOLDER_\d+###/g, '').trim();
  if (!cleaned) return '';
  const pathVal = decodeHtmlPathEntities(cleaned);
  if (INTERNAL_PATH_PATTERN.test(pathVal)) return '';
  return pathVal;
};

const isPathAllowedByFilter = (
  pathVal: string,
  allowedPaths?: AllowedFilePathsFilter,
): boolean => {
  if (!allowedPaths) return true;
  if (typeof allowedPaths === 'function') return allowedPaths(pathVal);
  return allowedPaths.has(pathVal);
};

const appendOpenLinkToPath = (
  rawPathVal: string,
  allowedPaths?: AllowedFilePathsFilter,
): string => {
  const pathVal = normalizeMatchedPath(rawPathVal);
  if (!pathVal) return rawPathVal;
  if (!isPathAllowedByFilter(pathVal, allowedPaths)) return rawPathVal;
  const visiblePath = rawPathVal.replace(/###HTML_TAG_PLACEHOLDER_\d+###/g, '').trim();
  const canvasUrl = `canvas://file?path=${encodeURIComponent(pathVal)}`;
  return `${visiblePath}<a href="${canvasUrl}" class="inline-flex items-center text-primary dark:text-primary hover:underline font-bold ml-1.5 text-[10.5px]" title="点击在画布中打开文件" style="cursor: pointer;">[打开]</a>`;
};

const collectCandidatePathsFromText = (text: string, sink: Set<string>): void => {
  if (!text) return;
  filePathRegex.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = filePathRegex.exec(text)) !== null) {
    const pathVal = normalizeMatchedPath(match[0]);
    if (pathVal) sink.add(pathVal);
  }
  filePathRegex.lastIndex = 0;
};

/**
 * 从已渲染的 HTML 片段中提取所有可能触发 `[打开]` 链接的候选本地文件路径（去重）。
 *
 * 与 `MessageRenderer` 的占位符保护口径保持一致：跳过已有 `<a>...</a>` 及 HTML 标签属性，
 * 同时覆盖正文与 `<code>...</code>` 内文本，确保提出来的候选路径集合与实际注入集合完全对齐。
 */
export const extractCandidateFilePathsFromHtml = (html: string): string[] => {
  if (!html) return [];
  const candidates = new Set<string>();
  const withoutLinks = html.replace(/<a\b[^>]*>[\s\S]*?<\/a>/gi, ' ');
  const plainText = withoutLinks.replace(/<[^>]+>/g, ' ');
  collectCandidatePathsFromText(plainText, candidates);
  // 单独再扫一遍非链接内的 <code>，与 `postProcessHtml` 的 `<code>` 兜底口径保持一致
  withoutLinks.replace(/<code>([^<]*)<\/code>/gi, (_match, inner: string) => {
    collectCandidatePathsFromText(inner, candidates);
    return '';
  });
  return Array.from(candidates);
};

/**
 * 给正文里出现的本地文件路径追加「打开」链接。
 *
 * 传入的必须是**已渲染的 HTML 片段**（`MessageRenderer` 在标签被替换成占位符之后调用），
 * 匹配到的原文一律原样保留，只在后面追加 `<a>`——所以路径本身不会被改写。
 *
 * 传入 `allowedPaths` 时，仅对命中该集合/谓词的路径追加 `[打开]`（用于后端存在性校验过滤）；
 * 省略时保持无条件追加（兼容纯正则单测与调用方）。
 */
export const injectOpenLinksForPaths = (
  text: string,
  allowedPaths?: AllowedFilePathsFilter,
): string =>
  text.replace(filePathRegex, (pathVal) => appendOpenLinkToPath(pathVal, allowedPaths));
