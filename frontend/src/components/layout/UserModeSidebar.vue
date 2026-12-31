<template>
  <div class="flex h-full min-h-0 flex-col">
    <!-- 品牌行：保留 logo 让用户知道自己在哪个平台，但不再放「返回首页」以外的入口 -->
    <div
      class="flex h-12 flex-shrink-0 items-center"
      :class="collapsed ? 'justify-center px-1' : 'gap-2.5 px-3.5'"
    >
      <!-- 收起态：logo 本身当展开按钮，否则收起来就没有回去的入口了 -->
      <button
        v-if="collapsed"
        type="button"
        class="flex h-9 w-9 items-center justify-center rounded-lg transition-colors hover:bg-gray-100 dark:hover:bg-white/[0.06]"
        title="展开侧栏"
        aria-label="展开侧栏"
        @click="emit('toggle-collapse')"
      >
        <img
          :src="branding.icon_url"
          alt="Logo"
          class="h-[26px] w-[26px] rounded-lg object-cover ring-1 ring-black/5"
        />
      </button>
      <img
        v-else
        :src="branding.icon_url"
        alt="Logo"
        class="h-[26px] w-[26px] flex-shrink-0 rounded-lg object-cover ring-1 ring-black/5"
      />
      <template v-if="!collapsed">
        <span
          class="min-w-0 flex-1 truncate text-[13px] font-semibold tracking-tight"
          :class="lightTheme ? 'text-gray-900' : 'text-white'"
          :title="branding.product_name"
        >{{ branding.product_name }}</span>
        <!-- 移动端是抽屉，没有「折叠」这个概念：收起由顶栏汉堡负责 -->
        <button
          v-if="!mobile"
          type="button"
          class="flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-lg text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-white/[0.06]"
          title="收起侧栏"
          aria-label="收起侧栏"
          @click="emit('toggle-collapse')"
        >
          <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
            <path stroke-linecap="round" stroke-linejoin="round" d="M15 6l-6 6 6 6" />
          </svg>
        </button>
      </template>
    </div>

    <!--
      菜单区与会话列表共享剩下的高度（仍是两个独立滚动区）。

      之前两者共用一个滚动容器：任务多或窗口矮（分屏 / 13 寸）时菜单会被一起滚走，
      想换入口得先滚回顶部。于是给菜单区加了 52vh 死上限——但「更多」展开后子项比
      52vh 还高，后面几项落到滚动条外，滚动条之外看着就像菜单只有这么多（作者本人
      漏看过「系统概览」「系统设置」）。

      现在改成：菜单区按内容自然高度铺开，会话列表 flex-1 让位（先被压缩，压到
      min-h-[9rem] 就停），空间不够时菜单区才开始自己滚动 + 底部渐隐提示。
      展开「更多」→ 整组可见、会话列表整体下移；收起 → 会话列表空间自动还回来。
      全靠 flex 分配，不需要测量像素，窗口缩放 / 分屏也不会算错。
    -->
    <div class="relative flex min-h-0 px-2.5">
      <div
        ref="menuScrollRef"
        class="min-h-0 w-full overflow-y-auto custom-scrollbar"
        @scroll.passive="updateMenuOverflow"
      >
        <nav class="flex flex-col gap-0.5" aria-label="用户模式导航">
          <template v-for="item in menu" :key="item.key">
            <!-- 一级项（非分组） -->
            <button
              v-if="item.kind !== 'group'"
              type="button"
              class="flex h-10 w-full items-center rounded-[11px] text-left transition-colors"
              :class="[navItemClass(item, isItemActive(item)), collapsed ? 'justify-center px-0' : 'gap-2.5 px-2.5', !collapsed && (mobile ? 'text-[15px]' : 'text-[14px]')]"
              :aria-disabled="item.locked ? 'true' : undefined"
              :title="item.locked ? lockedHint(item.label) : item.label"
              @click="onItemClick(item)"
            >
              <MenuIcon :name="item.icon" class="h-[18px] w-[18px] flex-shrink-0" :class="item.locked ? 'opacity-40' : ''" />
              <span v-if="!collapsed" class="min-w-0 flex-1 truncate">{{ item.label }}</span>
              <svg
                v-if="item.locked"
                class="h-3.5 w-3.5 flex-shrink-0 opacity-50"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.8"
              >
                <rect x="4.5" y="10.5" width="15" height="9.5" rx="2.5" />
                <path d="M8 10.5V8a4 4 0 0 1 8 0v2.5" />
              </svg>
            </button>

            <!-- 分组：标题本身可展开，展开后显示子项 -->
            <template v-else>
              <!-- 分组只负责展开/收起：子项选中时父项不跟着高亮，否则一屏会有两个「选中」 -->
              <button
                type="button"
                class="flex h-10 w-full items-center rounded-[11px] text-left transition-colors"
                :class="[navItemClass(item, false), collapsed ? 'justify-center px-0' : 'gap-2.5 px-2.5', !collapsed && (mobile ? 'text-[15px]' : 'text-[14px]')]"
                :aria-expanded="expanded[item.key] !== false"
                :title="collapsed ? item.label : undefined"
                @click="toggleGroup(item)"
              >
                <MenuIcon :name="item.icon" class="h-[18px] w-[18px] flex-shrink-0" />
                <span v-if="!collapsed" class="min-w-0 flex-1 truncate">{{ item.label }}</span>
                <svg
                  v-if="!collapsed"
                  class="h-3.5 w-3.5 flex-shrink-0 text-gray-400 transition-transform"
                  :class="expanded[item.key] === false ? '-rotate-90' : ''"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.8"
                >
                  <path stroke-linecap="round" stroke-linejoin="round" d="M6 9l6 6 6-6" />
                </svg>
              </button>

              <div
                v-show="!collapsed && expanded[item.key] !== false"
                :data-group-body="item.key"
                class="flex flex-col gap-0.5 pb-1 pl-[30px]"
              >
                <button
                  v-for="child in item.children"
                  :key="child.key"
                  type="button"
                  class="flex h-[34px] w-full items-center gap-2 rounded-[9px] px-2 text-left text-[13px] transition-colors"
                  :class="navSubClass(isActive(child.path), child.locked)"
                  :aria-disabled="child.locked ? 'true' : undefined"
                  @click="onChildClick(child)"
                >
                  <MenuIcon
                    v-if="child.icon"
                    :name="child.icon"
                    class="h-[15px] w-[15px] flex-shrink-0 opacity-85"
                  />
                  <span class="truncate">{{ child.label }}</span>
                </button>
              </div>
            </template>
          </template>
        </nav>
      </div>
      <!--
        展开「更多」后子项会超出 52vh，滚动条之外的那几项看起来就像不存在——
        加完「系统设置」后自己都找了两遍才发现在下面。压一层渐隐告诉用户
        「下面还有」，纯视觉、不拦点击。
      -->
      <div
        v-show="menuOverflowBelow"
        class="pointer-events-none absolute inset-x-2.5 bottom-0 h-8 bg-gradient-to-t"
        :class="lightTheme ? 'from-white' : 'from-sidebar'"
        aria-hidden="true"
      />
    </div>

    <!-- 会话列表（历史会话）：收起侧栏时空间不够，整块隐藏（v-show 保住滚动位置与搜索态）。
         min-h-[9rem]：菜单展开时要给会话列表留一条活路（标题行 + 两三条会话），
         不能再往下压，剩下的空间交给菜单区自己滚动。 -->
    <div
      v-show="!collapsed"
      ref="scrollRef"
      class="min-h-[9rem] flex-1 overflow-y-auto px-2.5 pb-3 custom-scrollbar"
      @scroll.passive="onScroll"
    >
      <!-- 标题行：sticky，任务多的时候搜索结果也还能关掉 -->
      <div
        class="sticky top-0 z-10 flex items-center justify-between gap-2 px-2.5 py-1.5"
        :class="lightTheme ? 'bg-white' : 'bg-sidebar'"
      >
        <template v-if="!taskSearchOpen">
          <span v-if="!taskKeyword.trim()" class="text-xs text-gray-400">会话列表（{{ taskTotal }}）</span>
          <span v-else class="text-xs text-gray-400">找到 {{ taskTotal }} 条</span>
        </template>
        <label v-else class="relative flex min-w-0 flex-1 items-center">
          <svg class="pointer-events-none absolute left-1.5 h-3.5 w-3.5 text-gray-400" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
            <circle cx="11" cy="11" r="7" />
            <path d="M16.5 16.5L21 21" stroke-linecap="round" />
          </svg>
          <input
            ref="taskSearchRef"
            v-model="taskKeyword"
            type="search"
            placeholder="搜索会话 / 智能体"
            class="w-full rounded-md border border-gray-200 bg-white py-1 pl-6 pr-1 text-xs outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
            @input="onTaskSearchInput"
            @keydown.esc="closeTaskSearch"
          />
        </label>
        <div class="flex flex-shrink-0 items-center gap-1">
          <!-- 手动刷新：列表只在切页 / 流结束 / 收到会话激活时自动拉一次，
               用户想「看看有没有新会话」时得能自己触发，不能逼他刷新整页 -->
          <button
            type="button"
            class="flex h-5 w-5 items-center justify-center rounded text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-700 disabled:cursor-not-allowed disabled:opacity-60 dark:hover:bg-white/[0.06]"
            :title="refreshingTasks ? '刷新中…' : '刷新会话列表'"
            aria-label="刷新会话列表"
            :disabled="refreshingTasks"
            @click="refreshTasks"
          >
            <svg
              class="h-3.5 w-3.5"
              :class="refreshingTasks ? 'animate-spin' : ''"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.9"
            >
              <path d="M20.5 12a8.5 8.5 0 1 1-2.6-6.1" stroke-linecap="round" />
              <path d="M20.5 4.5V11h-6.5" stroke-linecap="round" stroke-linejoin="round" />
            </svg>
          </button>
          <!-- 筛选：条件与聊天页历史面板同一套，浮层贴按钮右下方展开 -->
          <span ref="filterButtonRef" class="relative flex-shrink-0">
            <button
              type="button"
              class="flex h-5 w-5 items-center justify-center rounded transition-colors hover:bg-gray-100 dark:hover:bg-white/[0.06]"
              :class="filterPanelOpen || activeFilterCount ? 'bg-primary/10 text-primary' : 'text-gray-400 hover:text-gray-700'"
              :title="filterPanelOpen ? '收起筛选' : '筛选会话'"
              aria-label="筛选会话"
              :aria-expanded="filterPanelOpen"
              @click.stop="toggleFilterPanel"
            >
              <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
                <path d="M3 5h18M6.5 12h11M10 19h4" stroke-linecap="round" />
              </svg>
            </button>
            <span
              v-if="activeFilterCount"
              class="pointer-events-none absolute -right-1 -top-1 flex h-3 min-w-3 items-center justify-center rounded-full bg-primary px-0.5 text-[9px] font-bold text-white"
            >{{ activeFilterCount }}</span>
          </span>
          <button
            type="button"
            class="flex h-5 w-5 flex-shrink-0 items-center justify-center rounded text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-white/[0.06]"
            :title="taskSearchOpen ? '关闭搜索' : '搜索会话'"
            :aria-label="taskSearchOpen ? '关闭搜索' : '搜索会话'"
            @click="toggleTaskSearch"
          >
            <svg v-if="!taskSearchOpen" class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
              <circle cx="11" cy="11" r="7" />
              <path d="M16.5 16.5L21 21" stroke-linecap="round" />
            </svg>
            <svg v-else class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M6 6l12 12M18 6L6 18" stroke-linecap="round" />
            </svg>
          </button>
        </div>
      </div>

      <!-- 激活的筛选条件：不显示的话筛完就忘了自己筛过什么，列表变短会以为是数据丢了 -->
      <div v-if="activeFilterCount" class="flex flex-wrap items-center gap-1 px-2.5 pb-1">
        <button
          v-for="chip in activeFilterChips"
          :key="chip.key"
          type="button"
          class="inline-flex items-center gap-1 rounded-md bg-primary/10 px-1.5 py-0.5 text-[10px] font-semibold text-primary transition-colors hover:bg-primary/20"
          :title="`移除「${chip.label}」`"
          @click.stop="removeTaskFilter(chip.key)"
        >
          {{ chip.label }}
          <svg class="h-2.5 w-2.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6">
            <path d="M6 6l12 12M18 6L6 18" stroke-linecap="round" />
          </svg>
        </button>
        <button
          type="button"
          class="text-[10px] text-gray-400 transition-colors hover:text-gray-600"
          @click.stop="resetTaskFilters"
        >清除</button>
      </div>

      <div
        v-if="loadingTasks && !tasks.length && !pinned.length"
        class="space-y-1.5 px-1"
      >
        <div
          v-for="index in 4"
          :key="index"
          class="h-9 animate-pulse rounded-lg"
          :class="lightTheme ? 'bg-gray-100' : 'bg-white/[0.06]'"
        />
      </div>

      <!-- 加载失败：不能伪装成「没有会话」，否则用户会以为历史丢了 -->
      <div
        v-else-if="loadError && !tasks.length"
        class="mx-1 mt-1 rounded-lg border border-rose-200/70 bg-rose-50/60 px-2.5 py-2 text-xs text-rose-600 dark:border-rose-500/20 dark:bg-rose-500/10 dark:text-rose-300"
      >
        <p>会话列表加载失败。</p>
        <button type="button" class="mt-1 font-semibold underline underline-offset-2" @click="loadTasks">
          点此重试
        </button>
      </div>

      <template v-else>
        <div v-for="section in taskSections" :key="section.key">
          <!-- 分组标题当「标签」用：字号更小、字距放开、色值压到分组层级，
               不和会话标题抢同一档亮度。后面跟一个计数胶囊：和聊天页历史面板
               （ChatHistorySidebar）同一套口径，一眼看出这一组有多少条，
               不用靠滚动条估。计数是「已加载条数」——侧栏是分页加载的。 -->
          <p
            class="flex items-center gap-1.5 px-2.5 pb-1 pt-2 text-[10.5px] font-semibold tracking-[0.02em]"
            :class="lightTheme ? 'text-slate-500' : 'text-[#5b6472]'"
            :title="`已加载 ${section.items.length} 条`"
          >
            <span>{{ section.title }}</span>
            <span
              class="inline-flex h-[15px] min-w-[15px] items-center justify-center rounded-full px-1 text-[10px] font-medium leading-none tabular-nums"
              :class="lightTheme ? 'bg-slate-100 text-slate-500' : 'bg-white/[0.07] text-[#78828f]'"
            >{{ section.items.length }}</span>
          </p>
          <ul class="flex flex-col gap-0.5">
            <li v-for="item in section.items" :key="taskKeyOf(item)">
              <div class="group/item relative">
                <button
                  type="button"
                  class="flex h-9 w-full items-center gap-1.5 rounded-[9px] px-2.5 pr-7 text-left text-sm transition-colors sm:pr-2.5"
                  :class="
                    isConversationActive(item)
                      ? lightTheme
                        ? 'bg-[linear-gradient(90deg,rgba(22,119,255,.12),rgba(22,119,255,.03))] font-semibold text-[#0958d9] shadow-[inset_2px_0_0_0_#1677ff]'
                        : 'bg-[linear-gradient(90deg,rgba(22,119,255,.22),rgba(22,119,255,.05))] font-semibold text-white shadow-[inset_2px_0_0_0_#1677ff]'
                      : lightTheme
                        ? 'text-slate-700 hover:bg-[#f4f7fb] hover:text-slate-900'
                        : 'text-[#8b95a7] hover:bg-white/[0.06] hover:text-[#eef2f7]'
                  "
                  :title="taskAccessibilityLabel(item)"
                  :aria-label="taskAccessibilityLabel(item)"
                  @click="openConversation(item)"
                >
                  <!-- 状态槽位固定占 16px：有运行态时放转圈/琥珀点，没有时留空。
                       这样会话落终态后标题不会突然向左横跳。 -->
                  <span class="inline-grid h-4 w-4 flex-shrink-0 place-items-center" aria-hidden="true">
                    <span
                      v-if="isTaskRunning(item)"
                      class="inline-block h-3.5 w-3.5 rounded-full border-[1.5px] border-primary border-t-transparent animate-spin motion-reduce:animate-none"
                    ></span>
                    <span
                      v-else-if="isTaskStale(item)"
                      class="h-2.5 w-2.5 rounded-full"
                      :class="lightTheme ? 'bg-amber-700' : 'bg-amber-500'"
                    ></span>
                  </span>
                  <!-- 置顶项：常显小图钉，和普通会话区分开 -->
                  <svg
                    v-if="item.__pinned"
                    class="h-3 w-3 flex-shrink-0 text-primary"
                    viewBox="0 0 24 24"
                    fill="currentColor"
                    aria-hidden="true"
                  >
                    <path d="M14.5 2.5l7 7-2.2 2.2-1.1-1.1-3.2 3.2.4 3.5-2 2-4.7-4.7-4.2 4.2-1.4-1.4 4.2-4.2L2.6 8.5l2-2 3.5.4 3.2-3.2-1.1-1.1z" />
                  </svg>
                  <span class="min-w-0 flex-1 truncate">{{ itemTitle(item) }}</span>
                  <!-- 时间贴右边缘；鼠标移上来时淡出，把位置让给操作按钮。用透明度而不是
                       条件渲染：占位不变，标题宽度不会跟着跳。 -->
                  <span
                    class="flex-shrink-0 text-[11px] transition-opacity duration-150 sm:group-hover/item:opacity-0"
                    :class="isConversationActive(item)
                      ? (lightTheme ? 'text-[#4a86df]' : 'text-[#93b8ff]')
                      : (lightTheme ? 'text-slate-400' : 'text-[#4f5867]')"
                  >{{ formatTaskTime(item.created_at) }}</span>
                </button>
                <!-- 操作按钮不能嵌在行按钮里（HTML 不允许 button 套 button），改成同层绝对定位：
                     不占宽度，时间才能真正贴到右边缘 -->
                <button
                  v-if="!item.is_pending"
                  type="button"
                  data-task-menu
                  class="absolute right-1 top-1/2 flex h-5 w-5 -translate-y-1/2 items-center justify-center rounded text-gray-400 transition-opacity hover:bg-gray-200/70 hover:text-gray-700 focus-visible:opacity-100 focus-visible:outline-none dark:hover:bg-white/10"
                  :class="isMenuOpen(item) ? 'opacity-100' : 'opacity-100 sm:opacity-0 sm:group-hover/item:opacity-100'"
                  :title="isMenuOpen(item) ? '收起操作' : '更多操作'"
                  :aria-label="isMenuOpen(item) ? '收起操作' : '更多操作'"
                  :aria-expanded="isMenuOpen(item)"
                  @click.stop="toggleTaskMenu(item)"
                >
                  <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                    <circle cx="5" cy="12" r="1.6" />
                    <circle cx="12" cy="12" r="1.6" />
                    <circle cx="19" cy="12" r="1.6" />
                  </svg>
                </button>

                <!-- 操作行内联展开：不做浮层，窄侧栏里不会被裁剪，移动端也点得到 -->
                <div
                  v-if="isMenuOpen(item)"
                  data-task-menu
                  class="mt-0.5 flex items-center gap-1 rounded-[9px] bg-gray-50 px-1.5 py-1 dark:bg-white/[0.04]"
                >
                  <button
                    type="button"
                    class="rounded px-1.5 py-0.5 text-[11px] font-medium text-gray-600 hover:bg-white hover:text-gray-900 dark:text-slate-300 dark:hover:bg-white/10"
                    @click.stop="handleTogglePin(item)"
                  >{{ isPinned(String(item.conversation_id || '')) ? '取消置顶' : '置顶' }}</button>
                  <button
                    type="button"
                    class="rounded px-1.5 py-0.5 text-[11px] font-medium text-gray-600 hover:bg-white hover:text-gray-900 dark:text-slate-300 dark:hover:bg-white/10"
                    @click.stop="openShare(item)"
                  >分享</button>
                  <button
                    type="button"
                    class="rounded px-1.5 py-0.5 text-[11px] font-medium text-rose-600 hover:bg-rose-50 dark:hover:bg-rose-500/10"
                    @click.stop="askDelete(item)"
                  >删除</button>
                </div>
              </div>
            </li>
          </ul>
        </div>

        <!-- 空态：文案里的「新建会话」直接做成按钮，不用再让用户回菜单找 -->
        <div
          v-if="!taskSections.length && !loadError"
          class="px-2.5 py-2 text-xs text-gray-400"
        >
          <p v-if="taskKeyword.trim()">没有匹配的会话。</p>
          <template v-else>
            <p>还没有会话。</p>
            <button
              type="button"
              class="mt-1 font-semibold text-primary hover:underline"
              @click="emit('new-chat')"
            >新建会话</button>
          </template>
        </div>

        <p v-if="loadingMore" class="px-2.5 py-2 text-center text-xs text-gray-400">正在加载…</p>
        <!-- 到底提示不再独占一行「结论」，改成一条带渐隐线的分隔：先表达「列表到此为止」，
             文字只是注脚 -->
        <div
          v-else-if="displayedTasks.length && !hasMoreTasks && !taskKeyword.trim()"
          class="flex items-center gap-2 px-2.5 py-2 text-[10.5px] tracking-[0.08em]"
          :class="lightTheme ? 'text-[#a3adb9]' : 'text-[#3f4756]'"
        >
          <span
            class="h-px flex-1"
            :class="lightTheme ? 'bg-gradient-to-r from-transparent to-[#e3e9f1]' : 'bg-gradient-to-r from-transparent to-white/[0.07]'"
          ></span>
          <span class="flex-shrink-0">已加载全部会话</span>
          <span
            class="h-px flex-1"
            :class="lightTheme ? 'bg-gradient-to-l from-transparent to-[#e3e9f1]' : 'bg-gradient-to-l from-transparent to-white/[0.07]'"
          ></span>
        </div>

        <!-- 已有列表时刷新失败：保留旧数据，只在底部提示并提供重试 -->
        <div
          v-if="loadError && tasks.length"
          class="mx-1 mt-1 flex items-center justify-between rounded-lg bg-rose-50/70 px-2 py-1 text-[11px] text-rose-600 dark:bg-rose-500/10 dark:text-rose-300"
        >
          <span>刷新失败，列表可能不是最新</span>
          <button type="button" class="font-semibold underline underline-offset-2" @click="loadTasks">重试</button>
        </div>
      </template>
    </div>

    <!-- 用户卡：左半是个人信息，右半是原来顶栏的通知 / 主题 / 退出 -->
    <div
      class="flex flex-shrink-0 items-center gap-1.5 border-t p-2"
      :class="[
        collapsed ? 'flex-col' : 'flex-row',
        lightTheme ? 'border-gray-200/80 bg-white' : 'border-white/[0.06] bg-sidebar',
      ]"
    >
      <button
        type="button"
        class="flex min-w-0 items-center rounded-lg p-1 text-left transition-colors"
        :class="[
          collapsed ? 'flex-none justify-center' : 'flex-1 gap-2',
          lightTheme ? 'hover:bg-gray-100/80' : 'hover:bg-white/[0.06]',
        ]"
        data-account-trigger
        aria-haspopup="menu"
        :title="collapsed ? displayName : '账户与界面模式'"
        @click="emit('open-account-menu')"
      >
        <img
          v-if="avatarUrl"
          :src="avatarUrl"
          alt="我的头像"
          class="h-8 w-8 flex-shrink-0 rounded-full object-cover ring-1 ring-black/5"
        />
        <div
          v-else
          class="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-full text-[11px] font-semibold text-white"
          :style="{ background: 'linear-gradient(140deg, #4f8dff, #1b4fd8)' }"
        >{{ initial }}</div>

        <div v-if="!collapsed" class="min-w-0 flex-1">
          <p
            class="truncate text-[13px] font-semibold leading-tight"
            :class="lightTheme ? 'text-gray-900' : 'text-slate-200'"
          >{{ displayName }}</p>
          <p class="mt-0.5 truncate text-[11px] leading-none text-gray-400">{{ roleLabel }}</p>
        </div>
      </button>

      <!-- 收起态：通知 / 主题 / 退出竖排保留，否则想退出登录还得先把侧栏展开 -->
      <template v-if="collapsed">
        <PortalNotificationBell panel-placement="up" class="flex-shrink-0" />
        <button
          type="button"
          class="flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-md text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-white/[0.06]"
          :title="lightTheme ? '切换到深色' : '切换到浅色'"
          aria-label="切换界面主题"
          @click="emit('toggle-theme')"
        >
          <svg v-if="lightTheme" class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7">
            <path stroke-linecap="round" stroke-linejoin="round" d="M20.5 14.3A8.5 8.5 0 0 1 9.7 3.5a8.5 8.5 0 1 0 10.8 10.8z" />
          </svg>
          <svg v-else class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7">
            <circle cx="12" cy="12" r="4" />
            <path stroke-linecap="round" d="M12 2v2m0 16v2M4.9 4.9l1.4 1.4m11.4 11.4 1.4 1.4M2 12h2m16 0h2M4.9 19.1l1.4-1.4m11.4-11.4 1.4-1.4" />
          </svg>
        </button>
        <button
          type="button"
          class="flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-md text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-white/[0.06]"
          title="退出登录"
          aria-label="退出登录"
          @click="emit('logout')"
        >
          <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7">
            <path stroke-linecap="round" stroke-linejoin="round" d="M15 4h3.5A1.5 1.5 0 0 1 20 5.5v13a1.5 1.5 0 0 1-1.5 1.5H15" />
            <path stroke-linecap="round" stroke-linejoin="round" d="M10 8l4 4-4 4M14 12H3.5" />
          </svg>
        </button>
      </template>

      <template v-else>
        <!-- 站内通知：面板向上展开，避免被视口底部切掉 -->
        <PortalNotificationBell panel-placement="up" class="flex-shrink-0" />

        <button
          type="button"
          class="flex h-6 w-6 flex-shrink-0 items-center justify-center rounded-md text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-white/[0.06]"
          :title="lightTheme ? '切换到深色' : '切换到浅色'"
          aria-label="切换界面主题"
          @click="emit('toggle-theme')"
        >
          <svg v-if="lightTheme" class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7">
            <path stroke-linecap="round" stroke-linejoin="round" d="M20.5 14.3A8.5 8.5 0 0 1 9.7 3.5a8.5 8.5 0 1 0 10.8 10.8z" />
          </svg>
          <svg v-else class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7">
            <circle cx="12" cy="12" r="4" />
            <path stroke-linecap="round" d="M12 2v2m0 16v2M4.9 4.9l1.4 1.4m11.4 11.4 1.4 1.4M2 12h2m16 0h2M4.9 19.1l1.4-1.4m11.4-11.4 1.4-1.4" />
          </svg>
        </button>

        <button
          type="button"
          class="flex h-6 w-6 flex-shrink-0 items-center justify-center rounded-md text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-white/[0.06]"
          title="退出登录"
          aria-label="退出登录"
          @click="emit('logout')"
        >
          <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7">
            <path stroke-linecap="round" stroke-linejoin="round" d="M15 4h3.5A1.5 1.5 0 0 1 20 5.5v13a1.5 1.5 0 0 1-1.5 1.5H15" />
            <path stroke-linecap="round" stroke-linejoin="round" d="M10 8l4 4-4 4M14 12H3.5" />
          </svg>
        </button>
      </template>
    </div>

    <!-- 分享会话：复用聊天页同一个对话框（门户页不传 authHeaders，走 Cookie） -->
    <ShareConversationDialog
      v-if="shareTarget"
      :visible="shareVisible"
      :conversation-id="String(shareTarget.conversation_id || '')"
      :conversation-title="itemTitle(shareTarget)"
      :turn-count="Number(shareTarget.turn_count || 0)"
      :running="false"
      @close="closeShare"
      @created="handleShareCreated"
      @toast="handleShareToast"
    />

    <!-- 删除确认 -->
    <ConfirmModal
      v-if="deleteTarget"
      title="删除会话"
      :message="`「${itemTitle(deleteTarget)}」将被永久删除，删除后无法恢复。`"
      confirm-text="删除"
      type="danger"
      :loading="deleting"
      @confirm="confirmDelete"
      @cancel="deleteTarget = null"
    />
    <!-- 会话筛选浮层：fixed + teleport，避免被侧栏的滚动容器裁剪；移动端降级为底部抽屉 -->
  <Teleport to="body">
    <!--
      透明遮罩：光靠 document 上的判定兜不住「点主工作区」。
      用户模式右侧是全屏 iframe（Chat.vue），点它时指针事件发生在 iframe 自己的
      文档里，主文档收不到 pointerdown，浮层就一直挂着——这正是「点别处没反应」。
      遮罩铺满视口、层级压在面板下面，点哪都能收起（第一次点击只关浮层，
      不会穿透到下面的按钮，这也是浮层的常规行为）。
    -->
    <div
      v-if="filterPanelOpen"
      data-conversation-filter-backdrop
      class="fixed inset-0 z-[75]"
      @pointerdown="closeFilterPanel"
    ></div>
    <div
      v-if="filterPanelOpen"
      data-conversation-filter-panel
      class="fixed z-[80] rounded-2xl border border-gray-200/80 bg-white p-3 shadow-xl dark:border-gray-700/80 dark:bg-gray-900"
      :class="mobile ? 'inset-x-0 bottom-0 rounded-b-none' : ''"
      :style="filterPanelStyle"
    >
      <ConversationFilterPanel
        :filters="taskFilters"
        :agents="agentOptions"
        @update:filters="applyTaskFilters"
        @reset="resetTaskFilters"
      />
    </div>
  </Teleport>
</div>
</template>

<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onMounted, onUnmounted, reactive, ref, watch } from "vue"
import { useRoute } from "vue-router"
import axios from "@/utils/axios"
import MenuIcon from "@/components/menu/MenuIcon.vue"
import PortalNotificationBell from "@/components/PortalNotificationBell.vue"
import ConfirmModal from "@/components/ConfirmModal.vue"
import { useBranding } from "@/composables/useBranding"
import { usePinnedConversations } from "@/composables/chat/usePinnedConversations"
import {
  DEFAULT_HISTORY_FILTERS,
  buildHistoryFilterParams,
  isDefaultHistoryFilters,
  type ChatHistoryFilters,
} from "@/composables/chat/useHistoryFilters"
import {
  mergePendingConversationHistory,
  type PendingConversationSeed,
} from "@/composables/chat/useChatHistoryGroups"
import {
  buildUserModeActiveRunStates,
  parseActiveRunsPayload,
} from "@/utils/userModeActiveRuns"
import { createUserModeActiveRunsRuntime } from "@/utils/userModeActiveRunsRuntime"
import { agentApi } from "@/api/agent"
import ConversationFilterPanel from "@/components/chat/ConversationFilterPanel.vue"
import {
  USER_MODE_TASK_PAGE_SIZE,
  computeUserModeTaskPageSize,
  resolveUserModeMenu,
  type ResolvedUserModeChild,
  type ResolvedUserModeItem,
} from "@/constants/userModeMenu"

/**
 * 分享对话框带二维码生成（qrcode）与分享表单，对「只是看看任务」的用户是纯负担。
 * 异步加载：点「分享」时才拉这个 chunk。
 */
const ShareConversationDialog = defineAsyncComponent(
  () => import("@/components/ShareConversationDialog.vue"),
)

const props = defineProps<{
  lightTheme: boolean
  /** 当前用户 id，用于任务列表高亮当前会话 */
  userId: string
  userName: string
  realName: string
  avatarUrl: string
  role: string
  /** 当前用户的菜单权限码（permissions.menus） */
  menus: string[]
  /** 是否收起成图标条 */
  collapsed?: boolean
  /** 当前打开的会话 id（来自路由 query） */
  activeConversationId?: string
  /** 移动端的抽屉形态：没有折叠按钮，点击菜单后由父级关闭抽屉 */
  mobile?: boolean
}>()

const emit = defineEmits<{
  (e: "navigate", path: string): void
  (e: "new-chat"): void
  (e: "open-conversation", item: ChatHistoryItem): void
  (e: "open-account-menu"): void
  (e: "switch-mode", mode: "user" | "pro"): void
  (e: "toggle-theme"): void
  (e: "logout"): void
  (e: "toggle-collapse"): void
  (e: "toast", message: string, type?: "success" | "warning" | "error"): void
}>()

interface ChatHistoryItem {
  conversation_id?: string | null
  trace_id?: string
  query?: string | null
  title?: string | null
  created_at?: string
  turn_count?: number
  agent_name?: string
  /** 本地标记：这一条来自置顶快照 / 当前在置顶区 */
  __pinned?: boolean
  /** 本地标记：首轮尚未落库的临时占位（无 trace_id，不能置顶/分享/删除） */
  is_pending?: boolean
}

const route = useRoute()
const { branding } = useBranding()

const menu = computed<ResolvedUserModeItem[]>(() =>
  resolveUserModeMenu({
    menus: props.menus || [],
    isAdmin: String(props.role || "").toLowerCase() === "admin",
  }),
)

/** 菜单滚动容器：用来判断「下面还有没有内容」 */
const menuScrollRef = ref<HTMLElement | null>(null)
/**
 * 滚动区底部是否还有内容。
 *
 * 菜单区不再死锁 52vh，正常窗口下展开「更多」整组都看得见。但窗口矮（分屏 / 13 寸）
 * 或菜单再多几项时，菜单区会被会话列表的 min-h 顶住、只好自己滚动——这时溢出部分
 * 没有任何视觉提示，用户会以为菜单就这么多（作者本人就漏看过「系统设置」）。
 * 留 4px 容差：亚像素缩放时 scrollHeight 常比 clientHeight 大 1 左右，
 * 不加容差会在本来就没溢出时也闪出渐隐。
 */
const menuOverflowBelow = ref(false)
const updateMenuOverflow = () => {
  const el = menuScrollRef.value
  if (!el) return
  menuOverflowBelow.value = el.scrollHeight - el.scrollTop - el.clientHeight > 4
}

/**
 * 展开分组后，把这一组的子项挪进可视区。
 *
 * 空间够的时候子项本来就在视野里，这一步是空转；空间不够（菜单区已经顶到上限）时
 * 用户是点了「更多」才展开的，结果新展开的那几项落在他看不见的下面，等于点了个寂寞。
 */
const revealGroupBody = (key: string) => {
  const el = menuScrollRef.value
  if (!el) return
  const body = el.querySelector<HTMLElement>(`[data-group-body="${key}"]`)
  if (!body) return
  // 用两个 rect 的差值算「这一组相对滚动容器的偏移」。`offsetTop` 依赖 offsetParent
  // （容器自己没定位，实际挂在带 relative 的父级上），目前恰好因为父级没有纵向内边距
  // 才对得上——外层样式一调就静默错位，而错位表现为「点了更多却滚到别处」。
  const bodyTop = el.scrollTop + (body.getBoundingClientRect().top - el.getBoundingClientRect().top)
  const bodyBottom = bodyTop + body.offsetHeight
  const visibleTop = el.scrollTop
  const visibleBottom = visibleTop + el.clientHeight
  if (bodyBottom > visibleBottom) {
    // 露不全时至少保证最后一项贴着底边，别让「系统概览」这种末项继续藏起来
    el.scrollTop = bodyBottom - el.clientHeight + 6
  } else if (bodyTop < visibleTop) {
    el.scrollTop = Math.max(0, bodyTop - 6)
  }
  updateMenuOverflow()
}

// 内容变化（展开分组、权限码到位）不会触发 scroll，要用 ResizeObserver 补
let menuResizeObserver: ResizeObserver | null = null

/**
 * 分组展开状态：**只由「当前路由是否在该组内」决定**，外加用户点父项时的临时切换。
 *
 * 这里曾经把展开状态写进 localStorage、并在首帧优先恢复它（当时的说法是「切模式
 * 回来还展开着」）。副作用很明确：某个组只要被展开过一次（去过专家页、或点过父项），
 * 之后在**任何页面**刷新都会把它撑开——用户在聊天页刷新，看到「专家·技能·连接器」
 * 自动展开，第一反应就是「我没点它」。展开状态本来只回答一个问题：我在哪一组。
 * 盘里的历史状态回答不了这个问题，所以不再持久化。
 */
const expanded = reactive<Record<string, boolean>>({
  experts: false,
  more: false,
})

/**
 * 路由变化时，只让「当前所在的那一组」展开，其余收起。
 *
 * 之前只写 `expanded[key] = true`、从不置回 false：点开过「更多」之后，
 * 再去点定时任务/知识库，那一组会一直挂在下面，看起来像「点别的菜单把更多也展开了」。
 * 手动点父项展开不受这里影响——那条路径不改路由。
 */
watch(
  () => route.path,
  (path) => {
    for (const item of menu.value) {
      if (item.kind !== "group" || !item.children) continue
      const containsCurrent = item.children.some((child) => pathMatches(path, child.path))
      const wasOpen = expanded[item.key] !== false
      expanded[item.key] = containsCurrent
      // 路由把某一组撑开时，同样要让子项落在可视区（例如从聊天页直接跳到「更多」里的页面）
      if (containsCurrent && !wasOpen) void nextTick(() => revealGroupBody(item.key))
    }
  },
  { immediate: true },
)

/**
 * 当前路由是否落在某个菜单路径上。
 *
 * 「系统概览」指向 /dashboard 本身，必须精确匹配：按前缀匹配的话，所有 /dashboard/*
 * 都算命中它——既会让它和当前页同时高亮，也会让「更多」这一组被判定为「包含当前路由」
 * 而永远展开。高亮与分组展开共用这一个判断，避免两处各写一份再跑偏。
 */
function pathMatches(current: string, target?: string): boolean {
  if (!target) return false
  if (target === "/dashboard" || target === "/dashboard/") return current === "/dashboard"
  return current === target || current.startsWith(`${target}/`)
}

const isActive = (path?: string): boolean => pathMatches(route.path, path)

const isChildActive = (item: ResolvedUserModeItem): boolean =>
  (item.children || []).some((child) => isActive(child.path))

/**
 * 「新建会话」只在「聊天页 + 没有打开任何会话」时高亮。
 *
 * 聊天页的路径恒为 /dashboard/chat，打开历史会话只改 query；按路径判断的话
 * 「新建会话」会和当前会话同时亮，用户分不清自己到底在新会话还是历史里。
 */
const isNewChatActive = computed(
  () => route.path === "/dashboard/chat" && !String(props.activeConversationId || ""),
)

const isItemActive = (item: ResolvedUserModeItem): boolean =>
  item.kind === "new-chat" ? isNewChatActive.value : isActive(item.path)

const toggleGroup = (item: ResolvedUserModeItem) => {
  // 收起成图标条时没有空间展示子项：点一下直接进第一个可用的子项
  if (props.collapsed) {
    const first = (item.children || []).find((child) => !child.locked)
    if (first) emit("navigate", first.path)
    return
  }
  const isOpen = expanded[item.key] !== false
  // 「专家·技能·连接器」是「点即进入」的组：只要当前不在这组里，点一下就展开并进
  // 第一个子项（专家），而不是先展开、再让用户点一次子项。
  if (item.expandOpensFirst && !isChildActive(item)) {
    expanded[item.key] = true
    const first = (item.children || []).find((child) => !child.locked)
    if (first) emit("navigate", first.path)
    return
  }
  expanded[item.key] = !isOpen
  if (expanded[item.key]) {
    // 等 DOM 把子项撑开、flex 重新分配完高度，再决定要不要把这一组滚进视野
    void nextTick(() => revealGroupBody(item.key))
  }
}

const navItemClass = (item: ResolvedUserModeItem, active: boolean): string => {
  if (item.locked) return props.lightTheme ? "text-gray-400 cursor-not-allowed" : "text-slate-500 cursor-not-allowed"
  if (active) {
    return props.lightTheme
      ? "bg-gray-200/80 font-medium text-gray-900"
      : "bg-white/10 font-medium text-white"
  }
  return props.lightTheme
    ? "font-medium text-gray-800 hover:bg-gray-100"
    : "font-medium text-slate-200 hover:bg-white/[0.06]"
}

const navSubClass = (active: boolean, locked: boolean): string => {
  if (locked) return props.lightTheme ? "text-gray-300 cursor-not-allowed" : "text-slate-600 cursor-not-allowed"
  if (active) {
    return props.lightTheme
      ? "bg-gray-200/80 font-medium text-gray-900 shadow-[inset_2px_0_0_0_#1677ff]"
      : "bg-white/10 font-medium text-white"
  }
  return props.lightTheme ? "text-gray-600 hover:bg-gray-100" : "text-slate-300 hover:bg-white/[0.06]"
}

const lockedHint = (label: string) => `当前账号没有「${label}」权限，请联系管理员开通`

const onItemClick = (item: ResolvedUserModeItem) => {
  if (item.locked) {
    // 不能用 disabled：disabled 的 button 不派发 click，提示就永远弹不出来
    emit("toast", lockedHint(item.label), "warning")
    return
  }
  if (item.kind === "new-chat") {
    emit("new-chat")
    return
  }
  if (item.path) emit("navigate", item.path)
}

const onChildClick = (child: ResolvedUserModeChild) => {
  if (child.locked) {
    emit("toast", lockedHint(child.label), "warning")
    return
  }
  emit("navigate", child.path)
}

/* ---------------- 任务列表 ---------------- */
const tasks = ref<ChatHistoryItem[]>([])
const taskTotal = ref(0)
const loadingTasks = ref(false)
const loadingMore = ref(false)
const hasMoreTasks = ref(true)
const tasksPage = ref(1)
const loadError = ref(false)
/** 历史接口是否成功返回过一次：没成功前不插占位，避免先闪一条假的再被真数据替换 */
const tasksLoaded = ref(false)
/**
 * 挂件上报的首轮未落库会话（id → 标题 + 上报时刻）。
 * 侧栏在宿主里跨 iframe，拿不到挂件内的用户提问；种子只用于临时占位，
 * 一旦历史接口返回了该会话（已落库）就从这里清掉。
 */
const pendingConversationSeeds = ref<Record<string, PendingConversationSeed>>({})
const pageSize = ref(USER_MODE_TASK_PAGE_SIZE)
const scrollRef = ref<HTMLElement | null>(null)

/** 每次 loadTasks 自增；回包时对不上就丢掉，避免慢请求覆盖新结果 */
let loadSerial = 0

const pinnedApi = usePinnedConversations({ client: axios })
const pinned = pinnedApi.pinned
const isPinned = pinnedApi.isPinned

/* ---------------- 会话运行态（列表标题前转圈 / 僵死静态点） ---------------- */
/**
 * 用户模式侧栏是平台各页面的常驻入口，运行态不能只靠 EmbedChat 内部的轮询。
 * 这里复用与 EmbedChat 同一个 active-runs 接口和控制器：
 * - 默认由控制器每 15 秒低频刷新；
 * - 进入其他页面 / 窗口重新聚焦 / 会话轮次结束时主动补刷，避免用户刚切走就等半分钟；
 * - 页面隐藏时停表，认证失效时停表，恢复后重建。
 */
const fetchActiveRuns = async () => {
  const res = await axios.get("/api/v1/chat/active-runs")
  return parseActiveRunsPayload(res?.data?.data || {})
}

const {
  items: activeRunItems,
  refreshWhenActive: refreshActiveRunsWhenActive,
  scheduleRefreshWhenActive: scheduleActiveRunsRefresh,
  install: installActiveRunsRuntime,
  uninstall: uninstallActiveRunsRuntime,
} = createUserModeActiveRunsRuntime(fetchActiveRuns)

const taskKeyword = ref("")
/** 会话列表筛选（来源 / 智能体 / 状态 / 时间）：与聊天页历史面板同一套条件 */
const taskFilters = ref<ChatHistoryFilters>({ ...DEFAULT_HISTORY_FILTERS })
const filterPanelOpen = ref(false)
const filterButtonRef = ref<HTMLElement | null>(null)
const filterPanelStyle = ref<Record<string, string>>({})
const agentOptions = ref<Array<{ id: string; display_name: string; avatar_url?: string }>>([])
/** 智能体列表只在首次打开面板时拉一次；失败下次还能重试 */
let agentOptionsLoaded = false
const taskSearchOpen = ref(false)
const taskSearchRef = ref<HTMLInputElement | null>(null)
/** 用户自己点开的那条会话：它不在当前列表里（比如从置顶区点开）时不该触发重新拉取 */
const selfOpenedConversationId = ref("")

const fetchTaskPage = async (page: number) => {
  const params: Record<string, any> = {
    page,
    page_size: pageSize.value,
    group_by_conversation: true,
  }
  const keyword = taskKeyword.value.trim()
  if (keyword) params.keyword = keyword
  Object.assign(params, buildHistoryFilterParams(taskFilters.value))
  const res = await axios.get("/api/v1/chat/history", { params })
  return res?.data?.data || {}
}

/** 记住一次首轮未落库上报；重设键保持「后上报的在末尾」，空标题等于撤回 */
const rememberPendingConversation = (conversationId: string, title: string) => {
  const id = String(conversationId || "").trim()
  if (!id) return
  const next = { ...pendingConversationSeeds.value }
  delete next[id]
  if (title.trim()) {
    next[id] = { title, at: Date.now() }
    // 种子只是临时占位：限长避免长时间不刷新页面时无限累积
    const keys = Object.keys(next)
    for (const key of keys.slice(0, Math.max(0, keys.length - 30))) delete next[key]
  }
  pendingConversationSeeds.value = next
}

/** 历史里已出现过（真正落库）的会话，占位种子即可丢弃 */
const dropResolvedPendingConversations = () => {
  const seeds = pendingConversationSeeds.value
  const ids = Object.keys(seeds)
  if (!ids.length || !tasks.value.length) return
  const present = new Set(tasks.value.map((item) => String(item.conversation_id || "")))
  const next = { ...seeds }
  let changed = false
  for (const id of ids) {
    if (present.has(id)) {
      delete next[id]
      changed = true
    }
  }
  if (changed) pendingConversationSeeds.value = next
}

/** 搜索输入：300ms 防抖后从第一页重新拉（沿用同一套分页与滚动加载） */
let taskSearchTimer: ReturnType<typeof setTimeout> | null = null
const onTaskSearchInput = () => {
  if (taskSearchTimer) clearTimeout(taskSearchTimer)
  taskSearchTimer = setTimeout(() => {
    void loadTasks()
  }, 300)
}

const toggleTaskSearch = () => {
  if (taskSearchOpen.value) {
    closeTaskSearch()
    return
  }
  taskSearchOpen.value = true
  void nextTick(() => taskSearchRef.value?.focus())
}

const closeTaskSearch = () => {
  taskSearchOpen.value = false
  if (taskSearchTimer) clearTimeout(taskSearchTimer)
  if (taskKeyword.value) {
    taskKeyword.value = ""
    void loadTasks()
  }
}

/** 重新加载第一页（切页 / 上传完成 / 进入聊天页时调用） */
const loadTasks = async () => {
  const serial = ++loadSerial
  loadingTasks.value = true
  // 重新拉第一页时，上一轮「加载更多」已经作废：不重置的话底部会一直停在「正在加载…」
  loadingMore.value = false
  loadError.value = false
  tasksPage.value = 1
  try {
    const data = await fetchTaskPage(1)
    if (serial !== loadSerial) return
    const items: ChatHistoryItem[] = Array.isArray(data.items) ? data.items : []
    tasks.value = items
    tasksLoaded.value = true
    taskTotal.value = Number(data.total ?? items.length) || items.length
    // 不足一页 = 没有更多了
    hasMoreTasks.value = items.length >= pageSize.value
    tasksPage.value = 2
    dropResolvedPendingConversations()
  } catch {
    if (serial !== loadSerial) return
    // 保留旧列表：刷新失败不等于「没有任务」
    loadError.value = true
    hasMoreTasks.value = false
  } finally {
    if (serial === loadSerial) loadingTasks.value = false
  }
}

/* ---------------- 会话列表筛选 ---------------- */
const activeFilterChips = computed(() => {
  const chips: Array<{ key: keyof ChatHistoryFilters; label: string }> = []
  const f = taskFilters.value
  if (f.scope === "task") chips.push({ key: "scope", label: "任务会话" })
  if (f.scope === "chat") chips.push({ key: "scope", label: "普通对话" })
  if (f.agentId) {
    const matched = agentOptions.value.find((a) => a.id === f.agentId)
    chips.push({ key: "agentId", label: matched?.display_name || "指定智能体" })
  }
  if (f.status === "success") chips.push({ key: "status", label: "成功" })
  if (f.status === "failed") chips.push({ key: "status", label: "失败" })
  if (f.timeRange === "today") chips.push({ key: "timeRange", label: "今天" })
  if (f.timeRange === "7d") chips.push({ key: "timeRange", label: "近 7 天" })
  if (f.timeRange === "30d") chips.push({ key: "timeRange", label: "近 30 天" })
  if (f.timeRange === "custom") chips.push({ key: "timeRange", label: "自定义时间" })
  return chips
})
const activeFilterCount = computed(() => activeFilterChips.value.length)

/** 浮层用 fixed 定位：侧栏根节点在窄屏下会 overflow 裁剪，absolute 会被切掉 */
const positionFilterPanel = () => {
  const btn = filterButtonRef.value
  if (!btn) return
  const rect = btn.getBoundingClientRect()
  if (props.mobile) {
    filterPanelStyle.value = {}
    return
  }
  const width = 300
  const left = Math.min(rect.right + 8, window.innerWidth - width - 12)
  filterPanelStyle.value = {
    left: `${Math.max(12, left)}px`,
    top: `${Math.max(12, rect.top - 8)}px`,
    width: `${width}px`,
  }
}

const loadAgentOptions = async () => {
  if (agentOptionsLoaded) return
  agentOptionsLoaded = true
  try {
    const res = await agentApi.listAllowedAgents()
    const rows = Array.isArray(res?.data) ? (res.data as any[]) : []
    agentOptions.value = rows.map((agent) => ({
      id: String(agent.id),
      display_name: agent.display_name || agent.name || "未命名智能体",
      avatar_url: agent.avatar_url || "",
    }))
  } catch {
    // 拉不到就只留「全部智能体」，不影响其他筛选条件可用
    agentOptionsLoaded = false
  }
}

const toggleFilterPanel = () => {
  filterPanelOpen.value = !filterPanelOpen.value
  if (!filterPanelOpen.value) return
  positionFilterPanel()
  void loadAgentOptions()
}

const applyTaskFilters = (next: ChatHistoryFilters) => {
  taskFilters.value = next
  void loadTasks()
}

const removeTaskFilter = (key: keyof ChatHistoryFilters) => {
  const next = { ...taskFilters.value }
  if (key === "scope") next.scope = "all"
  if (key === "agentId") next.agentId = ""
  if (key === "status") next.status = ""
  if (key === "timeRange") {
    next.timeRange = ""
    next.startDate = ""
    next.endDate = ""
  }
  applyTaskFilters(next)
}

const resetTaskFilters = () => {
  filterPanelOpen.value = false
  applyTaskFilters({ ...DEFAULT_HISTORY_FILTERS })
}

/**
 * 手动刷新会话列表：任务列表与置顶一起拉。
 * 至少转 500ms —— 内网请求常常 30ms 就回来，按钮闪一下反而像是没点到。
 */
const refreshingTasks = ref(false)
let refreshFlashTimer: number | null = null
const refreshTasks = async () => {
  if (refreshingTasks.value) return
  refreshingTasks.value = true
  const startedAt = Date.now()
  await Promise.all([loadTasks(), pinnedApi.load()])
  const remain = 500 - (Date.now() - startedAt)
  refreshFlashTimer = window.setTimeout(() => {
    refreshingTasks.value = false
    refreshFlashTimer = null
  }, Math.max(0, remain))
}

/** 追加下一页 */
const loadMoreTasks = async () => {
  if (loadingMore.value || loadingTasks.value || !hasMoreTasks.value) return
  const serial = loadSerial
  loadingMore.value = true
  try {
    const data = await fetchTaskPage(tasksPage.value)
    // 期间换过关键词 / 重新加载过：这页数据属于旧查询，直接丢弃
    if (serial !== loadSerial) return
    const items: ChatHistoryItem[] = Array.isArray(data.items) ? data.items : []
    const seen = new Set(tasks.value.map((item: ChatHistoryItem) => taskKeyOf(item)))
    const fresh = items.filter((item) => !seen.has(taskKeyOf(item)))
    tasks.value = [...tasks.value, ...fresh]
    taskTotal.value = Number(data.total ?? taskTotal.value) || taskTotal.value
    hasMoreTasks.value = items.length >= pageSize.value
    tasksPage.value += 1
    dropResolvedPendingConversations()
  } catch {
    if (serial !== loadSerial) return
    // 失败就停在当前列表，不反复重试；用户滚动一次会再触发
    hasMoreTasks.value = false
  } finally {
    if (serial === loadSerial) loadingMore.value = false
  }
}

/**
 * 滚到底部自动加载下一页。
 *
 * 只监听任务区自己的滚动容器（菜单已拆成独立容器）：距离底部 48px 内补一页，
 * 够用户在列表末尾继续滑下去。
 */
const onScroll = () => {
  const el = scrollRef.value
  if (!el) return
  if (el.scrollTop + el.clientHeight >= el.scrollHeight - 48) void loadMoreTasks()
}

/** 视口高度变化时调整每页条数；条数变了就重新拉第一页，避免列表只显示半屏 */
let resizeTimer: ReturnType<typeof setTimeout> | null = null
const syncPageSize = () => {
  const next = computeUserModeTaskPageSize(window.innerHeight)
  if (next === pageSize.value) return
  pageSize.value = next
  void loadTasks()
}
const handleResize = () => {
  if (resizeTimer) clearTimeout(resizeTimer)
  resizeTimer = setTimeout(syncPageSize, 200)
}

const taskKeyOf = (item: ChatHistoryItem): string =>
  String(item.conversation_id || item.trace_id || "")

const itemTitle = (item: ChatHistoryItem): string =>
  String(item.title || item.query || "未命名对话")

const activeRunIds = computed(() => buildUserModeActiveRunStates(activeRunItems.value))
const activeRunIdSets = computed(() => ({
  running: new Set(activeRunIds.value.runningConversationIds),
  stale: new Set(activeRunIds.value.staleConversationIds),
}))

const isTaskRunning = (item: ChatHistoryItem): boolean =>
  Boolean(item?.conversation_id) && activeRunIdSets.value.running.has(String(item.conversation_id))

/** 疑似僵死是「占着锁但续约已停」，视觉上必须与真正在跑区分，不能继续转圈。 */
const isTaskStale = (item: ChatHistoryItem): boolean =>
  Boolean(item?.conversation_id) && activeRunIdSets.value.stale.has(String(item.conversation_id))

const parseTime = (value?: string): number | null => {
  if (!value) return null
  const parsed = new Date(value).getTime()
  return Number.isNaN(parsed) ? null : parsed
}

/**
 * 任务时间：今天显示时刻、昨天显示「昨天」、同年显示月日、跨年带上年份。
 *
 * 之前全部是 `M月D日`：今天发的和去年同一天发的长得一模一样，也没有「刚刚」的感知。
 */
const formatTaskTime = (value?: string): string => {
  const ts = parseTime(value)
  if (ts === null) return ""
  const date = new Date(ts)
  const now = new Date()
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
  if (ts >= startOfToday) {
    return `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`
  }
  if (ts >= startOfToday - 24 * 60 * 60 * 1000) return "昨天"
  if (date.getFullYear() === now.getFullYear()) {
    return `${date.getMonth() + 1}月${date.getDate()}日`
  }
  return `${date.getFullYear()}年${date.getMonth() + 1}月${date.getDate()}日`
}

const taskAccessibilityLabel = (item: ChatHistoryItem): string => {
  const title = itemTitle(item)
  const time = formatTaskTime(item.created_at)
  const base = time ? `${title}，${time}` : title
  if (isTaskRunning(item)) return `${base}，任务正在后台运行`
  if (isTaskStale(item)) return `${base}，任务疑似僵死`
  return base
}

interface TaskSection {
  key: string
  title: string
  items: ChatHistoryItem[]
}

/**
 * 侧栏展示用的列表：服务端历史之外，补上挂件刚上报、首轮还没落库的当前会话。
 * 搜索 / 非默认筛选、历史未加载时一条都不补（闸门收敛在纯函数里）。
 */
const displayedTasks = computed<ChatHistoryItem[]>(() =>
  mergePendingConversationHistory(tasks.value, pendingConversationSeeds.value, {
    historyLoaded: tasksLoaded.value,
    keyword: taskKeyword.value,
    isDefaultFilters: isDefaultHistoryFilters(taskFilters.value),
  }) as ChatHistoryItem[],
)

/**
 * 任务分组：置顶 / 今天 / 昨天 / 更早。
 *
 * 置顶项优先用当前列表里的实时数据（标题、时间更新过也能反映），列表里没有时
 * 退回置顶快照——否则第 5 页的置顶会话会从侧栏里消失。
 * 搜索状态下只显示命中结果，不塞置顶区，避免「搜不到却看到一堆置顶」。
 */
const taskSections = computed<TaskSection[]>(() => {
  const keyword = taskKeyword.value.trim()
  const pinnedIds = new Set(pinned.value.map((entry) => entry.conversation_id))
  const sections: TaskSection[] = []

  if (!keyword && pinned.value.length) {
    sections.push({
      key: "pinned",
      title: "置顶",
      items: pinned.value.map((entry) => {
        const live = tasks.value.find(
          (item) => String(item.conversation_id || "") === entry.conversation_id,
        )
        if (live) return { ...live, __pinned: true }
        return {
          conversation_id: entry.conversation_id,
          query: entry.title || "未命名对话",
          created_at: entry.created_at || "",
          turn_count: entry.turn_count,
          agent_name: entry.agent_name,
          __pinned: true,
        }
      }),
    })
  }

  const buckets: Record<"today" | "yesterday" | "earlier", ChatHistoryItem[]> = {
    today: [],
    yesterday: [],
    earlier: [],
  }
  const now = new Date()
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
  for (const item of displayedTasks.value) {
    const id = String(item.conversation_id || "")
    if (!keyword && pinnedIds.has(id)) continue
    const ts = parseTime(item.created_at)
    if (ts === null) {
      buckets.earlier.push(item)
      continue
    }
    if (ts >= startOfToday) buckets.today.push(item)
    else if (ts >= startOfToday - 24 * 60 * 60 * 1000) buckets.yesterday.push(item)
    else buckets.earlier.push(item)
  }

  const titles: Array<[keyof typeof buckets, string]> = [
    ["today", "今天"],
    ["yesterday", "昨天"],
    ["earlier", "更早"],
  ]
  for (const [key, title] of titles) {
    if (buckets[key].length) sections.push({ key, title, items: buckets[key] })
  }
  return sections
})

const openConversation = (item: ChatHistoryItem) => {
  const id = String(item.conversation_id || "")
  if (!id) return
  selfOpenedConversationId.value = id
  menuTaskKey.value = ""
  emit("open-conversation", item)
}

const isConversationActive = (item: ChatHistoryItem): boolean =>
  Boolean(
    props.activeConversationId &&
      String(item.conversation_id || "") === props.activeConversationId,
  )

/**
 * 挂件里新建 / 切换会话后，Chat.vue 会把新的 conversation_id 写回 URL。
 * 这里看到 URL 变了就刷新列表：新建的会话能立刻出现在「今天」里。
 * 自己点开的会话不重复拉取（那会把搜索结果重置掉）。
 */
watch(
  () => String(route.query.conversation_id || ""),
  (id) => {
    if (!id) return
    if (id === selfOpenedConversationId.value) {
      selfOpenedConversationId.value = ""
      return
    }
    refreshTasksForConversation(id)
  },
)

/* ---------------- 新会话落库后刷新任务列表 ---------------- */
let taskRefreshTimer: ReturnType<typeof setTimeout> | null = null

/**
 * 新建会话时 URL 在首条消息之前就有 id 了，而历史记录要等这一轮结束才落库：
 * 只靠路由 watch 会在「还没落库」的瞬间拉一次列表，之后不再刷新（用户得手动刷页）。
 * 这里按 id 补刷几次，找到就停；挂件每轮结束还会再报一次会话（CONVERSATION_ACTIVE），
 * 触发同一个入口，长回复也不会漏。
 */
const refreshTasksForConversation = (id: string) => {
  if (!id) return
  const exists = () => tasks.value.some((item) => String(item.conversation_id || "") === id)
  if (exists()) return
  if (taskRefreshTimer) {
    clearTimeout(taskRefreshTimer)
    taskRefreshTimer = null
  }
  void loadTasks()
  let attempt = 0
  const retry = () => {
    if (attempt >= 3) return
    attempt += 1
    taskRefreshTimer = setTimeout(() => {
      taskRefreshTimer = null
      if (exists()) return
      void loadTasks()
      retry()
    }, 1500 * attempt)
  }
  retry()
}

const onConversationActive = (event: Event) => {
  const detail = (event as CustomEvent<{ conversationId?: string }>).detail
  const id = String(detail?.conversationId || "").trim()
  if (id) refreshTasksForConversation(id)
  // 轮次结束事件可能早于后端运行锁释放；与 EmbedChat 一致延迟补刷，避免读到旧 active。
  scheduleActiveRunsRefresh()
}

/** 挂件上报首轮未落库会话：记住标题，先插一条占位；落库后由历史接口数据接替 */
const onConversationPending = (event: Event) => {
  const detail = (event as CustomEvent<{ conversationId?: string; title?: string }>).detail
  rememberPendingConversation(
    String(detail?.conversationId || ""),
    String(detail?.title || ""),
  )
}

/* ---------------- 任务操作（置顶 / 分享 / 删除） ---------------- */
const menuTaskKey = ref("")
const isMenuOpen = (item: ChatHistoryItem): boolean => menuTaskKey.value === taskKeyOf(item)
const toggleTaskMenu = (item: ChatHistoryItem) => {
  // 占位项没有 trace_id，置顶 / 分享 / 删除都无从谈起：连菜单都不给展开
  if (item.is_pending) return
  const key = taskKeyOf(item)
  menuTaskKey.value = menuTaskKey.value === key ? "" : key
}

/** 收起筛选浮层：遮罩、Esc、换页、按钮二次点击都走这里 */
const closeFilterPanel = () => {
  if (filterPanelOpen.value) filterPanelOpen.value = false
}

/** 浮层是 fixed 定位，列表一滚就与按钮脱开：直接关掉，比让它飘着更符合直觉 */
const onFilterPanelClose = () => {
  closeFilterPanel()
}

/**
 * 点外部收起筛选浮层。
 *
 * 判定必须挂在**捕获阶段**：侧栏里的筛选 chips、会话行的「⋯」按钮都带
 * `@click.stop`（点它们本来就不该触发外层动作），冒泡阶段的 click 到不了
 * document，浮层就会一直悬在页面上——看起来像「点了外面没反应」。
 * 捕获阶段先于这些元素的处理器执行，`stopPropagation` 拦不住它。
 *
 * 用 pointerdown 而不是 click：按下即收起，不必等抬手。
 */
const onFilterPanelOutsidePointerDown = (event: PointerEvent) => {
  if (!filterPanelOpen.value) return
  const target = event.target
  if (!(target instanceof Node)) return
  const element = target instanceof Element ? target : null
  const insidePanel = Boolean(element?.closest("[data-conversation-filter-panel]"))
  const insideButton = Boolean(filterButtonRef.value?.contains(target))
  if (!insidePanel && !insideButton) filterPanelOpen.value = false
}

/** Esc 收起浮层：和聊天页历史面板的行为保持一致 */
const onDocumentKeydown = (event: KeyboardEvent) => {
  if (event.key !== "Escape") return
  if (filterPanelOpen.value) filterPanelOpen.value = false
}

const onDocumentClick = (event: MouseEvent) => {
  if (!menuTaskKey.value) return
  const target = event.target as HTMLElement | null
  if (target?.closest("[data-task-menu]")) return
  menuTaskKey.value = ""
}

const handleTogglePin = async (item: ChatHistoryItem) => {
  const result = await pinnedApi.toggle(item)
  menuTaskKey.value = ""
  if (!result.ok) {
    emit("toast", result.message || "置顶失败，请稍后重试", "error")
    return
  }
  emit("toast", result.pinned ? "已置顶" : "已取消置顶", "success")
}

const shareTarget = ref<ChatHistoryItem | null>(null)
const shareVisible = ref(false)
const openShare = (item: ChatHistoryItem) => {
  if (!item.conversation_id) {
    emit("toast", "该记录没有会话 ID，暂不支持分享", "warning")
    return
  }
  shareTarget.value = item
  shareVisible.value = true
  menuTaskKey.value = ""
}
const closeShare = () => {
  shareVisible.value = false
  shareTarget.value = null
}
const handleShareCreated = () => {
  // 不能在这里调 closeShare()：ShareConversationDialog 创建成功后会在弹窗内切到结果态
  // 展示二维码、分享链接与访问密码，立刻关窗会让用户完全拿不到刚生成的链接和密码。
  emit("toast", "分享链接已创建", "success")
}
const handleShareToast = (message: string, type: "success" | "error" | "info" | "warning") => {
  emit("toast", message, type === "warning" ? "warning" : type === "error" ? "error" : "success")
}

const deleteTarget = ref<ChatHistoryItem | null>(null)
const deleting = ref(false)
const askDelete = (item: ChatHistoryItem) => {
  if (!item.conversation_id) return
  deleteTarget.value = item
  menuTaskKey.value = ""
}
const confirmDelete = async () => {
  const item = deleteTarget.value
  if (!item) return
  const conversationId = String(item.conversation_id || "")
  if (!conversationId) {
    deleteTarget.value = null
    return
  }
  deleting.value = true
  try {
    await axios.post("/api/v1/chat/history/batch-delete", {
      conversation_ids: [conversationId],
    })
    tasks.value = tasks.value.filter(
      (entry) => String(entry.conversation_id || "") !== conversationId,
    )
    taskTotal.value = Math.max(0, taskTotal.value - 1)
    // 置顶区不能留下点开必然为空的僵尸条目
    await pinnedApi.removeMany([conversationId])
    emit("toast", "会话已删除", "success")
    if (String(props.activeConversationId || "") === conversationId) {
      // 删掉的是当前会话：让父级开一条新会话，否则挂件还停在被删的对话上
      emit("new-chat")
    }
  } catch {
    emit("toast", "删除失败，请稍后重试", "error")
  } finally {
    deleting.value = false
    deleteTarget.value = null
  }
}

const displayName = computed(() => props.realName || props.userName || "未登录")
const initial = computed(() => Array.from(props.realName || props.userName || "U").slice(-1).join(""))
/** 副标题显示角色，和专业模式用户卡保持一致（原来是 @username） */
const roleLabel = computed(() =>
  String(props.role || "").toLowerCase() === "admin" ? "管理员" : "普通用户",
)

onMounted(() => {
  window.addEventListener("scroll", onFilterPanelClose, true)
  pageSize.value = computeUserModeTaskPageSize(window.innerHeight)
  document.addEventListener("pointerdown", onFilterPanelOutsidePointerDown, true)
  document.addEventListener("keydown", onDocumentKeydown)
  document.addEventListener("click", onDocumentClick)
  window.addEventListener("resize", handleResize)
  window.addEventListener("nanzi:conversation-active", onConversationActive)
  window.addEventListener("nanzi:conversation-pending", onConversationPending)
  installActiveRunsRuntime()
  void nextTick(updateMenuOverflow)
  if (typeof ResizeObserver !== "undefined" && menuScrollRef.value) {
    menuResizeObserver = new ResizeObserver(() => updateMenuOverflow())
    // 观察 nav：分组展开只改内部高度，滚动容器自身尺寸不变
    const nav = menuScrollRef.value.firstElementChild
    if (nav) menuResizeObserver.observe(nav)
    // 同时观察滚动容器：窗口变矮 / 会话列表把空间顶掉时，容器自身高度会变，
    // 这时候「下面还有内容」的渐隐提示也得跟着重算
    menuResizeObserver.observe(menuScrollRef.value)
  }
  void pinnedApi.load()
  void loadTasks()
})

onUnmounted(() => {
  document.removeEventListener("pointerdown", onFilterPanelOutsidePointerDown, true)
  document.removeEventListener("keydown", onDocumentKeydown)
  document.removeEventListener("click", onDocumentClick)
  window.removeEventListener("resize", handleResize)
  window.removeEventListener("nanzi:conversation-active", onConversationActive)
  window.removeEventListener("nanzi:conversation-pending", onConversationPending)
  uninstallActiveRunsRuntime()
  if (taskRefreshTimer) {
    clearTimeout(taskRefreshTimer)
    taskRefreshTimer = null
  }
  menuResizeObserver?.disconnect()
  menuResizeObserver = null
  if (resizeTimer) clearTimeout(resizeTimer)
  if (taskSearchTimer) clearTimeout(taskSearchTimer)
  if (refreshFlashTimer) {
    clearTimeout(refreshFlashTimer)
    refreshFlashTimer = null
  }
  // 与 addEventListener 的 capture 参数保持一致，否则移除不掉
  window.removeEventListener("scroll", onFilterPanelClose, true)
})

// 从聊天页回到列表时刷新一次：刚发起的会话可能才刚写进历史
watch(() => route.path, (path) => {
  // 换页时浮层必须收起来：它挂在 body 上，不属于任何路由，留着会飘在新页面上
  if (filterPanelOpen.value) filterPanelOpen.value = false
  if (path === "/dashboard/chat") void loadTasks()
  // 从聊天页切到工作台/数据门户时立刻拉一次，否则要等 15 秒低频轮询才会出现转圈。
  refreshActiveRunsWhenActive()
})
</script>
