<template>
  <!-- 兼容模式提示：宿主通过 URL 直传 API Key（?token=），引导迁移到 Ticket 模式 -->
  <Transition name="bash-banner-fade">
    <div
      v-if="showLegacyTokenHint"
      class="flex-shrink-0 flex items-start justify-between gap-2 border-b border-amber-200 bg-amber-50/95 px-3 py-2 text-xs text-amber-900 dark:border-amber-500/30 dark:bg-amber-950/40 dark:text-amber-100"
    >
      <div class="flex items-start gap-2 min-w-0">
        <span class="font-semibold shrink-0">兼容模式</span>
        <span class="text-amber-800/90 dark:text-amber-200/80 break-words">
          检测到兼容模式接入，密钥存在泄露风险。请联系开发人员升级为 <strong>Ticket 模式</strong>。
        </span>
      </div>
      <div class="flex items-center gap-1 shrink-0">
        <button
          type="button"
          class="rounded px-1.5 py-0.5 text-amber-700/90 hover:text-amber-900 hover:bg-amber-100 dark:text-amber-300/80 dark:hover:bg-amber-900/40"
          title="本次隐藏，刷新后仍会提示"
          @click="emit('dismiss-legacy-token-hint')"
        >
          关闭
        </button>
        <button
          type="button"
          class="rounded px-1.5 py-0.5 font-medium text-amber-700/90 hover:text-amber-900 hover:bg-amber-100 dark:text-amber-300/80 dark:hover:bg-amber-900/40"
          title="该嵌入实例不再提示"
          @click="emit('ignore-legacy-token-hint')"
        >
          不再提示
        </button>
      </div>
    </div>
  </Transition>

  <!-- Dynamic Header Status (New) -->
  <!--
    移动端「双击标题栏开/关平台顶栏」在这里判定，而不是像原来那样由宿主 Chat.vue
    叠一层透明热区盖在标题栏中间段上：那层热区挡住了标题栏里的「退出」「进行中会话」
    两个真按钮（用户反馈「移动端退出按钮和查看进行中的任务都点不了」）。
    双击不需要跟手，挂件自己收得到 click，判定完 postMessage 通知宿主即可，
    于是标题栏里的控件全部恢复可点。
    touch-action: manipulation 是必须的：iOS Safari 下没有它，双击不可交互元素会
    触发整页缩放（index.html 的 user-scalable=no 在 iOS 10+ 被忽略）。
  -->
  <div
    class="h-12 border-b border-gray-100 dark:border-gray-800 bg-white dark:bg-gray-900 px-4 flex items-center justify-between z-30 flex-shrink-0 select-none"
    style="touch-action: manipulation;"
    @click="emit('header-tap', $event)"
  >
    <div class="flex items-center space-x-2 min-w-0">
      <!-- 不能加 overflow-hidden：副标题行里挂着「进行中的会话」浮层（absolute 定位），
           祖先裁剪会让浮层整块不可见（表现为点了没反应）。文字截断由各行 span
           自己的 truncate 负责。 -->
      <div data-tour="header-status" class="flex flex-col min-w-0">
        <div class="flex items-center space-x-1.5 leading-tight">
          <span class="text-[13px] font-semibold text-gray-800 dark:text-gray-100 truncate">
            <template v-if="isProcessing">
              {{ lastAgentDisplayName || "智能体" }}
            </template>
            <template v-else-if="headerExpertLabel">
              {{ headerExpertLabel }}
            </template>
            <template v-else>
              {{ defaultAgentName || "NanZi · AI" }}
            </template>
          </span>
          <!-- 锁定徽章原本与状态点靠 v-if / v-else-if 二选一；点移到副标题行后，
               互斥条件必须显式写出来，否则生成中会同时出现徽章和状态点。 -->
          <span
            v-if="headerExpertLabel && !isProcessing"
            class="inline-flex items-center px-1.5 py-px rounded-full bg-primary/10 text-primary text-[9px] font-semibold uppercase tracking-wider shrink-0"
          >
            锁定
          </span>
          <!-- 团主专家在顶部也要能看出来：进对话后这里是最先被看到的位置，
               只在抽屉里标 TEAM 的话，用户会以为自己在跟一个普通专家聊。 -->
          <span
            v-if="headerExpertLabel && !isProcessing && currentExpertAgent?.is_expert_team_lead"
            class="inline-flex items-center gap-0.5 rounded-full border border-teal-200 bg-teal-50 px-1.5 py-px text-[9px] font-semibold text-teal-700 dark:text-teal-300 shrink-0 dark:border-primary-dark dark:bg-primary-dark/40 dark:text-teal-300"
            :title="`专家团主专家：${currentExpertAgent.team_name || currentExpertAgent.display_name}${
              currentExpertAgent.team_member_count
                ? ` · ${currentExpertAgent.team_member_count} 位子专家`
                : ''
            }`"
          >
            TEAM
          </span>
        </div>
        <div class="text-[11px] text-gray-400 dark:text-gray-500 flex items-center gap-1.5 min-w-0 leading-tight mt-0.5">
          <template v-if="isProcessing">
            <!-- 状态点贴在状态描述前（用户要求）：它修饰的是「这个状态正在发生」，
                 而不是主标题的装饰。 -->
            <span class="flex h-1.5 w-1.5 relative shrink-0">
              <span class="animate-ping absolute inline-flex h-full w-full rounded-full bg-primary opacity-75"></span>
              <span class="relative inline-flex rounded-full h-1.5 w-1.5 bg-primary"></span>
            </span>
            <span class="truncate">正在处理您的请求...</span>
          </template>
          <template v-else-if="headerExpertLabel">
            <span class="normal-case tracking-normal truncate">准备就绪</span>
            <button
              v-if="!isRoutingSettingsLocked"
              type="button"
              @click.stop="emit('switch-to-auto')"
              class="text-gray-400 hover:text-red-500 normal-case tracking-normal font-medium transition-colors shrink-0"
            >
              退出
            </button>
          </template>
          <template v-else>
            <span class="truncate">准备就绪</span>
          </template>
          <!-- 进行中的会话：挂在副标题后面（不占右侧按钮组），角标提示还有几个会话在跑。
               注意本行**不能**再用 truncate——overflow:hidden 会把下面的浮层裁掉，
               桌面与移动端**共用**这一个入口：移动端原本单独占一个 44px 按钮，
               与同样 44px 的「更多」并排，16px 图标被两圈 padding 撑出约 36px
               视觉空白，看起来「离得远」，因此并进副标题行。
               文字截断交给上面各 span 自己处理。 -->
          <div ref="activeRunsRef" class="relative inline-flex shrink-0">
            <button
              type="button"
              class="relative -my-0.5 rounded p-1 text-gray-400 transition-colors hover:bg-gray-100 hover:text-primary dark:hover:bg-gray-800"
              :class="showActiveRuns ? 'bg-primary/10 text-primary' : ''"
              :aria-label="activeRunsAriaLabel"
              :aria-expanded="showActiveRuns"
              @click="emit('toggle-active-runs')"
            >
              <template v-if="activeRunsCount">
                <!-- 有会话在跑：Loader 旋转，用动效表达「正在运行」。 -->
                <svg class="h-3.5 w-3.5 animate-spin" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="m21 12a9 9 0 1 1-6.219-8.56" />
                </svg>
              </template>
              <template v-else>
                <!-- 空闲：Radio 信号波，静态。 -->
                <svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4.9 19.1C1 15.2 1 8.8 4.9 4.9" />
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M7.8 16.2c-2.3-2.3-2.3-6.1 0-8.5" />
                  <circle cx="12" cy="12" r="2" />
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M16.2 7.8c2.3 2.3 2.3 6.1 0 8.5" />
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19.1 4.9C23 8.8 23 15.1 19.1 19" />
                </svg>
              </template>
              <span
                v-if="activeRunsCount"
                class="absolute -right-1 -top-1 flex h-3.5 min-w-[0.875rem] items-center justify-center rounded-full px-0.5 text-[8px] font-semibold leading-none text-white ring-1 ring-white dark:ring-gray-900"
                :class="activeRunsStaleCount ? 'bg-amber-500' : 'bg-primary'"
              >
                {{ activeRunsCount > 99 ? "99+" : activeRunsCount }}
              </span>
            </button>
            <ActiveRunsPopover
              v-if="!isMobile"
              :open="showActiveRuns"
              :items="activeRunViews"
              :loading="activeRunsLoading"
              :failed="activeRunsFailed"
              :active-conversation-id="conversationId"
              align="left"
              @select="emit('active-run-select', $event)"
              @terminate="emit('active-run-terminate', $event)"
              @refresh="emit('active-run-refresh')"
              @close="emit('close-active-runs')"
              @open-history="emit('active-runs-open-history')"
            />
          </div>
        </div>
      </div>
    </div>

    <div data-tour="header-actions" class="flex items-center space-x-1 sm:space-x-2">
      <!-- History Toggle Button（仅桌面端：与画布左缘微把手互为双入口）。
           移动端不在这里单独占位——顶栏只剩「⋯ 更多」一颗按钮，历史入口收进「更多」弹层，
           避免 375px 下右侧并排两颗图标把标题挤成窄条（用户反馈）。 -->
      <div v-if="!isMobile" class="relative group inline-flex items-center flex-shrink-0">
        <button
          type="button"
          data-tour="history-toggle"
          @click="emit('toggle-history-sidebar')"
          class="relative flex items-center justify-center rounded-lg p-2 transition-all hover:bg-gray-100 hover:text-primary dark:hover:bg-gray-800"
          :class="showHistorySidebar ? 'text-primary bg-primary/10' : 'text-gray-400'"
          :aria-expanded="showHistorySidebar"
          aria-label="历史会话"
        >
          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.9" d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z" />
          </svg>
        </button>
        <div class="pointer-events-none absolute top-full left-1/2 -translate-x-1/2 mt-1.5 opacity-0 group-hover:opacity-100 transition-all duration-150 flex flex-col items-center z-50 transform -translate-y-0.5 group-hover:translate-y-0">
          <div class="w-1.5 h-1.5 bg-gray-900/90 dark:bg-gray-800/95 rotate-45 -mb-0.5"></div>
          <div class="rounded-md bg-gray-900/90 dark:bg-gray-800/95 px-2 py-0.5 text-[10px] font-medium text-white shadow-lg backdrop-blur-sm whitespace-nowrap">
            {{ showHistorySidebar ? "收起会话历史 (⌘H)" : "展开会话历史 (⌘H)" }}
          </div>
        </div>
      </div>

      <!-- Shortcuts Button（移动端收进「更多」弹层；桌面端仅在
           config.showShortcuts 关闭时作为重新打开的入口出现） -->
      <div v-if="!isMobile" class="relative group inline-flex items-center">
        <button
          v-if="!showShortcuts"
          @click="emit('header-shortcuts-click')"
          class="p-2 text-gray-400 hover:text-primary hover:bg-gray-100 dark:hover:bg-gray-800 rounded-lg transition-all"
          :class="{ 'text-primary bg-primary/10': showShortcutsHint }"
          aria-label="显示快捷指令"
        >
          <CommandLineIcon class="h-4 w-4" aria-hidden="true" />
        </button>
        <div v-if="!showShortcutsHint && !showShortcuts" class="pointer-events-none absolute top-full left-1/2 -translate-x-1/2 mt-1.5 opacity-0 group-hover:opacity-100 transition-all duration-150 flex flex-col items-center z-50 transform -translate-y-0.5 group-hover:translate-y-0">
          <div class="w-1.5 h-1.5 bg-gray-900/90 dark:bg-gray-800/95 rotate-45 -mb-0.5"></div>
          <div class="rounded-md bg-gray-900/90 dark:bg-gray-800/95 px-2 py-0.5 text-[10px] font-medium text-white shadow-lg backdrop-blur-sm whitespace-nowrap">
            显示快捷指令
          </div>
        </div>

        <!-- 折叠快捷指令后的右上角气泡引导提示 -->
        <transition
          enter-active-class="transition-all duration-300 ease-out"
          enter-from-class="opacity-0 -translate-y-2 scale-95"
          enter-to-class="opacity-100 translate-y-0 scale-100"
          leave-active-class="transition-all duration-200 ease-in"
          leave-from-class="opacity-100 translate-y-0 scale-100"
          leave-to-class="opacity-0 -translate-y-1 scale-95"
        >
          <div
            v-if="showShortcutsHint && !showShortcuts"
            class="absolute right-0 top-full mt-2.5 z-50 flex items-center gap-2.5 whitespace-nowrap rounded-xl border border-primary/20 bg-primary/95 px-3 py-2 text-[12px] text-white shadow-2xl backdrop-blur-md dark:border-slate-700/60 dark:bg-slate-900/95 pointer-events-auto"
          >
            <!-- 顶部小尖角 -->
            <div class="absolute -top-1.5 right-3 h-3 w-3 rotate-45 border-l border-t border-primary/20 bg-primary/95 dark:border-slate-700/60 dark:bg-slate-900/95" />

            <CommandLineIcon class="h-4 w-4 shrink-0 text-white" aria-hidden="true" />
            <div class="flex flex-col text-left">
              <span class="font-bold leading-tight">已折叠快捷指令</span>
              <span class="text-[11px] text-white/85 dark:text-slate-300 leading-tight mt-0.5">下次点这里重新打开</span>
            </div>
            <button
              type="button"
              @click.stop="emit('dismiss-shortcuts-hint')"
              class="ml-1 rounded-md p-1 text-white/70 hover:text-white hover:bg-white/20 dark:text-slate-400 dark:hover:text-white dark:hover:bg-slate-800 transition-colors"
              title="知道了"
              aria-label="关闭快捷键提示"
            >
              <svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>
        </transition>
      </div>

      <!-- Settings Button（桌面端下拉菜单：收拢对话设置 / 服务端浏览器 / 全屏模式 / 查看帮助；移动端由「更多」弹层承接） -->
      <div v-if="!isMobile" ref="desktopSettingsMenuRef" class="relative group inline-flex items-center">
        <button
          type="button"
          ref="desktopSettingsMenuTriggerRef"
          @click="toggleDesktopSettingsMenu"
          @keydown.down.prevent="openDesktopSettingsMenu(true)"
          class="relative p-2 hover:text-primary hover:bg-gray-100 dark:hover:bg-gray-800 rounded-lg transition-all"
          :class="
            showDesktopSettingsMenu
              ? 'text-primary bg-primary/10'
              : enableGrounding
                ? 'text-emerald-600 dark:text-emerald-400 bg-emerald-50/50 dark:bg-emerald-950/20'
                : 'text-gray-400'
          "
          aria-haspopup="menu"
          :aria-expanded="showDesktopSettingsMenu"
          aria-controls="embed-desktop-settings-menu"
          :aria-label="headerMoreBadge ? '对话设置与更多（有开启中的状态）' : '对话设置与更多'"
        >
          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z" />
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
          </svg>
          <svg class="absolute right-0.5 bottom-0.5 h-2 w-2 opacity-70" fill="none" stroke="currentColor" stroke-width="2.5" viewBox="0 0 24 24" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" d="M6 9l6 6 6-6" />
          </svg>
          <span v-if="headerMoreBadge" class="absolute right-1 top-1 h-1.5 w-1.5 rounded-full bg-emerald-500 ring-2 ring-white dark:ring-gray-800" />
        </button>
        <div v-if="!showDesktopSettingsMenu" class="pointer-events-none absolute top-full right-0 mt-1.5 opacity-0 group-hover:opacity-100 transition-all duration-150 flex flex-col items-end z-50 transform -translate-y-0.5 group-hover:translate-y-0">
          <div class="w-1.5 h-1.5 bg-gray-900/90 dark:bg-gray-800/95 rotate-45 mr-3 -mb-0.5"></div>
          <div class="rounded-md bg-gray-900/90 dark:bg-gray-800/95 px-2 py-0.5 text-[10px] font-medium text-white shadow-lg backdrop-blur-sm whitespace-nowrap">
            对话设置与更多
          </div>
        </div>

        <transition
          enter-active-class="transition ease-out duration-100"
          enter-from-class="transform opacity-0 scale-95"
          enter-to-class="transform opacity-100 scale-100"
          leave-active-class="transition ease-in duration-75"
          leave-from-class="transform opacity-100 scale-100"
          leave-to-class="transform opacity-0 scale-95"
        >
          <div
            v-if="showDesktopSettingsMenu"
            ref="desktopSettingsMenuPanelRef"
            @keydown="handleDesktopSettingsMenuKeydown"
            class="absolute top-full right-0 z-50 mt-2 origin-top-right"
            data-header-popover
          >
            <div
              id="embed-desktop-settings-menu"
              class="w-52 rounded-xl border border-gray-200 bg-white py-1.5 shadow-xl dark:border-gray-700 dark:bg-gray-800"
              role="menu"
              aria-label="对话设置与更多"
            >
              <button
                type="button"
                role="menuitem"
                class="flex w-full items-center gap-3 px-3 py-2 text-sm text-gray-700 transition-all duration-150 hover:bg-primary/10 hover:text-primary dark:text-gray-200 dark:hover:bg-primary/20"
                @click="runDesktopSettingsOpen"
              >
                <svg class="h-4 w-4 shrink-0 text-slate-500 dark:text-slate-400" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z" />
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                </svg>
                <span class="flex-1 text-left font-medium">对话设置</span>
                <span v-if="enableGrounding" class="h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-500" title="反幻觉校验已开启" />
              </button>

              <button
                type="button"
                role="menuitem"
                class="flex w-full items-center gap-3 px-3 py-2 text-sm text-gray-700 transition-all duration-150 hover:bg-primary/10 hover:text-primary dark:text-gray-200 dark:hover:bg-primary/20"
                @click="runDesktopSettingsBrowser"
              >
                <svg class="h-4 w-4 shrink-0 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  <rect x="3" y="4" width="18" height="16" rx="2" stroke-width="1.8" />
                  <path stroke-linecap="round" stroke-width="1.8" d="M3 8h18M7 6h.01M10 6h.01" />
                </svg>
                <span class="flex-1 text-left font-medium">服务端浏览器</span>
                <span v-if="browserPanelVisible" class="flex items-center gap-1 text-[11px] font-medium text-emerald-600 dark:text-emerald-400 shrink-0">
                  <span class="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                  运行中
                </span>
              </button>

              <button
                type="button"
                role="menuitem"
                class="flex w-full items-center gap-3 px-3 py-2 text-sm text-gray-700 transition-all duration-150 hover:bg-primary/10 hover:text-primary dark:text-gray-200 dark:hover:bg-primary/20"
                @click="runDesktopSettingsFullscreen"
              >
                <svg v-if="!isFullScreen" class="h-4 w-4 shrink-0 text-slate-500 dark:text-slate-400" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 8V4m0 0h4M4 4l5 5m11-1V4m0 0h-4m4 0l-5 5M4 16v4m0 0h4m-4 0l5-5m11 5l-5-5m5 5v-4m0 4h-4" />
                </svg>
                <svg v-else class="h-4 w-4 shrink-0 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 14h6v6m0-6l-6 6m16-6h-6v6m0-6l6 6M4 10h6V4m0 6L4 4m16 6h-6V4m0 6l6-6" />
                </svg>
                <span class="flex-1 text-left font-medium">{{ isFullScreen ? "退出全屏" : "全屏模式" }}</span>
              </button>

              <button
                type="button"
                role="menuitem"
                class="flex w-full items-center gap-3 border-t border-gray-100 px-3 py-2 text-sm text-gray-700 transition-all duration-150 hover:bg-primary/10 hover:text-primary dark:border-gray-700 dark:text-gray-200 dark:hover:bg-primary/20"
                @click="runDesktopSettingsHelp"
              >
                <svg class="h-4 w-4 shrink-0 text-amber-500" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8.228 9c.549-1.165 2.03-2 3.772-2 2.21 0 4 1.343 4 3 0 1.4-1.278 2.575-3.006 2.907-.542.104-.994.54-.994 1.093m0 3h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                </svg>
                <span class="flex-1 text-left font-medium">查看帮助</span>
              </button>
            </div>
          </div>
        </transition>
      </div>

      <!-- 移动端「更多」：锚定弹层（与输入区「+」弹层同形态，不用底部抽屉）。
           min-h-11/min-w-11 = 44px，满足移动端触控热区下限。
           移动端顶栏右侧只留这一颗：会话历史已收进本弹层首项（`data-tour="header-more"` 同时
           让功能引导在移动端把它当作历史入口的锚点）。 -->
      <div v-if="isMobile" ref="headerMoreRef" class="relative inline-flex items-center">
        <button
          type="button"
          data-tour="header-more"
          @click="toggleHeaderMore"
          class="relative flex min-h-11 min-w-11 items-center justify-center rounded-lg transition-all hover:bg-gray-100 hover:text-primary dark:hover:bg-gray-800"
          :class="showHeaderMore ? 'text-primary bg-gray-100 dark:bg-gray-700' : 'text-gray-400'"
          aria-haspopup="menu"
          :aria-expanded="showHeaderMore"
          :aria-label="headerMoreBadge ? '更多（有新状态）' : '更多'"
        >
          <svg class="w-4 h-4" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
            <circle cx="12" cy="5" r="1.5" />
            <circle cx="12" cy="12" r="1.5" />
            <circle cx="12" cy="19" r="1.5" />
          </svg>
          <span v-if="headerMoreBadge" class="absolute right-1.5 top-1.5 h-1.5 w-1.5 rounded-full bg-emerald-500 ring-2 ring-white dark:ring-gray-800" />
        </button>

        <transition
          enter-active-class="transition ease-out duration-100"
          enter-from-class="transform opacity-0 scale-95"
          enter-to-class="transform opacity-100 scale-100"
          leave-active-class="transition ease-in duration-75"
          leave-from-class="transform opacity-100 scale-100"
          leave-to-class="transform opacity-0 scale-95"
        >
          <div v-if="showHeaderMore" class="absolute top-full right-0 z-50 mt-2 origin-top-right" data-header-popover>
            <div class="w-52 rounded-xl border border-gray-200 bg-white py-1.5 shadow-xl dark:border-gray-700 dark:bg-gray-800">
              <button
                type="button"
                class="flex w-full items-center gap-3 px-3 py-2 text-sm text-gray-700 transition-all duration-150 hover:bg-primary/10 hover:text-primary dark:text-gray-200 dark:hover:bg-primary/20"
                @click="runHeaderMoreHistory"
              >
                <svg class="h-5 w-5 shrink-0 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.9" d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z" />
                </svg>
                <span class="flex-1 text-left font-medium">会话历史</span>
              </button>
              <button
                type="button"
                class="flex w-full items-center gap-3 px-3 py-2 text-sm text-gray-700 transition-all duration-150 hover:bg-primary/10 hover:text-primary dark:text-gray-200 dark:hover:bg-primary/20"
                @click="runHeaderMoreSettings"
              >
                <svg class="h-5 w-5 shrink-0 text-slate-500" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z" /><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" /></svg>
                <span class="flex-1 text-left font-medium">对话设置</span>
                <span v-if="enableGrounding" class="h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-500" />
              </button>

              <button
                type="button"
                class="flex w-full items-center gap-3 px-3 py-2 text-sm text-gray-700 transition-all duration-150 hover:bg-primary/10 hover:text-primary dark:text-gray-200 dark:hover:bg-primary/20"
                @click="runHeaderMoreShortcuts"
              >
                <CommandLineIcon class="h-5 w-5 shrink-0 text-primary" aria-hidden="true" />
                <span class="flex-1 text-left font-medium">快捷指令</span>
              </button>

              <button
                type="button"
                class="flex w-full items-center gap-3 px-3 py-2 text-sm text-gray-700 transition-all duration-150 hover:bg-primary/10 hover:text-primary dark:text-gray-200 dark:hover:bg-primary/20"
                @click="runHeaderMoreHelp"
              >
                <svg class="h-5 w-5 shrink-0 text-amber-500" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8.228 9c.549-1.165 2.03-2 3.772-2 2.21 0 4 1.343 4 3 0 1.4-1.278 2.575-3.006 2.907-.542.104-.994.54-.994 1.093m0 3h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" /></svg>
                <span class="flex-1 text-left font-medium">查看帮助</span>
              </button>

              <button
                type="button"
                class="flex w-full items-center gap-3 px-3 py-2 text-sm text-gray-700 transition-all duration-150 hover:bg-primary/10 hover:text-primary dark:text-gray-200 dark:hover:bg-primary/20"
                @click="runHeaderMoreBrowser"
              >
                <svg class="h-5 w-5 shrink-0 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2" stroke-width="1.8" /><path stroke-linecap="round" stroke-width="1.8" d="M3 8h18M7 6h.01M10 6h.01" /></svg>
                <span class="flex-1 text-left font-medium">服务端浏览器</span>
                <span v-if="browserPanelVisible" class="h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-500" />
              </button>

              <button
                type="button"
                class="flex w-full items-center gap-3 px-3 py-2 text-sm text-gray-700 transition-all duration-150 hover:bg-primary/10 hover:text-primary dark:text-gray-200 dark:hover:bg-primary/20"
                @click="runHeaderMoreActiveRuns"
              >
                <template v-if="activeRunsCount">
                  <svg class="h-5 w-5 shrink-0 text-rose-500" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="m21 12a9 9 0 1 1-6.219-8.56" /></svg>
                </template>
                <template v-else>
                  <svg class="h-5 w-5 shrink-0 text-rose-500" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4.9 19.1C1 15.2 1 8.8 4.9 4.9" />
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M7.8 16.2c-2.3-2.3-2.3-6.1 0-8.5" />
                    <circle cx="12" cy="12" r="2" />
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M16.2 7.8c2.3 2.3 2.3 6.1 0 8.5" />
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19.1 4.9C23 8.8 23 15.1 19.1 19" />
                  </svg>
                </template>
                <span class="flex-1 text-left font-medium">进行中的会话</span>
                <span v-if="activeRunsCount" class="shrink-0 rounded-full px-1.5 text-[10px] font-semibold text-white" :class="activeRunsStaleCount ? 'bg-amber-500' : 'bg-primary'">{{ activeRunsCount > 99 ? "99+" : activeRunsCount }}</span>
              </button>

              <!-- 账号类入口用分隔线与上面的「功能」区分开 -->
              <button
                type="button"
                class="flex w-full items-center gap-3 border-t border-gray-100 px-3 py-2 text-sm text-gray-700 transition-all duration-150 hover:bg-primary/10 hover:text-primary dark:border-gray-700 dark:text-gray-200 dark:hover:bg-primary/20"
                @click="runHeaderMoreAccount"
              >
                <svg class="h-5 w-5 shrink-0 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M16 7a4 4 0 11-8 0 4 4 0 018 0zM12 14a7 7 0 00-7 7h14a7 7 0 00-7-7z" /></svg>
                <span class="flex-1 text-left font-medium">我的账号</span>
              </button>
            </div>
          </div>
        </transition>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref } from "vue";
import { CommandLineIcon } from "@heroicons/vue/24/outline";
import ActiveRunsPopover from "@/components/chat/ActiveRunsPopover.vue";

const props = defineProps<{
  showLegacyTokenHint: boolean;
  isProcessing: boolean;
  lastAgentDisplayName: string;
  headerExpertLabel: string;
  defaultAgentName: string;
  currentExpertAgent: any;
  isRoutingSettingsLocked: boolean;
  isMobile: boolean;
  showActiveRuns: boolean;
  activeRunsAriaLabel: string;
  activeRunsCount: number;
  activeRunsStaleCount: number;
  activeRunViews: any[];
  activeRunsLoading: boolean;
  activeRunsFailed: boolean;
  conversationId: string;
  showHistorySidebar: boolean;
  showShortcuts: boolean;
  showShortcutsHint: boolean;
  enableGrounding: boolean;
  browserPanelVisible: boolean;
  isFullScreen: boolean;
}>();

const emit = defineEmits<{
  (e: "dismiss-legacy-token-hint"): void;
  (e: "ignore-legacy-token-hint"): void;
  (e: "header-tap", event: MouseEvent): void;
  (e: "switch-to-auto"): void;
  (e: "toggle-active-runs"): void;
  (e: "close-active-runs"): void;
  (e: "open-active-runs"): void;
  (e: "active-run-select", conversationId: string): void;
  (e: "active-run-terminate", item: { conversation_id: string; trace_id: string | null }): void;
  (e: "active-run-refresh"): void;
  (e: "active-runs-open-history"): void;
  (e: "toggle-history-sidebar"): void;
  (e: "header-shortcuts-click"): void;
  (e: "dismiss-shortcuts-hint"): void;
  (e: "open-settings"): void;
  (e: "toggle-browser-panel"): void;
  (e: "toggle-full-screen"): void;
  (e: "open-help"): void;
  (e: "open-account"): void;
}>();

// 移动端头部「更多」弹层与桌面端「对话设置」下拉菜单：
// - 移动端（<640px）：会话历史 / 对话设置 / 快捷指令 / 帮助 / 服务端浏览器 / 进行中会话 / 我的账号
//   全部收进「更多」，顶栏右侧只留这一颗「⋯」（两颗并排会把「智能体名 + 准备就绪」挤成窄条）；
// - 桌面端（≥640px）：低频的对话设置 / 服务端浏览器 / 全屏模式 / 查看帮助收进「对话设置 ⚙」下拉菜单，
//   顶栏右侧只留高频的「会话历史」「(折叠后)快捷指令」「对话设置 ⚙」，兼顾清爽与可达性。
const showHeaderMore = ref(false);
const headerMoreRef = ref<HTMLElement | null>(null);
const showDesktopSettingsMenu = ref(false);
const desktopSettingsMenuRef = ref<HTMLElement | null>(null);
/** 触发按钮：Escape 收起菜单后要把焦点还回来，否则焦点停在 body 上。 */
const desktopSettingsMenuTriggerRef = ref<HTMLButtonElement | null>(null);
/** 下拉面板容器：键盘导航只在面板内查询 `[role="menuitem"]`。 */
const desktopSettingsMenuPanelRef = ref<HTMLElement | null>(null);
const activeRunsRef = ref<HTMLElement | null>(null);

/** 弹层里是否存在「值得提示」的状态：给入口按钮加小绿点，避免收起后状态不可见。 */
const headerMoreBadge = computed(() => props.browserPanelVisible || Boolean(props.enableGrounding));

const toggleHeaderMore = () => {
  showHeaderMore.value = !showHeaderMore.value;
};
const closeHeaderMore = () => {
  showHeaderMore.value = false;
};
const toggleDesktopSettingsMenu = () => {
  if (showDesktopSettingsMenu.value) {
    closeDesktopSettingsMenu();
    return;
  }
  void openDesktopSettingsMenu(false);
};
const closeDesktopSettingsMenu = () => {
  showDesktopSettingsMenu.value = false;
};

/** 桌面端设置下拉里的可聚焦项（顺序即 DOM 顺序，供方向键在菜单内循环）。 */
const desktopSettingsMenuItems = (): HTMLElement[] =>
  Array.from(
    desktopSettingsMenuPanelRef.value?.querySelectorAll<HTMLElement>('[role="menuitem"]') || []
  );

const focusDesktopSettingsMenuItem = (index: number) => {
  const items = desktopSettingsMenuItems();
  if (!items.length) return;
  const safe = ((index % items.length) + items.length) % items.length;
  items[safe]?.focus();
};

/**
 * 打开桌面端设置下拉。
 *
 * `focusFirst` 只给「从触发按钮按 ↓」这条键盘路径用：鼠标点开时不抢焦点，
 * 否则用户的注意力会被无故从按钮上挪走；键盘打开则必须把焦点送进菜单，
 * 否则 `role="menu"` 只是个空壳（后续按键仍在页面里游走）。
 */
const openDesktopSettingsMenu = async (focusFirst = false) => {
  if (showDesktopSettingsMenu.value) return;
  emit("close-active-runs");
  emit("dismiss-shortcuts-hint");
  showDesktopSettingsMenu.value = true;
  if (focusFirst) {
    await nextTick();
    focusDesktopSettingsMenuItem(0);
  }
};

/**
 * 菜单内键盘导航（WAI-ARIA menu 的最小实现）：↑↓ 循环、Home/End 到首尾、Tab 收起菜单。
 *
 * Tab 必须收起：菜单是浮层，焦点一旦 Tab 出去就会落到菜单背后的元素上，
 * 视觉上表现为「焦点凭空消失」。
 */
const handleDesktopSettingsMenuKeydown = (event: KeyboardEvent) => {
  if (!showDesktopSettingsMenu.value) return;
  const items = desktopSettingsMenuItems();
  const current = items.indexOf(document.activeElement as HTMLElement);
  switch (event.key) {
    case "ArrowDown":
      event.preventDefault();
      focusDesktopSettingsMenuItem(current < 0 ? 0 : current + 1);
      break;
    case "ArrowUp":
      event.preventDefault();
      focusDesktopSettingsMenuItem(current < 0 ? items.length - 1 : current - 1);
      break;
    case "Home":
      event.preventDefault();
      focusDesktopSettingsMenuItem(0);
      break;
    case "End":
      event.preventDefault();
      focusDesktopSettingsMenuItem(items.length - 1);
      break;
    case "Tab":
      // 先把焦点交还触发按钮，再让默认 Tab 从它继续往后走：菜单随即卸载，
      // 直接放行会让焦点落在一个已移除的节点上（浏览器回退到 body）。
      desktopSettingsMenuTriggerRef.value?.focus();
      closeDesktopSettingsMenu();
      break;
    default:
      break;
  }
};

// 桌面端设置下拉菜单内的动作一律「先关菜单、再触发原动作」，避免弹窗叠在菜单之上。
const runDesktopSettingsOpen = () => {
  closeDesktopSettingsMenu();
  emit("open-settings");
};
const runDesktopSettingsBrowser = () => {
  closeDesktopSettingsMenu();
  emit("toggle-browser-panel");
};
const runDesktopSettingsFullscreen = () => {
  closeDesktopSettingsMenu();
  emit("toggle-full-screen");
};
const runDesktopSettingsHelp = () => {
  closeDesktopSettingsMenu();
  emit("open-help");
};

// 弹层内的动作一律「先关弹层、再触发原动作」：否则 modal / 侧栏会叠在弹层之上，观感割裂。
const runHeaderMoreHistory = () => {
  closeHeaderMore();
  emit("toggle-history-sidebar");
};
const runHeaderMoreSettings = () => {
  closeHeaderMore();
  emit("open-settings");
};
const runHeaderMoreShortcuts = () => {
  closeHeaderMore();
  emit("header-shortcuts-click");
};
const runHeaderMoreHelp = () => {
  closeHeaderMore();
  emit("open-help");
};
const runHeaderMoreBrowser = () => {
  closeHeaderMore();
  emit("toggle-browser-panel");
};
// 移动端「进行中的会话」：顶部栏放不下，收进「更多」后用 modal 变体展示。
const runHeaderMoreActiveRuns = () => {
  showHeaderMore.value = false;
  emit("open-active-runs");
};
const runHeaderMoreAccount = () => {
  closeHeaderMore();
  emit("open-account");
};

// 点弹层外部关闭（与 ChatInput 的「+」弹层同做法：document 全局监听 + contains 判定）。
// 不额外加 @click.stop：按钮本身在容器内，contains 判定会放过它，toggle 行为不受影响。
const handleHeaderMoreGlobalClick = (event: MouseEvent) => {
  if (
    showHeaderMore.value &&
    headerMoreRef.value &&
    !headerMoreRef.value.contains(event.target as Node)
  ) {
    showHeaderMore.value = false;
  }
  if (
    showDesktopSettingsMenu.value &&
    desktopSettingsMenuRef.value &&
    !desktopSettingsMenuRef.value.contains(event.target as Node)
  ) {
    showDesktopSettingsMenu.value = false;
  }
  if (
    !props.isMobile &&
    props.showActiveRuns &&
    activeRunsRef.value &&
    !activeRunsRef.value.contains(event.target as Node)
  ) {
    emit("close-active-runs");
  }
};

const handleEscapeKey = (): boolean => {
  if (showDesktopSettingsMenu.value) {
    closeDesktopSettingsMenu();
    // 焦点必须回到触发按钮：菜单收起后焦点若留在已卸载的菜单项上，会掉到 body。
    desktopSettingsMenuTriggerRef.value?.focus();
    return true;
  }
  if (showHeaderMore.value) {
    closeHeaderMore();
    return true;
  }
  return false;
};

onMounted(() => document.addEventListener("click", handleHeaderMoreGlobalClick));
onUnmounted(() => document.removeEventListener("click", handleHeaderMoreGlobalClick));

defineExpose({
  closeHeaderMore,
  closeDesktopSettingsMenu,
  handleEscapeKey,
});
</script>

<style scoped>
.bash-banner-fade-enter-active,
.bash-banner-fade-leave-active {
  transition: opacity 0.28s ease-out, transform 0.28s ease-out;
}
.bash-banner-fade-enter-from {
  opacity: 0;
  transform: translateY(-6px);
}
.bash-banner-fade-leave-to {
  opacity: 0;
  transform: translateY(-6px);
}
</style>
