export type QuickTooltipIntentSource = "hover" | "focus";

export interface QuickTooltipIntentState<T> {
  visible: boolean;
  activeAnchor: T | null;
  /** 指针当前所在的 quick 按钮 */
  hoveredAnchor: T | null;
  /** 已经过悬停延迟、可以显示气泡的按钮 */
  hoverReadyAnchor: T | null;
  /** 当前键盘聚焦（:focus-visible）的按钮 */
  focusedAnchor: T | null;
  /** 指针是否位于气泡内部（用于滚动时保持气泡） */
  tooltipHovered: boolean;
  /** 最近一次触发来源：悬停与焦点同时存在时由它决定优先级 */
  preferredSource: QuickTooltipIntentSource | null;
}

/**
 * 计算此刻应该显示哪个按钮的气泡。
 *
 * 悬停与键盘焦点各自独立保留：指针移开时若焦点仍在，焦点气泡继续显示；
 * 失焦时若鼠标仍悬停或已在气泡内，悬停气泡继续显示。
 */
export function resolveQuickTooltipAnchor<T>(state: QuickTooltipIntentState<T>): T | null {
  const hoverAnchor =
    (state.visible &&
      state.activeAnchor &&
      (state.tooltipHovered || state.hoveredAnchor === state.activeAnchor)
      ? state.activeAnchor
      : null) ?? state.hoverReadyAnchor;

  if (state.preferredSource === "focus") {
    return state.focusedAnchor ?? hoverAnchor;
  }
  return hoverAnchor ?? state.focusedAnchor;
}
