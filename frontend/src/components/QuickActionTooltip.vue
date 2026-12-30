<template>
  <Teleport to="body">
    <Transition name="quick-action-tooltip">
      <div
        v-if="visible"
        :id="tooltipId"
        ref="tooltipRef"
        class="quick-action-tooltip"
        :data-placement="placement"
        role="tooltip"
        :style="{ left: `${left}px`, top: `${top}px` }"
        @pointerenter="onTooltipPointerEnter"
        @pointerleave="onTooltipPointerLeave"
      >
        <div class="quick-action-tooltip__content">
          <p class="quick-action-tooltip__label">{{ content.label }}</p>
          <div v-if="content.showTarget" class="quick-action-tooltip__target">
            <span class="quick-action-tooltip__kicker">点击后发送</span>
            <p class="quick-action-tooltip__question">{{ content.target }}</p>
          </div>
        </div>
        <span
          class="quick-action-tooltip__arrow"
          :style="{ left: `${arrowLeft}px` }"
          aria-hidden="true"
        ></span>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, useId, watch } from 'vue';
import {
  decodeQuickTarget,
  getQuickActionTooltipContent,
  isQuickHref,
  type QuickActionTooltipContent,
} from '@/utils/quickButtons';
import {
  computeQuickTooltipPlacement,
  isQuickTooltipAnchorVisible,
} from '@/utils/quickTooltipPosition';
import {
  resolveQuickTooltipAnchor,
  type QuickTooltipIntentSource,
} from '@/utils/quickTooltipIntent';

const props = defineProps<{
  /** 当前消息正文的根元素；组件只响应其内部的 quick: 追问链接 */
  root?: HTMLElement | null;
}>();

const SHOW_DELAY_MS = 180;
const HIDE_DELAY_MS = 70;

const tooltipId = `quick-action-tooltip-${useId()}`;
const tooltipRef = ref<HTMLElement | null>(null);
const visible = ref(false);
const content = ref<QuickActionTooltipContent>({ label: '', target: '', showTarget: false });
const placement = ref<'top' | 'bottom'>('top');
const left = ref(0);
const top = ref(0);
const arrowLeft = ref(0);

let activeAnchor: HTMLAnchorElement | null = null;
let hoveredAnchor: HTMLAnchorElement | null = null;
let hoverReadyAnchor: HTMLAnchorElement | null = null;
let focusedAnchor: HTMLAnchorElement | null = null;
let tooltipPointerInside = false;
let preferredSource: QuickTooltipIntentSource | null = null;
let showTimer: number | null = null;
let hideTimer: number | null = null;
let mutationObserver: MutationObserver | null = null;
let visibleListenersAttached = false;
let removeRootListeners: (() => void) | null = null;

function resolveQuickAnchor(target: EventTarget | null): HTMLAnchorElement | null {
  if (!(target instanceof Element)) return null;
  const anchor = target.closest<HTMLAnchorElement>('a[href]');
  if (!anchor) return null;
  if (!isQuickHref(anchor.getAttribute('href'))) return null;
  const root = props.root;
  if (!root || !root.contains(anchor)) return null;
  return anchor;
}

function attachDescribedBy(anchor: HTMLAnchorElement) {
  const current = anchor.getAttribute('aria-describedby');
  const tokens = current ? current.split(/\s+/).filter(Boolean) : [];
  if (!tokens.includes(tooltipId)) {
    tokens.push(tooltipId);
    anchor.setAttribute('aria-describedby', tokens.join(' '));
  }
}

function detachDescribedBy(anchor: HTMLAnchorElement) {
  const current = anchor.getAttribute('aria-describedby');
  if (!current) return;
  const tokens = current.split(/\s+/).filter((token) => token && token !== tooltipId);
  if (tokens.length) anchor.setAttribute('aria-describedby', tokens.join(' '));
  else anchor.removeAttribute('aria-describedby');
}

function clearShowTimer() {
  if (showTimer !== null) {
    window.clearTimeout(showTimer);
    showTimer = null;
  }
}

function clearHideTimer() {
  if (hideTimer !== null) {
    window.clearTimeout(hideTimer);
    hideTimer = null;
  }
}

function desiredTooltipAnchor(): HTMLAnchorElement | null {
  return resolveQuickTooltipAnchor({
    visible: visible.value,
    activeAnchor,
    hoveredAnchor,
    hoverReadyAnchor,
    focusedAnchor,
    tooltipHovered: tooltipPointerInside,
    preferredSource,
  });
}

function positionTooltip() {
  const anchor = activeAnchor;
  const tooltip = tooltipRef.value;
  if (!anchor || !tooltip) return;
  if (!anchor.isConnected || !props.root?.contains(anchor)) {
    dismiss();
    return;
  }

  const rect = anchor.getBoundingClientRect();
  const viewport = { width: window.innerWidth, height: window.innerHeight };
  if (!isQuickTooltipAnchorVisible(rect, viewport)) {
    dismiss();
    return;
  }

  const next = computeQuickTooltipPlacement(
    rect,
    { width: tooltip.offsetWidth, height: tooltip.offsetHeight },
    viewport,
  );
  placement.value = next.placement;
  left.value = next.left;
  top.value = next.top;
  arrowLeft.value = next.arrowLeft;
}

function onKeyDown(event: KeyboardEvent) {
  if (event.key === 'Escape') dismiss();
}

function onScrollOrResize() {
  if (activeAnchor) positionTooltip();
}

function attachVisibleListeners() {
  if (visibleListenersAttached) return;
  visibleListenersAttached = true;
  window.addEventListener('keydown', onKeyDown);
  window.addEventListener('scroll', onScrollOrResize, true);
  window.addEventListener('resize', onScrollOrResize);
  if (props.root) {
    mutationObserver = new MutationObserver(() => {
      if (activeAnchor && (!activeAnchor.isConnected || !props.root?.contains(activeAnchor))) {
        dismiss();
      }
    });
    mutationObserver.observe(props.root, { childList: true, subtree: true });
  }
}

function detachVisibleListeners() {
  if (!visibleListenersAttached) return;
  visibleListenersAttached = false;
  window.removeEventListener('keydown', onKeyDown);
  window.removeEventListener('scroll', onScrollOrResize, true);
  window.removeEventListener('resize', onScrollOrResize);
  mutationObserver?.disconnect();
  mutationObserver = null;
}

function hideTooltipNow() {
  clearHideTimer();
  if (activeAnchor) {
    detachDescribedBy(activeAnchor);
    activeAnchor = null;
  }
  visible.value = false;
  tooltipPointerInside = false;
  detachVisibleListeners();
}

function dismiss() {
  clearShowTimer();
  hoveredAnchor = null;
  hoverReadyAnchor = null;
  focusedAnchor = null;
  tooltipPointerInside = false;
  preferredSource = null;
  hideTooltipNow();
}

function show(anchor: HTMLAnchorElement) {
  clearHideTimer();

  const href = anchor.getAttribute('href') || '';
  const nextContent = getQuickActionTooltipContent(anchor.textContent || '', decodeQuickTarget(href));
  if (!nextContent.label) {
    dismiss();
    return;
  }

  if (activeAnchor && activeAnchor !== anchor) detachDescribedBy(activeAnchor);
  activeAnchor = anchor;
  content.value = nextContent;
  attachDescribedBy(anchor);
  visible.value = true;
  attachVisibleListeners();
  void nextTick().then(() => {
    if (activeAnchor === anchor) positionTooltip();
  });
}

function scheduleHide() {
  if (!visible.value) return;
  clearHideTimer();
  hideTimer = window.setTimeout(() => {
    hideTimer = null;
    if (desiredTooltipAnchor()) return;
    hideTooltipNow();
  }, HIDE_DELAY_MS);
}

function syncTooltip() {
  const desired = desiredTooltipAnchor();
  if (!desired) {
    scheduleHide();
    return;
  }
  clearHideTimer();
  if (visible.value && activeAnchor === desired) return;
  show(desired);
}

function onTooltipPointerEnter() {
  tooltipPointerInside = true;
  clearHideTimer();
  syncTooltip();
}

function onTooltipPointerLeave() {
  tooltipPointerInside = false;
  syncTooltip();
}

function onPointerOver(event: PointerEvent) {
  if (event.pointerType !== 'mouse') return;
  const anchor = resolveQuickAnchor(event.target);
  if (!anchor) return;

  clearHideTimer();
  if (hoveredAnchor === anchor) return;
  hoveredAnchor = anchor;

  if ((visible.value && activeAnchor === anchor) || hoverReadyAnchor === anchor) {
    clearShowTimer();
    hoverReadyAnchor = anchor;
    preferredSource = 'hover';
    syncTooltip();
    return;
  }

  clearShowTimer();
  showTimer = window.setTimeout(() => {
    showTimer = null;
    if (hoveredAnchor !== anchor) return;
    hoverReadyAnchor = anchor;
    preferredSource = 'hover';
    syncTooltip();
  }, SHOW_DELAY_MS);
}

function onPointerOut(event: PointerEvent) {
  const anchor = resolveQuickAnchor(event.target);
  if (!anchor || hoveredAnchor !== anchor) return;
  const related = event.relatedTarget;
  if (related instanceof Node && anchor.contains(related)) return;

  hoveredAnchor = null;
  clearShowTimer();
  if (hoverReadyAnchor === anchor) hoverReadyAnchor = null;
  syncTooltip();
}

function onFocusIn(event: FocusEvent) {
  const anchor = resolveQuickAnchor(event.target);
  if (!anchor) return;
  if (!anchor.matches(':focus-visible')) return;

  focusedAnchor = anchor;
  preferredSource = 'focus';
  clearHideTimer();
  syncTooltip();
}

function onFocusOut(event: FocusEvent) {
  const anchor = resolveQuickAnchor(event.target);
  if (!anchor) return;
  const related = event.relatedTarget;
  if (related instanceof Node && anchor.contains(related)) return;

  if (focusedAnchor === anchor) focusedAnchor = null;
  syncTooltip();
}

function onRootClick() {
  dismiss();
}

function attachRootListeners(root: HTMLElement) {
  root.addEventListener('pointerover', onPointerOver);
  root.addEventListener('pointerout', onPointerOut);
  root.addEventListener('focusin', onFocusIn);
  root.addEventListener('focusout', onFocusOut);
  root.addEventListener('click', onRootClick, true);
  removeRootListeners = () => {
    root.removeEventListener('pointerover', onPointerOver);
    root.removeEventListener('pointerout', onPointerOut);
    root.removeEventListener('focusin', onFocusIn);
    root.removeEventListener('focusout', onFocusOut);
    root.removeEventListener('click', onRootClick, true);
  };
}

watch(
  () => props.root,
  (root) => {
    dismiss();
    removeRootListeners?.();
    removeRootListeners = null;
    if (root) attachRootListeners(root);
  },
  { immediate: true },
);

onBeforeUnmount(() => {
  dismiss();
  removeRootListeners?.();
  removeRootListeners = null;
});
</script>

<style scoped>
.quick-action-tooltip {
  --quick-action-tooltip-bg: #0e1728;
  --quick-action-tooltip-border: rgba(255, 255, 255, 0.1);

  position: fixed;
  z-index: 9999;
  width: max-content;
  max-width: 340px;
  box-sizing: border-box;
  padding: 11px 13px;
  border: 1px solid var(--quick-action-tooltip-border);
  border-radius: 12px;
  background: var(--quick-action-tooltip-bg);
  color: #f8fafc;
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.06),
    0 20px 46px -16px rgba(6, 12, 24, 0.6),
    0 4px 12px rgba(6, 12, 24, 0.2);
  font-family: inherit;
  font-size: 12.5px;
  font-weight: 400;
  line-height: 1.6;
  text-align: left;
  pointer-events: auto;
  overflow-wrap: anywhere;
  will-change: transform, opacity;
}

/* 覆盖气泡与按钮之间的 10px 空隙，鼠标移入气泡滚动时不会被判为离开 */
.quick-action-tooltip::before {
  content: "";
  position: absolute;
  left: 0;
  right: 0;
  height: 10px;
  pointer-events: auto;
}

.quick-action-tooltip[data-placement="top"]::before {
  bottom: -10px;
}

.quick-action-tooltip[data-placement="bottom"]::before {
  top: -10px;
}

:global(.dark .quick-action-tooltip) {
  --quick-action-tooltip-bg: #1c2839;
  --quick-action-tooltip-border: rgba(255, 255, 255, 0.16);
}

.quick-action-tooltip__content {
  max-height: calc(100vh - 48px);
  max-height: calc(100dvh - 48px);
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-width: thin;
  scrollbar-color: rgba(148, 163, 184, 0.45) transparent;
}

.quick-action-tooltip__content::-webkit-scrollbar {
  width: 6px;
}

.quick-action-tooltip__content::-webkit-scrollbar-track {
  background: transparent;
}

.quick-action-tooltip__content::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: rgba(148, 163, 184, 0.45);
}

.quick-action-tooltip__label {
  margin: 0;
  color: #ffffff;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.55;
  letter-spacing: 0.005em;
}

.quick-action-tooltip__target {
  margin-top: 9px;
  padding-top: 8px;
  border-top: 1px solid rgba(255, 255, 255, 0.1);
}

.quick-action-tooltip__kicker {
  display: block;
  color: rgba(181, 212, 255, 0.72);
  font-size: 10.5px;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: 0.02em;
}

.quick-action-tooltip__question {
  margin: 3px 0 0;
  color: rgba(226, 232, 240, 0.86);
  font-size: 12px;
  line-height: 1.6;
}

.quick-action-tooltip__arrow {
  position: absolute;
  width: 10px;
  height: 10px;
  box-sizing: border-box;
  background: var(--quick-action-tooltip-bg);
  transform: translateX(-50%) rotate(45deg);
  pointer-events: none;
}

.quick-action-tooltip[data-placement="top"] .quick-action-tooltip__arrow {
  bottom: -5.5px;
  border-right: 1px solid var(--quick-action-tooltip-border);
  border-bottom: 1px solid var(--quick-action-tooltip-border);
}

.quick-action-tooltip[data-placement="bottom"] .quick-action-tooltip__arrow {
  top: -5.5px;
  border-top: 1px solid var(--quick-action-tooltip-border);
  border-left: 1px solid var(--quick-action-tooltip-border);
}

.quick-action-tooltip-enter-active,
.quick-action-tooltip-leave-active {
  transition:
    opacity 0.13s ease,
    transform 0.16s cubic-bezier(0.2, 0.8, 0.2, 1);
}

.quick-action-tooltip-enter-from,
.quick-action-tooltip-leave-to {
  opacity: 0;
}

.quick-action-tooltip[data-placement="top"] {
  transform-origin: center bottom;
}

.quick-action-tooltip[data-placement="bottom"] {
  transform-origin: center top;
}

.quick-action-tooltip[data-placement="top"].quick-action-tooltip-enter-from,
.quick-action-tooltip[data-placement="top"].quick-action-tooltip-leave-to {
  transform: translateY(5px) scale(0.98);
}

.quick-action-tooltip[data-placement="bottom"].quick-action-tooltip-enter-from,
.quick-action-tooltip[data-placement="bottom"].quick-action-tooltip-leave-to {
  transform: translateY(-5px) scale(0.98);
}

@media (max-width: 380px) {
  .quick-action-tooltip {
    max-width: calc(100vw - 24px);
  }
}

@media (prefers-reduced-motion: reduce) {
  .quick-action-tooltip-enter-active,
  .quick-action-tooltip-leave-active {
    transition-duration: 0.001ms;
  }
}
</style>
