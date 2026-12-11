<template>
  <div class="min-h-screen bg-[#f6f7fb] text-gray-900">
    <!-- 阅读进度：进度由正文列 .doc-col 的 scrollTop 计算，进度条固定在视口顶部 -->
    <div v-if="phase === 'ready'" class="fixed inset-x-0 top-0 z-40 h-[2px] bg-transparent" aria-hidden="true">
      <div class="h-full bg-primary transition-[width] duration-100" :style="{ width: `${readProgress}%` }"></div>
    </div>

    <!-- 加载：1:1 对齐真实双栏阅读器结构的骨架屏（贴合当前排版底色与目录折叠态，减少加载完成后的布局跳动） -->
    <div
      v-if="phase === 'loading'"
      class="share-shell share-reading-area"
      :data-reading-style="readingPrefs.styleId"
      role="status"
      aria-label="正在加载分享内容"
    >
      <div class="share-loading-bar" aria-hidden="true"></div>
      <div class="doc-layout" :class="`toc-${tocMode}`">
        <aside
          v-if="tocMode === 'expand' || tocMode === 'rail'"
          class="share-sk-side border-r border-gray-200/70 bg-[#fbfcfe] px-3 py-4"
          aria-hidden="true"
        >
          <div class="toc-overview rounded-xl border border-gray-200 bg-white px-2.5 py-2.5">
            <div class="space-y-2">
              <div class="flex items-center justify-between gap-2">
                <span class="share-sk h-2.5 w-9"></span>
                <span class="share-sk h-2.5 w-12"></span>
              </div>
              <div class="flex items-center justify-between gap-2">
                <span class="share-sk h-2.5 w-9"></span>
                <span class="share-sk h-2.5 w-20"></span>
              </div>
              <div class="flex items-center justify-between gap-2">
                <span class="share-sk h-2.5 w-7"></span>
                <span class="share-sk h-2.5 w-16"></span>
              </div>
              <div class="flex items-center justify-between gap-2">
                <span class="share-sk h-2.5 w-11"></span>
                <span class="share-sk h-2.5 w-24"></span>
              </div>
              <div class="flex items-center justify-between gap-2">
                <span class="share-sk h-2.5 w-9"></span>
                <span class="share-sk h-2.5 w-14"></span>
              </div>
            </div>
          </div>

          <div class="toc-head mt-3.5 flex items-center justify-between gap-1.5 px-1 pb-2">
            <span class="toc-head-title share-sk h-2.5 w-12"></span>
            <span class="flex items-center gap-1">
              <span class="share-sk h-6 w-6 rounded-[7px]"></span>
              <span class="share-sk h-6 w-6 rounded-[7px]"></span>
            </span>
          </div>

          <div class="flex flex-col gap-1.5">
            <div class="flex items-center gap-2 rounded-lg border-l-2 border-primary/40 bg-primary/[0.06] px-2 py-2">
              <span class="share-sk-blue h-3 w-3 shrink-0 rounded-[3px]"></span>
              <span class="toc-item-label share-sk-blue h-2.5 w-3/4 rounded"></span>
            </div>
            <div v-for="w in ['68%', '86%', '72%', '80%', '54%']" :key="w" class="flex items-center gap-2 rounded-lg px-2 py-2">
              <span class="share-sk h-3 w-3 shrink-0 rounded-[3px]"></span>
              <span class="toc-item-label share-sk h-2.5" :style="{ width: w }"></span>
            </div>
          </div>
        </aside>

        <div class="doc-col" aria-hidden="true">
          <header class="share-head sticky top-0 z-20 border-b border-gray-200/70 bg-[#f6f7fb]/90 backdrop-blur">
            <div class="mx-auto flex w-full max-w-[820px] items-start justify-between gap-3 px-5 py-3">
              <div class="min-w-0 flex-1">
                <div class="flex items-center gap-2">
                  <span class="share-sk h-4 w-4 rounded-[5px]"></span>
                  <span class="share-sk h-3 w-28"></span>
                  <span class="share-sk-blue h-4 w-12 rounded-full"></span>
                  <span class="share-sk hidden h-3 w-20 sm:inline-block"></span>
                </div>
                <div class="share-sk mt-2.5 h-5 w-2/5 max-w-[280px] rounded-lg"></div>
                <div class="mt-2.5 flex flex-wrap items-center gap-1.5">
                  <span class="share-sk h-5 w-16 rounded-full"></span>
                  <span class="share-sk h-5 w-36 rounded-full"></span>
                  <span class="share-sk h-5 w-20 rounded-full"></span>
                </div>
              </div>
              <div class="flex shrink-0 items-center gap-1.5 pt-0.5">
                <span class="share-sk hidden h-[26px] w-28 rounded-[7px] md:inline-block"></span>
                <span class="share-sk hidden h-[26px] w-14 rounded-[7px] md:inline-block"></span>
                <span class="share-sk h-[22px] w-[22px] rounded-[7px]"></span>
              </div>
            </div>
          </header>

          <main class="mx-auto w-full max-w-[820px] px-5 pb-4 pt-4">
            <div class="share-reading-paper">
              <div class="space-y-5">
                <!-- 第 1 轮骨架（右蓝提问 + 左白 AI 卡片含迷你表格占位） -->
                <div class="turn">
                  <div class="turn-mark">
                    <span class="share-sk h-2.5 w-3"></span>
                  </div>
                  <div class="msg-row msg-row-user">
                    <div class="share-sk-blue h-[42px] w-48 max-w-[74%] rounded-[16px_16px_6px_16px]"></div>
                    <div class="avatar-user share-sk-blue !bg-none"></div>
                  </div>
                  <div class="msg-row msg-row-ai">
                    <div class="avatar-ai share-sk"></div>
                    <div class="bubble-ai">
                      <div class="space-y-2.5">
                        <div class="share-sk h-3.5 w-3/5"></div>
                        <div class="share-sk mt-1 h-3.5 w-24"></div>
                        <div class="overflow-hidden rounded-lg border border-gray-100">
                          <div class="grid grid-cols-[100px_1fr] gap-3 border-b border-gray-100 bg-gray-50/80 px-3 py-2">
                            <span class="share-sk h-2.5 w-12"></span>
                            <span class="share-sk h-2.5 w-16"></span>
                          </div>
                          <div class="grid grid-cols-[100px_1fr] gap-3 border-b border-gray-100 px-3 py-2.5">
                            <span class="share-sk h-2.5 w-14"></span>
                            <span class="share-sk h-2.5 w-4/5"></span>
                          </div>
                          <div class="grid grid-cols-[100px_1fr] gap-3 px-3 py-2.5">
                            <span class="share-sk h-2.5 w-12"></span>
                            <span class="share-sk h-2.5 w-11/12"></span>
                          </div>
                        </div>
                        <div class="share-sk h-3 w-4/5"></div>
                        <div class="share-sk h-3 w-3/5"></div>
                      </div>
                    </div>
                  </div>
                </div>

                <!-- 第 2 轮骨架 -->
                <div class="turn">
                  <div class="turn-mark">
                    <span class="share-sk h-2.5 w-3"></span>
                  </div>
                  <div class="msg-row msg-row-user">
                    <div class="share-sk-blue h-[42px] w-60 max-w-[78%] rounded-[16px_16px_6px_16px]"></div>
                    <div class="avatar-user share-sk-blue !bg-none"></div>
                  </div>
                  <div class="msg-row msg-row-ai">
                    <div class="avatar-ai share-sk"></div>
                    <div class="bubble-ai">
                      <div class="space-y-2.5">
                        <div class="share-sk h-3 w-11/12"></div>
                        <div class="share-sk h-3 w-3/4"></div>
                        <div class="share-sk h-3 w-2/5"></div>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            </div>
            <p class="mt-3 text-center text-[11.5px] text-gray-400">正在加载分享内容…</p>
          </main>
        </div>
      </div>
    </div>

    <!-- 失效 / 出错 -->
    <div v-else-if="phase === 'error'" class="grid min-h-screen place-items-center px-4">
      <ShareGoneCard
        :message="errorMessage"
        :owner-display="meta?.owner_display || ''"
        @reload="reloadPage"
      />
    </div>

    <!-- 需要密码 -->
    <div v-else-if="phase === 'locked'" class="grid min-h-screen place-items-center px-4">
      <ShareLockCard
        :title="meta?.title || '对方给你分享了一段会话'"
        :owner-display="meta?.owner_display || ''"
        :expiry-label="expiryLabel"
        submit-label="查看会话"
        :error="unlockError"
        :busy="unlocking"
        @submit="onUnlock"
      />
    </div>

    <!--
      正文。
      根容器锁成视口高度、右侧正文列自己滚：全局 `style.css` 给 html/body/#app 设了
      `overflow-x: hidden`，body 因此成了滚动容器，`position: sticky` 找不到可滚动的
      祖先会退化成普通定位——侧栏与顶栏就都不跟随了。把滚动关进这一列，sticky 才生效。
    -->
    <div
      v-else-if="phase === 'ready'"
      class="share-shell share-reading-area"
      :data-reading-style="readingPrefs.styleId"
      :data-reading-size="readingPrefs.size"
      :class="{
        'share-hide-turn-no': readingPrefs.hideTurnNo,
        'share-hide-avatars': readingPrefs.hideAvatars,
        'share-hide-footer': readingPrefs.hideFooter,
      }"
    >
      <div class="doc-layout" :class="`toc-${tocMode}`">
        <!-- 左侧目录 -->
        <aside
          v-if="tocMode === 'expand' || tocMode === 'rail'"
          class="toc-side border-r border-gray-200/70 bg-[#fbfcfe] px-3 py-4"
          aria-label="会话目录"
          @scroll.passive="hideRailTooltip"
        >
          <div class="toc-overview rounded-xl border border-gray-200 bg-white px-2.5 py-2">
            <dl class="space-y-px">
              <div class="flex items-baseline justify-between gap-2 text-[10.5px] text-gray-500">
                <dt>分享人</dt><dd class="font-bold text-gray-700">{{ meta?.owner_display || '—' }}</dd>
              </div>
              <div class="flex items-baseline justify-between gap-2 text-[10.5px] text-gray-500">
                <dt>智能体</dt><dd class="truncate font-bold text-gray-700">{{ agentName || '—' }}</dd>
              </div>
              <div class="flex items-baseline justify-between gap-2 text-[10.5px] text-gray-500">
                <dt>轮次</dt><dd class="font-bold text-gray-700">{{ turnSummary }}</dd>
              </div>
              <div class="flex items-baseline justify-between gap-2 text-[10.5px] text-gray-500">
                <dt>对话时间</dt><dd class="font-bold text-gray-700">{{ conversationAtText || '—' }}</dd>
              </div>
              <div class="flex items-baseline justify-between gap-2 text-[10.5px] text-gray-500">
                <dt>有效期</dt>
                <dd class="font-bold" :class="expirySoon ? 'text-amber-700' : 'text-gray-700'">{{ expiryLabel }}</dd>
              </div>
            </dl>
          </div>

          <div class="toc-head mt-3 flex items-center justify-between gap-1.5 px-1 pb-1.5">
            <span class="toc-head-title text-[10px] font-extrabold uppercase tracking-[0.08em] text-gray-400">问题导航</span>
            <span class="flex items-center gap-1">
              <button
                type="button"
                class="toc-btn"
                title="改成悬浮目录（正文全宽，入口跟着滚动走）"
                aria-label="改成悬浮目录"
                @click="handleTocModeClick('float')"
              >
                <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
                  <rect x="2.4" y="3.4" width="11.2" height="3.6" rx="1.8" /><path d="M2.6 11.2h6.8" />
                </svg>
              </button>
              <button type="button" class="toc-btn" title="收起目录" aria-label="收起目录为图标条" @click="handleTocModeClick('rail')">
                <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">
                  <rect x="1.6" y="2.6" width="12.8" height="10.8" rx="2.4" /><path d="M6.3 2.6v10.8" /><path d="M4.7 6.4L3.1 8l1.6 1.6" />
                </svg>
              </button>
            </span>
          </div>

          <nav aria-label="问题导航">
            <ol class="flex flex-col gap-px">
              <li v-for="item in tocItems" :key="item.index">
                <a
                  :href="`#turn-${item.index}`"
                  :data-q="item.summary"
                  class="toc-item"
                  :class="{ 'is-active': activeTurn === item.index }"
                  @click.prevent="jumpToTurn(item.index)"
                  @mouseenter="showRailTooltip($event, item.summary)"
                  @focus="showRailTooltip($event, item.summary)"
                  @mouseleave="hideRailTooltip"
                  @blur="hideRailTooltip"
                >
                  <b class="toc-item-no">{{ item.index }}</b>
                  <span class="toc-item-label">{{ item.label }}</span>
                </a>
              </li>
            </ol>
          </nav>

          <div class="toc-rail-expand mt-2.5 flex justify-center">
            <button type="button" class="toc-btn" title="展开目录" aria-label="展开目录" @click="handleTocModeClick('expand')">
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round">
                <path d="M2.6 4.4h10.8M2.6 8h10.8M2.6 11.6h10.8" />
              </svg>
            </button>
          </div>
        </aside>

        <!-- 右侧正文（本列的滚动条才是页面滚动） -->
        <div ref="docScroller" class="doc-col" @scroll.passive="handleDocScroll">
          <header
            ref="headEl"
            class="share-head sticky top-0 border-b border-gray-200/70 bg-[#f6f7fb]/90 backdrop-blur"
            :class="stylePopoverOpen || exportMenuOpen ? 'z-30' : 'z-20'"
            :data-head="headCollapsed ? 'collapsed' : 'expanded'"
          >
            <!--
              顶栏用 grid 而不是「左列 + 右动作区」两栏：窄屏下左列会被动作区挤到 ~180px，
              品牌名与「由 xx 分享」会在任意字间断行、把顶栏撑成四五行（用户截图反馈）。
              现在是「第 1 行品牌 + 动作」「第 2 行标题」「第 3 行 chips」，后两行跨满整宽。
            -->
            <div class="head-inner relative mx-auto w-full max-w-[820px] px-5" :class="headCollapsed ? 'py-2' : 'py-3'">
              <!-- 收起态：滚过一段距离后只剩一行，把垂直空间还给正文（用 v-show + @media print 确保同步打印必出完整头） -->
              <div v-show="headCollapsed" class="hd-mini">
                <img v-if="brandIconUrl" :src="brandIconUrl" alt="" class="h-4 w-4 shrink-0 rounded-[5px]" />
                <span v-else class="h-4 w-4 shrink-0 rounded-[5px] bg-primary/15" aria-hidden="true"></span>
                <span class="hd-mini-title">{{ shareTitle }}</span>
              </div>

              <!-- 展开态第一行左：品牌条（分享人已下沉到 chips 行，这里只留 logo + 产品名 + 只读徽标） -->
              <div v-show="!headCollapsed" class="hd-brand">
                <ShareBrandBar padless />
              </div>

                <!--
                  动作区固定在首行右侧：收起态也必须够得着目录，否则「目录完全收起 + 顶部收起」
                  会让访客彻底没有打开目录的入口。窄屏（< 820px）无论历史偏好是否为 float，
                  一律走顶栏目录入口，避免悬浮胶囊压挡靠右的用户气泡。
                  「复制链接」只留在页脚——地址栏里就是这条链接，顶栏位置要留给目录与折叠。
                -->
                <div class="head-acts relative flex shrink-0 items-center gap-1.5 pt-0.5">
                  <button
                    v-if="showHeaderTocButton"
                    type="button"
                    class="toc-fab"
                    :aria-expanded="floatingTocOpen"
                    @click="floatingTocOpen = !floatingTocOpen"
                  >
                    <svg width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round">
                      <path d="M2.6 4.4h10.8M2.6 8h10.8M2.6 11.6h10.8" />
                    </svg>
                    <!-- 窄屏去掉全角括号省 ~8px：顶栏第一行还要放 ✨ 与折叠按钮 -->
                    <span class="hidden md:inline">目录（{{ turns.length }}）</span>
                    <span class="md:hidden">目录 {{ turns.length }}</span>
                  </button>
                  <ShareStylePopover
                    ref="stylePopoverRef"
                    v-model="readingPrefs"
                    class="share-no-print"
                    @open-change="handleStylePopoverOpenChange"
                  />
                  <!-- 导出下拉：导出 Markdown / 复制全文 / 按当前排版打印 / 复制带排版链接 -->
                  <div ref="exportMenuRef" class="share-no-print relative hidden md:block">
                    <button
                      type="button"
                      class="h-[26px] px-2 inline-flex items-center gap-1 text-[11px] font-semibold rounded-[7px] border transition-colors whitespace-nowrap"
                      :class="exportMenuOpen
                        ? 'border-primary/35 bg-primary/5 text-primary'
                        : 'border-gray-200 bg-white text-slate-600 hover:border-gray-300 hover:bg-slate-50'"
                      title="导出 Markdown、打印或复制带当前排版的链接"
                      aria-haspopup="menu"
                      :aria-expanded="exportMenuOpen"
                      @click.stop="toggleExportMenu"
                    >
                      <svg width="12.5" height="12.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                        <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                        <polyline points="7 10 12 15 17 10" />
                        <line x1="12" y1="15" x2="12" y2="3" />
                      </svg>
                      <span>导出</span>
                      <svg width="10.5" height="10.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" class="opacity-70 transition-transform" :class="exportMenuOpen ? 'rotate-180' : ''" aria-hidden="true">
                        <path d="m6 9 6 6 6-6" />
                      </svg>
                    </button>

                    <div
                      v-if="exportMenuOpen"
                      class="absolute top-[calc(100%+8px)] right-0 z-50 w-[256px] rounded-xl border border-gray-200 bg-white p-1.5 shadow-xl text-left"
                      role="menu"
                      @click.stop
                    >
                      <button
                        type="button"
                        class="w-full text-left px-2.5 py-2 rounded-lg hover:bg-slate-50 transition-colors flex items-start gap-2.5"
                        role="menuitem"
                        @click="exportMarkdown"
                      >
                        <span class="w-7 h-7 rounded-lg bg-slate-100 text-slate-600 flex items-center justify-center shrink-0">
                          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><polyline points="14 2 14 8 20 8" /><line x1="16" y1="13" x2="8" y2="13" /><line x1="16" y1="17" x2="8" y2="17" /></svg>
                        </span>
                        <span class="min-w-0">
                          <span class="block text-xs font-semibold text-slate-800">导出 Markdown</span>
                          <span class="block text-[10.5px] text-slate-400 mt-0.5 leading-snug">下载完整多轮对话文件（.md）</span>
                        </span>
                      </button>
                      <button
                        type="button"
                        class="w-full text-left px-2.5 py-2 rounded-lg hover:bg-slate-50 transition-colors flex items-start gap-2.5"
                        role="menuitem"
                        @click="copyAllMarkdown"
                      >
                        <span class="w-7 h-7 rounded-lg bg-slate-100 text-slate-600 flex items-center justify-center shrink-0">
                          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><rect x="9" y="9" width="13" height="13" rx="2" /><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" /></svg>
                        </span>
                        <span class="min-w-0">
                          <span class="block text-xs font-semibold text-slate-800">复制全文 Markdown</span>
                          <span class="block text-[10.5px] text-slate-400 mt-0.5 leading-snug">一键粘贴到飞书文档、Notion 或笔记</span>
                        </span>
                      </button>
                      <button
                        type="button"
                        class="w-full text-left px-2.5 py-2 rounded-lg hover:bg-slate-50 transition-colors flex items-start gap-2.5"
                        role="menuitem"
                        @click="printPage"
                      >
                        <span class="w-7 h-7 rounded-lg bg-slate-100 text-slate-600 flex items-center justify-center shrink-0">
                          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><polyline points="6 9 6 2 18 2 18 9" /><path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2" /><rect x="6" y="14" width="12" height="8" /></svg>
                        </span>
                        <span class="min-w-0">
                          <span class="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
                            <span>打印 / 另存 PDF</span>
                            <span class="inline-flex px-1.5 py-0 rounded-full bg-primary/10 text-primary text-[9.5px] font-semibold">
                              {{ currentReadingStyle.name }}
                            </span>
                          </span>
                          <span class="block text-[10.5px] text-slate-400 mt-0.5 leading-snug">按当前排版与净化设置调用打印机</span>
                        </span>
                      </button>
                      <div class="my-1 mx-1.5 h-px bg-gray-100" />
                      <button
                        type="button"
                        class="w-full text-left px-2.5 py-2 rounded-lg hover:bg-slate-50 transition-colors flex items-start gap-2.5"
                        role="menuitem"
                        @click="copyStyledLink"
                      >
                        <span class="w-7 h-7 rounded-lg bg-slate-100 text-slate-600 flex items-center justify-center shrink-0">
                          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71" /><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71" /></svg>
                        </span>
                        <span class="min-w-0">
                          <span class="block text-xs font-semibold text-slate-800">复制带当前排版的链接</span>
                          <span class="block font-mono text-[10.5px] text-slate-400 mt-0.5 truncate">{{ styledLinkPreview }}</span>
                        </span>
                      </button>
                    </div>
                  </div>
                  <button
                    type="button"
                    class="hd-toggle"
                    :aria-expanded="!headCollapsed"
                    :aria-label="headCollapsed ? '展开顶部信息' : '收起顶部信息'"
                    :title="headCollapsed ? '展开顶部信息' : '收起顶部信息'"
                    @click="toggleHeadCollapsed"
                  >
                    <svg
                      width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor"
                      stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"
                      :class="headCollapsed ? 'rotate-180' : ''"
                    >
                      <path d="M4 10l4-4 4 4" />
                    </svg>
                  </button>
                </div>

              <!--
                展开态第二、三行：标题与 chips 跨满整宽。
                这一步不能省——若仍把 chips 留在被动作区挤窄的左列里，加一个「由 xx 分享」
                芯片就会各占一行，顶栏反而更高。
              -->
              <h1 v-show="!headCollapsed" class="hd-title mt-1.5 text-[17px] font-extrabold leading-snug text-gray-900">
                {{ shareTitle }}
              </h1>

              <div v-show="!headCollapsed" class="hd-chips mt-2 flex flex-wrap items-center gap-1.5">
                <span class="chip">{{ turns.length }} 轮问答</span>
                <span v-if="conversationAtText" class="chip">对话时间 {{ conversationAtText }}</span>
                <span class="chip" :class="expirySoon ? 'chip-warn' : ''" :title="expiryTitle">{{ expiryLabel }}</span>
                <!-- 分享人是元信息而不是标签，用虚线芯片与上面三个状态芯片区分 -->
                <span class="chip border-dashed">由 {{ meta?.owner_display || '匿名用户' }} 分享</span>
              </div>


              <!-- 完全收起 / 窄屏：浮层挂在顶栏动作区下方，紧贴「目录」按钮 -->
              <ShareTocPanel
                v-if="showHeaderTocButton && floatingTocOpen"
                class="toc-panel-header"
                :items="tocItems"
                :count="turns.length"
                :active-turn="activeTurn"
                :show-expand="!isNarrow"
                @select="jumpToTurn"
                @close="floatingTocOpen = false"
                @expand="handleTocModeClick('expand')"
              />
            </div>
          </header>

          <!--
            悬浮目录：跟着滚动走的胶囊入口。默认半透明（不抢正文注意力），hover / 聚焦 / 展开才高亮。
            top 用头部实测高度算，头部收起变矮时胶囊会跟着上移，不会压在标题上。
            窄屏时隐藏胶囊、统一走顶栏入口，避免压住右侧用户气泡。
          -->
          <div
            v-if="!isNarrow && tocMode === 'float' && headHeight > 0"
            class="toc-pill-wrap"
            :style="{ top: `${headHeight + 8}px` }"
          >
            <button
              type="button"
              class="toc-pill"
              :aria-expanded="floatingTocOpen"
              aria-label="打开目录"
              @click="floatingTocOpen = !floatingTocOpen"
            >
              <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round">
                <path d="M2.6 4.4h10.8M2.6 8h10.8M2.6 11.6h10.8" />
              </svg>
              <span>目录</span>
              <span class="toc-pill-badge">{{ turns.length }}</span>
            </button>
            <ShareTocPanel
              v-if="floatingTocOpen"
              class="toc-panel-float"
              :items="tocItems"
              :count="turns.length"
              :active-turn="activeTurn"
              :show-expand="!isNarrow"
              @select="jumpToTurn"
              @close="floatingTocOpen = false"
              @expand="handleTocModeClick('expand')"
            />
          </div>

          <main class="mx-auto w-full max-w-[820px] px-5 pb-4 pt-4">
            <div class="share-reading-paper">
              <div class="space-y-3.5">
              <article
                v-for="turn in turns"
                :id="`turn-${turn.index}`"
                :key="turn.index"
                :data-turn="turn.index"
                :aria-label="`第 ${turn.index} 轮问答`"
                class="turn scroll-mt-[132px]"
                :style="{ scrollMarginTop: `${Math.max(headHeight + 16, 64)}px` }"
              >
                <!-- 轮次标记刻意做得很弱：默认只有一个浅灰编号，时间 hover 才淡入；复制浮标内嵌在消息气泡内，隐藏轮次序号后仍可复制 -->
                <div class="turn-mark">
                  <span class="turn-no">{{ turn.index }}</span>
                  <span class="turn-time">{{ turnStamp(turn) }}</span>
                </div>

                <div v-if="turn.question" class="msg-row msg-row-user">
                  <div class="bubble-user">
                    <button
                      type="button"
                      class="bubble-copy-btn bubble-copy-user share-no-print"
                      :title="copied === `q-${turn.index}` ? '已复制提问' : '复制提问'"
                      aria-label="复制提问"
                      @click="copyTurn(turn, 'question')"
                    >
                      <svg v-if="copied === `q-${turn.index}`" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12" /></svg>
                      <svg v-else width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2" /><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" /></svg>
                    </button>
                    <span class="bubble-user-text">{{ turn.question }}</span>
                  </div>
                  <div class="avatar-user" aria-hidden="true">{{ ownerInitial }}</div>
                </div>

                <div class="msg-row msg-row-ai">
                  <div class="avatar-ai" aria-hidden="true">AI</div>
                  <div class="bubble-ai">
                    <button
                      v-if="turn.answer"
                      type="button"
                      class="bubble-copy-btn bubble-copy-ai share-no-print"
                      :title="copied === `a-${turn.index}` ? '已复制回答' : '复制回答'"
                      aria-label="复制回答"
                      @click="copyTurn(turn, 'answer')"
                    >
                      <svg v-if="copied === `a-${turn.index}`" width="13.5" height="13.5" viewBox="0 0 24 24" fill="none" stroke="#16a34a" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12" /></svg>
                      <svg v-else width="13.5" height="13.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2" /><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" /></svg>
                    </button>
                    <div class="markdown-body text-[13.5px] leading-[1.75] text-gray-800">
                      <MessageRenderer
                        v-if="turn.answer"
                        :content="turn.answer"
                        theme="default"
                        hide-quick-buttons
                        :readonly="true"
                        @open-canvas="handleCanvasPreview"
                        @preview-generated-file="handleGeneratedFilePreview"
                      />
                      <p v-else class="text-[12px] text-gray-400">这一轮没有回答正文</p>
                    </div>
                  </div>
                </div>
              </article>
              </div>
            </div>

            <div v-if="turns.length === 0" class="py-16 text-center text-[12px] text-gray-400">
              这个会话没有可展示的正文
            </div>

            <footer class="share-snapshot-footer mt-3 flex flex-wrap items-center gap-x-2 gap-y-1.5 rounded-xl border border-gray-200 bg-white px-3.5 py-2.5 text-[10.5px] text-gray-400">
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <rect x="4.5" y="10" width="15" height="10.5" rx="2.5" /><path d="M8.5 10V7a3.5 3.5 0 017 0v3" />
              </svg>
              <span>只读快照 · 冻结于 {{ shareCreatedAtText || '分享创建时' }}，不会随原会话更新</span>
              <span class="ml-auto flex gap-1.5">
                <button type="button" class="turn-tool" @click="printPage">打印 / 存为 PDF</button>
                <button type="button" class="turn-tool" @click="copyLink">{{ copied === 'link' ? '已复制' : '复制链接' }}</button>
              </span>
            </footer>
          </main>
        </div>
      </div>
    </div>

    <!-- 图标条悬停摘要：fixed 定位放在滚动容器外，避免侧栏 overflow-y: auto 裁切气泡 -->
    <div
      v-if="phase === 'ready' && railTooltip && tocMode === 'rail' && !isNarrow"
      class="rail-tooltip"
      role="tooltip"
      :style="{ top: `${railTooltip.top}px`, left: `${railTooltip.left}px` }"
    >{{ railTooltip.text }}</div>

    <!-- 防截屏水印：当前查看时间 + 分享人账号名（按条分享可开关，打印时隐藏） -->
    <ShareWatermark
      v-if="phase === 'ready'"
      :owner-display="meta?.owner_display || ''"
      :enabled="meta?.watermark_enabled !== false"
    />

    <!-- 轻量操作反馈气泡（独立路由无 Dashboard Toast 宿主，打印自动隐藏） -->
    <div
      v-if="shareNotice"
      class="share-no-print fixed bottom-6 left-1/2 -translate-x-1/2 z-50 rounded-full bg-slate-900/90 px-4 py-1.5 text-xs font-semibold text-white shadow-lg backdrop-blur-sm pointer-events-none"
      role="status"
      aria-live="polite"
    >
      {{ shareNotice }}
    </div>

    <!-- 回到顶部 -->
    <button
      v-if="phase === 'ready' && showBackTop"
      type="button"
      class="fixed bottom-6 right-6 z-30 grid h-10 w-10 place-items-center rounded-full border border-gray-200 bg-white text-gray-500 shadow-lg hover:border-primary hover:text-primary"
      aria-label="回到顶部"
      @click="scrollToTop"
    >
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M12 19V5M5 12l7-7 7 7" />
      </svg>
    </button>
  </div>

  <LogFilePreviewModal
    :open="!!filePreview"
    :payload="filePreview"
    @close="closeFilePreview"
  />
</template>

<script setup lang="ts">
/**
 * 公开只读分享页（方案 B：阅读器化）。
 *
 * 加载顺序刻意分三步：先取元信息（不带内容、不计数），再判断要不要密码，最后才取正文。
 * 令牌存 sessionStorage 而不是 URL query——URL 会进浏览器历史、Referer 和访问日志。
 *
 * 三个形态约束：
 *
 * 1. **固定浅色**：公开链接不跟随访客的系统主题，避免深色下 Markdown 对比度失控；
 * 2. **访问态只走 sessionStorage**：第三方 iframe 里 localStorage 可能被拦，token 不能被它拖累；
 *    目录折叠偏好是纯 UI 偏好，允许走 localStorage，读写失败一律静默降级；
 * 3. **不上登录态依赖**：除 `MessageRenderer` 的 `readonly` 分支外，页面不请求任何需要鉴权的接口。
 */
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import {
  fetchShareContent,
  fetchShareMeta,
  unlockShare,
  type ShareContent,
  type ShareMessage,
  type ShareMeta,
} from '@/api/chatShare'
import ShareBrandBar from '@/components/share/ShareBrandBar.vue'
import ShareGoneCard from '@/components/share/ShareGoneCard.vue'
import ShareLockCard from '@/components/share/ShareLockCard.vue'
import ShareMessageSkeleton from '@/components/share/ShareMessageSkeleton.vue'
import ShareStylePopover from '@/components/share/ShareStylePopover.vue'
import ShareTocPanel from '@/components/share/ShareTocPanel.vue'
import ShareWatermark from '@/components/share/ShareWatermark.vue'
import '@/styles/shareConversationReadingThemes.css'
import { useBranding } from '@/composables/useBranding'
import { useReadonlyFilePreview } from '@/composables/useReadonlyFilePreview'
import { copyToClipboard } from '@/utils/clipboard'
import { formatRemaining } from '@/utils/shareExpiry'
import { installSharePageGuard } from '@/utils/sharePageGuard'
import { formatShareDateTime, formatShareMessageStamp, parseShareTime } from '@/utils/shareTime'
import {
  readTocMode,
  resolveDefaultTocMode,
  writeTocMode,
  type TocMode,
} from '@/utils/shareReaderToc'
import {
  buildSharedConversationMarkdown,
  buildSharedMarkdownFilename,
  buildStyledShareUrl,
  getShareReadingStyle,
  readShareReadingPrefs,
  resolveStyleIdFromQuery,
  saveShareReadingPrefs,
  type ShareReadingPrefs,
} from '@/utils/shareReadingStyle'

// echarts / mermaid 体积大，渲染内核必须懒加载，不能压进分享页首屏包；
// 补上 loadingComponent + 80ms delay，既避免本地秒开时闪烁，又消除首次加载时 AI 气泡短暂白框。
const MessageRenderer = defineAsyncComponent({
  loader: () => import('@/components/MessageRenderer.vue'),
  loadingComponent: ShareMessageSkeleton,
  delay: 80,
})
// 文件预览弹窗同理懒加载：访客多数时候只是读文字，不该为「可能点开一个附件」付首屏成本
const LogFilePreviewModal = defineAsyncComponent(
  () => import('@/components/chat/LogFilePreviewModal.vue'),
)

// 回答里的 PDF / Office / 图片链接原本在 readonly 下会被渲染器拦掉默认行为，点了没反应；
// 接上只读预览后访客至少能看一眼文件（产物链接自带 token，无需登录态）。
const {
  filePreview,
  closeFilePreview,
  handleCanvasPreview,
  handleGeneratedFilePreview,
} = useReadonlyFilePreview()

type Phase = 'loading' | 'locked' | 'ready' | 'error'

/** 一轮问答：把快照里的 user / assistant 两条消息折叠成一张卡。 */
interface ShareTurn {
  index: number
  question: string
  answer: string
  created_at: string | null
}

const route = useRoute()
const shareId = computed(() => String(route.params.shareId || ''))

const phase = ref<Phase>('loading')
const meta = ref<ShareMeta | null>(null)
const content = ref<ShareContent | null>(null)
const unlocking = ref(false)
const unlockError = ref('')
const errorMessage = ref('')
const copied = ref('')

const tokenKey = computed(() => `share_token:${shareId.value}`)

/* ----------------------------- 品牌 ----------------------------- */
const { branding, brandingReady, loadBranding } = useBranding()
const brandName = computed(() => branding.value.product_name || 'NanZi AI Agent')
/** 收起态只画 logo：品牌未就绪时用同尺寸占位，避免默认 logo 闪一下 */
const brandIconUrl = computed(() => (brandingReady.value ? branding.value.icon_url || '' : ''))

/* ----------------------------- 正文派生 ----------------------------- */
const turns = computed<ShareTurn[]>(() => {
  const out: ShareTurn[] = []
  for (const message of content.value?.messages || []) {
    if (message.role === 'user') {
      out.push({
        index: out.length + 1,
        question: message.content,
        answer: '',
        created_at: message.created_at,
      })
      continue
    }
    // assistant：仅当上一轮尚无回答时并入；连续 assistant 或首条即为 assistant 时单独成轮，
    // 否则第二段回答会覆盖丢弃前一段
    const last = out[out.length - 1]
    if (!last || last.answer) {
      out.push({
        index: out.length + 1,
        question: '',
        answer: message.content,
        created_at: message.created_at,
      })
    } else {
      last.answer = message.content
    }
  }
  return out
})

const shareTitle = computed(() => content.value?.title || meta.value?.title || '会话分享')

const agentName = computed(() => content.value?.agent_name || meta.value?.agent_name || '')

/**
 * 用户侧头像里的字：分享人显示名的首字。
 *
 * 分享快照里的 user 消息必然全部来自分享人本人（后端按 owner_user_id 过滤），
 * 所以这里放首字而不是真实头像——`ShareMeta` 也没有头像字段。与聊天页一致：
 * 用户消息右侧同样有头像，分享页缺一块会让左右失衡。
 */
const ownerInitial = computed(() => {
  const name = String(meta.value?.owner_display || '').trim()
  return name ? name.slice(0, 1) : '我'
})

const conversationAt = computed<string | null>(() => {
  const first = (content.value?.messages || []).find((m) => m.created_at)
  return first?.created_at || null
})
const conversationAtText = computed(() => formatShareDateTime(conversationAt.value))

/** 会话时长：首条到最后一条消息，只用于目录里的「6 轮 · 41 分钟」。 */
const turnSummary = computed(() => {
  const list = content.value?.messages || []
  const stamps = list
    .map((m: ShareMessage) => parseShareTime(m.created_at))
    .filter((value): value is Date => value !== null)
  const first = stamps[0]
  const last = stamps[stamps.length - 1]
  if (!first || !last) return `${turns.value.length} 轮`
  const spanMinutes = Math.round((last.getTime() - first.getTime()) / 60000)
  if (spanMinutes < 1) return `${turns.value.length} 轮`
  return `${turns.value.length} 轮 · ${spanMinutes} 分钟`
})

const shareCreatedAtText = computed(() => formatShareDateTime(meta.value?.created_at))

const expiryLabel = computed(() => {
  if (!meta.value?.expires_at) return '永久有效'
  return formatRemaining(meta.value.expires_at)
})
const expiryTitle = computed(() => {
  const exact = formatShareDateTime(meta.value?.expires_at)
  return exact ? `失效时间 ${exact}` : ''
})
/** 48 小时内到期就换琥珀色：访客可能刚收藏就失效，得让人看见。 */
const expirySoon = computed(() => {
  const target = parseShareTime(meta.value?.expires_at)
  if (!target) return false
  const diff = target.getTime() - Date.now()
  return diff > 0 && diff <= 48 * 3600 * 1000
})

/** 消息时间标签：同一轮问答的 user/assistant 共享同一个 created_at，一轮只打一次。 */
function turnStamp(turn: ShareTurn): string {
  const previous = turns.value[turn.index - 2]?.created_at || null
  return formatShareMessageStamp(turn.created_at, previous)
}

/* ----------------------------- 目录折叠 ----------------------------- */
const tocMode = ref<TocMode>('expand')
const floatingTocOpen = ref(false)

/* ----------------------------- 排版样式偏好与导出下拉 ----------------------------- */
const stylePopoverRef = ref<{ close: () => void } | null>(null)
const stylePopoverOpen = ref(false)
const exportMenuRef = ref<HTMLElement | null>(null)
const exportMenuOpen = ref(false)

const initShareReadingPrefs = (): ShareReadingPrefs => {
  const saved = readShareReadingPrefs(tocStorage())
  const queryStyle = resolveStyleIdFromQuery(route.query.style)
  return queryStyle ? { ...saved, styleId: queryStyle } : saved
}

const readingPrefs = ref<ShareReadingPrefs>(initShareReadingPrefs())
const currentReadingStyle = computed(() => getShareReadingStyle(readingPrefs.value.styleId))
const styledLinkPreview = computed(() =>
  readingPrefs.value.styleId === 'default'
    ? `/share/${shareId.value}`
    : `/share/${shareId.value}?style=${readingPrefs.value.styleId}`,
)
watch(readingPrefs, (next) => saveShareReadingPrefs(next, tocStorage()), { deep: true })
watch(
  () => route.query.style,
  (next) => {
    const queryStyle = resolveStyleIdFromQuery(next)
    if (queryStyle && queryStyle !== readingPrefs.value.styleId) {
      readingPrefs.value = { ...readingPrefs.value, styleId: queryStyle }
    }
  },
)

function closeExportMenu(): void {
  exportMenuOpen.value = false
}

function toggleExportMenu(): void {
  const next = !exportMenuOpen.value
  exportMenuOpen.value = next
  if (next) {
    stylePopoverRef.value?.close()
    floatingTocOpen.value = false
    hideRailTooltip()
  }
}

function handleStylePopoverOpenChange(open: boolean): void {
  stylePopoverOpen.value = open
  if (open) {
    closeExportMenu()
    floatingTocOpen.value = false
    hideRailTooltip()
  }
}

const shareNotice = ref('')
let shareNoticeTimer: number | null = null
function showShareNotice(message: string): void {
  shareNotice.value = message
  if (shareNoticeTimer !== null) window.clearTimeout(shareNoticeTimer)
  shareNoticeTimer = window.setTimeout(() => {
    shareNotice.value = ''
    shareNoticeTimer = null
  }, 2000)
}

/** 窄屏（< 820px）：侧栏被 CSS 隐藏，目录整体改成顶栏浮层，与 `hidden` 共用同一套 UI。 */
const NARROW_MAX_WIDTH = 820
const isNarrow = ref(false)

function syncNarrow(): void {
  isNarrow.value = typeof window !== 'undefined' && window.innerWidth < NARROW_MAX_WIDTH
}

interface TocItem {
  index: number
  label: string
  summary: string
}

const tocItems = computed<TocItem[]>(() =>
  turns.value.map((turn) => {
    const question = (turn.question || '（无提问正文）').replace(/\s+/g, ' ').trim()
    return {
      index: turn.index,
      label: question.length > 26 ? `${question.slice(0, 26)}…` : question,
      summary: question.length > 56 ? `${question.slice(0, 56)}…` : question,
    }
  }),
)

function tocStorage(): Storage | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage
  } catch {
    return null
  }
}

function setTocMode(mode: TocMode): void {
  tocMode.value = mode
  floatingTocOpen.value = false
  writeTocMode(mode, tocStorage())
}

/** 目录折叠记忆中「用户是否显式选过」：选过就不再被窗口宽度覆盖。 */
let userChoseToc = false

function handleTocModeClick(mode: TocMode): void {
  userChoseToc = true
  setTocMode(mode)
}

/* ----------------------------- 滚动与当前轮 ----------------------------- */
const activeTurn = ref<number | null>(null)
let observer: IntersectionObserver | null = null
const readProgress = ref(0)
const showBackTop = ref(false)

/**
 * 顶部信息可折叠：滚过 160px 自动收成一行（品牌 + 标题），滚回 60px 以内自动展开。
 *
 * 用户手动点过箭头就以手动为准（`headPinned`），直到滚回顶部才交还给自动——
 * 否则「往上翻一点看标题」会被下一次滚动立刻收回去，手感像在跟页面打架。
 */
const headCollapsed = ref(false)
let headPinned = false

/** 正文列是唯一滚动容器；顶部折叠、进度条、回顶都读它的 scrollTop。 */
const docScroller = ref<HTMLElement | null>(null)
const headEl = ref<HTMLElement | null>(null)
/** 头部实测高度：悬浮胶囊要贴在它下面；同时记录展开/收起态高度用于防折叠震荡 */
const headHeight = ref(0)
let expandedHeadHeight = 0
let collapsedHeadHeight = 40
let headResizeObserver: ResizeObserver | null = null

/**
 * 顶栏是否渲染「目录」按钮：
 * - 完全收起（hidden）时显示；
 * - 窄屏（< 820px）无论偏好是否为 float，统一走顶栏入口，避免悬浮胶囊压挡右侧用户气泡。
 */
const showHeaderTocButton = computed(() => tocMode.value === 'hidden' || isNarrow.value)

/** 图标条悬停提示（fixed 定位，不与侧栏滚动冲突） */
const railTooltip = ref<{ text: string; top: number; left: number } | null>(null)

function showRailTooltip(event: Event, text: string): void {
  if (tocMode.value !== 'rail' || isNarrow.value || !text) return
  const el = event.currentTarget as HTMLElement | null
  if (!el) return
  const rect = el.getBoundingClientRect()
  railTooltip.value = {
    text,
    top: Math.round(rect.top + rect.height / 2),
    left: Math.round(rect.right + 10),
  }
}

function hideRailTooltip(): void {
  railTooltip.value = null
}

function syncHeadHeight(): void {
  const height = headEl.value?.offsetHeight || 0
  headHeight.value = height
  if (height > 0) {
    if (headCollapsed.value) collapsedHeadHeight = height
    else expandedHeadHeight = height
  }
}

function setHeadCollapsed(collapsed: boolean): void {
  headCollapsed.value = collapsed
}

function toggleHeadCollapsed(): void {
  headCollapsed.value = !headCollapsed.value
  headPinned = true
}

function handleDocScroll(): void {
  const el = docScroller.value
  if (!el) return
  const max = el.scrollHeight - el.clientHeight
  readProgress.value = max > 0 ? Math.min(100, Math.max(0, (el.scrollTop / max) * 100)) : 0
  showBackTop.value = el.scrollTop > 240

  // 防止短页面 / 长折行标题在折叠瞬间因内容变短导致 scrollTop 被夹紧回 < 60px，引起反复弹跳
  const collapseDelta = Math.max(0, expandedHeadHeight - collapsedHeadHeight)
  const canAutoCollapse = max > 160 + collapseDelta + 60

  if (el.scrollTop < 40) headPinned = false
  if (!headPinned) {
    if (canAutoCollapse && el.scrollTop > 160) setHeadCollapsed(true)
    else if (el.scrollTop < 60) setHeadCollapsed(false)
  }
}

function scrollToTop(): void {
  docScroller.value?.scrollTo({ top: 0, behavior: 'smooth' })
  headPinned = false
  setHeadCollapsed(false)
}

/**
 * 浮层目录的关闭方式：点浮层外面、或按 Esc。
 *
 * 之前只有 ✕ 一个出口——点开之后想关掉必须精确点到那个 18px 的小按钮，
 * 在窄屏上尤其难受。触发按钮本身不在这里处理（它自己 toggle）。
 */
function handleDocumentPointerDown(event: Event): void {
  if (!floatingTocOpen.value) return
  const target = event.target
  if (!(target instanceof Element)) return
  if (
    target.closest('.toc-panel') ||
    target.closest('.toc-fab') ||
    target.closest('.toc-pill') ||
    target.closest('.toc-side')
  ) {
    return
  }
  floatingTocOpen.value = false
}

function handleExportMenuOutsidePointerDown(event: PointerEvent): void {
  if (!exportMenuOpen.value) return
  if (exportMenuRef.value && !exportMenuRef.value.contains(event.target as Node)) {
    closeExportMenu()
  }
}

function handleDocumentKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    if (exportMenuOpen.value) closeExportMenu()
    if (floatingTocOpen.value) floatingTocOpen.value = false
  }
}

async function jumpToTurn(index: number): Promise<void> {
  floatingTocOpen.value = false
  hideRailTooltip()
  const target = document.getElementById(`turn-${index}`)
  if (!target) return
  const scroller = docScroller.value
  if (scroller) {
    // 顶部展开态直接跳到下方轮次时，中途触发自动折叠会让正文瞬间上移导致滚偏：
    // 先预判是否会过折叠阈值，提前折好并重测头高再滚动。
    const scrollerRect = scroller.getBoundingClientRect()
    const initialOffset = Math.max(headHeight.value + 16, 64)
    const initialNextTop = Math.max(
      0,
      scroller.scrollTop + (target.getBoundingClientRect().top - scrollerRect.top) - initialOffset,
    )
    const max = scroller.scrollHeight - scroller.clientHeight
    const collapseDelta = Math.max(0, expandedHeadHeight - collapsedHeadHeight)
    const canAutoCollapse = max > 160 + collapseDelta + 60
    if (!headPinned && !headCollapsed.value && canAutoCollapse && initialNextTop > 160) {
      setHeadCollapsed(true)
      await nextTick()
      syncHeadHeight()
    }
    const finalRect = target.getBoundingClientRect()
    const finalScrollerRect = scroller.getBoundingClientRect()
    const offset = Math.max(headHeight.value + 16, 64)
    const nextTop = Math.max(
      0,
      scroller.scrollTop + (finalRect.top - finalScrollerRect.top) - offset,
    )
    scroller.scrollTo({ top: nextTop, behavior: 'smooth' })
    return
  }
  target.scrollIntoView({ block: 'start', behavior: 'smooth' })
}

/** 目录高亮：只认进入视口中段的卡片，避免「跳到某轮后上下两轮同时高亮」。 */
function setupTurnObserver(): void {
  observer?.disconnect()
  observer = null
  if (typeof IntersectionObserver === 'undefined') return
  observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue
        const index = Number((entry.target as HTMLElement).dataset.turn || 0)
        if (index) activeTurn.value = index
      }
    },
    {
      root: docScroller.value || null,
      // 吸顶头部会盖住视口顶部，用 rootMargin 把判定区间压到中间段
      rootMargin: '-20% 0px -60% 0px',
    },
  )
  document.querySelectorAll<HTMLElement>('[data-turn]').forEach((el) => observer?.observe(el))
}

/* ----------------------------- 复制 / 导出 / 打印 ----------------------------- */
async function copyText(text: string, marker: string, notice?: string): Promise<void> {
  const ok = await copyToClipboard(text)
  if (!ok) return
  copied.value = marker
  if (notice) showShareNotice(notice)
  window.setTimeout(() => {
    if (copied.value === marker) copied.value = ''
  }, 1800)
}

function copyLink(): void {
  void copyText(window.location.href, 'link', '已复制分享链接')
}

function copyStyledLink(): void {
  closeExportMenu()
  const target = buildStyledShareUrl(window.location.href, readingPrefs.value.styleId)
  const label =
    readingPrefs.value.styleId === 'default'
      ? '已复制分享链接'
      : `已复制带「${currentReadingStyle.value.name}」排版的链接`
  void copyText(target, 'styled-link', label)
}

function buildCurrentShareMarkdown(): string {
  return buildSharedConversationMarkdown({
    title: shareTitle.value,
    ownerDisplay: meta.value?.owner_display || '',
    agentName: agentName.value,
    conversationAtText: conversationAtText.value,
    turns: turns.value.map((t) => ({
      index: t.index,
      question: t.question,
      answer: t.answer,
      stamp: turnStamp(t),
    })),
  })
}

function copyAllMarkdown(): void {
  closeExportMenu()
  void copyText(buildCurrentShareMarkdown(), 'all-md', `已复制全文 Markdown（${turns.value.length} 轮）`)
}

function exportMarkdown(): void {
  closeExportMenu()
  const markdown = buildCurrentShareMarkdown()
  const filename = buildSharedMarkdownFilename(shareTitle.value)
  const blob = new Blob([markdown], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  try {
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
  } finally {
    URL.revokeObjectURL(url)
  }
  showShareNotice(`已导出 ${filename}`)
}

function copyTurn(turn: ShareTurn, kind: 'question' | 'answer'): void {
  const text = kind === 'question' ? turn.question : turn.answer
  if (!text) return
  void copyText(
    text,
    `${kind === 'question' ? 'q' : 'a'}-${turn.index}`,
    kind === 'question' ? '已复制提问' : '已复制回答',
  )
}

async function printPage(): Promise<void> {
  closeExportMenu()
  stylePopoverRef.value?.close()
  handleBeforePrint()
  await nextTick()
  window.print()
}

/**
 * 打印前先把顶部展开：配合 `@media print` 强制显示 `.hd-brand / .hd-title / .hd-chips`、
 * 隐藏 `.hd-mini`，无论通过按钮还是 Cmd/Ctrl+P 快捷键打印，纸上都能拿到完整标题与元信息。
 */
let headCollapsedBeforePrint: boolean | null = null
let headPinnedBeforePrint = false

function handleBeforePrint(): void {
  if (headCollapsedBeforePrint === null) {
    headCollapsedBeforePrint = headCollapsed.value
    headPinnedBeforePrint = headPinned
  }
  headPinned = true
  setHeadCollapsed(false)
}

function handleAfterPrint(): void {
  if (headCollapsedBeforePrint === null) return
  headPinned = headPinnedBeforePrint
  setHeadCollapsed(headCollapsedBeforePrint)
  headCollapsedBeforePrint = null
}

function reloadPage(): void {
  window.location.reload()
}

/* ----------------------------- 加载流程 ----------------------------- */
function readToken(): string {
  try {
    return sessionStorage.getItem(tokenKey.value) || ''
  } catch {
    return ''
  }
}

function writeToken(token: string): void {
  try {
    if (token) sessionStorage.setItem(tokenKey.value, token)
    else sessionStorage.removeItem(tokenKey.value)
  } catch {
    /* 隐私模式下 storage 可能不可用：退化为仅本次内存有效 */
  }
}

function markError(message: string): void {
  errorMessage.value = message
  phase.value = 'error'
}

async function loadContent(token?: string): Promise<void> {
  try {
    content.value = await fetchShareContent(shareId.value, token)
    phase.value = 'ready'
  } catch (error: any) {
    const status = error?.response?.status
    if (status === 401) {
      // 缓存的令牌可能已过期：清掉后回到密码卡片，而不是直接判失败
      writeToken('')
      phase.value = 'locked'
      return
    }
    if (status === 404) {
      markError('分享可能已被作废或已过期。')
      return
    }
    markError('加载失败，请稍后重试。')
  }
}

async function boot(): Promise<void> {
  if (!shareId.value) {
    markError('链接地址不完整。')
    return
  }
  try {
    meta.value = await fetchShareMeta(shareId.value)
  } catch (error: any) {
    const status = error?.response?.status
    markError(status === 404 ? '分享可能已被作废或已过期。' : '加载失败，请稍后重试。')
    return
  }

  if (meta.value.access_mode === 'public' || meta.value.is_owner) {
    await loadContent()
    return
  }

  // 设密分享：先试上次解锁留下的令牌，401 才落回密码卡片
  const cached = readToken()
  if (cached) {
    await loadContent(cached)
    return
  }
  phase.value = 'locked'
}

/**
 * 密码卡片回传的密码。
 *
 * 输入框、显示/隐藏、大小写提示都由 `ShareLockCard` 自己管（文件分享页共用同一份），
 * 这里只负责换令牌和决定去哪一态。
 */
async function onUnlock(secret: string): Promise<void> {
  if (unlocking.value) return
  unlocking.value = true
  unlockError.value = ''
  try {
    const result = await unlockShare(shareId.value, secret)
    writeToken(result.token)
    await loadContent(result.token)
  } catch (error: any) {
    const status = error?.response?.status
    // 分享在这期间被作废/过期：留在密码卡片上没有意义，直接转到失效页
    if (status === 404) {
      markError('分享可能已被作废或已过期。')
      return
    }
    unlockError.value = status === 429 ? '输错次数过多，请 10 分钟后再试' : '密码不正确，请重新输入'
  } finally {
    unlocking.value = false
  }
}

/* ----------------------------- 生命周期 ----------------------------- */
/** 首屏按宽度 + 偏好定形态；窄屏再切宽屏时，用户没手动选过才跟随重算。 */
function applyViewportTocMode(): void {
  syncNarrow()
  if (userChoseToc) return
  tocMode.value = resolveDefaultTocMode(window.innerWidth, readTocMode(tocStorage()))
}

function handleResize(): void {
  applyViewportTocMode()
  closeExportMenu()
}

watch(
  () => content.value,
  (value) => {
    if (!value) return
    void nextTick(() => {
      setupTurnObserver()
      syncHeadHeight()
      headResizeObserver?.disconnect()
      if (headResizeObserver && headEl.value) headResizeObserver.observe(headEl.value)
    })
  },
)

watch(
  () => [content.value?.title, brandName.value] as const,
  ([title, brand]) => {
    if (!content.value) return
    document.title = title ? `${title} - ${brand}` : brand
  },
  { immediate: true },
)

watch(
  () => shareId.value,
  (next, prev) => {
    if (!next || next === prev) return
    phase.value = 'loading'
    meta.value = null
    content.value = null
    unlockError.value = ''
    errorMessage.value = ''
    activeTurn.value = null
    readProgress.value = 0
    showBackTop.value = false
    headCollapsed.value = false
    headPinned = false
    headHeight.value = 0
    expandedHeadHeight = 0
    floatingTocOpen.value = false
    closeExportMenu()
    stylePopoverRef.value?.close()
    hideRailTooltip()
    void boot()
  },
)

watch(
  () => tocMode.value,
  () => {
    floatingTocOpen.value = false
    closeExportMenu()
    stylePopoverRef.value?.close()
    hideRailTooltip()
  },
)

let cleanupPageGuard: (() => void) | null = null

onMounted(() => {
  cleanupPageGuard = installSharePageGuard()
  applyViewportTocMode()
  void loadBranding()
  window.addEventListener('resize', handleResize)
  window.addEventListener('beforeprint', handleBeforePrint)
  window.addEventListener('afterprint', handleAfterPrint)
  document.addEventListener('pointerdown', handleDocumentPointerDown)
  document.addEventListener('pointerdown', handleExportMenuOutsidePointerDown, true)
  document.addEventListener('keydown', handleDocumentKeydown)
  if (typeof ResizeObserver !== 'undefined') {
    headResizeObserver = new ResizeObserver(() => syncHeadHeight())
  }
  void boot()
})

onBeforeUnmount(() => {
  cleanupPageGuard?.()
  cleanupPageGuard = null
  observer?.disconnect()
  observer = null
  window.removeEventListener('resize', handleResize)
  window.removeEventListener('beforeprint', handleBeforePrint)
  window.removeEventListener('afterprint', handleAfterPrint)
  document.removeEventListener('pointerdown', handleDocumentPointerDown)
  document.removeEventListener('pointerdown', handleExportMenuOutsidePointerDown, true)
  document.removeEventListener('keydown', handleDocumentKeydown)
  if (shareNoticeTimer !== null) {
    window.clearTimeout(shareNoticeTimer)
    shareNoticeTimer = null
  }
  headResizeObserver?.disconnect()
  headResizeObserver = null
})
</script>

<style scoped>
/* 分享页固定浅色：公开链接不跟随访客的系统主题，避免深色下 Markdown 对比度失控 */
:deep(.markdown-body) {
  color: #1f2937;
  word-break: break-word;
}
:deep(.markdown-body table) {
  width: 100%;
  border-collapse: collapse;
}
:deep(.markdown-body th),
:deep(.markdown-body td) {
  border: 1px solid #e5e7eb;
  padding: 6px 10px;
  font-size: 12px;
}

/* ---------- 骨架屏微光动效与顶部细进度条 ---------- */
.share-sk-side {
  height: 100%;
  overflow: hidden;
}
@media (max-width: 820px) {
  .share-sk-side {
    display: none;
  }
}
.toc-rail .share-sk-side {
  padding-left: 8px;
  padding-right: 8px;
}
.toc-rail .share-sk-side .toc-head {
  display: none;
}
.share-loading-bar {
  position: fixed;
  inset: 0 0 auto 0;
  z-index: 40;
  height: 2.5px;
  overflow: hidden;
  background: rgba(22, 119, 255, 0.12);
}
.share-loading-bar::after {
  content: '';
  display: block;
  width: 40%;
  height: 100%;
  border-radius: 9999px;
  background: linear-gradient(90deg, transparent, #1677ff, #60a5fa, transparent);
  animation: shareTopBarSlide 1.35s ease-in-out infinite;
}
.share-sk {
  display: inline-block;
  border-radius: 6px;
  background: linear-gradient(
    110deg,
    var(--share-sk-base, #e9edf3) 25%,
    var(--share-sk-shine, #f5f7fb) 42%,
    var(--share-sk-base, #e9edf3) 60%
  );
  background-size: 240% 100%;
  animation: shareShimmer 1.6s ease-in-out infinite;
}
.share-sk-blue {
  background: linear-gradient(110deg, #dbeafe 25%, #eff6ff 42%, #dbeafe 60%);
  background-size: 240% 100%;
  animation: shareShimmer 1.6s ease-in-out infinite;
}
@keyframes shareShimmer {
  0% {
    background-position: 200% 0;
  }
  100% {
    background-position: -200% 0;
  }
}
@keyframes shareTopBarSlide {
  0% {
    transform: translateX(-100%);
  }
  100% {
    transform: translateX(260%);
  }
}
@media (prefers-reduced-motion: reduce) {
  .share-sk,
  .share-sk-blue,
  .share-loading-bar::after {
    animation: none;
  }
}

/* ---------- 视口锁高 + 正文列自己滚：让 sticky 真正生效 ---------- */
.share-shell {
  height: 100dvh;
  overflow: hidden;
}

/* ---------- 双列布局：收成图标条 / 完全收起 / 悬浮时列宽必须跟着变 ---------- */
.doc-layout {
  display: grid;
  grid-template-columns: 236px minmax(0, 1fr);
  height: 100%;
  max-width: 1200px;
  margin: 0 auto;
  transition: grid-template-columns 0.2s ease;
}
.doc-layout.toc-rail {
  grid-template-columns: 56px minmax(0, 1fr);
}
/* 收起 / 悬浮时侧栏是 v-if 移除的，网格只剩正文一列——这里必须切回单列，
   否则正文会落进第 1 列（宽度 0）被压成竖排 */
.doc-layout.toc-hidden,
.doc-layout.toc-float {
  grid-template-columns: minmax(0, 1fr);
}

/* 正文列：这一列的滚动条才是页面滚动 */
.doc-col {
  min-width: 0;
  height: 100%;
  overflow-x: hidden;
  overflow-y: auto;
}

/* 侧栏：整列常驻，自己滚（目录很长时不会撑开页面） */
.toc-side {
  height: 100%;
  overflow-y: auto;
}

/* ---------- 悬浮目录胶囊：默认半透明，hover / 聚焦才高亮 ----------
   类名不能叫 .toc-float：`.doc-layout` 在悬浮档上的类名就是 `toc-float`，
   撞名会让整个布局套上胶囊样式（inline-flex + 999px 圆角 + 半透明白底）。 */
.toc-pill-wrap {
  position: sticky;
  /* 高于 header(20)，避免内部 ShareTocPanel 被父级层叠上下文压级 */
  z-index: 25;
  display: flex;
  align-items: flex-start;
  height: 0;
  justify-content: flex-end;
  padding-right: 18px;
}
.toc-pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  height: 36px;
  margin-top: 10px;
  padding: 0 15px;
  border: 1px solid #d8dee8;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.9);
  color: #374151;
  font-size: 12.5px;
  font-weight: 700;
  cursor: pointer;
  backdrop-filter: blur(8px);
  box-shadow: 0 6px 18px -10px rgba(15, 23, 42, 0.28), 0 1px 3px rgba(15, 23, 42, 0.06);
  opacity: 0.42;
  transition: opacity 0.16s ease, border-color 0.16s, color 0.16s, background 0.16s, transform 0.16s, box-shadow 0.16s;
}
.toc-pill:hover,
.toc-pill:focus-visible,
.toc-pill[aria-expanded='true'] {
  opacity: 1;
  border-color: #1677ff;
  background: #fff;
  color: #0958d9;
  transform: translateY(-1px);
  box-shadow: 0 10px 24px -10px rgba(22, 119, 255, 0.32);
}
.toc-pill-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 20px;
  height: 20px;
  padding: 0 6px;
  border-radius: 999px;
  background: rgba(22, 119, 255, 0.08);
  color: #1677ff;
  font-size: 11px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
@media (max-width: 820px) {
  .doc-layout,
  .doc-layout.toc-expand,
  .doc-layout.toc-rail,
  .doc-layout.toc-hidden,
  .doc-layout.toc-float {
    grid-template-columns: minmax(0, 1fr);
  }
  .toc-side {
    display: none;
  }
}

/* ---------- 目录 ---------- */
.toc-btn {
  display: grid;
  place-items: center;
  flex: none;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 1px solid #e5e7eb;
  border-radius: 7px;
  background: #fff;
  color: #9ca3af;
  cursor: pointer;
}
.toc-btn:hover {
  border-color: #1677ff;
  background: rgba(22, 119, 255, 0.08);
  color: #0958d9;
}

.toc-item {
  display: flex;
  gap: 7px;
  padding: 6px 8px;
  border-left: 2px solid transparent;
  border-radius: 8px;
  color: #6b7280;
  font-size: 11.5px;
  line-height: 1.45;
  text-decoration: none;
}
.toc-item b {
  flex: 0 0 14px;
  color: #9ca3af;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.toc-item span {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.toc-item:hover {
  background: rgba(22, 119, 255, 0.08);
  color: #0958d9;
}
.toc-item.is-active {
  border-left-color: #1677ff;
  background: rgba(22, 119, 255, 0.08);
  color: #0958d9;
  font-weight: 600;
}

/* 图标条形态：只留序号，hover 浮出问题摘要 */
.toc-rail .toc-overview,
.toc-rail .toc-head-title,
.toc-rail .toc-item-label {
  display: none;
}
.toc-rail .toc-head {
  justify-content: center;
}
.toc-rail .toc-head .toc-btn {
  display: none;
}
.toc-rail .toc-side {
  /* 保持可滚动：长会话在图标条模式下也能滚到底部轮次，悬停摘要由 fixed 浮层承担 */
  overflow-y: auto;
  overflow-x: hidden;
  padding-left: 8px;
  padding-right: 8px;
}
.toc-rail .toc-item {
  position: relative;
  justify-content: center;
  gap: 0;
  border-left: 0;
  padding: 5px 0;
}
.toc-rail .toc-item b {
  display: grid;
  place-items: center;
  flex: none;
  width: 22px;
  height: 22px;
  border: 1px solid #e5e7eb;
  border-radius: 7px;
  background: #fff;
  font-size: 10.5px;
}
.toc-rail .toc-item.is-active b {
  border-color: #1677ff;
  background: #1677ff;
  color: #fff;
}
.rail-tooltip {
  position: fixed;
  z-index: 40;
  width: 212px;
  padding: 7px 9px;
  transform: translateY(-50%);
  border: 1px solid #e5e7eb;
  border-radius: 9px;
  background: #fff;
  box-shadow: 0 12px 28px -14px rgba(16, 24, 40, 0.45);
  color: #374151;
  font-size: 11px;
  font-weight: 500;
  line-height: 1.55;
  pointer-events: none;
}
.toc-rail-expand {
  display: none;
}
.toc-rail .toc-rail-expand {
  display: flex;
}

/* ---------- 顶栏控件 ---------- */
.chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2.5px 8px;
  border: 1px solid #e5e7eb;
  border-radius: 999px;
  background: #fff;
  color: #6b7280;
  font-size: 11px;
  font-weight: 600;
}
.chip-warn {
  border-color: #fde68a;
  background: #fffbeb;
  color: #b45309;
}

.toc-fab {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border: 1px solid #e5e7eb;
  border-radius: 7px;
  background: #fff;
  color: #6b7280;
  font-size: 10.5px;
  font-weight: 700;
  cursor: pointer;
}
.toc-fab:hover {
  border-color: #1677ff;
  color: #0958d9;
}

/*
  浮层目录的两种锚点：都紧贴各自的触发按钮，避免「点完还要把鼠标移半个屏幕」。
  - 顶栏「目录」按钮 / 悬浮胶囊 → 各自容器的正下方右对齐
*/
.toc-panel-header {
  position: absolute;
  /* 对齐顶栏容器的 px-5 (20px) 动作区右缘，避免偏右贴边 */
  right: 20px;
  top: calc(100% + 8px);
}
.toc-panel-float {
  position: absolute;
  right: 18px;
  top: 52px;
}

/* ---------- 每轮卡片里的复制按钮 ---------- */
.turn-tool {
  padding: 3.5px 9px;
  border: 1px solid #e5e7eb;
  border-radius: 7px;
  background: #fff;
  color: #6b7280;
  font-size: 10.5px;
  font-weight: 700;
  cursor: pointer;
}
.turn-tool:hover {
  border-color: #1677ff;
  color: #0958d9;
}

/* ---------- 打印 / 存为 PDF ---------- */
/* ---------- 顶部折叠 ---------- */
.hd-toggle {
  display: grid;
  place-items: center;
  flex: none;
  width: 22px;
  height: 22px;
  padding: 0;
  border: 1px solid #e5e9f0;
  border-radius: 7px;
  background: #fff;
  color: #9ca3af;
  cursor: pointer;
}
.hd-toggle:hover {
  border-color: #1677ff;
  background: rgba(22, 119, 255, 0.08);
  color: #0958d9;
}
/*
  顶栏骨架：第 1 行「品牌 + 动作区」，第 2 行标题、第 3 行 chips，后两行跨满整宽。

  历史包袱：原来是「左列（品牌/标题/chips）+ 右侧动作区」的两栏 flex。桌面够宽看不出问题，
  窄屏（375px）左列只剩 ~180px，中文在任意字间断行——「晋景·智能体中心」被压成两行、
  「由 xx 分享」被压成三行，顶栏因此撑到 ~120px。把标题与 chips 提成跨列元素后，
  它们有整宽可排，顶栏回落到 ~90px，且所有文字不再竖排。
*/
.share-head .head-inner {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  column-gap: 8px;
}
.share-head .hd-mini,
.share-head .hd-brand {
  grid-column: 1;
  grid-row: 1;
  min-width: 0;
}
.share-head .head-acts {
  grid-column: 2;
  grid-row: 1;
  align-self: start;
}
.share-head .hd-title {
  grid-column: 1 / -1;
  grid-row: 2;
}
.share-head .hd-chips {
  grid-column: 1 / -1;
  grid-row: 3;
}

/* 窄屏：左右内边距 20 → 14（多出 12px 给品牌名与 chips），收起态再收一档 */
@media (max-width: 767px) {
  .share-head .head-inner {
    padding: 10px 14px 12px;
    column-gap: 6px;
  }
  .share-head[data-head='collapsed'] .head-inner {
    padding: 8px 14px;
  }
  /* 窄屏 chips 字号略降，分享人芯片可换行到第二行 */
  .share-head .chip {
    padding: 2px 7px;
    font-size: 10.5px;
  }
}
.hd-mini {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
  min-height: 22px;
}
.hd-mini-title {
  font-size: 13px;
  font-weight: 800;
  color: #111827;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ---------- 轮次与气泡：与聊天页一致的左右对话 ---------- */
.turn {
  margin-bottom: 18px;
}

/* 轮次标记：默认只有一个浅灰编号。时间和复制按钮用 opacity 淡入而不是 display，
   否则鼠标划过会因为元素出现/消失而抖一下 */
.turn-mark {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0 2px 5px;
  min-height: 14px;
  font-size: 10px;
  color: #9ca3af;
  font-variant-numeric: tabular-nums;
}
.turn-no {
  font-weight: 800;
  color: #c3cad6;
  letter-spacing: 0.02em;
}
.turn-time,
.turn-acts {
  opacity: 0;
  transition: opacity 0.15s;
}
.turn-acts {
  margin-left: auto;
  display: flex;
  gap: 4px;
}
.turn:hover .turn-time,
.turn:hover .turn-acts,
.turn:focus-within .turn-time,
.turn:focus-within .turn-acts {
  opacity: 1;
}
@media (hover: none) {
  /* 触屏设备没有 hover，常显时间与复制入口 */
  .turn-time,
  .turn-acts {
    opacity: 1;
  }
}

.msg-row {
  display: flex;
  gap: 10px;
  width: 100%;
}
.msg-row + .msg-row {
  margin-top: 8px;
}
.msg-row-user {
  justify-content: flex-end;
}

.bubble-user {
  position: relative;
  max-width: 85%;
  padding: 10px 14px;
  border-radius: 16px 16px 6px 16px;
  background: #1677ff;
  color: #fff;
  font-size: 13.5px;
  line-height: 1.65;
  white-space: normal;
}

.bubble-user-text {
  display: block;
  white-space: pre-wrap;
  word-break: break-word;
}

.bubble-ai {
  position: relative;
  flex: 1;
  min-width: 0;
  max-width: calc(100% - 34px);
  padding: 12px 14px;
  border: 1px solid #eef0f5;
  border-radius: 16px 16px 16px 6px;
  background: #fff;
  box-shadow: 0 1px 2px rgba(16, 24, 40, 0.04), 0 1px 3px rgba(16, 24, 40, 0.06);
}

/* 悬停消息气泡内嵌复制浮标（即使隐藏轮次序号仍可随时复制，打印自动隐藏） */
.bubble-copy-btn {
  position: absolute;
  top: 7px;
  right: 7px;
  z-index: 5;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  padding: 0;
  border-radius: 7px;
  border: 1px solid rgba(15, 23, 42, 0.1);
  background: rgba(255, 255, 255, 0.92);
  color: #64748b;
  cursor: pointer;
  backdrop-filter: blur(4px);
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.15s ease, color 0.15s ease, border-color 0.15s ease, background-color 0.15s ease;
}
.bubble-copy-btn:hover {
  color: #1677ff;
  border-color: rgba(22, 119, 255, 0.35);
  background: #fff;
}
.bubble-copy-user {
  top: 6px;
  right: 6px;
  width: 24px;
  height: 24px;
  border-color: transparent;
  background: rgba(255, 255, 255, 0.18);
  color: rgba(255, 255, 255, 0.92);
}
.bubble-copy-user:hover {
  border-color: transparent;
  background: rgba(255, 255, 255, 0.28);
  color: #fff;
}
.bubble-user:hover .bubble-copy-btn,
.bubble-ai:hover .bubble-copy-btn,
.bubble-copy-btn:focus-visible {
  opacity: 1;
  pointer-events: auto;
}
@media (hover: none) {
  .bubble-copy-btn {
    opacity: 0.72;
    pointer-events: auto;
  }
}

.avatar-ai,
.avatar-user {
  display: grid;
  place-items: center;
  flex: 0 0 24px;
  width: 24px;
  height: 24px;
  margin-top: 4px;
  border-radius: 50%;
  font-size: 10px;
  font-weight: 800;
  user-select: none;
}
.avatar-ai {
  background: rgba(22, 119, 255, 0.1);
  color: #0958d9;
}
/* 与聊天页一致：渐变蓝底 + 分享人首字 */
.avatar-user {
  background: linear-gradient(135deg, #60a5fa, #3b82f6);
  color: #fff;
  font-size: 11px;
}

@media print {
  /* 打印时解除「视口锁高 + 列内滚动」，否则只会打出一屏 */
  .share-shell {
    height: auto !important;
    overflow: visible !important;
  }
  .doc-layout {
    display: block !important;
    height: auto !important;
  }
  .doc-col {
    height: auto !important;
    overflow: visible !important;
  }
  .toc-pill-wrap {
    display: none !important;
  }
  .hd-toggle {
    display: none !important;
  }
  .hd-mini {
    display: none !important;
  }
  /* 展开态被拆成「品牌行 / 标题 / chips」三块（顶栏改 grid），打印时逐个强制显示 */
  .hd-brand,
  .hd-title,
  .hd-chips {
    display: block !important;
  }
  .rail-tooltip {
    display: none !important;
  }
  header {
    position: static !important;
    background: #fff !important;
    backdrop-filter: none !important;
  }
  .turn-time {
    opacity: 1;
  }
  .turn-acts {
    display: none;
  }
  /* 打印时不保留任何浮层、固定定位与底色：气泡底色、进度条、回顶按钮都会脏页 */
  .toc-side,
  .toc-panel,
  .toc-fab,
  .turn-tool,
  [aria-label='回到顶部'] {
    display: none !important;
  }
  .doc-layout,
  .doc-layout.toc-expand,
  .doc-layout.toc-rail,
  .doc-layout.toc-float {
    display: block !important;
  }
  article {
    break-inside: avoid;
    page-break-inside: avoid;
    box-shadow: none !important;
  }
  :deep(.markdown-body table) {
    display: table;
    width: 100% !important;
  }
  :deep(.markdown-body th),
  :deep(.markdown-body td) {
    white-space: normal !important;
  }
}
</style>
