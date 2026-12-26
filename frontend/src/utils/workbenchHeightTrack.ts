import type { WorkbenchView } from "../types/workbench"

/**
 * 工作台卡片高度的 36px 行轨。
 *
 * 宽度用 12 栏栅格，高度也用同一套栅格语言：20px 行 + 16px 行间距 = 36px 一条行轨。
 * 卡片外框高度取 `36n - 16` 时，正好填满 span n 的网格区域；拖拽吸附到行轨之后，
 * 同一行的底边会自然落到同一条线上，卡片间 16px 的 gap 也会保持不变。
 */

export const WORKBENCH_TRACK_ROW_PX = 20
export const WORKBENCH_TRACK_GAP_PX = 16
export const WORKBENCH_TRACK_STEP_PX = WORKBENCH_TRACK_ROW_PX + WORKBENCH_TRACK_GAP_PX
/** 1 行轨 · 对应 36px；5 行 = 164px，27 行 = 956px（仍在 160~960 的有效区间内）。 */
export const WORKBENCH_TRACK_MIN_ROWS = 5
export const WORKBENCH_TRACK_MAX_ROWS = 27
/** 自动高度没有手动 160px 的最低约束：内容很短时也可以只占一行轨，避免底部大片留白。 */
export const WORKBENCH_TRACK_AUTO_MIN_ROWS = 1

/** 行数 → 卡片外框高度（span n 的完整网格区高度）。 */
export function workbenchTrackHeight(rows: number): number {
  const safeRows = Math.max(1, Math.round(rows))
  return safeRows * WORKBENCH_TRACK_ROW_PX + (safeRows - 1) * WORKBENCH_TRACK_GAP_PX
}

/** 任意外框高度 → 最近的行轨行数（夹在允许范围内）。 */
export function workbenchTrackRows(heightPx: number): number {
  if (!Number.isFinite(heightPx)) return WORKBENCH_TRACK_MIN_ROWS
  const rows = Math.round((heightPx + WORKBENCH_TRACK_GAP_PX) / WORKBENCH_TRACK_STEP_PX)
  return Math.max(WORKBENCH_TRACK_MIN_ROWS, Math.min(WORKBENCH_TRACK_MAX_ROWS, rows))
}

/** 拖拽/读旧值统一过一遍：把高度吸附到最近的 36px 行轨。 */
export function snapWorkbenchHeightToTrack(heightPx: number): number {
  return workbenchTrackHeight(workbenchTrackRows(heightPx))
}

/**
 * 自动高度卡片按内容高度向上取整到完整行轨（不套用手动调高的 27 行上限，
 * 自动内容超过 956px 时也要继续向下铺）。返回值是卡片实际要占的行数。
 */
export function workbenchAutoTrackRows(heightPx: number): number {
  if (!Number.isFinite(heightPx) || heightPx <= 0) return WORKBENCH_TRACK_AUTO_MIN_ROWS
  return Math.max(
    WORKBENCH_TRACK_AUTO_MIN_ROWS,
    Math.ceil((heightPx + WORKBENCH_TRACK_GAP_PX) / WORKBENCH_TRACK_STEP_PX),
  )
}

/**
 * 自动高度卡片为了让外框正好落在行轨上，需要在正文底部补上的余量。
 * 这段 padding 参与外框高度、但不改内容：内容缩小时 padding 会被重新算大，内容长高时变 0。
 */
export function workbenchAutoTrackPadding(heightPx: number): number {
  if (!Number.isFinite(heightPx) || heightPx <= 0) return 0
  return workbenchTrackHeight(workbenchAutoTrackRows(heightPx)) - heightPx
}

/** 服务端读回的旧 `height_px`（12px 步进 / 主体高度时代）在进入界面状态前就归到行轨。 */
export function normalizeWorkbenchHeightViews(views: WorkbenchView[]): WorkbenchView[] {
  let changed = false
  const nextViews = views.map((view) => {
    let viewChanged = false
    const nextWidgets = view.widgets.map((widget) => {
      const raw = widget.height_px
      if (typeof raw !== "number" || !Number.isFinite(raw)) return widget
      const snapped = snapWorkbenchHeightToTrack(raw)
      if (snapped === raw) return widget
      viewChanged = true
      changed = true
      return { ...widget, height_px: snapped }
    })
    return viewChanged ? { ...view, widgets: nextWidgets } : view
  })
  return changed ? nextViews : views
}

/** 当前画布上所有可停靠的底边 y（相对画布顶部），用于拖拽时铺行轨参考线。 */
export function workbenchTrackBoundaries(containerHeightPx: number): number[] {
  const boundaries: number[] = []
  if (!Number.isFinite(containerHeightPx) || containerHeightPx <= 0) return boundaries
  const maxRows = Math.ceil(
    (containerHeightPx + WORKBENCH_TRACK_GAP_PX) / WORKBENCH_TRACK_STEP_PX,
  )
  for (let rows = 1; rows <= maxRows; rows++) {
    const boundary = workbenchTrackHeight(rows)
    if (boundary > containerHeightPx + 0.5) break
    boundaries.push(boundary)
  }
  return boundaries
}

export interface WorkbenchHeightGuideRect {
  id: string
  name: string
  left: number
  right: number
  top: number
  bottom: number
}

export interface WorkbenchHeightGuideSnapshot {
  /** 底边与当前拖拽卡片对齐的其它卡片 id。 */
  alignedIds: string[]
  /** 对齐名牌的完整文案；没有对齐对象时为空串。 */
  alignedLabel: string
  /** 横向有交集、位于当前卡片下方的最近一张卡片的真实间距。 */
  gapPx: number | null
  gapTop: number
  gapLeft: number
}

const HEIGHT_ALIGN_TOLERANCE_PX = 1.25
const HEIGHT_GAP_RULER_MAX_PX = 120

/**
 * 拖拽中的对齐反馈（纯几何，不碰 DOM）：
 * - 底边对齐看全宽行轨，不限同列；
 * - 间距标尺只量横向相交的最近下方卡片；
 * - 1.25px 内算对齐，容忍浏览器亚像素取整。
 */
export function computeWorkbenchHeightGuide(
  active: WorkbenchHeightGuideRect,
  rects: WorkbenchHeightGuideRect[],
): WorkbenchHeightGuideSnapshot {
  const others = rects.filter((rect) => rect.id !== active.id)
  const aligned = others.filter(
    (rect) => Math.abs(rect.bottom - active.bottom) <= HEIGHT_ALIGN_TOLERANCE_PX,
  )

  let alignedLabel = ""
  const singleAligned = aligned[0]
  if (aligned.length === 1 && singleAligned) {
    alignedLabel = `底边对齐 · ${singleAligned.name || "卡片"}`
  } else if (aligned.length > 1) {
    alignedLabel = `底边对齐 · 与 ${aligned.length} 张卡片`
  }

  const below = others
    .filter(
      (rect) =>
        rect.left < active.right - 1 &&
        rect.right > active.left + 1 &&
        rect.top > active.bottom + 0.5,
    )
    .sort((a, b) => a.top - b.top)[0]
  const measuredGap = below ? Math.round(below.top - active.bottom) : null

  return {
    alignedIds: aligned.map((rect) => rect.id),
    alignedLabel,
    // 跨了几张卡的大空洞不是「组件间距」，不画会横跨别的卡片的巨型标尺。
    gapPx:
      measuredGap !== null && measuredGap > 0 && measuredGap < HEIGHT_GAP_RULER_MAX_PX
        ? measuredGap
        : null,
    gapTop: active.bottom,
    gapLeft: Math.min(active.right - 8, active.left + 24),
  }
}
