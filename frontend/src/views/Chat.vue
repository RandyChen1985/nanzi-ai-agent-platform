<template>
  <div class="h-full w-full max-w-full flex flex-col bg-white overflow-hidden relative min-w-0">
    <!-- Header Decor Removed for full-screen look -->
    
    <div class="flex-1 relative w-full max-w-full min-w-0 overflow-hidden">
        <iframe 
            v-if="iframeUrl"
            ref="chatFrame"
            :key="iframeKey"
            :src="iframeUrl"
            frameborder="0"
            class="w-full h-full min-w-full block"
            style="width: 100%; min-width: 100%; max-width: 100%; height: 100%; border: none;"
        ></iframe>
        
        <!-- Loading State -->
        <div v-if="loading" class="absolute inset-0 flex flex-col items-center justify-center bg-gray-50/50 backdrop-blur-sm z-20">
            <div class="w-12 h-12 border-4 border-primary/10 border-b-blue-600 rounded-full animate-spin mb-4"></div>
            <p class="text-sm font-bold text-gray-400 uppercase tracking-widest mb-4">初始化智能对话中...</p>
            
            <!-- Timeout Retry Button -->
            <div v-if="isInitTimedOut" class="flex flex-col items-center space-y-2 animate-fade-in">
                <span class="text-xs text-red-400">连接似乎有点慢...</span>
                <button 
                    @click="retryInit" 
                    class="px-4 py-2 bg-white border border-gray-200 shadow-sm text-sm text-gray-600 hover:text-primary hover:border-primary/25 rounded-lg transition-all flex items-center space-x-2"
                >
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                    </svg>
                    <span>手动初始化</span>
                </button>
            </div>
        </div>
    </div>

    <!--
      移动端手势热区（完全透明、不可见）：
        · 左缘右滑 → 打开平台导航侧栏
        · 双击挂件标题栏 → 开/关平台顶栏（**不在这一层做**：双击判定已搬进挂件，
          `EmbedChat.handleHeaderTap` → postMessage `TOGGLE_TOPBAR` → 这里广播事件，
          因为覆盖层会连标题栏里的真按钮一起吃掉，见下方注释）
      为什么左缘这条必须留在父页：触摸一旦落在 iframe 上，后续 touchmove 归 iframe
      自己的文档处理，父页收不到；只有起点落在父页元素上，整条触摸序列才留在父页，
      侧栏的跟手 transform 才有数据可用。
      代价（已知，尚未解决）：左侧 64px 条带内的触摸由父页接管，这一条带里的
      ① 挂件控件（x < 64px 的可点元素）收不到 click，② 纵向滑动滚不动消息列表
      （`touch-action: pan-y` 让给的是父页滚动，而父页没有可滚内容）。
      输入区已经按实测高度让位（`composerHeight`），所以 + 号恢复正常；其余控件
      与纵向滚动只能靠「把左缘手势也搬进挂件（触摸从 iframe 内起手）」根治，
      见 CHECKLIST 里的已知残留，属后续工作。
    -->
    <template v-if="embedView === 'chat'">
      <!--
        左缘热区覆盖整条边缘 0–64px（为什么不是从 24px 起：那样用户从最边缘起手时
        手指落点还在 iframe 上，手势根本收不到，实测「从左往右滑没反应」）。
        iOS Safari 会把最左缘 20px 内的右滑判成「浏览器后退」，那一段我们收不到事件、
        也无害；20–64px 这段仍然可用，Android / 微信内置浏览器则整段都能用。
        touch-action: pan-y 只把垂直滚动让给浏览器，水平方向留给我们的右滑。
        纵向从 48px（挂件标题栏 h-12）之下才开始：挂件标题栏左侧的 ◧（会话历史）实际
        占 12–40px，热区若从顶部铺下来会盖掉它，表现为「点历史图标没反应」。
        底边抬到挂件输入区之上（composerHeight，由挂件实测上报）：输入框左下的「+」号
        实测占 25–57px、正好整块落在 0–64px 里，热区铺到底会把点击吃掉，表现为「移动端
        加号点不开」——同一个洞也盖住 + 菜单左起那一段与输入框左端。消息区仍然可以
        左缘右滑开侧栏。
      -->
      <div
        class="absolute z-30 lg:hidden"
        style="left: 0; width: 64px; top: 48px; touch-action: pan-y;"
        :style="{ bottom: `${composerHeight}px` }"
        aria-hidden="true"
        @touchstart="onNavEdgeTouchStart"
        @touchmove="onNavEdgeTouchMove"
        @touchend="onNavEdgeTouchEnd"
        @touchcancel="onNavEdgeTouchEnd"
      ></div>
      <!--
        双击热区**已移除**（原先是标题栏中间段 `left:64px; right:64px; top:0; height:48px`
        的一层透明 div）。它确实能收双击，但把挂件标题栏里的两个真按钮一起吃掉了：
        「退出」（切回自动路由）与「进行中的会话」都在 64px 之后、⋮ 之前，点击被父页吞掉、
        挂件收不到 click，用户反馈「移动端退出按钮和查看进行中的任务都点不了」。
        为什么仍用「双击」而不是顶缘下滑：下拉与系统手势硬碰——iOS Safari 顶缘下拉是刷新
        页面、Android 是通知栏、微信内还叠一层，系统优先级更高，实测「经常滑不动」；
        双击是两个 tap，不参与系统边缘手势竞争，且天然是 toggle。
        双击不需要跟手，所以判定搬进了挂件（`EmbedChat` 的 `handleHeaderTap`），
        判定完 `postMessage({type:'TOGGLE_TOPBAR'})` 回来，这里转发成
        `nanzi-mobile-topbar-toggle` —— 与原先广播的是同一个事件，Dashboard 无改动。
        左缘热区仍然只能留在父页：它要跟手驱动侧栏 transform，触摸必须从父页起手。
      -->
    </template>

    <!--
      新手提示：两条各自独立，**不自动消失**。
      之前是播 2.6 秒就淡出——用户反馈「还没来得及看就没了」，而双击恰恰是最难自己发现的
      交互，定时消失等于白提示。现在改成「用户真的做过这个动作才消失」：
        · 左缘提示：成功把侧栏滑出来一次 → 消失
        · 顶部提示：双击真的触发了 toggle → 消失
      各自用 localStorage 记住，学会了就不再出现。不想看的人可以点气泡旁的 ×。
      气泡本身 pointer-events-none（绝不挡手势，否则用户在提示上双击就没反应了），
      只有那个 × 是 pointer-events-auto。
    -->
    <transition name="gesture-hint">
      <div v-if="embedView === 'chat' && (navHintVisible || topHintVisible)" class="pointer-events-none absolute inset-0 z-40 lg:hidden">
        <div v-if="navHintVisible" class="gesture-hint-left">
          <span class="flex items-center gap-1.5" aria-hidden="true">
            <svg class="h-3 w-3" fill="none" stroke="currentColor" stroke-width="2.5" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" d="M5 12h14m0 0l-6-6m6 6l-6 6" />
            </svg>
            右滑打开导航
          </span>
          <button
            type="button"
            class="gesture-hint-close"
            aria-label="关闭新手提示"
            @click.stop="dismissNavHint"
          >
            <svg class="h-3 w-3" fill="none" stroke="currentColor" stroke-width="2.5" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>
        <div v-if="topHintVisible" class="gesture-hint-top">
          <span class="flex items-center gap-1.5" aria-hidden="true">
            <svg class="h-3 w-3" fill="none" stroke="currentColor" stroke-width="2.5" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" d="M9 3v10a3 3 0 106 0V3a3 3 0 10-6 0z" />
              <path stroke-linecap="round" stroke-linejoin="round" d="M15 9h1.5a2.5 2.5 0 010 5H15" />
            </svg>
            双击这里显示导航
          </span>
          <button
            type="button"
            class="gesture-hint-close"
            aria-label="关闭新手提示"
            @click.stop="dismissTopHint"
          >
            <svg class="h-3 w-3" fill="none" stroke="currentColor" stroke-width="2.5" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>
      </div>
    </transition>

    <!--
      移动端「我的账号」把手：一道 32×4 的圆角竖灰线，视觉 10px 宽。
      （原先 Dashboard 顶部还有一条同视觉语言的横向把手撑着平台顶栏，2026-11-30 已随
       手势方案一起移除，这里不再需要与之对齐。）
      右侧只保留这道竖灰线，其余完全透明，不加背景色、图标、阴影与圆角——
      照抄「白条」会变成一条莫名其妙的**白边**（用户截图反馈）。
      - 放在 Chat.vue 而不是 Dashboard：**谁持有 iframe，谁负责跟它通信**。
      - 只在 `embedView === 'chat'` 时出现：挂件切到 /embed/personal 后会上报
        EMBED_VIEW=personal，此时必须让位给账号页那颗同坐标的把手（否则上层那颗盖住下层，
        表现为「点了没反应」）。
      - 视觉 10px 宽，热区用 before 伪元素向左扩 44px（约 54×44），不影响可点性。
    -->
    <button
      v-if="embedView === 'chat'"
      type="button"
      class="group fixed right-0 top-1/2 z-30 -mt-[22px] flex h-11 w-2.5 items-center justify-center before:absolute before:inset-y-0 before:-left-11 before:w-11 before:content-[''] lg:hidden"
      title="我的账号"
      aria-label="我的账号"
      @click="openEmbeddedAccount"
    >
      <span class="h-8 w-1 rounded-full bg-gray-300 transition-colors group-hover:bg-gray-400 dark:bg-gray-600 dark:group-hover:bg-gray-500" />
    </button>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onUnmounted, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import axios from '../utils/axios';
import { isAuthExpired, onAuthRestored } from '../utils/authSessionEvents';
import { createHostAuthRecoveryController } from '../utils/authRecovery';
import {
    SAVED_REPORT_OPEN_EVENT,
    createSavedReportOpenMessage,
    type SavedReportOpenRequest,
} from '../utils/savedReportOpenProtocol';
const route = useRoute();
const router = useRouter();

const chatFrame = ref<HTMLIFrameElement | null>(null);
const iframeUrl = ref('');
/** 每次 initChat 递增：`new=1` 等「换一条会话」的指令必须让挂件整页重载，改 src 不够。 */
const iframeKey = ref(0);
const loading = ref(true);
const isInitTimedOut = ref(false);
const widgetReady = ref(false);
/** 挂件当前停在哪一屏：chat（对话）/ personal（我的账号）。 */
const embedView = ref<'chat' | 'personal'>('chat');
/**
 * 挂件输入区在它自己视口里占掉的高度（px），由挂件经 postMessage 上报。
 *
 * 移动端左缘手势热区的底边要抬到这条线之上：热区叠在 iframe 之上、宽 0–64px、
 * 一直铺到视口底，正好盖住输入框左下的「+」号（实测占 25–57px），点击被热区吃掉，
 * 用户看到的就是「+ 号点不开」。初值 0 表示挂件还没报到数——这时保持原来的全高手势，
 * 宁可手势优先，不可瞎让位。
 */
const composerHeight = ref(0);
/** 挂件上报的原始输入区高度：iframe 尺寸变化（软键盘收起/转屏/顶栏开关）时按最新容器高度重算截断 */
let rawComposerHeight = 0;
let frameResizeObserver: ResizeObserver | null = null;

const syncClampedComposerHeight = () => {
    if (rawComposerHeight <= 0) {
        composerHeight.value = 0;
        return;
    }
    const frameHeight = chatFrame.value?.clientHeight || window.innerHeight;
    const maxKeepOpen = Math.max(0, frameHeight - 48 - 80);
    composerHeight.value = Math.min(Math.round(rawComposerHeight), maxKeepOpen);
};

/* ── 移动端手势：左缘右滑开导航 / 双击标题栏开顶栏 ────────────────────────
 * 手势只负责「判定 + 播报」，真正的侧栏/顶栏状态在 Dashboard.vue 手里：
 *   nanzi-mobile-nav-swipe  { progress: 0~1 }  拖动中逐帧播报，用于跟手
 *   nanzi-mobile-nav-end    { open: boolean }  松手吸附结果
 *   nanzi-mobile-topbar-toggle                 请求开/关顶栏（双击判定在挂件里做，
 *                                               见 handleMessage 的 TOGGLE_TOPBAR）
 * 用 window 自定义事件而不是 provide/inject：Chat.vue 是 router-view 的子组件，
 * 拿不到 Dashboard 的实例，事件是这两个兄弟模块之间最轻的耦合。
 */
const NAV_SWIPE_WIDTH = 256;    // 与侧栏 mobile 宽度 w-64 对齐
const NAV_OPEN_RATIO = 0.35;    // 水平拖过 35% 宽即吸附展开
const GESTURE_SLOP = 10;        // 方向判定死区，避免手指抖动

let navStartX = 0;
let navStartY = 0;
let navActive = false;
let navProgress = 0;
let navFrame = 0;
/** 主方向是否已锁定为水平。早期几帧的斜向抖动（dx=8, dy=11）不能直接判死，
 *  否则从边缘起手永远起不来——实测「从左往右滑没反应」的第二个原因。 */
let navAxisLocked = false;

const emitNavSwipe = (progress: number) => {
    navProgress = progress;
    if (navFrame) return;
    navFrame = requestAnimationFrame(() => {
        navFrame = 0;
        window.dispatchEvent(new CustomEvent('nanzi-mobile-nav-swipe', { detail: { progress: navProgress } }));
    });
};

const resetNavGesture = () => {
    navActive = false;
    navProgress = 0;
    // 关键：取消排队中的 swipe 播报。否则收尾之后那一帧仍会把 progress=0 发出去，
    // 把 Dashboard 刚复位的 navSwipeProgress 又顶回 0，透明遮罩重新盖住页面。
    if (navFrame) {
        cancelAnimationFrame(navFrame);
        navFrame = 0;
    }
};

/** 收尾统一走这里：复位本地手势态 + 通知 Dashboard 复位（它会清掉内联 transform 与遮罩） */
const finishNavGesture = (open: boolean) => {
    resetNavGesture();
    // 真的把侧栏滑出来了 = 学会了，左缘那条提示可以退休
    if (open) dismissNavHint();
    window.dispatchEvent(new CustomEvent('nanzi-mobile-nav-end', { detail: { open } }));
};

const onNavEdgeTouchStart = (event: TouchEvent) => {
    const touch = event.touches[0];
    if (event.touches.length !== 1 || !touch) return;
    navStartX = touch.clientX;
    navStartY = touch.clientY;
    navProgress = 0;
    navAxisLocked = false;
    navActive = true;
};

const onNavEdgeTouchMove = (event: TouchEvent) => {
    const touch = event.touches[0];
    if (!navActive || event.touches.length !== 1 || !touch) return;
    const dx = touch.clientX - navStartX;
    const dy = touch.clientY - navStartY;
    const absDx = Math.abs(dx);
    const absDy = Math.abs(dy);

    if (!navAxisLocked) {
        // 位移还在死区内：先不表态，等一个更明确的信号。早期抖动不判死。
        if (absDx < GESTURE_SLOP && absDy < GESTURE_SLOP) return;
        if (absDy > absDx) {
            // 明确是纵向手势 → 让给内容滚动。
            // 必须走 finishNavGesture 而不是只 reset：navActive 被置 false 后 touchend
            // 会提前 return，没有事件通知 Dashboard，它的 navSwipeProgress 会永远停在 0，
            // 那层全透明遮罩会一直盖在页面上，用户点哪都没反应。
            finishNavGesture(false);
            return;
        }
        navAxisLocked = true;
    }

    if (dx <= 0) { emitNavSwipe(0); return; }
    if (event.cancelable) event.preventDefault();
    emitNavSwipe(Math.min(1, dx / NAV_SWIPE_WIDTH));
};

/**
 * 把落点在热区内的「轻点」转发给挂件。
 *
 * 热区是叠在 iframe 之上的父页元素：触摸从它起手之后整条序列都归父页，iframe 收不到
 * 任何事件——于是 x < 64px 那条竖带里的挂件控件（弹窗行、全屏遮罩、输入框左端…）
 * 全都点不动，连「点遮罩关闭弹窗」都失效。逐个给控件让位治不完（挂件里浮层还在长），
 * 这里兜一层：**只处理没有演变成滑动的轻点**，用同源 `contentDocument.elementFromPoint`
 * 找到挂件在那个坐标上的真实元素，补发一次带坐标的 click。
 *
 * 为什么用 `dispatchEvent(MouseEvent)` 而不是 `el.click()`：`click()` 的落点固定是
 * (0,0)，挂件里凡是按坐标判定的逻辑（例如标题栏双击的 10px 容差）会被骗成「同一位置
 * 连点两下」，直接误触发顶栏切换。
 *
 * 已知边界（可接受）：合成事件的 `isTrusted === false`，对**需要用户激活**的控件
 * （`<input type="file">` 弹系统选择器、`<select>` 展开下拉）无效。
 */
const forwardTapToWidget = (clientX: number, clientY: number) => {
    const frame = chatFrame.value;
    // 跨域 iframe 拿不到 contentDocument：直接放弃（本项目挂件同源，正常走不到这里）
    const doc = frame?.contentDocument;
    if (!frame || !doc) return;
    const rect = frame.getBoundingClientRect();
    const x = clientX - rect.left;
    const y = clientY - rect.top;
    if (x < 0 || y < 0 || x > rect.width || y > rect.height) return;
    const target = doc.elementFromPoint(x, y);
    if (!target) return;
    // 用挂件自己的构造器，事件归属文档一致，处理器读到的坐标也仍是挂件坐标系
    // （`contentWindow` 的类型只有 Window，全局构造器要显式并到 typeof globalThis 上）
    const frameWindow = frame.contentWindow as (Window & typeof globalThis) | null;
    const MouseEventCtor = frameWindow?.MouseEvent ?? MouseEvent;
    target.dispatchEvent(new MouseEventCtor('click', {
        bubbles: true,
        cancelable: true,
        clientX: x,
        clientY: y,
        view: frameWindow,
    }));
};

const onNavEdgeTouchEnd = (event: TouchEvent) => {
    if (!navActive) return;
    const touch = event.changedTouches?.[0];
    // 轻点：没锁成水平滑动，位移还在死区内。垂直滚动会在 touchmove 里提前收尾
    // （navActive 已被置 false），走不到这里。
    const isTap = event.type === 'touchend'
        && Boolean(touch)
        && !navAxisLocked
        && Math.abs(touch!.clientX - navStartX) < GESTURE_SLOP
        && Math.abs(touch!.clientY - navStartY) < GESTURE_SLOP;
    const open = navProgress >= NAV_OPEN_RATIO;
    finishNavGesture(open);
    if (isTap && !open && touch) forwardTapToWidget(touch.clientX, touch.clientY);
};

/**
 * 新手提示：两条手势各一条提示，**不设自动消失时限**。
 *
 * 原先播 2.6 秒就淡出，用户反馈「还没看清就没了」。双击又是最难自己发现的交互，
 * 定时消失等于没提示。现在改为「学会了才消失」：
 *   · nanzi:chat-gesture-hint-nav-v2 —— 成功滑出过一次侧栏
 *   · nanzi:chat-gesture-hint-top-v2 —— 双击真的触发过 toggle
 * 用户也可以点气泡旁的 × 主动关掉（视同已学会，不再打扰）。
 * v2 而非沿用 v1：语义从「显示过」变成「学会了」，旧标记不该压住新提示。
 */
const GESTURE_HINT_NAV_KEY = 'nanzi:chat-gesture-hint-nav-v2';
const GESTURE_HINT_TOP_KEY = 'nanzi:chat-gesture-hint-top-v2';
const navHintVisible = ref(false);
const topHintVisible = ref(false);
let gestureHintBootTimer: ReturnType<typeof setTimeout> | null = null;

const readHintFlag = (key: string) => {
    try {
        return window.localStorage.getItem(key) === '1';
    } catch {
        // 隐私模式 / 禁用 storage：读不到就当作「还没学会」，继续提示。
        // 反过来（当作已看过）会让用户永远看不到入口提示，代价更大。
        return false;
    }
};

const writeHintFlag = (key: string) => {
    try {
        window.localStorage.setItem(key, '1');
    } catch {
        // 写不进去就只在本次会话内记住，不影响功能
    }
};

const maybeShowGestureHint = () => {
    if (typeof window === 'undefined') return;
    // 桌面端不提示（热区本身也是 lg:hidden）
    if (!window.matchMedia('(max-width: 1023px)').matches) return;
    navHintVisible.value = !readHintFlag(GESTURE_HINT_NAV_KEY);
    topHintVisible.value = !readHintFlag(GESTURE_HINT_TOP_KEY);
};

const dismissNavHint = () => {
    navHintVisible.value = false;
    writeHintFlag(GESTURE_HINT_NAV_KEY);
};

const dismissTopHint = () => {
    topHintVisible.value = false;
    writeHintFlag(GESTURE_HINT_TOP_KEY);
};

let timeoutTimer: any = null;
/** 挂件主动新开会话后清 URL 钉选时，跳过一次 query watch 触发的 INIT，避免重复初始化 */
let skipNextQueryInit = false;
/**
 * 门户快捷问题的幂等键：一个页面生命周期内固定，重推 INIT_CONFIG 时挂件据此去重。
 * 挂件侧按 request_id 记忆已消费的提问，避免「重试握手 / 切智能体重推」把同一问题发两次。
 */
const portalQuestionRequestId = `portal-q-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

/**
 * 一次性消费 URL 里的门户提问参数。
 *
 * `portal_question` 以前一直留在地址栏：用户随手刷新，`Chat.vue` 重新挂载后会在
 * `NANZI_WIDGET_READY` 时把同一个问题再发一遍（`open_saved_report` 有 request_id 幂等，
 * 这里没有）。投递给挂件后立刻从 query 移除，刷新不再重放，也不会污染分享/回退链接。
 */
const consumePortalQuestionFromUrl = () => {
    if (!route.query.portal_question) return;
    const nextQuery = { ...route.query };
    delete nextQuery.portal_question;
    delete nextQuery.portal_action;
    delete nextQuery.source;
    router.replace({ path: route.path, query: nextQuery });
};

const parseSavedReportDetailTab = (value: unknown): SavedReportOpenRequest["detail_tab"] | null => {
  const tab = String(value || "").trim();
  if (tab === "info" || tab === "runs" || tab === "subscription") return tab;
  return null;
};

const initChat = () => {
    // 每次重建 iframe 都先把让位高度清 0（= 热区恢复整条全高）：新挂件加载期间
    // 沿用上一次的旧值只会在下方留一块白丢的手势区，且新挂件挂载后不一定会再报一次
    // （鉴权失败时输入区根本不渲染）。
    rawComposerHeight = 0;
    composerHeight.value = 0;
    // 基础路径。两个标记都要透传给挂件：
    // - preview=1：预览对话，开干净的临时会话（不落盘）；
    // - new=1：用户模式「新建任务」，开干净的正式会话（正常落盘）。
    // 都不传时挂件会按会话指针续接上一次对话。
    const embedQuery = new URLSearchParams();
    if (String(route.query.preview || '') === '1') embedQuery.set('preview', '1');
    if (String(route.query.new || '') === '1') embedQuery.set('new', '1');
    // 门户提问同时塞进挂件 URL：`INIT_CONFIG` 那条路要经过握手 + 主初始化，任何一步提前
    // return（认证未就绪 / 消息没送达 / 重推）都只留一条 console.warn，用户端就是「点了
    // 没反应」。URL 在 iframe 首帧就能读到，作为兜底；request_id 与 INIT_CONFIG 里的一致，
    // 挂件侧按它去重，两条路不会发两次。
    const pendingPortalQuestion = String(route.query.portal_question || '').trim();
    if (pendingPortalQuestion) {
        embedQuery.set('ask', pendingPortalQuestion);
        embedQuery.set('ask_action', route.query.portal_action === 'fill' ? 'fill' : 'send');
        embedQuery.set('ask_id', portalQuestionRequestId);
    }
    const embedSearch = embedQuery.toString();
    iframeUrl.value = `/embed/chat${embedSearch ? `?${embedSearch}` : ''}`;
    iframeKey.value += 1;

    // `new=1` 已经交给挂件了，立刻从地址栏摘掉：否则这一页刷新会再开一条新的空会话，
    // 刚建的那条就"丢"了。摘掉之后刷新走正常续接，接回刚开的会话。
    //
    // conversation_id 必须一起摘：新建任务时地址栏往往还留着**上一条**会话的 ID。
    // 挂件 URL 本身只带 preview/new，问题出在挂件就绪后的 `INIT_CONFIG`——它的兜底
    // 是「route.query.new === '1' 时下发 null」，而这里刚把 new 摘掉，兜底立刻失效，
    // 于是 else 分支会把**旧** conversation_id 下发给刚建的空会话，把它顶掉；
    // 刷新时也会带着旧 ID 直接跳回上一轮。两个 query 一起摘，两种时序拿到的都是 null。
    if (embedQuery.has('new')) {
        const nextQuery = { ...route.query };
        delete nextQuery.new;
        delete nextQuery.conversation_id;
        void router.replace({ path: route.path, query: nextQuery });
    }
    
    // 设置超时检测 (5秒)
    isInitTimedOut.value = false;
    clearTimeout(timeoutTimer);
    timeoutTimer = setTimeout(() => {
        if (loading.value) {
            isInitTimedOut.value = true;
            // 超时后必须把遮罩本身撤掉：它是 `bg-gray-50/50 + backdrop-blur-sm + z-20`，
            // 永久压在 iframe 之上会把挂件里已经正确渲染的画面糊成一片白雾
            // （用户反馈「dark 啥也看不清、内容隐约可见」）。撤掉后即使挂件真的没就绪，
            // 用户看到的是真实状态而不是一层蒙版。
            loading.value = false;
        }
    }, 5000);
};

const sendInitConfig = () => {
    if (chatFrame.value?.contentWindow) {
        chatFrame.value.contentWindow.postMessage({
            type: 'INIT_CONFIG',
            // 凭据由同源 HttpOnly Cookie 承载（iframe 指向同源 /embed/chat），
            // 不再从本地存储读取令牌；初始化配置必须照常下发，否则会话/报告等参数会一起丢失。
            // `new=1` 表示这次挂载就是要一条空白会话：即使地址栏里还留着上一条的
            // conversation_id（摘除 query 与重挂载之间存在微任务窗口），也不能下发。
            conversation_id: String(route.query.new || '') === '1'
                ? null
                : (route.query.conversation_id ? String(route.query.conversation_id) : null),
            agent_id: route.query.agent_id ? String(route.query.agent_id) : null,
            open_saved_report: route.query.report_id ? {
                report_id: String(route.query.report_id),
                run_id: String(route.query.run_id || ''),
                request_id: String(route.query.open_request_id || ''),
                ...(parseSavedReportDetailTab(route.query.report_detail_tab)
                  ? { detail_tab: parseSavedReportDetailTab(route.query.report_detail_tab) }
                  : {}),
                ...(route.query.run_now === '1' ? { run_now: true } : {}),
            } : null,
            portal_question: route.query.portal_question ? {
                query: String(route.query.portal_question),
                action: route.query.portal_action === 'fill' ? 'fill' : 'send',
                request_id: portalQuestionRequestId
            } : null
        }, window.location.origin);

        // 参数已经交给挂件，立刻从地址栏摘掉：否则这一页刷新（或回退再进）会把同一问题再发一遍。
        consumePortalQuestionFromUrl();
            
        // 发送成功后，稍微延迟关闭 loading，以确保子页面有时间渲染
        setTimeout(() => {
            loading.value = false;
        }, 500);
    }
};

const retryInit = () => {
    // 尝试直接发送配置
    sendInitConfig();
    // 同时也重置一下 iframe，双重保险 (Optional, logic depends on if postMessage works blindly)
    // iframeUrl.value = iframeUrl.value; // Force reload might be too aggressive if frame is just slow
};

const sendSavedReportOpenRequest = (target: SavedReportOpenRequest) => {
    if (!widgetReady.value || !target?.report_id || !chatFrame.value?.contentWindow) return;
    chatFrame.value.contentWindow.postMessage(createSavedReportOpenMessage(target), window.location.origin);
};

const handleSavedReportOpenEvent = (event: Event) => {
    sendSavedReportOpenRequest((event as CustomEvent<SavedReportOpenRequest>).detail);
};

/**
 * 右侧把手 → 让挂件切到「我的账号」。
 *
 * 走 postMessage 而不是改 iframe src：改 src 会把整个挂件重新加载，
 * 对话上下文、流式状态、未发完的消息全部丢失。挂件内部是 SPA 跳转，代价最小。
 */
const openEmbeddedAccount = () => {
    const frame = chatFrame.value?.contentWindow;
    if (!frame) return;
    frame.postMessage({ type: 'OPEN_ACCOUNT' }, window.location.origin);
};

/**
 * 把挂件正在使用的会话写回宿主 URL。
 *
 * 用户模式把「任务」当成主入口：侧栏要靠 URL 上的 conversation_id 才知道当前停在
 * 哪条会话。挂件里新建会话时 ID 只存在于 iframe 内，之前宿主完全感知不到——
 * 表现为「刚发的任务不出现在侧栏」「新建任务和历史任务同时高亮」。
 *
 * 写回时置 `skipNextQueryInit`：这次 URL 变化是我们自己同步的，不能再向挂件重推
 * INIT_CONFIG，否则会把刚建好的会话重新初始化一遍（流式内容会丢）。
 */
const syncActiveConversationToUrl = (conversationId: unknown) => {
  const id = String(conversationId || '').trim();
  if (!id) return;
  // 预览对话是临时会话（不落盘）：把它写进 URL 会让刷新后的「预览」变成一条真实会话
  if (String(route.query.preview || '') === '1') return;
  if (String(route.query.conversation_id || '') === id) return;
  const nextQuery: Record<string, any> = { ...route.query, conversation_id: id };
  delete nextQuery.new;
  skipNextQueryInit = true;
  void router.replace({ path: route.path, query: nextQuery });
};

const clearHostConversationPin = () => {
    if (!route.query.conversation_id) return;
    const nextQuery = { ...route.query };
    delete nextQuery.conversation_id;
    skipNextQueryInit = true;
    router.replace({ path: route.path, query: nextQuery });
};

let unsubscribeHostAuthRestored: (() => void) | null = null;

const notifyFrameAuthRecovered = () => {
    const frame = chatFrame.value?.contentWindow;
    if (!frame) return;
    frame.postMessage({ type: 'AUTH_RECOVERED' }, window.location.origin);
};

const hostAuthRecovery = createHostAuthRecoveryController({
    isAuthExpired,
    isLoginPage: () => window.location.pathname === '/login',
    getFrame: () => chatFrame.value?.contentWindow ?? null,
    getFrameOrigin: () => window.location.origin,
    // 核验门户主会话：若门户 Cookie 也已过期，utils/axios 的 401 拦截器会自动广播停表并跳登录页；
    // 若门户仍在线（仅嵌入态短期令牌失效），不误踢出，并让 iframe 静默重新鉴权后恢复轮询。
    probeSession: async () => {
        await axios.get('/api/portal/auth/me');
    },
    redirectToLogin: () => {
        void router.replace({ path: '/login', query: { next: route.fullPath } }).catch(() => undefined);
    },
});

const verifyPortalSessionAfterEmbedAuthExpired = (options?: { recoverIfValid?: boolean }) =>
    hostAuthRecovery.handle(options);

const handleMessage = (event: MessageEvent) => {
    // 只认自己那颗 iframe 发来的消息：本页是全站最外层容器，任何同源/跨源的窗口都能
    // 向它 postMessage，不校验 source 就等于把「切视图/清置顶」这些动作开放给任意页面。
    const frame = chatFrame.value?.contentWindow;
    if (!frame || event.source !== frame) return;
    if (event.origin !== window.location.origin) return;

    const data = event.data;
    if (!data || typeof data !== 'object') return;
    if (data.source === 'nanzi-agent-embed' && data.type === 'OPEN_DATA_PORTAL_FULL') {
        router.push({ path: '/dashboard/personal', query: { tab: 'data' } });
        return;
    }
    if (
        data.source === 'nanzi-agent-embed' &&
        data.type === 'CONVERSATION_CHANGED' &&
        data.clear_host_conversation_pin
    ) {
        clearHostConversationPin();
        return;
    }

    // 挂件上报「当前会话」：用户模式的侧栏靠它高亮当前任务、把新建的会话插进列表。
    // 只在宿主 URL 还没有这个 ID 时写回，避免与 INIT 参数来回打架。
    if (data.source === 'nanzi-agent-embed' && data.type === 'CONVERSATION_ACTIVE') {
        syncActiveConversationToUrl(data.conversation_id);
        // 同一会话在每轮结束后会再报一次：URL 没变，但用户模式侧栏的「任务」列表
        // 需要据此把刚落库的新会话补进来（新建会话时 URL 在首条消息之前就写好了）。
        window.dispatchEvent(new CustomEvent('nanzi:conversation-active', {
            detail: { conversationId: String(data.conversation_id || '') },
        }));
        return;
    }
    
    // 挂件上报「当前会话首轮尚未落库」：用户模式侧栏在宿主里，拿不到挂件内的首条提问，
    // 由挂件把标题带过来，侧栏先补一条占位（落库后由 /chat/history 的数据接替）。
    if (data.source === 'nanzi-agent-embed' && data.type === 'CONVERSATION_PENDING') {
        window.dispatchEvent(new CustomEvent('nanzi:conversation-pending', {
            detail: {
                conversationId: String(data.conversation_id || ''),
                title: String(data.title || ''),
            },
        }));
        return;
    }

    // 挂件上报当前视图：切到账号页时要收起宿主自己的「我的账号」把手，
    // 否则两颗按钮叠在同一像素上，点到的永远是上层那颗（表现为「点了没反应」）
    if (data.source === 'nanzi-agent-embed' && data.type === 'EMBED_VIEW') {
        embedView.value = data.view === 'personal' ? 'personal' : 'chat';
        return;
    }

    // 当挂件准备好后，注入当前用户信息
    if (data.source === 'nanzi-agent-embed' && data.type === 'NANZI_WIDGET_READY') {
        widgetReady.value = true;
        sendInitConfig();
        return;
    }

    // 挂件内检测到业务接口 401 并已停表：同源门户侧补做一次主会话核验，
    // 门户仍有效时通知挂件重新鉴权（AUTH_RECOVERED），同样过期则引导回登录页。
    if (data.source === 'nanzi-agent-embed' && data.type === 'AUTH_EXPIRED') {
        void verifyPortalSessionAfterEmbedAuthExpired({ recoverIfValid: true });
        return;
    }

    // 挂件初始化/重鉴权失败：宿主核验自己的主会话；主会话有效时不再反复下发恢复，
    // 避免 iframe 校验持续失败造成 AUTH_EXPIRED ↔ AUTH_RECOVERED 往返循环。
    if (data.source === 'nanzi-agent-embed' && data.type === 'INIT_FAILURE') {
        loading.value = false;
        void verifyPortalSessionAfterEmbedAuthExpired({ recoverIfValid: false });
        return;
    }

    // 挂件上报「双击了标题栏」：转发成 Dashboard 已监听的窗口事件。
    // 双击判定为什么在挂件里做：宿主原来靠一层盖在标题栏中间段上的透明热区收双击，
    // 那层热区把挂件标题栏的「退出」「进行中的会话」两个真按钮一起吃掉了（点了没反应）。
    // 双击不需要跟手，挂件自己收得到 click，判定完回来这里广播，Dashboard 无需改动。
    // 顶部那条新手提示的退休条件也在这里：双击真的生效了 = 学会了。
    if (data.source === 'nanzi-agent-embed' && data.type === 'TOGGLE_TOPBAR') {
        // 断点必须在**做布局决策的这一侧**再判一次：挂件用 `window.innerWidth`（iframe 宽）
        // 预过滤，而桌面端侧栏展开时 iframe 会窄于 1024px —— 1280px 的桌面窗口里挂件会
        // 误以为自己是移动端。桌面双击标题栏本不该切顶栏（顶栏恒开），更不该顺手把
        // 「顶部引导已学会」这条 localStorage 标记写掉。
        if (!window.matchMedia('(max-width: 1023px)').matches) return;
        dismissTopHint();
        window.dispatchEvent(new CustomEvent('nanzi-mobile-topbar-toggle'));
        return;
    }

    // 挂件上报「输入区在它视口里占掉的高度」：移动端左缘手势热区据此把底边抬起来。
    // 热区是叠在 iframe 之上的一层透明 div（触摸只有落在父页元素上才留得住手势），
    // 铺满整条左边缘到视口底部，正好把挂件输入框左下的「+」号盖住——+ 号实测占
    // 25–57px，全在 0–64px 热区里，点下去事件被热区吞掉，挂件里的 button 收不到
    // click。用户反馈「移动端输入框下的 + 号点不开」即此。
    // `0` 是合法值：表示「挂件当前没有输入区，不需要让位」，此时热区恢复整条全高。
    if (data.source === 'nanzi-agent-embed' && data.type === 'COMPOSER_HEIGHT') {
        const height = Number(data.height);
        if (Number.isFinite(height) && height >= 0) {
            rawComposerHeight = height;
            // 参照系必须是 **iframe 自身高度**，不是整窗：移动端平台顶栏会吃掉一部分
            // window.innerHeight，用整窗算上限会低估可用空间，把热区压得过短。
            const frameHeight = chatFrame.value?.clientHeight || window.innerHeight;
            // 至少给左缘手势留 80px 可用带（标题栏 48px 之下）：没有下限时一个异常
            // 上报值就能把热区压成 0 高，手势「静默死亡」且没有任何报错。
            const maxKeepOpen = Math.max(0, frameHeight - 48 - 80);
            composerHeight.value = Math.min(Math.round(height), maxKeepOpen);
        }
        return;
    }
};

watch(chatFrame, (el) => {
    frameResizeObserver?.disconnect();
    frameResizeObserver = null;
    if (!el || typeof ResizeObserver === 'undefined') return;
    frameResizeObserver = new ResizeObserver(syncClampedComposerHeight);
    frameResizeObserver.observe(el);
    syncClampedComposerHeight();
});

onMounted(() => {
    window.addEventListener('message', handleMessage);
    window.addEventListener(SAVED_REPORT_OPEN_EVENT, handleSavedReportOpenEvent);
    // 宿主主会话在其它标签页重新登录/本页恢复后，挂件也需要重新鉴权闭环。
    unsubscribeHostAuthRestored = onAuthRestored(notifyFrameAuthRecovered);
    initChat();
    // 等挂件首帧再提示，别和「初始化智能对话中…」的遮罩叠在一块
    gestureHintBootTimer = setTimeout(maybeShowGestureHint, 600);
});

// 工作台等入口再次带 agent_id / conversation_id 进入时，向已就绪的挂件重推配置
watch(
    () => [
        route.query.agent_id,
        route.query.conversation_id,
        route.query.report_id,
        route.query.run_id,
        route.query.report_detail_tab,
        route.query.run_now,
    ],
    () => {
        if (skipNextQueryInit) {
            skipNextQueryInit = false;
            return;
        }
        if (widgetReady.value) {
            sendInitConfig();
        }
    },
);

// 兜底：用户模式「新建任务」在聊天页内触发时只改 query 并重挂载，若重挂载早于地址栏
// 更新（微任务窗口），挂载瞬间读不到 `new=1`。这里补一次监听，确保指令最终生效。
watch(
    () => route.query.new,
    (value) => {
        if (String(value || '') !== '1') return;
        initChat();
    },
);

onUnmounted(() => {
    // 手势进行中组件被卸载（拖动时另一只手点了侧栏菜单、或程序化导航）：
    // navActive 只是本组件的局部变量，随组件一起消失，但 Dashboard 的
    // navSwipeProgress 会永久停在拖到的那一格 —— 遮罩盖住新页面、侧栏锁在半开。
    // 所以卸载也必须收尾。
    if (navActive) finishNavGesture(false);
    if (navFrame) cancelAnimationFrame(navFrame);
    frameResizeObserver?.disconnect();
    frameResizeObserver = null;
    if (gestureHintBootTimer) {
        clearTimeout(gestureHintBootTimer);
        gestureHintBootTimer = null;
    }
    window.removeEventListener('message', handleMessage);
    window.removeEventListener(SAVED_REPORT_OPEN_EVENT, handleSavedReportOpenEvent);
    unsubscribeHostAuthRestored?.();
    unsubscribeHostAuthRestored = null;
    clearTimeout(timeoutTimer);
});
</script>

<style scoped>
/* 首次手势引导：左侧滑入、顶部下落，2.6 秒后整体淡出（逻辑见 maybeShowGestureHint） */
.gesture-hint-left {
    position: absolute;
    left: 8px;
    top: 46%;
    display: flex;
    align-items: center;
    gap: 5px;
    padding: 6px 12px 6px 10px;
    border-radius: 0 999px 999px 0;
    background: rgba(79, 110, 247, 0.92);
    color: #fff;
    font-size: 12px;
    font-weight: 600;
    box-shadow: 0 6px 18px -8px rgba(15, 23, 42, 0.55);
    animation: gesture-hint-in-right 0.32s ease-out both;
}
.gesture-hint-top {
    position: absolute;
    left: 50%;
    top: 13px;
    display: flex;
    align-items: center;
    gap: 5px;
    padding: 5px 12px;
    border-radius: 999px;
    background: rgba(79, 110, 247, 0.92);
    color: #fff;
    font-size: 12px;
    font-weight: 600;
    white-space: nowrap;
    transform: translate(-50%, 0);
    box-shadow: 0 6px 18px -8px rgba(15, 23, 42, 0.55);
    animation: gesture-hint-in-down 0.32s ease-out 0.12s both;
}
@keyframes gesture-hint-in-right {
    from { opacity: 0; transform: translateX(-14px); }
    to { opacity: 1; transform: translateX(0); }
}
@keyframes gesture-hint-in-down {
    from { opacity: 0; transform: translate(-50%, -10px); }
    to { opacity: 1; transform: translate(-50%, 0); }
}
/* 气泡里的 × 是唯一接收点击的部分：气泡本身 pointer-events-none，
   否则用户想在提示所在位置双击时会被气泡吃掉。 */
.gesture-hint-close {
    pointer-events: auto;
    display: grid;
    place-items: center;
    width: 22px;
    height: 22px;
    margin-left: 2px;
    border-radius: 999px;
    background: rgba(255, 255, 255, 0.22);
    color: #fff;
    transition: background 0.15s ease;
}
.gesture-hint-close:hover { background: rgba(255, 255, 255, 0.34); }
.gesture-hint-leave-active { transition: opacity 0.28s ease; }
.gesture-hint-leave-to { opacity: 0; }
</style>
