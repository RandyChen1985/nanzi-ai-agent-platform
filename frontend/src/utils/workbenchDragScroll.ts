/**
 * 工作台拖高把手跑到视口上下边缘时，自动滚动所在滚动容器的速度（px/帧）。
 * 返回正数向下滚、负数向上滚、0 表示不在边缘滚动区。
 */
export const WORKBENCH_DRAG_SCROLL_EDGE_PX = 72
export const WORKBENCH_DRAG_SCROLL_MAX_STEP_PX = 18

export function workbenchDragScrollSpeed(
  pointerY: number,
  viewportTop: number,
  viewportBottom: number,
  edgePx: number = WORKBENCH_DRAG_SCROLL_EDGE_PX,
  maxStepPx: number = WORKBENCH_DRAG_SCROLL_MAX_STEP_PX,
): number {
  if (
    !Number.isFinite(pointerY) ||
    !Number.isFinite(viewportTop) ||
    !Number.isFinite(viewportBottom) ||
    !Number.isFinite(edgePx) ||
    !Number.isFinite(maxStepPx)
  ) {
    return 0
  }
  const height = viewportBottom - viewportTop
  if (height <= 0 || maxStepPx <= 0) return 0

  const edge = Math.max(1, Math.min(edgePx, height / 2))
  if (pointerY < viewportTop + edge) {
    const depth = viewportTop + edge - pointerY
    return -Math.max(1, Math.min(maxStepPx, Math.ceil((depth / edge) * maxStepPx)))
  }
  if (pointerY > viewportBottom - edge) {
    const depth = pointerY - (viewportBottom - edge)
    return Math.max(1, Math.min(maxStepPx, Math.ceil((depth / edge) * maxStepPx)))
  }
  return 0
}
