<template>
  <div class="relative space-y-3 px-3 py-3 sm:space-y-4 sm:px-0 sm:py-0">
    <Teleport to="body">
      <div
        v-if="identityResetPending"
        data-testid="workbench-identity-reset-overlay"
        role="status"
        aria-live="assertive"
        class="fixed inset-0 z-[300] flex items-center justify-center bg-white px-6 text-center text-sm font-medium text-gray-700 dark:bg-gray-950 dark:text-gray-200"
      >
        登录状态已变化，正在重新载入工作台…
      </div>
    </Teleport>
    <!-- 进度条始终占位，用透明度切换，避免出现/消失时视觉跳动 -->
    <div
      class="pointer-events-none absolute inset-x-0 top-0 h-0.5 overflow-hidden rounded-full transition-opacity duration-150"
      :class="refreshing ? 'opacity-100' : 'opacity-0'"
      aria-hidden="true"
    >
      <div
        class="h-full w-1/3 rounded-full bg-primary"
        :class="refreshing ? 'animate-pulse' : ''"
      />
    </div>

    <header>
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="flex min-w-0 flex-wrap items-center gap-3">
          <h1 class="min-w-0 text-2xl font-bold tracking-normal text-gray-900 dark:text-gray-100">
            我的工作台
          </h1>

          <!-- 多视图自定义页签（仅在工作台 Tab 下显示） -->
          <div
            v-if="activeTab === 'workbench'"
            class="inline-flex flex-wrap items-center gap-1 rounded-[10px] bg-[#e9eef6] p-[3px] ring-1 ring-inset ring-slate-200/80 dark:bg-gray-800 dark:ring-gray-700/70"
            role="tablist"
            aria-label="自定义工作台视图"
          >
            <button
              v-for="view in views"
              :key="view.id"
              type="button"
              role="tab"
              :aria-selected="view.id === activeView.id"
              class="rounded-[7px] px-2.5 py-1 text-xs font-semibold transition-all"
              :class="
                view.id === activeView.id
                  ? 'bg-white text-gray-900 shadow-xs dark:bg-gray-900 dark:text-gray-100'
                  : 'text-gray-600 hover:text-gray-900 dark:text-gray-400 dark:hover:text-gray-200'
              "
              @click="switchView(view.id)"
            >
              {{ view.name }}
              <span
                v-if="layout.default_view_id === view.id"
                class="ml-1 text-[10px] text-amber-500"
                title="默认打开的视图"
                aria-label="默认打开的视图"
              >★</span>
            </button>
            <button
              v-if="views.length < WORKBENCH_MAX_VIEWS"
              type="button"
              class="rounded-[7px] px-2 py-1 text-xs font-semibold text-primary transition-colors hover:bg-primary/10 disabled:cursor-not-allowed disabled:opacity-45"
              :disabled="layoutLoadFailed || layoutLoading || enteringEdit"
              :title="layoutLoadFailed ? '布局尚未成功加载，请先重试或恢复默认布局' : layoutLoading ? '正在加载工作台布局…' : enteringEdit ? '正在保存当前布局，请稍候…' : '新建一个自定义工作台视图'"
              @click="openNewViewModal"
            >
              + 新建视图
            </button>
          </div>
          <button
            v-if="activeTab === 'workbench' && editing"
            type="button"
            data-testid="workbench-view-manager-button"
            class="rounded-lg px-2 py-1 text-xs font-medium text-gray-500 transition-colors hover:bg-white/70 hover:text-primary disabled:cursor-not-allowed disabled:opacity-45 dark:text-gray-400 dark:hover:bg-gray-800"
            :disabled="layoutLoadFailed || layoutLoading || enteringEdit"
            title="管理视图：排序、重命名、复制、删除、默认打开"
            @click="openViewManager"
          >
            ⋯ 视图管理
          </button>
        </div>

        <div class="flex flex-wrap items-center justify-end gap-2 sm:shrink-0">
          <button
            v-if="activeTab === 'workbench'"
            type="button"
            data-testid="workbench-view-share-center-button"
            class="relative inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-medium text-gray-600 transition-colors hover:border-primary/40 hover:text-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
            title="查看收到的分享和我发出的分享"
            @click="openViewShareCenter('received')"
          >
            <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
              <path d="M22 12h-6l-2 3h-4l-2-3H2" />
              <path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z" />
            </svg>
            <span>分享中心</span>
            <span
              v-if="shareSummary.received_pending > 0"
              class="inline-grid h-4 min-w-4 place-items-center rounded-full bg-rose-500 px-1 text-[10px] font-bold leading-none text-white tabular-nums"
              :aria-label="`${shareSummary.received_pending} 个待保存分享`"
            >
              {{ shareSummary.received_pending > 99 ? "99+" : shareSummary.received_pending }}
            </span>
          </button>

          <button
            v-if="activeTab === 'workbench' && !editing"
            type="button"
            data-testid="workbench-view-share-button"
            class="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-medium text-gray-600 transition-colors hover:border-primary/40 hover:text-primary disabled:cursor-not-allowed disabled:opacity-45 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
            :disabled="!!shareViewDisabledReason"
            :title="shareViewDisabledReason || '选择接收人分享当前视图'"
            @click="openViewShareDialog"
          >
            <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
              <circle cx="18" cy="5" r="3" />
              <circle cx="6" cy="12" r="3" />
              <circle cx="18" cy="19" r="3" />
              <path d="m8.59 13.51 6.83 3.98M15.41 6.51l-6.82 3.98" />
            </svg>
            <span>分享视图</span>
          </button>

          <button
            type="button"
            class="workbench-refresh-btn inline-flex shrink-0 items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-sm font-medium text-gray-500 transition-colors hover:bg-primary/5 hover:text-primary focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/20 disabled:cursor-not-allowed disabled:opacity-50 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-primary"
            :disabled="busy"
            :aria-busy="busy"
            :aria-label="
              busy
                ? '刷新中'
                : activeTab === 'square'
                  ? '刷新资源广场'
                  : activeTab === 'gallery'
                    ? '刷新技能广场'
                    : '刷新工作台'
            "
            @click="refreshCurrent"
          >
            <svg
              class="h-3.5 w-3.5"
              :class="{ 'animate-spin': busy }"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
              aria-hidden="true"
            >
              <path
                stroke-linecap="round"
                stroke-linejoin="round"
                stroke-width="2"
                d="M4 4v5h.6m14.8 2A8 8 0 004.6 9m0 0H9m11 11v-5h-.6m0 0A8 8 0 014.6 13m14.8 2H15"
              />
            </svg>
            <span>{{ busy ? "刷新中" : "刷新" }}</span>
          </button>

          <button
            v-if="activeTab === 'workbench' && !editing"
            type="button"
            class="workbench-customize-btn inline-flex items-center gap-1.5 rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-primary-hover active:scale-95 disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="layoutLoadFailed || layoutLoading || enteringEdit"
            :title="layoutLoadFailed ? '布局尚未成功加载，请先重试或恢复默认布局' : layoutLoading ? '正在加载工作台布局…' : enteringEdit ? '正在保存当前布局，请稍候…' : '自定义当前工作台布局'"
            @click="handleEnterEditMode"
          >
            <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <rect x="3" y="3" width="7" height="7" rx="1" />
              <rect x="14" y="3" width="7" height="7" rx="1" />
              <rect x="14" y="14" width="7" height="7" rx="1" />
              <path d="M6.5 14v7M3 17.5h7" />
            </svg>
            <span>{{ enteringEdit ? "保存中…" : "自定义工作台" }}</span>
          </button>
        </div>
      </div>
    </header>

    <nav class="flex items-center justify-between gap-4 border-b border-slate-200/90 dark:border-gray-800" aria-label="工作台视图">
      <div class="flex gap-6">
        <button
          type="button"
          class="-mb-px border-b-2 pb-2.5 text-sm font-medium transition-colors"
          :class="activeTab === 'workbench' ? 'border-primary text-primary' : 'border-transparent text-gray-500 hover:text-gray-700 dark:text-gray-400'"
          @click="switchTab('workbench')"
        >
          工作台
        </button>
        <button
          type="button"
          class="-mb-px border-b-2 pb-2.5 text-sm font-medium transition-colors"
          :class="activeTab === 'square' ? 'border-primary text-primary' : 'border-transparent text-gray-500 hover:text-gray-700 dark:text-gray-400'"
          @click="switchTab('square')"
        >
          资源广场
        </button>
        <button
          type="button"
          class="-mb-px border-b-2 pb-2.5 text-sm font-medium transition-colors"
          :class="activeTab === 'gallery' ? 'border-primary text-primary' : 'border-transparent text-gray-500 hover:text-gray-700 dark:text-gray-400'"
          @click="switchTab('gallery')"
        >
          技能广场
        </button>
      </div>

      <div
        v-if="activeTab === 'workbench'"
        class="hidden pb-2 text-[11.5px] text-gray-400 sm:flex sm:items-center sm:gap-2 dark:text-gray-500"
      >
        <span>12 栏网格 · {{ activeView.widgets.length }} 个组件</span>
      </div>
    </nav>

    <!-- 编辑态引导工具栏 -->
    <div
      v-if="activeTab === 'workbench' && editing"
      class="flex min-w-0 flex-nowrap items-center justify-between gap-3 rounded-xl border border-primary/25 bg-gradient-to-r from-primary/[0.06] to-violet-500/[0.05] px-4 py-2.5 dark:border-primary/40 dark:from-primary/15 dark:to-violet-950/30"
    >
      <div
        class="flex min-w-0 flex-1 flex-nowrap items-center gap-2 overflow-x-auto"
        role="region"
        aria-label="视图名称与模板工具，可左右滚动"
        tabindex="0"
      >
        <span class="h-2 w-2 shrink-0 rounded-full bg-primary ring-4 ring-primary/20" aria-hidden="true" />
        <div class="flex shrink-0 flex-nowrap items-center gap-1.5">
          <span class="text-xs font-bold text-gray-900 dark:text-gray-100">正在自定义：</span>
          <input
            :value="activeView.name"
            type="text"
            maxlength="32"
            aria-label="当前视图名称"
            class="w-36 rounded-lg border border-gray-200 bg-white px-2.5 py-1 text-xs font-semibold text-gray-900 outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100"
            @input="handleActiveViewNameInput"
            @compositionend="handleActiveViewNameInput"
            @blur="($event.target as HTMLInputElement).value = activeView.name"
          />
          <span
            v-if="localDraftSavedAt"
            data-testid="workbench-draft-chip"
            class="rounded-full bg-primary/5 px-2 py-0.5 text-[10px] text-primary/80"
            title="草稿已自动保存到本机浏览器；离开页面或刷新后可恢复"
          >
            草稿已暂存 · {{ formatLocalDraftTime(localDraftSavedAt) }}
          </span>
          <span
            v-if="localDraftSaveFailed"
            data-testid="workbench-draft-save-failed-chip"
            class="rounded-full bg-red-50 px-2 py-0.5 text-[10px] font-semibold text-red-600 dark:bg-red-950/40 dark:text-red-300"
            title="本机存储不可用或空间不足，离开会丢失本次修改"
          >
            最新修改未暂存
          </span>
          <button
            type="button"
            data-testid="workbench-undo-button"
            class="rounded-lg border border-gray-200 bg-white px-2 py-1 text-xs font-medium text-gray-600 hover:border-primary/50 hover:text-primary disabled:cursor-not-allowed disabled:opacity-40 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300"
            :disabled="!canUndo"
            :title="canUndo ? '撤销上一步（⌘Z / Ctrl+Z）' : '暂无可撤销的操作'"
            @click="handleUndo"
          >
            ↶ 撤销
          </button>
          <button
            type="button"
            data-testid="workbench-redo-button"
            class="rounded-lg border border-gray-200 bg-white px-2 py-1 text-xs font-medium text-gray-600 hover:border-primary/50 hover:text-primary disabled:cursor-not-allowed disabled:opacity-40 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300"
            :disabled="!canRedo"
            :title="canRedo ? '重做（⇧⌘Z / Ctrl+Shift+Z）' : '暂无可重做的操作'"
            @click="handleRedo"
          >
            ↷ 重做
          </button>
          <select
            aria-label="套用预设模板"
            class="w-[140px] shrink-0 rounded-lg border border-gray-200 bg-white px-2 py-1 text-xs text-gray-600 outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300"
            @change="onApplyPreset"
          >
            <option value="">套用预设模板…</option>
            <option v-for="opt in WORKBENCH_PRESET_OPTIONS" :key="opt.key" :value="opt.key">
              {{ opt.name }}
            </option>
          </select>
          <button
            type="button"
            data-testid="workbench-save-template-button"
            class="rounded-lg border border-gray-200 bg-white px-2 py-1 text-xs font-medium text-gray-600 hover:border-primary/50 hover:text-primary disabled:cursor-not-allowed disabled:opacity-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300"
            :disabled="saveTemplateSubmitting"
            @click="openSaveTemplateDialog"
          >
            {{ saveTemplateSubmitting ? "保存中…" : "存为我的模板" }}
          </button>
        </div>
      </div>

      <div class="flex shrink-0 flex-nowrap items-center gap-1.5">
        <button
          type="button"
          class="inline-flex items-center gap-1 rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-white hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50"
          :disabled="activeView.widgets.length >= WORKBENCH_MAX_WIDGETS_PER_VIEW"
          :title="activeView.widgets.length >= WORKBENCH_MAX_WIDGETS_PER_VIEW ? `单视图最多添加 ${WORKBENCH_MAX_WIDGETS_PER_VIEW} 个组件` : '从组件库添加组件'"
          @click="catalogOpen = true"
        >
          <span>+ 添加组件</span>
        </button>
        <button
          type="button"
          class="rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50 disabled:opacity-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
          :disabled="layoutSaving"
          @click="openResetBackupModal"
        >
          恢复默认
        </button>
        <button
          type="button"
          class="rounded-lg px-2.5 py-1.5 text-xs font-medium text-gray-500 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800"
          :disabled="layoutSaving"
          @click="handleCancelEditMode"
        >
          取消
        </button>
        <button
          type="button"
          class="rounded-lg bg-gray-900 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-gray-800 disabled:opacity-50 dark:bg-gray-100 dark:text-gray-900"
          :disabled="layoutSaving"
          @click="handleSaveLayout"
        >
          {{ layoutSaving ? "保存中…" : "保存布局" }}
        </button>
      </div>
    </div>

    <div
      v-if="bannerMessage"
      class="flex items-start gap-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-700 dark:border-amber-700/60 dark:bg-amber-950/30 dark:text-amber-300"
    >
      <span class="min-w-0 flex-1">{{ bannerMessage }}</span>
      <div v-if="layoutLoadFailed && !editing" class="flex shrink-0 items-center gap-2">
        <button
          type="button"
          class="rounded-md border border-amber-300 bg-white/70 px-2 py-1 text-xs font-semibold hover:bg-white dark:border-amber-700 dark:bg-amber-900/30 dark:hover:bg-amber-900/60"
          :disabled="layoutLoading || layoutSaving"
          @click="loadLayout"
        >
          {{ layoutLoading ? "加载中…" : "重试加载布局" }}
        </button>
        <button
          type="button"
          class="rounded-md border border-amber-300 bg-white/70 px-2 py-1 text-xs font-semibold hover:bg-white dark:border-amber-700 dark:bg-amber-900/30 dark:hover:bg-amber-900/60"
          :disabled="layoutSaving"
          @click="resetConfirmOpen = true"
        >
          恢复默认
        </button>
      </div>
    </div>

    <div
      v-if="activeTab === 'workbench' && hasRecoverableDraft && !editing && !layoutLoading && !layoutLoadFailed"
      data-testid="workbench-draft-banner"
      class="flex flex-wrap items-center gap-2 rounded-xl border border-amber-300 bg-amber-50 px-3 py-2.5 text-xs text-amber-800 dark:border-amber-700/60 dark:bg-amber-950/30 dark:text-amber-300"
    >
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-amber-200/80 font-bold text-amber-700 dark:bg-amber-800/60 dark:text-amber-200" aria-hidden="true">!</span>
      <div class="min-w-0 flex-1">
        <p class="font-semibold">
          发现上次未保存的编辑草稿
          <span class="font-normal opacity-70">· 暂存于 {{ formatLocalDraftTime(localDraftSavedAt) }}</span>
        </p>
        <p v-if="localDraftStale" class="mt-0.5 text-[11px] leading-relaxed text-amber-700/80 dark:text-amber-300/70">
          服务器上的布局已经更新；恢复会以这份草稿覆盖当前内容，但点「撤销」仍可回退。
        </p>
        <p v-else class="mt-0.5 text-[11px] leading-relaxed text-amber-700/80 dark:text-amber-300/70">
          恢复后进入编辑态，点「保存布局」后才会写入服务器。
        </p>
      </div>
      <div class="flex shrink-0 items-center gap-2">
        <button
          type="button"
          class="rounded-lg border border-amber-300 bg-white px-2.5 py-1.5 text-[11px] font-semibold text-amber-800 hover:bg-amber-100 disabled:cursor-not-allowed disabled:opacity-50 dark:border-amber-700 dark:bg-amber-950/50 dark:text-amber-200"
          :disabled="restoringDraft"
          @click="handleRestoreLocalDraft"
        >
          {{ localDraftStale ? "仍要恢复" : "恢复草稿" }}
        </button>
        <button
          type="button"
          class="rounded-lg px-2 py-1.5 text-[11px] font-medium text-amber-700 hover:bg-amber-100/70 disabled:cursor-not-allowed disabled:opacity-50 dark:text-amber-300 dark:hover:bg-amber-900/40"
          :disabled="restoringDraft"
          @click="handleDiscardLocalDraft"
        >
          丢弃草稿
        </button>
      </div>
    </div>

    <div v-if="activeTab === 'workbench'">
      <div
        v-if="loading && !payload"
        class="grid grid-cols-1 gap-4 md:grid-cols-12"
      >
        <div class="h-32 animate-pulse rounded-xl bg-gray-100 md:col-span-8 dark:bg-gray-800/50" />
        <div class="h-32 animate-pulse rounded-xl bg-gray-100 md:col-span-4 dark:bg-gray-800/50" />
        <div class="h-52 animate-pulse rounded-xl bg-gray-100 md:col-span-8 dark:bg-gray-800/50" />
        <div class="h-52 animate-pulse rounded-xl bg-gray-100 md:col-span-4 dark:bg-gray-800/50" />
      </div>

      <div v-else class="space-y-4">
        <!-- 新用户未自定义时保留首屏欢迎与场景包引导 -->
        <template v-if="newUserMode && !layout.customized && !editing">
          <section
            class="rounded-xl border border-gray-200/80 bg-white px-6 py-8 text-center shadow-xs dark:border-gray-800 dark:bg-gray-900/40"
          >
            <span
              class="mx-auto mb-3 flex h-[46px] w-[46px] items-center justify-center rounded-[14px] bg-primary/5 text-primary dark:bg-primary-dark/50 dark:text-primary"
              aria-hidden="true"
            >
              <svg class="h-6 w-6" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <path d="M12 3c.6 3.6 2.4 5.4 6 6-3.6.6-5.4 2.4-6 6-.6-3.6-2.4-5.4-6-6 3.6-.6 5.4-2.4 6-6Z" />
                <path d="M19 15c.3 1.8 1.2 2.7 3 3-1.8.3-2.7 1.2-3 3-.3-1.8-1.2-2.7-3-3 1.8-.3 2.7-1.2 3-3Z" />
              </svg>
            </span>
            <h2 class="text-[17px] font-bold tracking-tight text-gray-900 dark:text-gray-100">
              {{
                failedSources.length
                  ? "工作台部分数据暂时不可用"
                  : `欢迎使用 ${branding.product_name || "NanZi AI Agent"}`
              }}
            </h2>
            <p class="mt-1.5 text-[13px] text-gray-500 dark:text-gray-400">
              {{
                failedSources.length
                  ? "你仍可从当前可用的业务助手继续工作。"
                  : "选择一个业务场景、找一个助手开始，或点击右上角「自定义工作台」添置你的数据指标与实时分享看板。"
              }}
            </p>
            <div class="mt-4 flex flex-wrap justify-center gap-2">
              <button
                type="button"
                class="rounded-lg bg-gray-900 px-3.5 py-1.5 text-[13px] font-semibold text-white hover:bg-gray-800 active:scale-95 dark:bg-gray-100 dark:text-gray-900 dark:hover:bg-white"
                @click="openScenarios"
              >
                浏览场景包
              </button>
              <button
                type="button"
                class="rounded-lg border border-gray-200 bg-white px-3.5 py-1.5 text-[13px] font-semibold text-gray-700 hover:border-primary/20 hover:text-primary active:scale-95 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
                @click="openChat"
              >
                打开智能助手
              </button>
            </div>
          </section>

          <WorkbenchScenarios
            :scenarios="payload?.recommended_scenarios || []"
            :agents-available="(payload?.favorite_agents?.length || 0) > 0"
            @open-scenario="openScenario"
            @view-all="openScenarios"
          />
        </template>

        <!-- 方案 A：12 栏自由网格画布 -->
        <WorkbenchCanvas
          :widgets="visibleCanvasWidgets"
          :editing="editing"
          :payload="canvasPayload"
          :feed-items="feedItems"
          :personal-resources="workbenchPersonalResources"
          :quiet-mode="quietMode"
          :report-metrics="reportMetrics"
          :report-metrics-loading="reportMetricsLoading"
          :layout-load-failed="layoutLoadFailed"
          @reorder="reorderWidgets"
          @move="moveWidget"
          @resize="setWidgetSpan"
          @resize-height="setWidgetHeight"
          @remove="removeWidget"
          @duplicate="duplicateWidget"
          @configure="openWidgetConfig"
          @update-widget="handleCanvasUpdateWidget"
          @open-catalog="catalogOpen = true"
          @open-item="openItem"
          @open-tasks="openTasks"
          @feed-view-all="onFeedViewAll"
          @open-resource="openPersonalResource"
          @open-agent="openAgent"
          @open-chat="openChat"
          @open-report="openReportById"
          @refresh-report="(rid) => loadReportMetrics([rid])"
          @refresh-reports="(ids) => loadReportMetrics(ids)"
          @pin-share="pinShareToWorkbench"
          @quick-ask="openQuickAsk"
          @navigate="navigateQuickLink"
          @import-favorites="importFavoriteLinks"
        />

        <!-- 当前视图清空时的引导 -->
        <div
          v-if="!activeView.widgets.length && !editing"
          class="rounded-xl border border-dashed border-gray-200 bg-white px-6 py-10 text-center dark:border-gray-700 dark:bg-gray-900/40"
        >
          <p class="text-sm font-semibold text-gray-700 dark:text-gray-200">
            「{{ activeView.name }}」还没有任何组件
          </p>
          <p class="mt-1 text-xs text-gray-400">
            点击自定义工作台，添加固化报表数据卡片、嵌入分享网页或效率组件
          </p>
          <button
            type="button"
            class="mt-3 rounded-lg bg-primary px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="layoutLoading || layoutLoadFailed || enteringEdit"
            @click="enterEditAndOpenCatalog"
          >
            + 添加第一个组件
          </button>
        </div>
      </div>
    </div>

    <ResourceSquarePanel v-if="activeTab === 'square'" ref="squarePanel" />
    <SkillGalleryPanel v-if="activeTab === 'gallery'" ref="galleryPanel" />

    <!-- 组件库抽屉 -->
    <WorkbenchCatalogDrawer
      :visible="catalogOpen"
      :added-counts="activeViewWidgetCounts"
      @close="catalogOpen = false"
      @select="onSelectCatalogType"
    />

    <!-- 组件属性配置抽屉 -->
    <WorkbenchWidgetConfigDrawer
      :visible="configOpen"
      :widget="configuringWidget"
      :is-new="configuringIsNew"
      :available-resources="workbenchPersonalResources"
      :report-metrics="reportMetrics"
      @close="closeConfigDrawer"
      @save="onSaveWidgetConfig"
      @prefetch-report="(rid) => loadReportMetrics([rid])"
    />

    <!-- 恢复默认布局二次确认弹窗，防止编辑态误点永久清空多视图与待办 -->
    <ConfirmModal
      v-if="resetConfirmOpen"
      title="恢复默认工作台布局"
      message="将清除当前账号下所有自定义视图、数据指标卡、嵌入网页与待办配置，并恢复为系统默认布局，确定继续吗？"
      confirm-text="确认恢复"
      type="danger"
      :loading="layoutSaving"
      initial-focus="cancel"
      @confirm="handleResetLayout"
      @cancel="resetConfirmOpen = false"
    />
    <ConfirmModal
      v-if="deleteConfirmOpen"
      title="删除工作台视图"
      :message="`确定删除视图「${pendingDeleteViewName}」吗？点击「保存布局」后删除才会生效。`"
      confirm-text="删除此视图"
      type="danger"
      initial-focus="cancel"
      @confirm="confirmDeleteActiveView"
      @cancel="deleteConfirmOpen = false"
    />
    <ConfirmModal
      v-if="workbenchConfirm"
      :key="workbenchConfirmSeq"
      :title="workbenchConfirm.title"
      :message="workbenchConfirm.message"
      :confirm-text="workbenchConfirm.confirmText || '确认'"
      :cancel-text="workbenchConfirm.cancelText || '取消'"
      :type="workbenchConfirm.type || 'warning'"
      initial-focus="cancel"
      @confirm="resolveWorkbenchConfirm(true)"
      @cancel="resolveWorkbenchConfirm(false)"
    />

    <Teleport to="body">
      <div
        v-if="saveTemplateOpen"
        data-testid="workbench-save-template-dialog"
        class="fixed inset-0 z-[70] flex items-center justify-center bg-black/45 p-4 backdrop-blur-[2px]"
        @click.self="closeSaveTemplateDialog"
        @keydown.esc.prevent="closeSaveTemplateDialog"
      >
        <form
          class="w-full max-w-md rounded-2xl border border-gray-200 bg-white p-5 shadow-2xl dark:border-gray-800 dark:bg-gray-900"
          role="dialog"
          aria-modal="true"
          aria-labelledby="workbench-save-template-title"
          @submit.prevent="handleSaveAsMyTemplate"
        >
          <h3
            id="workbench-save-template-title"
            class="text-base font-bold text-gray-900 dark:text-gray-100"
          >
            存为我的模板
          </h3>
          <p class="mt-1 text-xs leading-relaxed text-gray-500 dark:text-gray-400">
            把「{{ activeView.name }}」的 {{ activeView.widgets.length }} 个组件、宽度和高度保存为我的模板；之后新建视图时可以直接选用。
          </p>
          <label
            for="workbench-save-template-name-input"
            class="mt-4 block text-xs font-semibold text-gray-700 dark:text-gray-200"
          >
            模板名称
          </label>
          <input
            id="workbench-save-template-name-input"
            ref="saveTemplateInput"
            v-model="saveTemplateName"
            type="text"
            maxlength="32"
            autocomplete="off"
            placeholder="例如：我的销售周报"
            class="mt-1.5 w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs font-semibold text-gray-900 outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100"
            @keydown.enter="onSaveTemplateEnter"
          />
          <div class="mt-1 text-right text-[10.5px] tabular-nums text-gray-400">
            {{ saveTemplateName.length }}/32
          </div>
          <p class="mt-2 text-[11px] leading-relaxed text-gray-400">
            不会改变当前布局；模板只保存在你的账号里。
          </p>
          <div class="mt-5 flex justify-end gap-2">
            <button
              type="button"
              class="rounded-lg border border-gray-200 bg-white px-3 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50 disabled:opacity-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
              :disabled="saveTemplateSubmitting"
              @click="closeSaveTemplateDialog"
            >
              取消
            </button>
            <button
              type="submit"
              class="rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-white hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="saveTemplateSubmitting || !saveTemplateName.trim()"
            >
              {{ saveTemplateSubmitting ? "保存中…" : "保存为我的模板" }}
            </button>
          </div>
        </form>
      </div>
    </Teleport>

    <!-- 新建自定义视图：可视模板中心弹窗 -->
    <WorkbenchNewViewModal
      :visible="newViewModalOpen"
      :existing-names="views.map((v) => v.name)"
      :my-templates="myWorkbenchTemplates"
      :my-templates-loading="myTemplatesLoading"
      :my-templates-error="myTemplatesError"
      @close="newViewModalOpen = false"
      @create="handleCreateView"
      @delete-template="handleDeleteMyTemplate"
      @retry-templates="loadMyWorkbenchTemplates"
    />

    <WorkbenchPresetConfirmModal
      :visible="presetConfirmKey !== null"
      :preset-key="presetConfirmKey"
      :view-name="activeView.name"
      :widget-count="activeView.widgets.length"
      :can-create-view="canCreateView"
      :max-views="WORKBENCH_MAX_VIEWS"
      @close="closePresetConfirm"
      @replace="handleReplaceWithPreset"
      @create-new="handleCreateNewViewFromPreset"
    />

    <WorkbenchViewManagerModal
      :visible="viewManagerOpen"
      :views="views"
      :active-view-id="activeView.id"
      :default-view-id="layout.default_view_id ?? null"
      :can-create-view="canCreateView"
      :max-views="WORKBENCH_MAX_VIEWS"
      @close="viewManagerOpen = false"
      @switch="handleViewManagerSwitch"
      @rename="renameView"
      @duplicate="handleViewManagerDuplicate"
      @remove="handleViewManagerRemove"
      @move="handleViewManagerMove"
      @set-default="handleViewManagerSetDefault"
      @new-view="handleViewManagerNewView"
      @open-reset="handleViewManagerOpenReset"
    />

    <WorkbenchResetBackupModal
      :visible="resetBackupOpen"
      :view-name="activeView.name"
      :view-widget-count="activeView.widgets.length"
      :view-preset="activeView.preset ?? null"
      @close="closeResetBackupModal"
      @reset-current="handleResetCurrentView"
      @reset-all="handleResetAllViews"
      @export="handleExportLayout"
      @import="triggerImportLayout"
    />

    <WorkbenchArtifactPreviewModal
      :visible="artifactPreviewOpen"
      :item="artifactPreviewItem"
      @close="closeArtifactPreview"
    />

    <WorkbenchViewShareDialog
      :visible="viewShareDialogOpen"
      :view="activeView"
      @close="viewShareDialogOpen = false"
      @sent="handleViewShareSent"
    />

    <WorkbenchViewShareCenterModal
      :visible="viewShareCenterOpen"
      :initial-tab="viewShareCenterTab"
      :existing-view-names="views.map((v) => v.name)"
      :save-disabled-reason="saveSharedViewDisabledReason"
      @close="viewShareCenterOpen = false"
      @accepted="handleViewShareAccepted"
      @open-view="handleOpenSharedView"
      @request-share="handleShareCenterRequestShare"
    />

    <input
      ref="importLayoutInput"
      type="file"
      accept=".json,application/json"
      class="hidden"
      aria-hidden="true"
      @change="handleImportLayoutFile"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, provide, ref, watch } from "vue"
import { onBeforeRouteLeave, useRoute, useRouter } from "vue-router"
import axios from "@/utils/axios"
import ConfirmModal from "@/components/ConfirmModal.vue"
import WorkbenchArtifactPreviewModal from "@/components/workbench/WorkbenchArtifactPreviewModal.vue"
import WorkbenchCanvas from "@/components/workbench/WorkbenchCanvas.vue"
import WorkbenchCatalogDrawer from "@/components/workbench/WorkbenchCatalogDrawer.vue"
import WorkbenchNewViewModal from "@/components/workbench/WorkbenchNewViewModal.vue"
import WorkbenchPresetConfirmModal from "@/components/workbench/WorkbenchPresetConfirmModal.vue"
import WorkbenchResetBackupModal from "@/components/workbench/WorkbenchResetBackupModal.vue"
import WorkbenchScenarios from "@/components/workbench/WorkbenchScenarios.vue"
import WorkbenchViewShareCenterModal from "@/components/workbench/WorkbenchViewShareCenterModal.vue"
import WorkbenchViewShareDialog from "@/components/workbench/WorkbenchViewShareDialog.vue"
import WorkbenchViewManagerModal from "@/components/workbench/WorkbenchViewManagerModal.vue"
import WorkbenchWidgetConfigDrawer from "@/components/workbench/WorkbenchWidgetConfigDrawer.vue"
import ResourceSquarePanel from "@/components/resource-square/ResourceSquarePanel.vue"
import SkillGalleryPanel from "@/components/skill-gallery/SkillGalleryPanel.vue"

import { useWorkbenchCatalogCounts } from "@/composables/useWorkbenchCatalogCounts"
import { useWorkbenchHome } from "@/composables/useWorkbenchHome"
import { stripPersonalDraftConfig, useWorkbenchLayout } from "@/composables/useWorkbenchLayout"
import {
  clearWorkbenchPersonalStates,
  getWorkbenchPersonalState,
  pruneWorkbenchPersonalStates,
  reloadAllWorkbenchPersonalStates,
} from "@/composables/useWorkbenchPersonalState"
import { useWorkbenchTemplates } from "@/composables/useWorkbenchTemplates"
import { useToast } from "@/composables/useToast"
import { useBranding } from "@/composables/useBranding"
import { useUser } from "@/composables/useUser"
import { resolveGeneratedFileHref } from "@/utils/generatedFileUrl"
import { buildArtifactDownloadUrl, resolveGeneratedPreviewPlan } from "@/utils/generatedFilePreviewPlan"
import { validateWorkbenchViewsForRestore } from "@/utils/workbenchLayoutRestore"
import {
  WORKBENCH_CATALOG,
  WORKBENCH_MAX_QUICK_LINKS,
  WORKBENCH_MAX_VIEWS,
  WORKBENCH_MAX_WIDGETS_PER_VIEW,
  WORKBENCH_PRESET_OPTIONS,
  createDefaultWidget,
  type WorkbenchPresetKey,
} from "@/constants/workbenchCatalog"
import {
  filterWorkbenchPersonalResources,
  isInboxPersonalResource,
  openPortalInboxPanel,
} from "@/constants/personalResources"
import type { FileShareItem } from "@/api/fileShare"
import {
  fetchWorkbenchViewShareSummary,
  type WorkbenchShareAcceptResult,
  type WorkbenchViewShareSummary,
} from "@/api/workbenchViewShare"
import {
  isSafeWorkbenchQuickLinkUrl,
  mergeFavoritesIntoQuickLinks,
} from "@/utils/workbenchFavoriteLinks"
import {
  normalizeWorkbenchUserId,
  resolveWorkbenchIdentityAction,
  workbenchUserIdFromStorageValue,
} from "@/utils/workbenchIdentityLifecycle"
import {
  WORKBENCH_REFRESH_TOKEN_KEY,
  type WorkbenchAgent,
  type WorkbenchHomePayload,
  type WorkbenchItem,
  type WorkbenchPersonalResource,
  type WorkbenchQuickLinkItem,
  type WorkbenchScenario,
  type WorkbenchTemplate,
  type WorkbenchView,
  type WorkbenchWidget,
  type WorkbenchWidgetType,
} from "@/types/workbench"

const router = useRouter()
const route = useRoute()

type WorkbenchTab = "workbench" | "square" | "gallery"

const TAB_QUERY_VALUES: readonly WorkbenchTab[] = ["square", "gallery"]

function tabFromQuery(value: unknown): WorkbenchTab {
  const raw = Array.isArray(value) ? value[0] : value
  return TAB_QUERY_VALUES.includes(raw as WorkbenchTab) ? (raw as WorkbenchTab) : "workbench"
}

const activeTab = ref<WorkbenchTab>(tabFromQuery(route.query.tab))

function switchTab(next: WorkbenchTab) {
  if (next !== "workbench" && editing.value) {
    flushLocalDraft()
    showToast({
      title: "工作台仍处于编辑态，切回「工作台」标签页后可继续编辑或保存",
      type: "info",
    })
  }
  activeTab.value = next
  const query = { ...route.query }
  if (next === "workbench") {
    delete query.tab
    delete query.section
    delete query.status
  } else {
    query.tab = next
    if (next === "gallery") {
      delete query.section
      delete query.status
    }
  }
  router.replace({ query })
}

watch(
  () => route.query.tab,
  (tab) => {
    activeTab.value = tabFromQuery(tab)
  },
)

watch(activeTab, (tab) => {
  if (tab !== "workbench") {
    closeWorkbenchDialogs()
  } else {
    void loadViewShareSummary()
  }
})

const { branding } = useBranding()
const { payload, loading, refreshing, error, load, refresh } = useWorkbenchHome()
const {
  layout,
  views,
  activeView,
  loading: layoutLoading,
  saving: layoutSaving,
  error: layoutError,
  editing,
  enteringEdit,
  reportMetrics,
  reportMetricsLoading,
  layoutLoadFailed,
  hasPendingPersist,
  flushPendingPersist,
  loadLayout,
  applyServerLayout,
  reloadLayoutSafely,
  loadReportMetrics,
  enterEditMode,
  restoreLocalDraft,
  cancelEditMode,
  saveEditMode,
  resetLayoutToDefault,
  switchView,
  createView,
  renameView,
  renameActiveView,
  deleteView,
  duplicateView,
  moveViewOrder,
  setDefaultView,
  applyPresetToActiveView,
  addWidget,
  updateWidget,
  duplicateWidget,
  persistLayout,
  removeWidget,
  setWidgetSpan,
  setWidgetHeight,
  reorderWidgets,
  moveWidget,
  resetActiveViewToDefault,
  resetAllViewsToDefault,
  importLayoutDraft,
  undo,
  redo,
  canUndo,
  canRedo,
  hasRecoverableDraft,
  localDraftStale,
  localDraftSavedAt,
  localDraftSaveFailed,
  restoringDraft,
  flushLocalDraft,
  flushLocalDraftForIdentitySwitch,
  invalidateForIdentityChange,
  discardLocalDraft,
} = useWorkbenchLayout()
const { userInfo } = useUser()

const workbenchRefreshToken = ref(0)
provide(WORKBENCH_REFRESH_TOKEN_KEY, workbenchRefreshToken)

const canCreateView = computed(() => views.value.length < WORKBENCH_MAX_VIEWS)

// 同源的另一标签页可以切换登录身份。Cookie 是共享的，本页内存里的布局、草稿、
// 模板和个人状态却都属于旧 user；不重载就会把旧账号内容显示/写入新账号。
// 记录最近一次已确立的非空用户 ID：首屏水合（null -> "1"）与同页登出（"1" -> null）不重载，
// 跨标签页「登出 → 换号登录」（"1" -> null -> "2"）会立即触发重载防串号。
const workbenchIdentity = computed(() =>
  normalizeWorkbenchUserId(userInfo.value?.user_id ?? userInfo.value?.id),
)
let establishedIdentity: string | null = workbenchIdentity.value
const identityResetPending = ref(false)
let identityResetStarted = false

function beginWorkbenchIdentityReset(nextIdentity: string | null): void {
  if (identityResetStarted) return
  identityResetStarted = true
  identityResetPending.value = true
  establishedIdentity = nextIdentity
  // 只有真正换号时才把旧账号最后一次编辑写回旧账号 key；登出必须保留服务端/其他
  // 标签的清理结果，不能把草稿重新写回本机。随后所有身份相关响应立即失效。
  if (nextIdentity !== null) {
    flushLocalDraftForIdentitySwitch()
  } else {
    discardLocalDraft()
  }
  clearWorkbenchPersonalStates()
  clearMyWorkbenchTemplates()
  invalidateForIdentityChange()
  if (typeof window === "undefined") return
  if (nextIdentity === null) {
    window.location.replace("/login")
  } else {
    window.location.reload()
  }
}

function handleWorkbenchStorage(event: StorageEvent): void {
  if (event.storageArea && event.storageArea !== window.localStorage) return
  if (event.key !== null && event.key !== "user_info") return
  let nextRaw: string | null = event.newValue
  if (event.key === null) {
    try {
      nextRaw = window.localStorage.getItem("user_info")
    } catch {
      return
    }
  }
  const nextIdentity = workbenchUserIdFromStorageValue(nextRaw)
  const action = resolveWorkbenchIdentityAction(establishedIdentity, nextIdentity, {
    external: true,
  })
  if (action === "none") return
  beginWorkbenchIdentityReset(nextIdentity)
}

watch(workbenchIdentity, (identity) => {
  if (identity === null) return
  if (establishedIdentity === null) {
    establishedIdentity = identity
    return
  }
  if (identity !== establishedIdentity) {
    beginWorkbenchIdentityReset(identity)
  }
})

const { showToast } = useToast()
const {
  templates: myWorkbenchTemplates,
  loading: myTemplatesLoading,
  error: myTemplatesError,
  loadTemplates: loadMyWorkbenchTemplates,
  saveTemplate: saveMyWorkbenchTemplate,
  deleteTemplate: deleteMyWorkbenchTemplate,
  clearTemplates: clearMyWorkbenchTemplates,
} = useWorkbenchTemplates()

// /home 失败时仍渲染画布：KPI、嵌入网页、便签、番茄钟等卡片不依赖首页聚合数据。
const canvasPayload = computed<WorkbenchHomePayload>(() => payload.value ?? {
  mode: "quiet",
  attention: [],
  latest_results: [],
  resume_items: [],
  recent_tasks: [],
  favorite_agents: [],
  recommended_scenarios: [],
  running_items: [],
  next_scheduled_item: null,
  personal_resources: [],
  source_status: {},
  generated_at: "",
})

const squarePanel = ref<InstanceType<typeof ResourceSquarePanel> | null>(null)
const squareRefreshing = ref(false)
const galleryPanel = ref<InstanceType<typeof SkillGalleryPanel> | null>(null)
const galleryRefreshing = ref(false)

const catalogOpen = ref(false)
const activeViewWidgetCounts = useWorkbenchCatalogCounts(activeView)
const configOpen = ref(false)
const configuringWidget = ref<WorkbenchWidget | null>(null)
const configuringIsNew = ref(false)
const focusDurationBaseline = ref<number | null>(null)
let configSaveSeq = 0
// 编辑态的新卡片/新副本要等布局保存成功后才落库；在此之前先记住用户改的时长，
// 保存成功后再下发，避免服务端的 widget 归属校验把一次合法的编辑判成 404。
const pendingFocusDurations = new Map<string, number>()
interface PendingFocusDurationTarget {
  viewIndex: number
  widgetIndex: number
  fallbackId: string
  minutes: number
}
let pendingFocusDurationTargets: PendingFocusDurationTarget[] = []

const newViewModalOpen = ref(false)
const resetConfirmOpen = ref(false)
const deleteConfirmOpen = ref(false)
const pendingDeleteViewId = ref<string | null>(null)
const workbenchConfirm = ref<{
  title: string
  message: string
  confirmText?: string
  cancelText?: string
  type?: "danger" | "primary" | "warning"
} | null>(null)
let workbenchConfirmResolver: ((allowed: boolean) => void) | null = null
const workbenchConfirmSeq = ref(0)
const saveTemplateOpen = ref(false)
const saveTemplateName = ref("")
const saveTemplateSubmitting = ref(false)
const saveTemplateInput = ref<HTMLInputElement | null>(null)
const viewManagerOpen = ref(false)
const presetConfirmKey = ref<WorkbenchPresetKey | null>(null)
const resetBackupOpen = ref(false)
const importLayoutInput = ref<HTMLInputElement | null>(null)
const viewShareDialogOpen = ref(false)
const viewShareCenterOpen = ref(false)
const viewShareCenterTab = ref<"received" | "sent">("received")
const shareSummary = ref<WorkbenchViewShareSummary>({
  received_pending: 0,
  sent_total: 0,
})
let viewShareSummarySeq = 0

const busy = computed(
  () =>
    refreshing.value ||
    loading.value ||
    reportMetricsLoading.value ||
    squareRefreshing.value ||
    galleryRefreshing.value,
)

const shareViewDisabledReason = computed(() => {
  if (layoutLoading.value) return "正在加载工作台布局"
  if (layoutLoadFailed.value) return "工作台布局加载失败，请先重试或恢复默认布局"
  if (editing.value || enteringEdit.value) return "请先保存或取消当前编辑"
  if (layoutSaving.value || hasPendingPersist()) return "正在保存布局，请稍候"
  return ""
})

const saveSharedViewDisabledReason = computed(() => {
  if (shareViewDisabledReason.value) return shareViewDisabledReason.value
  if (hasRecoverableDraft.value) return "请先处理本机未保存的编辑草稿"
  if (views.value.length >= WORKBENCH_MAX_VIEWS) {
    return `已达到 ${WORKBENCH_MAX_VIEWS} 个视图上限，请先删除一个旧视图`
  }
  return ""
})

const pendingDeleteViewName = computed(
  () =>
    views.value.find((view) => view.id === pendingDeleteViewId.value)?.name ||
    activeView.value.name,
)

async function refreshCurrent() {
  if (layoutLoadFailed.value && !editing.value) {
    await loadLayout()
  }
  if (activeTab.value === 'gallery') {
    galleryRefreshing.value = true
    try {
      await Promise.all([refresh(), galleryPanel.value?.reloadAll() ?? Promise.resolve()])
    } finally {
      galleryRefreshing.value = false
    }
    return
  }
  if (activeTab.value !== 'square') {
    workbenchRefreshToken.value += 1
    await Promise.all([refresh(), loadReportMetrics(), loadViewShareSummary()])
    return
  }
  squareRefreshing.value = true
  try {
    await Promise.all([refresh(), squarePanel.value?.reloadAll() ?? Promise.resolve()])
  } finally {
    squareRefreshing.value = false
  }
}

async function loadViewShareSummary() {
  const seq = ++viewShareSummarySeq
  try {
    const data = await fetchWorkbenchViewShareSummary()
    if (seq !== viewShareSummarySeq) return
    shareSummary.value = data
  } catch {
    // 摘要只用于入口角标，失败时保留上一次结果，不影响工作台和其他分享操作。
  }
}

function openViewShareCenter(tab: "received" | "sent" = "received") {
  viewShareCenterTab.value = tab
  viewShareCenterOpen.value = true
  // 打开时同步一次全量摘要，避免头部角标长期停留在上次挂载的结果。
  void loadViewShareSummary()
}

function openViewShareDialog() {
  if (shareViewDisabledReason.value) return
  viewShareDialogOpen.value = true
}

function handleViewShareSent(payload: { recipientCount: number; viewId: string }) {
  viewShareDialogOpen.value = false
  showToast({
    title: `已分享给 ${payload.recipientCount} 人`,
    description: "对方可在「分享中心」查看并保存为独立视图",
    type: "success",
  })
  void loadViewShareSummary()
}

async function handleViewShareAccepted(result: WorkbenchShareAcceptResult) {
  viewShareCenterOpen.value = false
  let applied = applyServerLayout(result.layout)
  if (!applied) {
    // 兜底请求同样经过 applyServerLayout 的本地状态门禁，不能在等待期间
    // 进入编辑或产生待保存修改时直接覆盖当前工作台。
    applied = await reloadLayoutSafely(result.saved_view_id)
  }
  showToast({
    title: applied ? `已保存为「${result.saved_view_name}」` : "分享已保存",
    description: applied
      ? "已加入你的工作台视图；数据会按你的权限重新加载"
      : "当前有未保存的修改或仍在加载布局，已避免覆盖；请稍后刷新工作台查看新视图",
    type: applied ? "success" : "warning",
  })
  void loadViewShareSummary()
}

async function handleOpenSharedView(viewId: string) {
  if (!views.value.some((view) => view.id === viewId)) {
    showToast({
      title: "该视图已不存在",
      description: "可能已在其他窗口删除，请重新加载工作台布局",
      type: "warning",
    })
    void loadViewShareSummary()
    return
  }
  viewShareCenterOpen.value = false
  await switchView(viewId)
}

function handleShareCenterRequestShare() {
  viewShareCenterOpen.value = false
  if (shareViewDisabledReason.value) {
    showToast({
      title: "暂时不能分享视图",
      description: shareViewDisabledReason.value,
      type: "warning",
    })
    return
  }
  viewShareDialogOpen.value = true
}

const workbenchPersonalResources = computed(() =>
  filterWorkbenchPersonalResources(payload.value?.personal_resources || []),
)
const quietMode = computed(() => payload.value?.mode === "quiet")
const newUserMode = computed(() => payload.value?.mode === "new_user")

/** 新用户未自定义且处于浏览态时，顶部已有欢迎卡与场景包，跳过空的待处理与活动流避免零内容空卡 */
const visibleCanvasWidgets = computed<WorkbenchWidget[]>(() => {
  const list = activeView.value.widgets
  if (!newUserMode.value || layout.value.customized || editing.value) return list
  return list.filter((w) => {
    if (w.type === "feed" && !feedItems.value.length) return false
    if (
      w.type === "attention" &&
      !payload.value?.attention.length &&
      !payload.value?.running_items.length &&
      !payload.value?.next_scheduled_item
    ) {
      return false
    }
    return true
  })
})

const feedItems = computed<WorkbenchItem[]>(() => {
  const data = payload.value
  if (!data) return []
  return [...data.resume_items, ...data.latest_results, ...data.recent_tasks].sort(
    (a, b) => timestampOf(b.occurred_at) - timestampOf(a.occurred_at),
  )
})

function timestampOf(value?: string | null): number {
  if (!value) return 0
  const parsed = new Date(value).getTime()
  return Number.isNaN(parsed) ? 0 : parsed
}

function onFeedViewAll(filter: string) {
  if (filter === "report") {
    openReports()
    return
  }
  if (filter === "task") {
    openMyTasks()
    return
  }
  openChat()
}

const sourceLabels: Record<string, string> = {
  notifications: "通知",
  tasks: "任务",
  reports: "报表",
  artifacts: "AI 产物",
  conversations: "会话",
  agents: "助手",
  scenarios: "场景",
  running: "运行态",
}
const failedSources = computed(() =>
  Object.entries(payload.value?.source_status || {})
    .filter(([, status]) => status === "error")
    .map(([name]) => sourceLabels[name] || name),
)

const bannerMessage = computed(() => {
  const parts: string[] = []
  if (error.value) parts.push(error.value)
  if (layoutError.value) parts.push(layoutError.value)
  if (failedSources.value.length) {
    parts.push(`部分数据暂时无法获取（${failedSources.value.join("、")}），其他区域仍可正常使用。`)
  }
  return parts.join(" ")
})

const artifactPreviewOpen = ref(false)
const artifactPreviewItem = ref<WorkbenchItem | null>(null)

function closeArtifactPreview() {
  artifactPreviewOpen.value = false
}

function openArtifactDownload(item: WorkbenchItem) {
  const raw = String(item.target?.download_url || "").trim()
  const resolved = raw ? resolveGeneratedFileHref(raw) : ""
  let url = ""
  if (resolved.startsWith("/") && !resolved.startsWith("//")) {
    url = resolved
  } else if (/^https?:\/\//i.test(resolved)) {
    try {
      const parsed = new URL(resolved)
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        url = parsed.toString()
      }
    } catch {
      url = ""
    }
  }
  if (!url) {
    showToast({ title: "该产物下载链接不可用或已过期，请前往会话重新获取", type: "warning" })
    return
  }
  window.open(buildArtifactDownloadUrl(url), "_blank", "noopener,noreferrer")
}

function openArtifactPreview(item: WorkbenchItem) {
  const filename = String(item.target?.filename || item.title || "AI 产物")
  if (resolveGeneratedPreviewPlan(filename).kind === "download-only") {
    showToast({ title: "该格式暂不支持在线预览，已为你下载原文件", type: "info" })
    openArtifactDownload(item)
    return
  }
  artifactPreviewItem.value = item
  artifactPreviewOpen.value = true
}

// ==================== 自定义工作台交互 ====================

function handleActiveViewNameInput(event: Event) {
  if ((event as InputEvent).isComposing) return
  renameActiveView((event.target as HTMLInputElement).value)
}

async function handleEnterEditMode() {
  if (layoutLoading.value || layoutLoadFailed.value || enteringEdit.value || editing.value) return
  if (hasRecoverableDraft.value) {
    showToast({ title: "请先选择上方的「恢复草稿」或「丢弃草稿」", type: "warning" })
    return
  }
  await enterEditMode()
}

async function enterEditAndOpenCatalog() {
  if (layoutLoading.value || layoutLoadFailed.value) return
  if (hasRecoverableDraft.value) {
    showToast({ title: "请先选择上方的「恢复草稿」或「丢弃草稿」", type: "warning" })
    return
  }
  await enterEditMode()
  if (editing.value) catalogOpen.value = true
}

function onSelectCatalogType(type: WorkbenchWidgetType) {
  const meta = WORKBENCH_CATALOG.find((item) => item.type === type)
  const draft = createDefaultWidget(type)
  catalogOpen.value = false
  if (meta?.needsConfig) {
    configuringWidget.value = draft
    configuringIsNew.value = true
    configOpen.value = true
  } else {
    addWidget(draft)
  }
}

function readDraftFocusMinutes(widget: WorkbenchWidget | null | undefined): number | undefined {
  const raw = widget?.config?._draft_focus_minutes
  if (typeof raw !== "number" || !Number.isFinite(raw)) return undefined
  const rounded = Math.round(raw)
  return rounded >= 5 && rounded <= 90 ? rounded : undefined
}

function syncPendingFocusDurationsFromViews() {
  pendingFocusDurations.clear()
  for (const view of views.value) {
    for (const widget of view.widgets) {
      if (widget.type !== "focus_countdown") continue
      const minutes = readDraftFocusMinutes(widget)
      if (minutes !== undefined) {
        pendingFocusDurations.set(widget.id, minutes)
      }
    }
  }
}

function guardLayoutEditableOrToast(): boolean {
  if (layoutLoading.value || enteringEdit.value) {
    showToast({ title: "布局仍在加载中，请稍候再试", type: "warning" })
    return false
  }
  if (layoutLoadFailed.value && !editing.value) {
    showToast({ title: "布局尚未加载成功，请先点击「重试加载布局」或「恢复默认」后再操作", type: "warning" })
    return false
  }
  return true
}

function handleCanvasUpdateWidget(widget: WorkbenchWidget, autoSave?: boolean) {
  if (!guardLayoutEditableOrToast()) return
  updateWidget(widget, autoSave)
}

function openWidgetConfig(widget: WorkbenchWidget) {
  if (!guardLayoutEditableOrToast()) return
  configSaveSeq += 1
  const focusState =
    widget.type === "focus_countdown" ? getWorkbenchPersonalState(widget.id) : undefined
  const focusMinutes =
    readDraftFocusMinutes(widget) ??
    pendingFocusDurations.get(widget.id) ??
    focusState?.focus.duration_minutes ??
    25
  focusDurationBaseline.value = widget.type === "focus_countdown" ? focusMinutes : null
  configuringWidget.value =
    widget.type === "focus_countdown"
      ? {
          ...widget,
          config: { focus_minutes: focusMinutes },
        }
      : widget
  configuringIsNew.value = false
  configOpen.value = true
}

function closeConfigDrawer() {
  configSaveSeq += 1
  configOpen.value = false
  configuringWidget.value = null
  configuringIsNew.value = false
  focusDurationBaseline.value = null
}

async function onSaveWidgetConfig(nextWidget: WorkbenchWidget) {
  if (!guardLayoutEditableOrToast()) return
  const saveSeq = ++configSaveSeq
  const isFocusWidget = nextWidget.type === "focus_countdown"
  const minutes = Math.round(Number(nextWidget.config?.focus_minutes))
  const widgetState = isFocusWidget ? getWorkbenchPersonalState(nextWidget.id) : undefined
  const durationChanged =
    isFocusWidget &&
    focusDurationBaseline.value !== null &&
    Number.isFinite(minutes) &&
    minutes >= 5 &&
    minutes <= 90 &&
    minutes !== focusDurationBaseline.value

  // 配置抽屉打开后，首次 GET 或窗口 focus 刷新仍可能更新同一个 state；不能在保存时
  // 拿“实时 state”当基线，否则用户只改标题也会把抽屉里的旧时长写回去。
  if (durationChanged && !editing.value) {
    if (!widgetState) {
      showToast({ title: "专注卡片状态不存在，无法修改时长", type: "warning" })
      return
    }
    if (!widgetState.loaded) await widgetState.load()
    if (saveSeq !== configSaveSeq) return
    if (!widgetState.loaded) {
      showToast({
        title: widgetState.error || "专注数据加载失败，时长未保存",
        type: "error",
      })
      return
    }
    const saved = await widgetState.setFocusDuration(minutes)
    if (saveSeq !== configSaveSeq) return
    if (!saved) {
      showToast({
        title: widgetState.error || "修改专注时长失败，请稍后重试",
        type: "error",
      })
      return
    }
  }
  if (saveSeq !== configSaveSeq) return

  const existingWidget = activeView.value.widgets.find((item) => item.id === nextWidget.id)
  const existingDraftMinutes = isFocusWidget ? readDraftFocusMinutes(existingWidget) : undefined
  let personalConfig: Record<string, unknown> = {}
  if (isFocusWidget && editing.value) {
    if (durationChanged) {
      personalConfig = { _draft_focus_minutes: minutes }
    } else if (existingDraftMinutes !== undefined) {
      personalConfig = { _draft_focus_minutes: existingDraftMinutes }
    }
  }

  const widgetToPersist =
    nextWidget.type === "focus_countdown" || nextWidget.type === "notes"
      ? { ...nextWidget, config: personalConfig }
      : nextWidget
  if (configuringIsNew.value) {
    addWidget(widgetToPersist)
  } else {
    // 非编辑态下直接修改单卡配置时自动持久化
    updateWidget(widgetToPersist, !editing.value)
  }
  if (durationChanged && editing.value) {
    pendingFocusDurations.set(nextWidget.id, minutes)
  }
  closeConfigDrawer()
}

function onApplyPreset(event: Event) {
  const select = event.target as HTMLSelectElement
  const value = select.value as WorkbenchPresetKey | ""
  if (!value) return
  select.value = ""
  presetConfirmKey.value = value
}

function closePresetConfirm() {
  presetConfirmKey.value = null
}

function handleReplaceWithPreset() {
  const key = presetConfirmKey.value
  if (!key) return
  presetConfirmKey.value = null
  applyPresetToActiveView(key)
  syncPendingFocusDurationsFromViews()
  showToast({ title: "已替换当前视图（可撤销）", type: "success" })
}

function uniqueNewViewName(base: string): string {
  const clean = (base.trim() || "自定义视图").slice(0, 32)
  const names = new Set(views.value.map((view) => view.name.trim().toLowerCase()))
  if (!names.has(clean.toLowerCase())) return clean
  for (let i = 2; i <= 99; i += 1) {
    const suffix = ` ${i}`
    const candidate = `${clean.slice(0, Math.max(1, 32 - suffix.length))}${suffix}`.trimEnd()
    if (!names.has(candidate.toLowerCase())) return candidate
  }
  return `${clean.slice(0, 27)} ${Date.now().toString().slice(-4)}`
}

async function handleCreateNewViewFromPreset() {
  const key = presetConfirmKey.value
  if (!key) return
  if (views.value.length >= WORKBENCH_MAX_VIEWS) {
    presetConfirmKey.value = null
    showToast({ title: `最多允许创建 ${WORKBENCH_MAX_VIEWS} 个工作台视图`, type: "warning" })
    return
  }
  const meta = WORKBENCH_PRESET_OPTIONS.find((opt) => opt.key === key)
  presetConfirmKey.value = null
  const name = uniqueNewViewName(meta?.defaultViewName || meta?.name || "新视图")
  const beforeCount = views.value.length
  await createView(name, key)
  if (views.value.length > beforeCount) {
    showToast({ title: `已新建视图「${name}」`, type: "success" })
  }
}

function handleUndo() {
  if (!canUndo.value) return
  undo()
  syncPendingFocusDurationsFromViews()
  showToast({ title: "已撤销", type: "info" })
}

function handleRedo() {
  if (!canRedo.value) return
  redo()
  syncPendingFocusDurationsFromViews()
  showToast({ title: "已重做", type: "info" })
}

function closeWorkbenchDialogs() {
  catalogOpen.value = false
  if (configOpen.value) closeConfigDrawer()
  newViewModalOpen.value = false
  viewManagerOpen.value = false
  presetConfirmKey.value = null
  resetBackupOpen.value = false
  if (!saveTemplateSubmitting.value) saveTemplateOpen.value = false
  resetConfirmOpen.value = false
  deleteConfirmOpen.value = false
  pendingDeleteViewId.value = null
  viewShareDialogOpen.value = false
  viewShareCenterOpen.value = false
}

function anyWorkbenchDialogOpen(): boolean {
  return Boolean(
    catalogOpen.value ||
      configOpen.value ||
      newViewModalOpen.value ||
      resetConfirmOpen.value ||
      deleteConfirmOpen.value ||
      saveTemplateOpen.value ||
      viewManagerOpen.value ||
      resetBackupOpen.value ||
      presetConfirmKey.value ||
      viewShareDialogOpen.value ||
      viewShareCenterOpen.value ||
      workbenchConfirm.value,
  )
}

function handleWorkbenchKeydown(event: KeyboardEvent) {
  if (event.key === "Escape" && saveTemplateOpen.value && !event.isComposing) {
    closeSaveTemplateDialog()
    return
  }
  if (activeTab.value !== "workbench" || !editing.value || anyWorkbenchDialogOpen()) return
  const target = event.target as HTMLElement | null
  if (target?.closest("input, textarea, select, [contenteditable='true']")) return
  if (!event.metaKey && !event.ctrlKey) return
  const key = event.key.toLowerCase()
  if (key === "z") {
    event.preventDefault()
    if (event.shiftKey) handleRedo()
    else handleUndo()
  } else if (key === "y") {
    event.preventDefault()
    handleRedo()
  }
}

function formatLocalDraftTime(ts: number | null): string {
  if (!ts) return "--:--"
  const date = new Date(ts)
  return `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`
}

async function handleRestoreLocalDraft() {
  const wasStale = localDraftStale.value
  const restored = await restoreLocalDraft()
  if (!restored) return
  syncPendingFocusDurationsFromViews()
  showToast({
    title: "已恢复本机草稿",
    description: wasStale ? "已覆盖服务器上更新的版本，保存布局后才会写入" : "继续编辑并点「保存布局」后才会写入服务器",
    type: "success",
  })
}

function handleDiscardLocalDraft() {
  discardLocalDraft()
  showToast({ title: "已丢弃本机草稿", type: "success" })
}

function openViewManager() {
  if (layoutLoading.value || layoutLoadFailed.value || enteringEdit.value) return
  if (editing.value) viewManagerOpen.value = true
}

function handleViewManagerSwitch(viewId: string) {
  void switchView(viewId)
  viewManagerOpen.value = false
}

function handleViewManagerDuplicate(viewId: string) {
  const beforeCount = views.value.length
  duplicateView(viewId)
  if (views.value.length > beforeCount) {
    showToast({ title: "已复制视图（可撤销）", type: "success" })
  }
}

function handleViewManagerRemove(viewId: string) {
  if (!views.value.some((view) => view.id === viewId)) return
  if (views.value.length <= 1) {
    showToast({ title: "至少保留一个视图", type: "warning" })
    return
  }
  requestDeleteActiveView(viewId)
}

function handleViewManagerMove(viewId: string, delta: -1 | 1) {
  moveViewOrder(viewId, delta)
}

function handleViewManagerSetDefault(viewId: string | null) {
  setDefaultView(viewId)
  if (viewId) {
    const target = views.value.find((view) => view.id === viewId)
    showToast({
      title: `已将「${target?.name || "该视图"}」设为默认打开`,
      description: "下次进入工作台会优先打开它",
      type: "success",
    })
  } else {
    showToast({ title: "已取消默认打开", type: "success" })
  }
}

function handleViewManagerNewView() {
  viewManagerOpen.value = false
  openNewViewModal()
}

function handleViewManagerOpenReset() {
  viewManagerOpen.value = false
  resetBackupOpen.value = true
}

function openResetBackupModal() {
  if (!editing.value) return
  resetBackupOpen.value = true
}

function closeResetBackupModal() {
  resetBackupOpen.value = false
}

function handleResetCurrentView() {
  resetActiveViewToDefault()
  syncPendingFocusDurationsFromViews()
  resetBackupOpen.value = false
  showToast({ title: "已重置当前视图（可撤销，保存后生效）", type: "success" })
}

function handleResetAllViews() {
  resetAllViewsToDefault()
  syncPendingFocusDurationsFromViews()
  resetBackupOpen.value = false
  showToast({ title: "已重置全部工作台（可撤销，保存后生效）", type: "success" })
}

function handleExportLayout() {
  const sanitizedViews = stripPersonalDraftConfig(views.value)
  const payload = {
    format: "workbench-layout",
    version: 1,
    exported_at: new Date().toISOString(),
    active_view_id: layout.value.active_view_id,
    default_view_id: layout.value.default_view_id ?? null,
    views: sanitizedViews,
  }
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" })
  const url = URL.createObjectURL(blob)
  const link = document.createElement("a")
  link.href = url
  link.download = `workbench-layout-${new Date().toISOString().slice(0, 10)}.json`
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  showToast({ title: "已导出布局 JSON", type: "success" })
}

function triggerImportLayout() {
  importLayoutInput.value?.click()
}

function importLayoutError(err: any): string {
  const detail = err?.response?.data?.detail
  if (typeof detail === "string" && detail.trim()) return detail
  if (err instanceof Error && err.message) return err.message
  return "JSON 结构不正确"
}

function parseImportedLayout(raw: any): { views: WorkbenchView[]; activeViewId: string | null; defaultViewId: string | null } {
  if (!raw || typeof raw !== "object") throw new Error("文件内容不是 JSON 对象")
  if (raw.format && raw.format !== "workbench-layout") throw new Error("不是工作台布局备份文件")
  const validationError = validateWorkbenchViewsForRestore(raw.views)
  if (validationError) throw new Error(validationError)
  return {
    views: raw.views as WorkbenchView[],
    activeViewId: typeof raw.active_view_id === "string" ? raw.active_view_id : null,
    defaultViewId: typeof raw.default_view_id === "string" ? raw.default_view_id : null,
  }
}

function extractImportedFocusMinutes(viewsList: WorkbenchView[]): {
  byId: Map<string, number>
  byPos: Map<string, number>
} {
  const byId = new Map<string, number>()
  const byPos = new Map<string, number>()
  viewsList.forEach((view, viewIndex) => {
    view.widgets.forEach((widget, widgetIndex) => {
      if (widget.type !== "focus_countdown") return
      const rawMinutes: unknown = widget.config?._draft_focus_minutes ?? widget.config?.focus_minutes
      if (
        rawMinutes === "" ||
        rawMinutes === null ||
        rawMinutes === undefined ||
        typeof rawMinutes === "boolean"
      ) {
        return
      }
      const n = Number(rawMinutes)
      if (!Number.isFinite(n)) return
      const rounded = Math.round(n)
      if (rounded >= 5 && rounded <= 90) {
        byId.set(widget.id, rounded)
        byPos.set(`${viewIndex}:${widgetIndex}`, rounded)
      }
    })
  })
  return { byId, byPos }
}

function applyImportedFocusMinutes(
  viewsList: WorkbenchView[],
  extracted: { byId: Map<string, number>; byPos: Map<string, number> },
): WorkbenchView[] {
  if (!extracted.byId.size && !extracted.byPos.size) return viewsList
  return viewsList.map((view, viewIndex) => ({
    ...view,
    widgets: view.widgets.map((widget, widgetIndex) => {
      if (widget.type !== "focus_countdown") return widget
      const migratedMinutes =
        extracted.byId.get(widget.id) ?? extracted.byPos.get(`${viewIndex}:${widgetIndex}`)
      if (migratedMinutes === undefined) return widget
      return {
        ...widget,
        config: { ...(widget.config || {}), _draft_focus_minutes: migratedMinutes },
      }
    }),
  }))
}

async function handleImportLayoutFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  try {
    const raw = JSON.parse(await file.text())
    const parsed = parseImportedLayout(raw)
    // 在 /layout/validate 清洗旧版 focus_countdown.config.focus_minutes 之前提取待迁移专注时长
    const extractedFocus = extractImportedFocusMinutes(parsed.views)
    // 再让服务端做一次白名单归一化（含各类 widget.config 的深层字段清洗）：
    // 手工改过的备份可能有 config.metrics 不是数组等畸形结构，前端浅校验不够。
    const validationResponse = await axios.post("/api/portal/workbench/layout/validate", {
      views: parsed.views,
      active_view_id: parsed.activeViewId,
      default_view_id: parsed.defaultViewId,
    })
    const validated = validationResponse.data?.data as
      | { views?: WorkbenchView[]; active_view_id?: string; default_view_id?: string | null }
      | undefined
    if (!validated || !Array.isArray(validated.views) || validated.views.length === 0) {
      throw new Error("布局校验接口返回了无效数据")
    }
    const ok = importLayoutDraft(
      applyImportedFocusMinutes(validated.views, extractedFocus),
      validated.active_view_id ?? parsed.activeViewId,
      validated.default_view_id === undefined ? parsed.defaultViewId : validated.default_view_id,
    )
    if (!ok) throw new Error("请先进入编辑态再导入")
    syncPendingFocusDurationsFromViews()
    resetBackupOpen.value = false
    showToast({ title: "已导入布局 · 可撤销，保存后生效", type: "success" })
  } catch (err: any) {
    showToast({ title: "导入布局失败", description: importLayoutError(err), type: "error" })
  } finally {
    input.value = ""
  }
}

function capturePendingFocusDurationTargets() {
  syncPendingFocusDurationsFromViews()
  const targets: PendingFocusDurationTarget[] = []
  views.value.forEach((view, viewIndex) => {
    view.widgets.forEach((widget, widgetIndex) => {
      if (widget.type !== "focus_countdown") return
      const minutes = readDraftFocusMinutes(widget) ?? pendingFocusDurations.get(widget.id)
      if (minutes !== undefined) {
        targets.push({
          viewIndex,
          widgetIndex,
          fallbackId: widget.id,
          minutes,
        })
      }
    })
  })
  pendingFocusDurationTargets = targets
}

function collectAlivePersonalWidgetIds(): string[] {
  const ids: string[] = []
  for (const view of views.value) {
    for (const widget of view.widgets) {
      if (widget.type === "notes" || widget.type === "focus_countdown") {
        ids.push(widget.id)
      }
    }
  }
  return ids
}

async function handleSaveLayout() {
  capturePendingFocusDurationTargets()
  const ok = await saveEditMode()
  if (ok) {
    const alivePersonalIds = collectAlivePersonalWidgetIds()
    pruneWorkbenchPersonalStates(alivePersonalIds)
    const focusSaved = await flushPendingFocusDurations()
    void reloadAllWorkbenchPersonalStates(alivePersonalIds)
    if (focusSaved) {
      showToast({ title: "布局已保存", type: "success" })
    } else {
      showToast({
        title: "布局已保存，但部分专注时长未能保存，请重新设置",
        type: "warning",
      })
    }
  } else {
    pendingFocusDurationTargets = []
  }
}

async function handleResetLayout() {
  const ok = await resetLayoutToDefault()
  if (ok) {
    pendingFocusDurations.clear()
    pendingFocusDurationTargets = []
    pruneWorkbenchPersonalStates(collectAlivePersonalWidgetIds())
  }
  // 成功/失败都关掉确认框：失败信息在页面横幅里，不能继续被弹窗挡住。
  resetConfirmOpen.value = false
  return ok
}

function handleCancelEditMode() {
  pendingFocusDurations.clear()
  pendingFocusDurationTargets = []
  cancelEditMode()
}

async function flushPendingFocusDurations(): Promise<boolean> {
  const capturedTargets = pendingFocusDurationTargets
  pendingFocusDurationTargets = []
  if (capturedTargets.length === 0 && pendingFocusDurations.size === 0) return true
  const widgetIds = new Set(
    views.value.flatMap((view) => view.widgets.map((widget) => widget.id)),
  )
  const resolvedEntries: Array<[string, number]> = []
  if (capturedTargets.length > 0) {
    for (const entry of capturedTargets) {
      const positioned = views.value[entry.viewIndex]?.widgets[entry.widgetIndex]
      const targetId =
        positioned && positioned.type === "focus_countdown"
          ? positioned.id
          : widgetIds.has(entry.fallbackId)
            ? entry.fallbackId
            : ""
      if (targetId) resolvedEntries.push([targetId, entry.minutes])
    }
  } else {
    for (const [widgetId, minutes] of pendingFocusDurations.entries()) {
      if (widgetIds.has(widgetId)) resolvedEntries.push([widgetId, minutes])
    }
  }
  pendingFocusDurations.clear()
  let allSaved = true
  for (const [widgetId, minutes] of resolvedEntries) {
    const widgetState = getWorkbenchPersonalState(widgetId)
    if (!widgetState) {
      try {
        await axios.post("/api/portal/workbench/personal-state/actions", {
          widget_id: widgetId,
          kind: "focus_set_duration",
          minutes,
        })
      } catch (err: any) {
        const detail = err?.response?.data?.detail
        showToast({
          title: typeof detail === "string" && detail.trim() ? detail : "修改专注时长失败，请稍后重试",
          type: "error",
        })
        allSaved = false
      }
      continue
    }
    if (!widgetState.loaded) await widgetState.load()
    if (!widgetState.loaded) {
      showToast({
        title: widgetState.error || "专注数据加载失败，时长未保存",
        type: "error",
      })
      allSaved = false
      continue
    }
    const saved = await widgetState.setFocusDuration(minutes)
    if (!saved) {
      showToast({
        title: widgetState.error || "修改专注时长失败，请稍后重试",
        type: "error",
      })
      allSaved = false
    }
  }
  return allSaved
}

function requestDeleteActiveView(viewId: string = activeView.value.id) {
  if (views.value.length <= 1) return
  if (!views.value.some((view) => view.id === viewId)) return
  pendingDeleteViewId.value = viewId
  deleteConfirmOpen.value = true
}

function confirmDeleteActiveView() {
  const targetId = pendingDeleteViewId.value || activeView.value.id
  const target = views.value.find((view) => view.id === targetId)
  const deleted = deleteView(targetId)
  deleteConfirmOpen.value = false
  pendingDeleteViewId.value = null
  if (deleted) {
    syncPendingFocusDurationsFromViews()
    if (target) showToast({ title: `已删除视图「${target.name}」（可撤销）`, type: "success" })
  }
}

function handleBeforeUnload(event: BeforeUnloadEvent) {
  // 换号/登出已进入强制重建流程时不能再弹离开确认，否则会阻止清掉旧身份页面；
  // 401 等场景 userInfo 已被清空，也无法安全写回任何账号的草稿。
  if (identityResetPending.value || !userInfo.value) return
  if (!editing.value && !hasPendingPersist()) return
  if (editing.value) flushLocalDraft()
  event.preventDefault()
  event.returnValue = ""
}

function askWorkbenchConfirm(options: {
  title: string
  message: string
  confirmText?: string
  cancelText?: string
  type?: "danger" | "primary" | "warning"
}): Promise<boolean> {
  // 同一时间只保留一个确认框；若前一个仍在等待，先按取消处理，避免 Promise 悬挂。
  workbenchConfirmResolver?.(false)
  workbenchConfirmResolver = null
  // 视图删除/重置的 ConfirmModal 还在时，先收起它们，避免多个实例的全局键盘监听互相串线。
  deleteConfirmOpen.value = false
  resetConfirmOpen.value = false
  pendingDeleteViewId.value = null
  workbenchConfirmSeq.value += 1
  workbenchConfirm.value = options
  return new Promise<boolean>((resolve) => {
    workbenchConfirmResolver = resolve
  })
}

function resolveWorkbenchConfirm(allowed: boolean) {
  const resolver = workbenchConfirmResolver
  workbenchConfirmResolver = null
  workbenchConfirm.value = null
  resolver?.(allowed)
}

onBeforeRouteLeave(async () => {
  if (identityResetPending.value) return true
  // 登出 / 401 已清掉 identity 时，离开确认不能把用户扣在失效会话页里。
  if (!userInfo.value) return true
  if (editing.value) {
    const draftSaved = flushLocalDraft()
    return askWorkbenchConfirm(
      draftSaved
        ? {
            title: "离开正在编辑的工作台？",
            message:
              "当前修改已自动暂存为本机草稿，下次进入工作台时仍可恢复。确定离开吗？",
            confirmText: "离开编辑",
            cancelText: "继续编辑",
            type: "warning",
          }
        : {
            title: "最新修改未能暂存",
            message:
              "本机存储不可用或空间不足，当前修改没有写入草稿；离开后本次修改将丢失。仍要离开吗？",
            confirmText: "仍要离开",
            cancelText: "继续编辑",
            type: "warning",
          },
    )
  }
  if (hasPendingPersist()) {
    const outcome = await flushPendingPersist()
    if (outcome !== "saved") {
      return askWorkbenchConfirm({
        title: "有修改尚未保存",
        message: "工作台最新修改保存失败，仍要离开吗？",
        confirmText: "仍要离开",
        cancelText: "留下重试",
        type: "warning",
      })
    }
  }
  return true
})

async function pinShareToWorkbench(share: FileShareItem) {
  if (!guardLayoutEditableOrToast()) return
  const widget = createDefaultWidget("embed_web")
  widget.title = share.file_name || "实时分享看板"
  widget.config = {
    source_mode: "share",
    share_id: share.share_id,
    share_name: share.file_name,
    share_kind: share.share_kind || "file",
    content_mode: share.content_mode || "snapshot",
    height: "md",
    hide_chrome: false,
    clean_embed: true,
    url: "",
  }
  const pinViewId = activeView.value.id
  const beforeCount = activeView.value.widgets.length
  addWidget(widget)
  if (!editing.value && activeView.value.widgets.length > beforeCount) {
    const outcome = await persistLayout()
    if (outcome === "failed" || outcome === "conflict") {
      const viewAfter = views.value.find((view) => view.id === pinViewId)
      const stillExists = Boolean(viewAfter?.widgets.some((item) => item.id === widget.id))
      showToast({
        title: !stillExists
          ? outcome === "conflict"
            ? "保存被拦截，本次固定已回退：工作台布局已被其他窗口更新，请先加载最新布局后再试"
            : "保存失败，本次固定已回退；请先点击上方「重试加载布局」后再试"
          : outcome === "conflict"
            ? "保存被拦截，当前布局可能仍包含本次固定：工作台布局已被其他窗口更新，请先加载最新布局后再试"
            : "保存失败，当前布局可能仍包含本次固定；请先点击上方「重试加载布局」后再试",
        type: "error",
      })
    }
  }
}

function openNewViewModal() {
  if (layoutLoading.value || layoutLoadFailed.value || enteringEdit.value) return
  if (hasRecoverableDraft.value) {
    showToast({ title: "请先选择上方的「恢复草稿」或「丢弃草稿」", type: "warning" })
    return
  }
  if (views.value.length >= WORKBENCH_MAX_VIEWS) {
    showToast({ title: `最多允许创建 ${WORKBENCH_MAX_VIEWS} 个工作台视图`, type: "warning" })
    return
  }
  newViewModalOpen.value = true
  void loadMyWorkbenchTemplates()
}

let createViewSubmitting = false
async function handleCreateView(payload: {
  name: string
  preset?: WorkbenchPresetKey
  widgets?: WorkbenchWidget[]
}) {
  if (createViewSubmitting) return
  createViewSubmitting = true
  newViewModalOpen.value = false
  try {
    await createView(payload.name, payload.preset || "mixed", payload.widgets)
  } finally {
    createViewSubmitting = false
  }
}

function openSaveTemplateDialog() {
  if (saveTemplateSubmitting.value) return
  saveTemplateName.value = activeView.value.name.slice(0, 32)
  saveTemplateOpen.value = true
  void nextTick(() => {
    saveTemplateInput.value?.focus()
    saveTemplateInput.value?.select()
  })
}

function closeSaveTemplateDialog() {
  if (saveTemplateSubmitting.value) return
  saveTemplateOpen.value = false
}

function templateErrorText(err: any, fallback: string): string {
  const detail = err?.response?.data?.detail
  return typeof detail === "string" && detail.trim() ? detail : fallback
}

function onSaveTemplateEnter(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  void handleSaveAsMyTemplate()
}

async function handleSaveAsMyTemplate() {
  if (saveTemplateSubmitting.value) return
  const name = saveTemplateName.value.trim().slice(0, 32)
  if (!name) {
    showToast({ title: "请输入模板名称", type: "warning" })
    saveTemplateInput.value?.focus()
    return
  }
  saveTemplateSubmitting.value = true
  try {
    const sanitizedWidgets = stripPersonalDraftConfig([activeView.value])[0]?.widgets ?? []
    await saveMyWorkbenchTemplate(name, sanitizedWidgets)
    saveTemplateOpen.value = false
    showToast({ title: "已存为我的模板", description: "新建视图时选「我的模板」即可复用", type: "success" })
  } catch (err: any) {
    showToast({
      title: "保存我的模板失败",
      description: templateErrorText(err, "请稍后重试"),
      type: "error",
    })
  } finally {
    saveTemplateSubmitting.value = false
  }
}

async function handleDeleteMyTemplate(templateId: number) {
  const target = myWorkbenchTemplates.value.find((tpl: WorkbenchTemplate) => tpl.id === templateId)
  if (!target) return
  const confirmed = await askWorkbenchConfirm({
    title: "删除我的模板",
    message: `确定删除我的模板「${target.name}」吗？保存或使用中的视图不受影响。`,
    confirmText: "删除模板",
    cancelText: "取消",
    type: "danger",
  })
  if (!confirmed) return
  try {
    await deleteMyWorkbenchTemplate(templateId)
    showToast({ title: "已删除我的模板", type: "success" })
  } catch (err: any) {
    showToast({
      title: "删除我的模板失败",
      description: templateErrorText(err, "请稍后重试"),
      type: "error",
    })
  }
}

// ==================== 路由跳转（完全闭合） ====================

function openPersonalResource(item: WorkbenchPersonalResource) {
  if (item.key === "knowledge" || item.key === "datasets") {
    router.push({
      path: "/dashboard/workbench",
      query: {
        tab: "square",
        section: item.key === "knowledge" ? "knowledge" : "datasets",
        status: "has",
      },
    })
    return
  }
  if (isInboxPersonalResource(item)) {
    openPortalInboxPanel()
    return
  }
  router.push({ path: "/dashboard/personal", query: { tab: item.tab } })
}

function openItem(item: WorkbenchItem) {
  const target = item.target || {}
  if (
    item.action === "open_task_log" ||
    item.action === "open_task" ||
    item.action === "open_task_run"
  ) {
    router.push({
      path: "/dashboard/personal",
      query: {
        tab: "tasks",
        view: item.action === "open_task_run" ? "history" : "tasks",
        ...(target.task_id != null ? { task_id: String(target.task_id) } : {}),
        ...(target.run_id != null ? { run_id: String(target.run_id) } : {}),
        ...(target.trace_id ? { trace_id: String(target.trace_id) } : {}),
      },
    })
  } else if (item.action === "open_digest") {
    router.push({
      path: "/dashboard/chat",
      query: {
        dataset_portal: "1",
        report_id: target.report_id,
        run_id: target.run_id,
        delivery: "1",
      },
    })
  } else if (item.action === "open_report") {
    router.push({
      path: "/dashboard/chat",
      query: {
        dataset_portal: "1",
        report_id: target.report_id,
        run_id: target.run_id,
      },
    })
  } else if (item.action === "download_artifact" || item.action === "open_artifact") {
    openArtifactPreview(item)
  } else if (item.action === "open_conversation") {
    router.push({
      path: "/dashboard/chat",
      query: { conversation_id: target.conversation_id },
    })
  }
}

function openReportById(reportId: string, runId?: number) {
  router.push({
    path: "/dashboard/chat",
    query: {
      dataset_portal: "1",
      report_id: reportId,
      ...(runId != null ? { run_id: String(runId) } : {}),
    },
  })
}

function openQuickAsk(prompt: string, agentId?: string) {
  const cleaned = prompt.trim()
  if (!cleaned) return
  // 与 Chat.vue 对齐：通过 portal_question + portal_action=send + new=1 触发新建会话并自动发送
  router.push({
    path: "/dashboard/chat",
    query: {
      new: "1",
      portal_question: cleaned,
      portal_action: "send",
      ...(agentId ? { agent_id: agentId } : {}),
    },
  })
}

async function importFavoriteLinks(links: WorkbenchQuickLinkItem[]) {
  if (!links.length || !activeView.value) return
  if (layoutLoading.value || enteringEdit.value) {
    showToast({ title: "布局仍在加载中，请稍候再试", type: "warning" })
    return
  }
  if (layoutLoadFailed.value) {
    showToast({
      title: "工作台布局尚未成功加载，请先点击上方「重试加载布局」后再导入收藏",
      type: "warning",
    })
    return
  }
  const existing = activeView.value.widgets.find((widget) => widget.type === "quick_links")
  if (!existing && activeView.value.widgets.length >= WORKBENCH_MAX_WIDGETS_PER_VIEW) {
    showToast({ title: "当前视图组件已满，无法再新建快捷入口", type: "warning" })
    return
  }
  const existingLinks = Array.isArray(existing?.config?.links) ? existing.config.links : []
  const importViewId = activeView.value.id
  const previousQuickLinksJson = JSON.stringify(existingLinks)
  const merged = mergeFavoritesIntoQuickLinks(existingLinks, links, WORKBENCH_MAX_QUICK_LINKS)
  if (merged.addedCount === 0) {
    showToast({
      title:
        merged.overflowCount > 0
          ? `快捷入口已满（最多 ${WORKBENCH_MAX_QUICK_LINKS} 条）`
          : merged.duplicateCount > 0
            ? "这些收藏已经在快捷入口里了"
            : "没有可加入的收藏",
      type: merged.overflowCount > 0 ? "warning" : "info",
    })
    return
  }

  let target: WorkbenchWidget
  let isNew = false
  if (existing) {
    target = { ...existing, config: { ...existing.config, links: merged.links } }
  } else {
    target = createDefaultWidget("quick_links")
    target.title = "快捷入口"
    target.config = { ...target.config, links: merged.links }
    isNew = true
  }
  if (isNew) addWidget(target)
  else updateWidget(target, false)

  if (!editing.value) {
    const outcome = await persistLayout()
    if (outcome === "failed" || outcome === "conflict") {
      // 失败/409 只有在没有更新保存排队时才会真正回滚；回滚是否发生以界面上的
      // 快捷入口是否恢复为准，不能无条件向用户宣称“已回退”。
      const viewAfter = views.value.find((view) => view.id === importViewId)
      const widgetAfter = viewAfter?.widgets.find((widget) => widget.id === target.id)
      const linksAfter = Array.isArray(widgetAfter?.config?.links) ? widgetAfter.config.links : []
      const rolledBack = isNew
        ? !widgetAfter
        : JSON.stringify(linksAfter) === previousQuickLinksJson
      const title = rolledBack
        ? outcome === "conflict"
          ? "保存被拦截，本次收藏导入已回退：工作台布局已被其他窗口更新，请先加载最新布局后再试"
          : "保存失败，本次收藏导入已回退；请先点击上方「重试加载布局」后再试"
        : outcome === "conflict"
          ? "保存被拦截，本次收藏导入未回退，当前布局仍可能包含导入结果：工作台布局已被其他窗口更新，请先加载最新布局后再试"
          : "保存失败，本次收藏导入未回退，当前布局仍可能包含导入结果；请先点击上方「重试加载布局」后再试"
      showToast({
        title,
        type: "error",
      })
      return
    }
  }

  let title = `已将 ${merged.addedCount} 个收藏加入快捷入口`
  if (merged.duplicateCount > 0) title += `，${merged.duplicateCount} 个已存在`
  if (merged.overflowCount > 0) title += `，${merged.overflowCount} 个因超过 ${WORKBENCH_MAX_QUICK_LINKS} 条未加入`
  showToast({ title, type: merged.overflowCount > 0 ? "warning" : "success" })
}

function navigateQuickLink(url: string, newTab: boolean) {
  const trimmed = String(url || "").trim()
  if (!isSafeWorkbenchQuickLinkUrl(trimmed)) {
    showToast({ title: "链接地址不安全或格式无效，已拦截跳转", type: "error" })
    return
  }
  if (
    newTab ||
    /^https?:\/\//i.test(trimmed) ||
    trimmed.startsWith("/s/") ||
    trimmed.startsWith("/share/")
  ) {
    window.open(trimmed, "_blank", "noopener,noreferrer")
    return
  }
  router.push(trimmed)
}

function openAgent(agent: WorkbenchAgent) {
  if (agent.action === "open_agent") {
    router.push({ path: "/dashboard/chat", query: { agent_id: agent.target.agent_id } })
  }
}

function openScenario(scenario: WorkbenchScenario) {
  if (scenario.action === "open_scenario") {
    router.push({
      path: `/dashboard/scenario-templates/${scenario.target.scenario_id || scenario.id}`,
    })
  }
}

function openTasks() {
  router.push({ path: "/dashboard/personal", query: { tab: "tasks" } })
}

function openMyTasks() {
  router.push({ path: "/dashboard/personal", query: { tab: "tasks", view: "history" } })
}

function openReports() {
  router.push({ path: "/dashboard/personal", query: { tab: "data" } })
}

function openChat() {
  router.push({ path: "/dashboard/chat" })
}

function openScenarios() {
  router.push({ path: "/dashboard/scenario-templates" })
}

function consumeWorkbenchShareQuery() {
  const raw = Array.isArray(route.query.workbench_share)
    ? route.query.workbench_share[0]
    : route.query.workbench_share
  if (raw !== "received" && raw !== "sent") return
  const query = { ...route.query }
  delete query.workbench_share
  if (activeTab.value !== "workbench") {
    activeTab.value = "workbench"
    delete query.tab
  }
  viewShareCenterTab.value = raw
  viewShareCenterOpen.value = true
  void router.replace({ query })
  void loadViewShareSummary()
}

watch(() => route.query.workbench_share, consumeWorkbenchShareQuery, { immediate: true })

onMounted(() => {
  window.addEventListener("beforeunload", handleBeforeUnload)
  window.addEventListener("keydown", handleWorkbenchKeydown)
  window.addEventListener("storage", handleWorkbenchStorage)
  void Promise.all([load(), loadLayout(), loadMyWorkbenchTemplates(), loadViewShareSummary()])
})

onBeforeUnmount(() => {
  window.removeEventListener("beforeunload", handleBeforeUnload)
  window.removeEventListener("keydown", handleWorkbenchKeydown)
  window.removeEventListener("storage", handleWorkbenchStorage)
  viewShareSummarySeq += 1
})
</script>
