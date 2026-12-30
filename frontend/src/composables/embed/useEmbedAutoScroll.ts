import { computed, nextTick, onUnmounted, ref, watch, type Ref } from "vue";
import type { Message } from "@/types/embedChat";

/**
 * 消息条数达到该阈值才显示定位浮标。
 *
 * 取 8 条（约 4 轮问答）：更短的会话一屏基本看得完，浮标只会挤占空间。
 * 同时还要满足 canScrollMessages，两个条件缺一不可。
 */
const SCROLL_ANCHOR_MIN_MESSAGES = 8;
/** 判定「在顶 / 在底 / 可滚动」的容差，吸收亚像素与滚动回弹。 */
const SCROLL_ANCHOR_EPSILON_PX = 4;
/**
 * 用户停手后浮标再撑这么久就淡出。
 *
 * 取 1.2s：够把手从滚轮移到按钮上，又不会让浮标长期占着屏幕——
 * 不滚动的时候页面应该是干净的。
 */
const SCROLL_ANCHOR_IDLE_HIDE_MS = 1200;
/** 程序滚底的保护窗口：要盖住 settleScrollToBottom 的 6 帧（约 100ms），留足余量 */
const PROGRAMMATIC_SCROLL_GUARD_MS = 400;
const USER_SCROLL_INTENT_MS = 300;
const BOTTOM_THRESHOLD_PX = 80;
const SCROLL_INTENT_KEY_CODES = new Set([
  "ArrowUp",
  "ArrowDown",
  "PageUp",
  "PageDown",
  "Home",
  "End",
  " ",
]);

export interface UseEmbedAutoScrollOptions {
  messages: Ref<Message[]>;
  isProcessing: Ref<boolean>;
  getHasMoreHistory: () => boolean;
  getIsLoadingHistory: () => boolean;
  onLoadMoreHistory: () => void;
}

export function useEmbedAutoScroll(options: UseEmbedAutoScrollOptions) {
  const messagesContainer = ref<HTMLDivElement | null>(null);
  // Scroll State
  const isAtBottom = ref(true);
  /** 是否停在消息区最顶部，决定「第一条」浮标要不要露出来。 */
  const isAtTop = ref(true);
  /** 消息区当前是否真的能滚动：条数够了但内容不足一屏时，浮标点了也没效果。 */
  const canScrollMessages = ref(false);
  /** 用户刚滚动过（或正停在浮标上），浮标才露面。 */
  const isScrollingMessages = ref(false);
  /** 鼠标停在浮标上时不淡出，否则刚要点击按钮就没了。 */
  const scrollAnchorHovered = ref(false);
  let scrollAnchorIdleTimer: number | null = null;
  const showNewMessageHint = ref(false);
  const autoScrollEnabled = ref(true);
  /** 程序滚底后的短时间内忽略 handleScroll 的「误判为手动上滚」，避免关掉 autoScroll（smooth 中间帧会触发） */
  const programmaticScrollUntil = ref(0);

  /**
   * 用户「主动滚动」的意图窗口。
   *
   * `scroll` 事件分不清是用户滚的还是布局挤出来的：流式输出时内容不断变高，
   * 浏览器默认开启滚动锚定（overflow-anchor: auto）会自行调整 scrollTop 并派发
   * scroll 事件，此时 scrollHeight 刚变大、scrollTop 还没跟上，`atBottom` 算出来
   * 是 false——用户手指没动，autoScrollEnabled 却被关掉，之后再也不自动跟底，
   * 只剩一个「查看最新消息」。
   *
   * 因此只有真实输入（滚轮 / 触摸 / 翻页键）之后的一小段时间内，才允许关掉跟底。
   */
  let userScrollIntentUntil = 0;
  const markUserScrollIntent = () => {
    userScrollIntentUntil = Date.now() + USER_SCROLL_INTENT_MS;
  };
  const handleScrollIntentKey = (e: KeyboardEvent) => {
    if (SCROLL_INTENT_KEY_CODES.has(e.key)) markUserScrollIntent();
  };

  /**
   * `content-visibility: auto` 会让离屏消息先按 contain-intrinsic-size 估算高度，于是首次
   * `scrollTop = scrollHeight` 只滚到「估算出来的底部」——历史越长，离真实底部越远；等元素
   * 进入视口被真正渲染，scrollHeight 才会变大。这里在随后几帧里继续贴底，只在**强制贴底**
   * （打开会话 / 发送 / 切会话）时使用。
   *
   * 流式增量绝不能走这条链：委派时高度每帧都在长，`height !== lastHeight` 恒真，12 帧
   * 会全部跑满，而每帧都要读一次 `scrollHeight`——等于把每次贴底的强制布局放大成十几倍，
   * 叠加 scroll 事件里的读取就是主线程被打满的直接原因（Chrome「页面无响应」）。
   */
  const settleScrollToBottom = (
    el: HTMLDivElement,
    attempt = 0,
    lastHeight = -1,
    lastTop = -1
  ) => {
    if (attempt >= 6 || messagesContainer.value !== el) return;
    requestAnimationFrame(() => {
      if (messagesContainer.value !== el) return;
      // 空会话渲染的是欢迎页，没有「最新消息」可贴底；残留的补帧链不能把它拉回底部。
      if (options.messages.value.length === 0) return;
      if (attempt > 0 && lastTop >= 0 && el.scrollTop < lastTop - BOTTOM_THRESHOLD_PX) return;
      const height = el.scrollHeight;
      el.scrollTop = height;
      if (height !== lastHeight) {
        settleScrollToBottom(el, attempt + 1, height, el.scrollTop);
      }
    });
  };

  const runScrollToBottom = (force: boolean) => {
    const el = messagesContainer.value;
    if (!el) return;
    // 空会话（欢迎页）没有「最新消息」可贴底。移动端欢迎页比一屏高，首屏贴底会把
    // 问候语与首页入口推到屏外，只剩最下面的卡片。新建会话应停在顶部，先看到首页信息。
    // 设置保护窗口：滚顶触发的 scroll 事件不能被当成用户滚到顶去加载更早历史。
    if (options.messages.value.length === 0) {
      autoScrollEnabled.value = true;
      showNewMessageHint.value = false;
      programmaticScrollUntil.value = Date.now() + PROGRAMMATIC_SCROLL_GUARD_MS;
      el.scrollTop = 0;
      return;
    }
    if (force) {
      autoScrollEnabled.value = true;
      showNewMessageHint.value = false;
    }
    const { scrollHeight, clientHeight, scrollTop } = el;
    const maxScroll = Math.max(0, scrollHeight - clientHeight);
    const isNearBottom = maxScroll - scrollTop <= BOTTOM_THRESHOLD_PX;
    if (force || isNearBottom || autoScrollEnabled.value) {
      programmaticScrollUntil.value = Date.now() + PROGRAMMATIC_SCROLL_GUARD_MS;
      el.scrollTop = scrollHeight;
      showNewMessageHint.value = false;
      // 流式跟底只做这一次；下一帧有新内容时会再调进来，不需要链式补帧。
      if (force) settleScrollToBottom(el);
    } else {
      showNewMessageHint.value = true;
    }
  };

  /**
   * 流循环里每个 SSE 事件都会调它，原先逐条 `nextTick` + 读 `scrollHeight`：委派场景
   * 单轮上千条事件 → 上千次强制同步布局。合并成「一帧最多贴一次」，force 会向上合并
   * （任一调用要求强制，就按强制执行）。
   */
  let scrollToBottomFrame: number | null = null;
  let scrollToBottomForcePending = false;

  const scrollToBottom = (force = false) => {
    scrollToBottomForcePending = scrollToBottomForcePending || force;
    if (scrollToBottomFrame !== null) return;
    scrollToBottomFrame = requestAnimationFrame(() => {
      scrollToBottomFrame = null;
      const pendingForce = scrollToBottomForcePending;
      scrollToBottomForcePending = false;
      nextTick(() => runScrollToBottom(pendingForce));
    });
  };

  /**
   * 首屏贴底：历史落地与骨架撤掉后各做一次。
   *
   * 骨架占位期间消息区还没真正排版，只贴一次会在骨架撤掉的瞬间失效；两次都走强制，
   * 因为此刻用户还没看过内容，不存在「打断手动浏览」的问题。
   */
  const settleInitialScroll = () => {
    nextTick(() => scrollToBottom(true));
  };

  /** 重新开始「停手后淡出」的倒计时；悬停期间不会被清掉。 */
  const scheduleScrollAnchorHide = () => {
    if (scrollAnchorIdleTimer !== null) window.clearTimeout(scrollAnchorIdleTimer);
    scrollAnchorIdleTimer = window.setTimeout(() => {
      scrollAnchorIdleTimer = null;
      if (scrollAnchorHovered.value) return;
      isScrollingMessages.value = false;
    }, SCROLL_ANCHOR_IDLE_HIDE_MS);
  };

  /**
   * 点亮浮标。
   *
   * 只由「用户真实的滚动意图」调用（滚轮 / 触摸 / 指针 / 翻页键）——流式输出时的
   * 自动跟底同样是 scroll 事件，若一并算进来，浮标会在整个生成过程中一直挂着，
   * 与「不滚动就不显示」相悖。
   */
  const markScrollAnchorActivity = () => {
    isScrollingMessages.value = true;
    scheduleScrollAnchorHide();
  };

  onUnmounted(() => {
    if (scrollToBottomFrame !== null) {
      cancelAnimationFrame(scrollToBottomFrame);
      scrollToBottomFrame = null;
      scrollToBottomForcePending = false;
    }
    if (scrollAnchorIdleTimer !== null) {
      window.clearTimeout(scrollAnchorIdleTimer);
      scrollAnchorIdleTimer = null;
    }
  });

  /** 鼠标进入时暂停淡出倒计时，离开后重新计时。 */
  const handleScrollAnchorHover = (hovered: boolean) => {
    scrollAnchorHovered.value = hovered;
    if (hovered) {
      if (scrollAnchorIdleTimer !== null) {
        window.clearTimeout(scrollAnchorIdleTimer);
        scrollAnchorIdleTimer = null;
      }
      return;
    }
    scheduleScrollAnchorHide();
  };

  /**
   * 刷新定位浮标的显示条件。
   *
   * 单独抽出来是因为它有两个调用点：滚动事件，以及消息条数变化——新消息进来时
   * 内容可能刚变得可滚动，但用户没滚过，scroll 事件不会来。
   */
  const syncScrollAnchorState = (el?: HTMLDivElement | null) => {
    const target = el ?? messagesContainer.value;
    if (!target) return;
    isAtTop.value = target.scrollTop <= SCROLL_ANCHOR_EPSILON_PX;
    canScrollMessages.value = target.scrollHeight - target.clientHeight > SCROLL_ANCHOR_EPSILON_PX;
  };

  /** 跳到当前已加载的第一条消息。若还有更早历史，滚到顶会继续向上加载。 */
  const jumpToFirstMessage = () => {
    const el = messagesContainer.value;
    if (!el) return;
    markUserScrollIntent();
    el.scrollTo({ top: 0, behavior: "smooth" });
  };

  /**
   * 跳到最后一条消息。
   *
   * 这里不能复用 `scrollToBottom`：它是流式跟底用的，逐帧直接写 `scrollTop`
   * （`el.scrollTop = scrollHeight`），视觉上是瞬移。用户手动点导航时应该看到
   * 滚动过程，所以单独走 smooth，滚到底之后 `handleScroll` 照样会恢复贴底状态。
   */
  const jumpToLastMessage = () => {
    const el = messagesContainer.value;
    if (!el) return;
    markUserScrollIntent();
    el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  };

  // 会话切换、历史加载、新消息到达都会改变「能不能滚」，但都不一定触发 scroll 事件。
  watch(
    () => options.messages.value.length,
    (length, previousLength) => {
      // 消息被清空后界面切回欢迎页：容器节点复用，旧 scrollTop 只会被夹到新内容底部——
      // 移动端就表现为「新会话停在最下面的我的资源」。这里统一回顶，覆盖不经过
      // initChat 的路径（空历史落地、换身份/实例清空等）；非空历史随后仍由
      // settleInitialScroll 强制贴底。
      if (length === 0 && previousLength > 0) {
        settleInitialScroll();
      }
      void nextTick(() => syncScrollAnchorState());
    }
  );

  /** 条数够多、且确实能滚，两个条件都成立才显示定位浮标。 */
  const showScrollAnchors = computed(
    () =>
      isScrollingMessages.value &&
      options.messages.value.length >= SCROLL_ANCHOR_MIN_MESSAGES &&
      canScrollMessages.value
  );
  /** 已经在顶部就藏掉「第一条」，避免点下去毫无反应。 */
  const showScrollAnchorTop = computed(() => showScrollAnchors.value && !isAtTop.value);
  const showScrollAnchorBottom = computed(() => showScrollAnchors.value && !isAtBottom.value);

  const handleScroll = (e: Event) => {
    const target = e.target as HTMLDivElement;
    // 浮标的显示条件必须在保护窗口内也保持准确，先更新；
    // 代价可以忽略——这个事件里本来就要读 scrollHeight。
    syncScrollAnchorState(target);
    // 只有用户动了滚轮/手指（markUserScrollIntent 留下的意图窗口）才点亮浮标；
    // 流式自动跟底产生的事件不算，否则生成过程中浮标会一直挂着。
    if (Date.now() < userScrollIntentUntil) markScrollAnchorActivity();
    // 程序性贴底自己触发的 scroll 事件：下面每条判断都要读 scrollHeight，而贴底
    // 那一刻已经决定了状态（autoScrollEnabled / showNewMessageHint）。委派时每秒
    // 几十次贴底，这里每读一次就是一次整页强制同步布局，直接跳过。
    if (Date.now() < programmaticScrollUntil.value) return;
    // 1. History Loading Logic (Scroll to Top)
    if (
      target.scrollTop === 0 &&
      options.getHasMoreHistory() &&
      !options.getIsLoadingHistory() &&
      options.messages.value.length > 0
    ) {
      options.onLoadMoreHistory();
    }
    const { scrollHeight, clientHeight, scrollTop } = target;
    const maxScroll = Math.max(0, scrollHeight - clientHeight);
    const atBottom = maxScroll - scrollTop <= BOTTOM_THRESHOLD_PX;
    isAtBottom.value = atBottom;

    if (atBottom) {
      showNewMessageHint.value = false;
      autoScrollEnabled.value = true;
    } else {
      // 只有真实输入（滚轮 / 触摸 / 翻页键）之后才认这是「用户主动上滚」。
      // 否则多半是流式内容长高 + 滚动锚定引发的 scroll 事件，关掉跟底会让页面
      // 从此停在半路、只剩一个「查看最新消息」。
      if (options.isProcessing.value && Date.now() < userScrollIntentUntil) {
        autoScrollEnabled.value = false;
      }
    }
  };

  return {
    messagesContainer,
    isAtBottom,
    isAtTop,
    canScrollMessages,
    showNewMessageHint,
    autoScrollEnabled,
    markUserScrollIntent,
    handleScrollIntentKey,
    scrollToBottom,
    settleInitialScroll,
    handleScrollAnchorHover,
    syncScrollAnchorState,
    jumpToFirstMessage,
    jumpToLastMessage,
    showScrollAnchors,
    showScrollAnchorTop,
    showScrollAnchorBottom,
    handleScroll,
  };
}
