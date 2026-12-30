export interface QuickTooltipAnchorRect {
  top: number;
  bottom: number;
  left: number;
  right: number;
}

export interface QuickTooltipSize {
  width: number;
  height: number;
}

export interface QuickTooltipViewport {
  width: number;
  height: number;
}

export interface QuickTooltipPlacement {
  placement: "top" | "bottom";
  left: number;
  top: number;
  arrowLeft: number;
}

const EDGE = 12;
const GAP = 10;
const ARROW_INSET = 16;

/** 触发器完全离开视口后不显示气泡（滚动时尤其需要）。 */
export function isQuickTooltipAnchorVisible(
  anchor: QuickTooltipAnchorRect,
  viewport: QuickTooltipViewport,
): boolean {
  return (
    anchor.bottom > 0 &&
    anchor.top < viewport.height &&
    anchor.right > 0 &&
    anchor.left < viewport.width
  );
}

/**
 * 计算气泡位置：默认在按钮上方，放不下就翻到下方；水平夹在视口内，
 * 箭头跟随按钮中心并限制在气泡边缘以内。
 */
export function computeQuickTooltipPlacement(
  anchor: QuickTooltipAnchorRect,
  tooltip: QuickTooltipSize,
  viewport: QuickTooltipViewport,
): QuickTooltipPlacement {
  const center = anchor.left + (anchor.right - anchor.left) / 2;
  const spaceAbove = anchor.top - EDGE;
  const spaceBelow = viewport.height - anchor.bottom - EDGE;

  let placement: "top" | "bottom" = "top";
  if (spaceAbove < tooltip.height + GAP && (spaceBelow >= tooltip.height + GAP || spaceBelow > spaceAbove)) {
    placement = "bottom";
  }

  const maxLeft = Math.max(EDGE, viewport.width - EDGE - tooltip.width);
  const left = Math.max(EDGE, Math.min(center - tooltip.width / 2, maxLeft));
  const rawTop = placement === "top" ? anchor.top - GAP - tooltip.height : anchor.bottom + GAP;
  const maxTop = Math.max(EDGE, viewport.height - EDGE - tooltip.height);
  const top = Math.max(EDGE, Math.min(rawTop, maxTop));
  const maxArrowLeft = Math.max(ARROW_INSET, tooltip.width - ARROW_INSET);
  const arrowLeft = Math.max(ARROW_INSET, Math.min(center - left, maxArrowLeft));

  return {
    placement,
    left: Math.round(left),
    top: Math.round(top),
    arrowLeft: Math.round(arrowLeft),
  };
}
