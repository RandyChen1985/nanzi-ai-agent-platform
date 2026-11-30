/**
 * iPhone 桌面图标（Apple touch icon）合成工具。
 *
 * 为什么必须在浏览器里合成：
 * 1. iOS 会给桌面图标自己套圆角、并在外层垫黑底，所以必须交一张「满版不透明」的 180×180
 *    方图——直接把带透明底的 favicon 丢过去，桌面上就是四个黑角；
 * 2. 合成要渲染用户上传的原图，可能是 SVG，后端要渲染 SVG 就得引 cairosvg/Pillow 和系统库，
 *    而浏览器天生会渲染 SVG，于是这一层放在前端零依赖。
 *
 * 参数（缩放 / 背景）由后端存在 `branding.apple_touch_icon` 配置里，这里只负责按参数画图。
 */

export type AppleTouchBackground = 'gradient' | 'white' | 'black' | 'cover' | 'custom'

export interface AppleTouchIconParams {
  /** 内容占画布的比例，0.5 ~ 1.0；`cover` 模式忽略该值 */
  scale: number
  background: AppleTouchBackground
  /** 自定义背景：主色 */
  color1: string
  /** 自定义背景：次色（仅 gradient 为 true 时参与渐变） */
  color2: string
  /** 自定义背景是否用双色渐变 */
  gradient: boolean
}

export const APPLE_TOUCH_ICON_SIZE = 180

/** 默认参数与后端 `DEFAULT_APPLE_TOUCH_PARAMS` 保持一致 */
export const DEFAULT_APPLE_TOUCH_PARAMS: AppleTouchIconParams = {
  scale: 0.72,
  background: 'gradient',
  color1: '#4c4ce6',
  color2: '#4464ee',
  gradient: true,
}

export const APPLE_TOUCH_BACKGROUND_OPTIONS: { value: AppleTouchBackground; label: string }[] = [
  { value: 'gradient', label: '品牌渐变' },
  { value: 'white', label: '纯白' },
  { value: 'black', label: '纯黑' },
  { value: 'cover', label: '原图铺满' },
  { value: 'custom', label: '自定义' },
]

const BRAND_GRADIENT = ['#4c4ce6', '#4464ee'] as const
/** 源图不透明像素占比高于这条线就认为它自带整块底板，`gradient/white/black` 下按铺满处理 */
export const APPLE_TOUCH_FULL_BLEED_RATIO = 0.55

export interface AppleTouchImageMetrics {
  /** 不透明像素占比（0~1）；取不到像素（如无内嵌尺寸的 SVG）时为 0 */
  coverage: number
  /** 不透明像素平均亮度（0~255）；用于判断「白底 + 白 logo」这类对比度问题 */
  brightness: number
}

function toHex(value: string, fallback: string): string {
  return /^#[0-9a-fA-F]{6}$/.test(value || '') ? value : fallback
}

function normalizeParams(params?: Partial<AppleTouchIconParams> | null): AppleTouchIconParams {
  const raw = params || {}
  const scale = Number(raw.scale)
  return {
    scale: Number.isFinite(scale) ? Math.min(1, Math.max(0.5, scale)) : DEFAULT_APPLE_TOUCH_PARAMS.scale,
    background: APPLE_TOUCH_BACKGROUND_OPTIONS.some((option) => option.value === raw.background)
      ? (raw.background as AppleTouchBackground)
      : DEFAULT_APPLE_TOUCH_PARAMS.background,
    color1: toHex(String(raw.color1 || ''), DEFAULT_APPLE_TOUCH_PARAMS.color1),
    color2: toHex(String(raw.color2 || ''), DEFAULT_APPLE_TOUCH_PARAMS.color2),
    gradient: raw.gradient === undefined ? DEFAULT_APPLE_TOUCH_PARAMS.gradient : Boolean(raw.gradient),
  }
}

function loadImage(src: string): Promise<HTMLImageElement | null> {
  return new Promise((resolve) => {
    const element = new Image()
    element.onload = () => resolve(element)
    element.onerror = () => resolve(null)
    element.src = src
  })
}

/**
 * 采样源图：算出不透明覆盖率和平均亮度。
 *
 * 缩到 64×64 采样即可，没必要按原尺寸逐像素；跨源污染或取不到像素时返回 0，
 * 由调用方走保守策略（不判满版、不做对比度告警）。
 */
export function measureImage(image: HTMLImageElement, probeSize = 64): AppleTouchImageMetrics {
  try {
    const probe = document.createElement('canvas')
    probe.width = probeSize
    probe.height = probeSize
    const ctx = probe.getContext('2d')
    if (!ctx) return { coverage: 0, brightness: 0 }
    ctx.drawImage(image, 0, 0, probeSize, probeSize)
    const { data } = ctx.getImageData(0, 0, probeSize, probeSize)
    let opaque = 0
    let brightnessSum = 0
    for (let index = 0; index < data.length; index += 4) {
      if ((data[index + 3] ?? 0) <= 200) continue
      opaque += 1
      brightnessSum += 0.299 * (data[index] ?? 0) + 0.587 * (data[index + 1] ?? 0) + 0.114 * (data[index + 2] ?? 0)
    }
    return {
      coverage: opaque / (probeSize * probeSize),
      brightness: opaque > 0 ? brightnessSum / opaque : 0,
    }
  } catch {
    return { coverage: 0, brightness: 0 }
  }
}

function applyBackground(ctx: CanvasRenderingContext2D, size: number, params: AppleTouchIconParams): void {
  if (params.background === 'white') {
    ctx.fillStyle = '#ffffff'
    ctx.fillRect(0, 0, size, size)
    return
  }
  if (params.background === 'black') {
    ctx.fillStyle = '#000000'
    ctx.fillRect(0, 0, size, size)
    return
  }
  const gradient = ctx.createLinearGradient(0, 0, size, size)
  if (params.background === 'custom') {
    gradient.addColorStop(0, params.color1)
    gradient.addColorStop(1, params.gradient ? params.color2 : params.color1)
  } else {
    gradient.addColorStop(0, BRAND_GRADIENT[0])
    gradient.addColorStop(1, BRAND_GRADIENT[1])
  }
  ctx.fillStyle = gradient
  ctx.fillRect(0, 0, size, size)
}

/**
 * 把品牌图合成到一块 180×180 的离屏 canvas（满版不透明）。
 *
 * 预览直接画这块 canvas 即可：`buildAppleTouchIconBlob` 只在真正要上传 PNG 时用。
 * 早先的写法是「每次预览都 toBlob → objectURL → 再解码」，拖滑块时每帧白做一次 PNG 编码+解码。
 */
export async function buildAppleTouchIconCanvas(
  source: Blob | string,
  params?: Partial<AppleTouchIconParams> | null,
): Promise<HTMLCanvasElement | null> {
  if (typeof document === 'undefined') return null
  const normalized = normalizeParams(params)
  const objectUrl = typeof source === 'string' ? '' : URL.createObjectURL(source)
  try {
    const image = await loadImage(typeof source === 'string' ? source : objectUrl)
    if (!image) return null

    const canvas = document.createElement('canvas')
    canvas.width = APPLE_TOUCH_ICON_SIZE
    canvas.height = APPLE_TOUCH_ICON_SIZE
    const ctx = canvas.getContext('2d')
    if (!ctx) return null

    applyBackground(ctx, APPLE_TOUCH_ICON_SIZE, normalized)

    const naturalWidth = image.naturalWidth || image.width || 0
    const naturalHeight = image.naturalHeight || image.height || 0
    const metrics = measureImage(image)
    // 自带底板的整图（覆盖率高的方图）：铺满，避免「渐变底 + 内缩的一张带底图标」叠出双层边；
    // 「原图铺满」是显式选择，同样走 cover。
    const fullBleed = normalized.background === 'cover' || metrics.coverage >= APPLE_TOUCH_FULL_BLEED_RATIO
    const box = APPLE_TOUCH_ICON_SIZE * normalized.scale
    const scale = naturalWidth > 0 && naturalHeight > 0
      ? (fullBleed
        ? Math.max(APPLE_TOUCH_ICON_SIZE / naturalWidth, APPLE_TOUCH_ICON_SIZE / naturalHeight)
        : Math.min(box / naturalWidth, box / naturalHeight))
      : 1
    const drawWidth = naturalWidth > 0 ? naturalWidth * scale : box
    const drawHeight = naturalHeight > 0 ? naturalHeight * scale : box
    ctx.drawImage(
      image,
      (APPLE_TOUCH_ICON_SIZE - drawWidth) / 2,
      (APPLE_TOUCH_ICON_SIZE - drawHeight) / 2,
      drawWidth,
      drawHeight,
    )
    return canvas
  } catch {
    return null
  } finally {
    if (objectUrl) URL.revokeObjectURL(objectUrl)
  }
}

/**
 * 把品牌图合成为 iOS 桌面图标（180×180 满版不透明 PNG）。
 *
 * @param source 原图（上传中的 Blob/File，或已经上传好的图标 URL）
 * @returns 合成结果；源图加载失败时返回 null（调用方据此提示「沿用默认图标」）
 */
export async function buildAppleTouchIconBlob(
  source: Blob | string,
  params?: Partial<AppleTouchIconParams> | null,
): Promise<Blob | null> {
  const canvas = await buildAppleTouchIconCanvas(source, params)
  if (!canvas) return null
  return await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/png'))
}

/** 把合成好的 canvas 铺到任意尺寸的预览 canvas 上（等比缩放由目标尺寸决定） */
export function paintIconToCanvas(
  target: HTMLCanvasElement | null,
  source: HTMLCanvasElement | null,
): void {
  if (!target || !source) return
  const ctx = target.getContext('2d')
  if (!ctx) return
  ctx.clearRect(0, 0, target.width, target.height)
  ctx.drawImage(source, 0, 0, target.width, target.height)
}

/**
 * 从原图里取一个有代表性的品牌色（供「从原图取色」用）。
 *
 * 跳过透明与近白像素：白色 logo 取出来是白色，做背景等于没取；全部偏白时返回 null，
 * 由调用方提示「手动选个深色底」而不是静默给一个没用的值。
 */
export async function pickDominantColor(source: Blob | string): Promise<string | null> {
  if (typeof document === 'undefined') return null
  const objectUrl = typeof source === 'string' ? '' : URL.createObjectURL(source)
  try {
    const image = await loadImage(typeof source === 'string' ? source : objectUrl)
    if (!image) return null
    const size = 64
    const probe = document.createElement('canvas')
    probe.width = size
    probe.height = size
    const ctx = probe.getContext('2d')
    if (!ctx) return null
    ctx.drawImage(image, 0, 0, size, size)
    const { data } = ctx.getImageData(0, 0, size, size)
    let red = 0
    let green = 0
    let blue = 0
    let count = 0
    for (let index = 0; index < data.length; index += 4) {
      const alpha = data[index + 3] ?? 0
      const sum = (data[index] ?? 0) + (data[index + 1] ?? 0) + (data[index + 2] ?? 0)
      if (alpha <= 200 || sum >= 600) continue
      red += data[index] ?? 0
      green += data[index + 1] ?? 0
      blue += data[index + 2] ?? 0
      count += 1
    }
    if (count === 0) return null
    return '#' + [red, green, blue]
      .map((value) => Math.round(value / count).toString(16).padStart(2, '0'))
      .join('')
  } catch {
    return null
  } finally {
    if (objectUrl) URL.revokeObjectURL(objectUrl)
  }
}

/** 一次解码算出原图的覆盖率与亮度（预览的「满版判定」与「白底对比度告警」共用） */
export async function measureSourceMetrics(
  source: Blob | string,
): Promise<AppleTouchImageMetrics> {
  if (typeof document === 'undefined') return { coverage: 0, brightness: 0 }
  const objectUrl = typeof source === 'string' ? '' : URL.createObjectURL(source)
  try {
    const image = await loadImage(typeof source === 'string' ? source : objectUrl)
    return image ? measureImage(image) : { coverage: 0, brightness: 0 }
  } finally {
    if (objectUrl) URL.revokeObjectURL(objectUrl)
  }
}
