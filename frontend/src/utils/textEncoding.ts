/**
 * 工作区文本文件的解码探测（UTF-8 / GBK 系 / UTF-16）。
 *
 * ## 为什么需要它
 *
 * 用户从本地（尤其 Windows 中文 Excel「另存为 CSV」）上传的 `.csv` / `.txt` / `.sql`
 * 常常是 **GBK** 编码。后端 `/chat/fs/preview` 原样返回文件字节，而浏览器的
 * `Response.text()` / XHR `responseType: 'text'` 一律按 UTF-8 解码——于是中文变成一串
 * `�`（U+FFFD 替换字符）。更糟的是 U+FFFD 不是「原始字节」而是「我不知道这里是什么」，
 * 一旦这份解码结果被画布编辑器回填并保存，原文件就被永久写坏（私有工作区没有
 * `.versions` 可回滚）。
 *
 * 所以预览链路统一改成：取 `arrayBuffer()` → 本模块探测解码。判定顺序与后端
 * `app/utils/text_encoding.py` 严格保持一致：
 *
 *   BOM（UTF-8 / UTF-16LE / UTF-16BE） → 严格 UTF-8 → GB18030（GBK 超集） → UTF-8 容错
 *
 * UTF-8 必须排在 GB18030 前面：UTF-8 的多字节序列有结构约束（续字节必须是 10xxxxxx），
 * 随机 GBK 字节很难碰巧构成合法 UTF-8；反过来 GB18030 几乎能把任意 UTF-8 字节解释成
 * 「合法」汉字。顺序反了会把 UTF-8 文件判成 GBK。
 *
 * 与后端 `app/utils/text_encoding.py` 的一致性由 `tests/frontend/test_text_encoding_parity.py`
 * 用同一批样例对拍守住。已知**标准差异**：孤立的 `0x80` 字节，WHATWG 的 gb18030 解码器
 * 解作 `U+20AC`，Python 的 gb18030 codec 判为非法——这里会判 `gb18030`、后端判 `lossy`
 * （后端更保守、拒绝写回）。真实 GBK 文本里 `0x80` 只作为双字节的第二字节出现，两端一致。
 */

/** 探测结果的稳定标识（与后端 `TextEncoding.name` 同口径）。 */
export type WorkspaceTextEncoding =
  | 'utf-8'
  | 'utf-8-sig'
  | 'utf-16-le'
  | 'utf-16-be'
  | 'gb18030'

export interface DecodedWorkspaceText {
  text: string
  encoding: WorkspaceTextEncoding
  /**
   * 解码是否发生了不可逆的替换（原始字节已丢失）。
   *
   * 为 `true` 时**必须禁止写回**：内容里已经没有任何办法还原原文字节。
   */
  lossy: boolean
}

const UTF8_BOM = [0xef, 0xbb, 0xbf]
const UTF16_LE_BOM = [0xff, 0xfe]
const UTF16_BE_BOM = [0xfe, 0xff]

/** 各编码在 UI 上的展示名（避免在多个组件里各写一套）。 */
const ENCODING_LABELS: Record<WorkspaceTextEncoding, string> = {
  'utf-8': 'UTF-8',
  'utf-8-sig': 'UTF-8 (BOM)',
  'utf-16-le': 'UTF-16 LE',
  'utf-16-be': 'UTF-16 BE',
  gb18030: 'GBK/GB18030',
}

export function describeTextEncoding(encoding: WorkspaceTextEncoding): string {
  return ENCODING_LABELS[encoding] || encoding
}

/** 非 UTF-8 系编码：预览时需要提示用户「看到的不是原编码」。 */
export function isLegacyTextEncoding(encoding: WorkspaceTextEncoding): boolean {
  return encoding === 'gb18030' || encoding === 'utf-16-le' || encoding === 'utf-16-be'
}

/** 所有可被 `/chat/fs/write` 接受的编码标识。 */
export const WORKSPACE_TEXT_ENCODINGS: ReadonlySet<string> = new Set<WorkspaceTextEncoding>([
  'utf-8',
  'utf-8-sig',
  'utf-16-le',
  'utf-16-be',
  'gb18030',
])

function startsWithBytes(bytes: Uint8Array, prefix: number[]): boolean {
  if (bytes.length < prefix.length) return false
  for (let i = 0; i < prefix.length; i += 1) {
    if (bytes[i] !== prefix[i]) return false
  }
  return true
}

const EMPTY_BYTES = new Uint8Array(0)

/**
 * 归一化成字节视图。
 *
 * 返回 `null` 表示「传进来的根本不是字节」——调用方必须按**不可信**处理（标记 lossy），
 * 而不能当成「空文件」放行：空内容 + 允许保存 = 一次保存清空原文件。
 */
function toBytes(input: ArrayBuffer | ArrayBufferView | null | undefined): Uint8Array | null {
  if (input === null || input === undefined) return EMPTY_BYTES
  // ArrayBuffer.isView 对跨 realm 的 TypedArray / DataView 同样成立
  if (ArrayBuffer.isView(input)) {
    // Buffer / Uint8Array / 其它视图：必须尊重 byteOffset / byteLength，不能整 buffer 全读
    return new Uint8Array(input.buffer, input.byteOffset, input.byteLength)
  }
  // 只接受真正的 ArrayBuffer（含跨 realm / SharedArrayBuffer）。不能直接交给
  // `new Uint8Array(x)`：它对 `{}` 之类会**静默**造出长度 0 的数组，把「拿错东西」
  // 伪装成「空文件」——而空文件是允许保存的。
  const tag = Object.prototype.toString.call(input)
  if (tag !== '[object ArrayBuffer]' && tag !== '[object SharedArrayBuffer]') return null
  try {
    return new Uint8Array(input as ArrayBuffer)
  } catch {
    return null
  }
}

function decodeStrict(bytes: Uint8Array, label: string): string | null {
  try {
    // fatal=true：遇到非法序列直接抛，而不是静默替换成 U+FFFD
    return new TextDecoder(label, { fatal: true }).decode(bytes)
  } catch {
    return null
  }
}

/**
 * 按 BOM 声明的编码解码：严格解一次，解不动就标记 lossy。
 *
 * 「声明了某编码」不等于「内容真是该编码」，这是 S1 那类数据损坏的来源：BOM + GBK 正文
 * 会被非严格解码成一片 U+FFFD，若还允许保存就永久写坏原文。
 */
function decodeAsDeclared(
  bytes: Uint8Array,
  encoding: WorkspaceTextEncoding,
  label: string,
): DecodedWorkspaceText {
  const strict = decodeStrict(bytes, label)
  if (strict !== null) return decodedResult(strict, encoding)
  // 与后端 `decode_text_bytes` 同口径：strict 失败 → 容错显示 + lossy
  return decodedResult(new TextDecoder(label).decode(bytes), encoding, true)
}

/**
 * 把原始字节解码成文本，并报告所用编码。
 *
 * 不抛错：任何输入都返回一份可展示的文本（最差是 `lossy: true` 的容错结果），
 * 调用方据 `lossy` 决定是否允许保存。
 */
export function decodeTextBytes(
  input: ArrayBuffer | ArrayBufferView | null | undefined,
): DecodedWorkspaceText {
  const bytes = toBytes(input)
  if (bytes === null) {
    // 无法识别的输入：内容不可信，禁止写回
    return { text: '', encoding: 'utf-8', lossy: true }
  }
  if (bytes.length === 0) {
    return { text: '', encoding: 'utf-8', lossy: false }
  }

  // BOM 是**编码声明**而不是**编码保证**：文件可能写着 UTF-8 BOM 但正文其实是 GBK
  // （打包工具/脚本拼接的产物）。所以 BOM 分支也只能「按该编码严格解一次」，解不动
  // 就必须标 lossy——否则会渲染出一堆 U+FFFD 还允许保存，保存即把原文写死，且因为
  // 后端的 fail-closed 拿同一份字节比 U+FFFD 也判断不出来（原文里本来就有）。
  // TextDecoder 默认 ignoreBOM=false，解码时会自己吃掉 BOM，不会留在正文里。
  if (startsWithBytes(bytes, UTF8_BOM)) {
    return decodeAsDeclared(bytes, 'utf-8-sig', 'utf-8')
  }
  if (startsWithBytes(bytes, UTF16_LE_BOM)) {
    return decodeAsDeclared(bytes, 'utf-16-le', 'utf-16le')
  }
  if (startsWithBytes(bytes, UTF16_BE_BOM)) {
    return decodeAsDeclared(bytes, 'utf-16-be', 'utf-16be')
  }

  // 2. 无 BOM 的 UTF-16 启发式，必须排在 UTF-8 前面：UTF-16LE 的 ASCII 段
  //    （`n\0a\0m\0e`）本身就是**合法** UTF-8（NUL 也是合法字符），先试 UTF-8
  //    就会把它当普通文本放过去，正文里全是 \u0000。UTF-16 的 ASCII 字符每隔一
  //    字节就是 0x00，而 UTF-8 / GBK 文本几乎不会有 NUL，据此可以兜住。
  //    注意：纯中文的 UTF-16 没有 NUL 特征，这条兜不住（业界通病，只能靠 BOM）。
  const guessedUtf16 = guessBomlessUtf16(bytes)
  if (guessedUtf16) {
    const decoded = decodeStrict(bytes, guessedUtf16 === 'utf-16-le' ? 'utf-16le' : 'utf-16be')
    if (decoded !== null) {
      return decodedResult(decoded, guessedUtf16)
    }
  }

  // 3. 严格 UTF-8（绝大多数文件命中这里，且顺序必须在 GB18030 之前）
  const utf8 = decodeStrict(bytes, 'utf-8')
  if (utf8 !== null) {
    return decodedResult(utf8, 'utf-8')
  }

  // 4. GB18030 兜底（GBK / GB2312 的超集，浏览器原生支持该 legacy 编码标签）
  const gb = decodeStrict(bytes, 'gb18030')
  if (gb !== null) {
    // 只靠 WHATWG 的 0x80→€ 扩展映射才解得出来的内容：后端解不了，保存必然失败。
    // 按「不可信」处理（禁用保存 + 提示），而不是给一个点了就报错的保存按钮。
    return decodedResult(gb, 'gb18030', hasLoneEuroByte(bytes))
  }

  // 5. 两种都判不动（二进制垃圾 / 混合拼接）：按 UTF-8 容错显示，并标记不可保存
  return decodedResult(new TextDecoder('utf-8').decode(bytes), 'utf-8', true)
}

/** NUL 字节占比判据：UTF-16 文本远高于这个值，UTF-8 / GBK 文本几乎为 0。 */
const BOMLESS_UTF16_NUL_RATIO = 0.15

/**
 * NUL 是否集中在同一字节位。
 *
 * 真 UTF-16 文本里 NUL 全落在一侧（LE 在奇数位、BE 在偶数位）；JPEG / ZIP 之类的
 * 二进制里 NUL 随机分布。不看这条就会把 JPEG 头判成 UTF-16——显示乱码还不算 `lossy`，
 * 用户一保存就按错的编码写回。
 */
const BOMLESS_UTF16_NUL_SIDE_RATIO = 0.7

/** NUL 个数下限：只有一两个 NUL 时「同侧」是巧合，不足以支持 UTF-16 的判断。 */
const BOMLESS_UTF16_MIN_NUL_COUNT = 4

/** 采样上限：只回答「这是什么编码」，不需要扫全文。 */
const BOMLESS_UTF16_SAMPLE_BYTES = 4096

/**
 * 猜测无 BOM 的 UTF-16（含字节序）。
 *
 * 只在 NUL 字节密集、且取样长度为偶数时才给结论，否则返回 `null` 交给后续判定。
 */
function guessBomlessUtf16(bytes: Uint8Array): WorkspaceTextEncoding | null {
  const sampleLen = Math.min(bytes.length, BOMLESS_UTF16_SAMPLE_BYTES)
  if (sampleLen < 4) return null
  let nulCount = 0
  let evenNul = 0
  let oddNul = 0
  for (let i = 0; i < sampleLen; i += 1) {
    if (bytes[i] !== 0) continue
    nulCount += 1
    if (i % 2 === 0) evenNul += 1
    else oddNul += 1
  }
  if (nulCount < BOMLESS_UTF16_MIN_NUL_COUNT) return null
  if (nulCount / sampleLen < BOMLESS_UTF16_NUL_RATIO) return null
  if (Math.max(evenNul, oddNul) / nulCount < BOMLESS_UTF16_NUL_SIDE_RATIO) return null
  // 偶数位多为 0 → 大端（高字节在前）；奇数位多为 0 → 小端
  return evenNul > oddNul ? 'utf-16-be' : 'utf-16-le'
}

/**
 * 控制字符（C0 里除 \t \n \r \f \v \x1b）占比超过这个值就认为「这不是文本」。
 *
 * 刻意排除 ESC（`\x1b`）：带 ANSI 颜色/光标序列的日志（pytest 彩色输出、`docker logs`、
 * 进度条）里 ESC 密度可以很高，算进来会把正常 `.log` 误判成不可编辑。二进制的判别力
 * 主要来自 NUL 与其余控制字符。
 */
const BINARY_CONTROL_RATIO = 0.05

/** 样本不足时不下结论（太短的串里一两个控制字符不代表什么）。 */
const BINARY_MIN_CHARS = 64

/**
 * 文本是否「其实不是文本」（控制字符占比过高）。
 *
 * `.csv` / `.txt` 扩展名下塞了二进制时，UTF-8 / GB18030 都可能「成功」解码出一堆乱码。
 * 不识别的话，画布会把它当正常文本展示并且**允许保存**——一次保存就把原文件覆盖成乱码。
 * 与后端 `app/utils/text_encoding.py::looks_like_binary_text` 同一口径。
 */
export function looksLikeBinaryText(text: string): boolean {
  // NUL 几乎只出现在二进制里（UTF-16 被当成 GBK/UTF-8 解出来时也会带出 \u0000）。
  // 这条不看样本长度：短文件被误判成「正常文本」照样允许保存、照样会写坏原文件。
  if (text.includes('\u0000')) return true
  const sample = text.slice(0, BINARY_MIN_CHARS * 8)
  if (sample.length < BINARY_MIN_CHARS) return false
  let control = 0
  for (const char of sample) {
    if (
      char < ' '
      && char !== '\t' && char !== '\n' && char !== '\r' && char !== '\f' && char !== '\v'
      && char !== '\u001b'
    ) {
      control += 1
    }
  }
  return control / sample.length >= BINARY_CONTROL_RATIO
}

/**
 * 字节流里是否存在**孤立的 0x80**。
 *
 * 这是前后端唯一的已知解码差异：WHATWG 的 gb18030 解码器把孤立 `0x80` 解成 `€`（U+20AC），
 * 而 Python 的 gb18030 codec 判非法。若前端照常解、后端判 lossy，用户会遇到最难查的一类
 * 故障：界面上表格完全正常、保存按钮也亮着，但**每次保存都 409**。
 *
 * 必须按 GB18030 结构扫描，不能简单 `bytes.includes(0x80)`——`0x80` 完全可以是某个双字节
 * 序列的第二字节（如 `0x81 0x80`），那类两端都能解，属于正常 GBK。
 */
export function hasLoneEuroByte(bytes: Uint8Array): boolean {
  let index = 0
  while (index < bytes.length) {
    const byte = bytes[index] ?? 0
    if (byte < 0x80) {
      index += 1
      continue
    }
    if (byte === 0x80) return true
    if (byte === 0xff) {
      // 0xFF 不是任何序列的首字节：跳过，交给解码器判错
      index += 1
      continue
    }
    const next = bytes[index + 1]
    if (next === undefined) return false
    if (next >= 0x30 && next <= 0x39) {
      index += 4 // 四字节序列
      continue
    }
    index += 2 // 双字节序列
  }
  return false
}

/** 统一出口：正常解码后再判一次「这是不是文本」，避免把二进制内容的乱码当成可编辑内容。 */
function decodedResult(text: string, encoding: WorkspaceTextEncoding, lossy = false): DecodedWorkspaceText {
  return { text, encoding, lossy: lossy || looksLikeBinaryText(text) }
}

/** 从一个可读的 Blob / Response 里取字节再解码（供 `fetch()` 链路使用）。 */
export async function decodeTextFromBlob(blob: Blob): Promise<DecodedWorkspaceText> {
  return decodeTextBytes(await blob.arrayBuffer())
}

/**
 * 把 `axios` 的 `responseType: 'arraybuffer'` 响应解码成文本。
 *
 * 兼容：标准 ArrayBuffer、某些适配器返回的 `Buffer`/`Uint8Array`、以及被误转成字符串的
 * 响应体。**其它形态一律按不可信处理（空文本 + lossy）**——绝不能把「拿不到内容」当成
 * 「空文件」放行保存（那等于一次保存清空原文件）。
 */
export function decodeAxiosTextData(
  data: ArrayBuffer | ArrayBufferView | string | null | undefined,
): DecodedWorkspaceText {
  if (typeof data === 'string') {
    // 适配器已经解过码（极少见），无法再回头探测编码；但含替换字符就说明已经丢过字节
    return {
      text: data,
      encoding: 'utf-8',
      lossy: data.includes('\uFFFD') || looksLikeBinaryText(data),
    }
  }
  // 无数据（fetch 返回空）与「拿错东西」要分开：后者一律按不可信处理。
  // 统一交给 decodeTextBytes，避免这里再写一套 fail-open 的兜底（空内容 + 允许保存 =
  // 一次保存清空原文件）。
  return decodeTextBytes(data as ArrayBuffer | ArrayBufferView | null | undefined)
}
