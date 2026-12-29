<template>
  <Teleport to="body">
    <div
      v-if="visible && draft"
      class="fixed inset-0 z-50 flex justify-end bg-black/35 backdrop-blur-[2px]"
      @click.self="!submitting && $emit('close')"
    >
      <div
        class="flex h-full w-full max-w-[460px] flex-col bg-white shadow-2xl dark:bg-gray-900"
        role="dialog"
        aria-modal="true"
        aria-label="配置工作台组件"
      >
        <div class="flex items-start justify-between gap-3 border-b border-gray-200 px-5 py-4 dark:border-gray-800">
          <div>
            <h2 class="text-base font-bold text-gray-900 dark:text-gray-100">
              {{ isNew ? "配置新组件" : `配置「${draft.title || "组件"}」` }}
            </h2>
            <p class="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
              调整组件标题、宽度与绑定的数据或网页来源
            </p>
          </div>
          <button
            type="button"
            :disabled="submitting"
            class="rounded-lg p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700 disabled:cursor-not-allowed disabled:opacity-40 dark:hover:bg-gray-800"
            aria-label="关闭配置"
            @click="!submitting && $emit('close')"
          >
            <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </div>

        <div class="flex-1 space-y-4 overflow-y-auto px-5 py-4 text-xs">
          <!-- 通用：标题与宽度 -->
          <div class="space-y-1.5">
            <label class="block font-semibold text-gray-700 dark:text-gray-200">卡片标题</label>
            <input
              v-model="draft.title"
              type="text"
              maxlength="60"
              class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs text-gray-900 outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
              placeholder="输入卡片展示标题"
            />
          </div>

          <div class="space-y-1.5">
            <label class="block font-semibold text-gray-700 dark:text-gray-200">卡片宽度（12 栏网格）</label>
            <select
              v-model.number="draft.span"
              class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs text-gray-900 outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
            >
              <option v-for="opt in WORKBENCH_SPAN_OPTIONS" :key="opt.span" :value="opt.span">
                {{ opt.fullLabel }}
              </option>
            </select>
          </div>

          <!-- 通用：卡片外观（只影响当前卡片） -->
          <div
            class="rounded-xl border border-primary/20 bg-primary/[0.035] p-3 dark:border-primary/30 dark:bg-primary/10"
            data-testid="workbench-card-appearance"
          >
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-1.5">
                <span class="text-xs font-semibold text-gray-800 dark:text-gray-100">卡片外观</span>
                <span class="rounded-full bg-primary/10 px-1.5 py-0.5 text-[10px] font-semibold text-primary-dark dark:text-primary-bright">新增</span>
              </div>
              <span class="text-[10.5px] text-gray-500 dark:text-gray-400">只影响当前卡片</span>
            </div>
            <div class="mt-3 flex items-start gap-3">
              <div class="min-w-0 flex-1">
                <div
                  id="workbench-hide-header-label"
                  class="text-xs font-semibold text-gray-700 dark:text-gray-200"
                >
                  隐藏卡片头部（标题栏）
                </div>
                <p
                  id="workbench-hide-header-help"
                  class="mt-1 text-[11px] leading-relaxed text-gray-500 dark:text-gray-400"
                >
                  隐藏图标、标题、状态标签与头部操作；筛选和内容页签保留。编辑态控制条不受影响。
                </p>
              </div>
              <Switch
                :model-value="draft.hide_header === true"
                class="shrink-0"
                aria-labelledby="workbench-hide-header-label"
                aria-describedby="workbench-hide-header-help"
                @update:model-value="setHideHeader"
              />
            </div>
            <div class="mt-3 grid grid-cols-2 gap-2 border-t border-primary/10 pt-2.5" aria-hidden="true">
              <div class="min-w-0">
                <div class="overflow-hidden rounded-md border border-gray-200 bg-white dark:border-gray-700">
                  <div class="flex h-5 items-center gap-1 border-b border-gray-100 px-1.5 dark:border-gray-800">
                    <span class="h-1.5 w-1.5 rounded-sm bg-violet-500" />
                    <span class="h-1 w-8 rounded-full bg-gray-400" />
                    <span class="ml-auto h-2 w-5 rounded-full bg-violet-100" />
                  </div>
                  <div class="h-7 bg-slate-900" />
                </div>
                <p class="mt-1 text-[9.5px] text-gray-400">显示时 · 头部占位</p>
              </div>
              <div class="min-w-0">
                <div class="overflow-hidden rounded-md border border-primary/40 bg-white shadow-[0_0_0_2px_rgba(22,119,255,0.08)] dark:border-primary/40">
                  <div class="h-7 bg-slate-900" />
                </div>
                <p class="mt-1 text-[9.5px] text-gray-400">隐藏后 · 内容顶到上沿</p>
              </div>
            </div>
          </div>

          <!-- 1. 嵌入分享网页 / 外部链接 -->
          <template v-if="draft.type === 'embed_web'">
            <div class="space-y-1.5">
              <label class="block font-semibold text-gray-700 dark:text-gray-200">嵌入来源方式</label>
              <div class="grid grid-cols-3 gap-2">
                <button
                  type="button"
                  data-testid="embed-mode-workspace"
                  class="rounded-xl border p-2 text-left transition-colors"
                  :class="
                    embedSourceTab === 'workspace'
                      ? 'border-primary bg-primary/5 text-primary'
                      : 'border-gray-200 text-gray-600 hover:border-gray-300 dark:border-gray-700 dark:text-gray-300'
                  "
                  @click="switchEmbedSourceTab('workspace')"
                >
                  <div class="font-semibold">工作空间文件</div>
                  <div class="mt-0.5 text-[10.5px] opacity-80">直选文件或目录</div>
                </button>
                <button
                  type="button"
                  data-testid="embed-mode-share"
                  class="rounded-xl border p-2 text-left transition-colors"
                  :class="
                    embedSourceTab === 'share'
                      ? 'border-primary bg-primary/5 text-primary'
                      : 'border-gray-200 text-gray-600 hover:border-gray-300 dark:border-gray-700 dark:text-gray-300'
                  "
                  @click="switchEmbedSourceTab('share')"
                >
                  <div class="font-semibold">已有分享链接</div>
                  <div class="mt-0.5 text-[10.5px] opacity-80">复用历史分享</div>
                </button>
                <button
                  type="button"
                  data-testid="embed-mode-url"
                  class="rounded-xl border p-2 text-left transition-colors"
                  :class="
                    embedSourceTab === 'url'
                      ? 'border-primary bg-primary/5 text-primary'
                      : 'border-gray-200 text-gray-600 hover:border-gray-300 dark:border-gray-700 dark:text-gray-300'
                  "
                  @click="switchEmbedSourceTab('url')"
                >
                  <div class="font-semibold">自定义 URL</div>
                  <div class="mt-0.5 text-[10.5px] opacity-80">/s/... 或 https://</div>
                </button>
              </div>
            </div>

            <!-- 来源 A：直接浏览工作空间文件 / 目录 -->
            <div v-if="embedSourceTab === 'workspace'" data-testid="workbench-workspace-picker" class="space-y-2">
              <div class="flex items-center justify-between gap-2">
                <div class="inline-flex rounded-lg bg-gray-100 p-0.5 dark:bg-gray-800">
                  <button
                    type="button"
                    class="rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors"
                    :class="
                      wsScope === 'personal'
                        ? 'bg-white text-gray-900 shadow-2xs dark:bg-gray-700 dark:text-gray-100'
                        : 'text-gray-500 hover:text-gray-700 dark:text-gray-400'
                    "
                    @click="switchWsScope('personal')"
                  >
                    我的目录
                  </button>
                  <button
                    v-if="enabledTeamSpaces.length > 0"
                    type="button"
                    class="rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors"
                    :class="
                      wsScope === 'team'
                        ? 'bg-white text-gray-900 shadow-2xs dark:bg-gray-700 dark:text-gray-100'
                        : 'text-gray-500 hover:text-gray-700 dark:text-gray-400'
                    "
                    @click="switchWsScope('team')"
                  >
                    团队空间（{{ enabledTeamSpaces.length }}）
                  </button>
                </div>
                <button
                  type="button"
                  class="text-[11px] text-primary hover:underline"
                  @click="refreshWsCurrentDir"
                >
                  {{ wsLoading ? "加载中…" : "刷新目录" }}
                </button>
              </div>

              <!-- 面包屑 + 当前目录过滤 -->
              <div class="rounded-xl border border-gray-200 bg-white dark:border-gray-700 dark:bg-gray-900/60">
                <div class="flex flex-wrap items-center justify-between gap-2 border-b border-gray-100 bg-gray-50/70 px-2.5 py-1.5 dark:border-gray-800 dark:bg-gray-800/50">
                  <div class="flex min-w-0 flex-1 flex-wrap items-center gap-1 text-[11px]">
                    <button
                      type="button"
                      class="rounded px-1 py-0.5 font-medium text-gray-600 hover:bg-gray-200/70 hover:text-gray-900 dark:text-gray-300 dark:hover:bg-gray-700"
                      @click="navigateWsBreadcrumb(-1)"
                    >
                      {{ wsScope === "team" ? "团队空间" : "根目录" }}
                    </button>
                    <template v-for="(crumb, idx) in wsBreadcrumbs" :key="crumb.key">
                      <span class="text-gray-300 dark:text-gray-600">/</span>
                      <button
                        type="button"
                        class="max-w-[130px] truncate rounded px-1 py-0.5 font-medium hover:bg-gray-200/70 dark:hover:bg-gray-700"
                        :class="
                          idx === wsBreadcrumbs.length - 1
                            ? 'text-primary'
                            : 'text-gray-600 dark:text-gray-300'
                        "
                        @click="navigateWsBreadcrumb(idx)"
                      >
                        {{ crumb.label }}
                      </button>
                    </template>
                  </div>
                </div>

                <div class="border-b border-gray-100 p-2 dark:border-gray-800">
                  <input
                    v-model="wsFilterQuery"
                    type="text"
                    class="w-full rounded-lg border border-gray-200 bg-gray-50 px-2.5 py-1.5 text-[11px] text-gray-900 outline-none focus:border-primary focus:bg-white dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
                    placeholder="过滤当前目录的文件或文件夹…"
                  />
                </div>

                <!-- 团队空间列表层 -->
                <div
                  v-if="wsScope === 'team' && !wsActiveTeamSpace"
                  class="max-h-56 divide-y divide-gray-100 overflow-y-auto dark:divide-gray-800/80"
                >
                  <div v-if="!enabledTeamSpaces.length" class="px-3 py-6 text-center text-[11px] text-gray-400">
                    暂无可访问的团队空间
                  </div>
                  <button
                    v-for="space in filteredTeamSpaces"
                    :key="space.id"
                    type="button"
                    class="flex w-full items-center justify-between gap-2 px-3 py-2 text-left hover:bg-gray-50 dark:hover:bg-gray-800/70"
                    @click="enterWsTeamSpace(space)"
                  >
                    <div class="flex min-w-0 items-center gap-2">
                      <svg class="h-4 w-4 shrink-0 text-indigo-500" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
                        <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" />
                      </svg>
                      <span class="truncate font-medium text-gray-800 dark:text-gray-100">{{ space.name }}</span>
                    </div>
                    <span class="shrink-0 text-[10.5px] text-primary">进入 →</span>
                  </button>
                </div>

                <!-- 文件与目录列表 -->
                <div v-else class="max-h-56 divide-y divide-gray-100 overflow-y-auto dark:divide-gray-800/80">
                  <div v-if="wsLoading" class="px-3 py-6 text-center text-[11px] text-gray-400">
                    正在读取目录内容…
                  </div>
                  <div v-else-if="wsLoadError" class="px-3 py-5 text-center text-[11px] text-rose-500">
                    {{ wsLoadError }}
                  </div>
                  <div v-else-if="!filteredWsItems.length" class="px-3 py-6 text-center text-[11px] text-gray-400">
                    {{ wsItems.length ? "没有匹配的文件或文件夹" : "当前目录为空" }}
                  </div>

                  <div
                    v-for="entry in filteredWsItems"
                    :key="entry.path"
                    class="flex items-center justify-between gap-2 px-3 py-2 transition-colors"
                    :class="
                      selectedWsTarget?.path === entry.path
                        ? 'bg-primary/5 dark:bg-primary/15'
                        : 'hover:bg-gray-50 dark:hover:bg-gray-800/70'
                    "
                  >
                    <button
                      type="button"
                      class="flex min-w-0 flex-1 items-center gap-2 text-left"
                      @click="entry.is_dir ? enterWsDirectory(entry) : pickWsTarget(entry)"
                    >
                      <svg
                        v-if="entry.is_dir"
                        class="h-4 w-4 shrink-0 text-amber-500"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        stroke-width="1.8"
                      >
                        <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" />
                      </svg>
                      <svg
                        v-else
                        class="h-4 w-4 shrink-0 text-slate-400"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        stroke-width="1.8"
                      >
                        <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                        <polyline points="14 2 14 8 20 8" />
                      </svg>
                      <div class="min-w-0 flex-1">
                        <div class="flex items-center gap-1.5">
                          <span
                            class="truncate font-medium"
                            :class="
                              selectedWsTarget?.path === entry.path
                                ? 'text-primary'
                                : 'text-gray-800 dark:text-gray-100'
                            "
                            :title="entry.name"
                          >
                            {{ entry.name }}
                          </span>
                          <span
                            v-if="!entry.is_dir && wsFileExtBadge(entry.name)"
                            class="shrink-0 rounded px-1 py-0.5 text-[9.5px] font-semibold uppercase"
                            :class="wsFileExtBadgeClass(entry.name)"
                          >
                            {{ wsFileExtBadge(entry.name) }}
                          </span>
                        </div>
                        <div v-if="!entry.is_dir" class="text-[10.5px] text-gray-400">
                          {{ formatWsSize(entry.size) }}
                          <template v-if="entry.mtime"> · {{ formatWsMtime(entry.mtime) }}</template>
                        </div>
                      </div>
                    </button>

                    <!-- 文件夹提供“选此目录（整站嵌入）”与进入箭头；文件显示选中态 -->
                    <div v-if="entry.is_dir" class="flex shrink-0 items-center gap-1.5">
                      <button
                        type="button"
                        class="rounded-md border px-2 py-0.5 text-[10.5px] font-medium transition-colors"
                        :class="
                          selectedWsTarget?.path === entry.path
                            ? 'border-primary bg-primary text-white'
                            : 'border-gray-200 bg-white text-gray-600 hover:border-primary hover:text-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300'
                        "
                        @click.stop="pickWsTarget(entry)"
                      >
                        {{ selectedWsTarget?.path === entry.path ? "已选目录" : "选此目录" }}
                      </button>
                      <button
                        type="button"
                        class="rounded p-1 text-gray-400 hover:bg-gray-200/60 hover:text-gray-700 dark:hover:bg-gray-700"
                        title="进入文件夹"
                        @click.stop="enterWsDirectory(entry)"
                      >
                        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                          <path d="m9 18 6-6-6-6" />
                        </svg>
                      </button>
                    </div>
                    <svg
                      v-else-if="selectedWsTarget?.path === entry.path"
                      class="h-4 w-4 shrink-0 text-primary"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      stroke-width="2.5"
                    >
                      <path d="m5 12 5 5L20 7" />
                    </svg>
                  </div>
                </div>
              </div>

              <!-- 已选工作空间文件/目录状态卡 -->
              <div
                v-if="selectedWsTarget"
                class="rounded-xl border border-primary/25 bg-primary/5 px-3 py-2.5 text-[11px]"
              >
                <div class="flex items-center justify-between gap-2">
                  <div class="flex min-w-0 items-center gap-1.5">
                    <span class="truncate font-semibold text-gray-900 dark:text-gray-100">
                      {{ selectedWsTarget.name }}
                    </span>
                    <span class="shrink-0 rounded bg-white px-1.5 py-0.5 text-[10px] font-medium text-primary shadow-2xs dark:bg-gray-800">
                      {{ selectedWsTarget.is_dir ? "目录整站" : "单文件" }}
                    </span>
                  </div>
                  <button
                    type="button"
                    class="shrink-0 text-[10.5px] text-gray-400 hover:text-gray-600"
                    @click="selectedWsTarget = null"
                  >
                    取消选择
                  </button>
                </div>
                <div class="mt-1 truncate font-mono text-[10.5px] text-gray-500 dark:text-gray-400">
                  {{ selectedWsTarget.displayPath }}
                </div>
                <p
                  v-if="!sharesLoading && sharesLoadFailed"
                  class="mt-1.5 flex items-center justify-between gap-2 rounded-md bg-amber-50 px-2 py-1 text-[10.5px] text-amber-700 dark:bg-amber-950/40 dark:text-amber-300"
                >
                  <span>已有分享列表加载失败，需先重试再保存以防重复创建。</span>
                  <button
                    type="button"
                    class="shrink-0 font-semibold text-primary hover:underline"
                    @click="loadShares"
                  >
                    重试加载
                  </button>
                </p>
                <p
                  v-else-if="matchedExistingLiveShare"
                  class="mt-1.5 text-[10.5px] text-emerald-700 dark:text-emerald-300"
                >
                  已存在生效中的实时分享（#{{ matchedExistingLiveShare.share_id.slice(0, 8) }}），保存时将直接复用。
                </p>
                <p v-else class="mt-1.5 text-[10.5px] text-gray-500 dark:text-gray-400">
                  保存时将自动创建加密的实时分享（仅你本人免密直看，源文件更新后工作台同步刷新）。
                </p>
              </div>
              <p v-else class="text-[11px] text-gray-400">
                支持直接点选 HTML / Markdown / PDF / 图片等文件，或点击文件夹右侧「选此目录」以整站模式嵌入多文件网页。
              </p>
            </div>

            <!-- 来源 B：已有分享链接 -->
            <div v-else-if="embedSourceTab === 'share'" ref="shareDropdownRef" class="relative space-y-1.5">
              <div class="flex items-center justify-between">
                <label class="font-semibold text-gray-700 dark:text-gray-200">选择工作空间分享</label>
                <div class="flex items-center gap-2.5">
                  <button
                    v-if="draft.config.share_id"
                    type="button"
                    class="text-[11px] text-gray-400 hover:text-gray-600 dark:hover:text-gray-300"
                    @click="clearSelectedShare"
                  >
                    清空
                  </button>
                  <button
                    type="button"
                    class="text-[11px] text-primary hover:underline"
                    @click="loadShares"
                  >
                    {{ sharesLoading ? "加载中…" : "刷新列表" }}
                  </button>
                </div>
              </div>

              <!-- 触发器：多行展示当前选中的分享名称、文件夹与分享时间 -->
              <button
                type="button"
                data-testid="workbench-share-picker-trigger"
                class="flex w-full items-center justify-between gap-2 rounded-xl border bg-white px-3 py-2 text-left transition-colors dark:bg-gray-800"
                :class="
                  shareDropdownOpen
                    ? 'border-primary ring-2 ring-primary/15'
                    : 'border-gray-200 hover:border-gray-300 dark:border-gray-700 dark:hover:border-gray-600'
                "
                :aria-expanded="shareDropdownOpen"
                aria-haspopup="listbox"
                @click="toggleShareDropdown"
              >
                <div v-if="selectedShareItem" class="min-w-0 flex-1 space-y-1">
                  <div class="flex items-center gap-1.5">
                    <span class="truncate font-semibold text-gray-900 dark:text-gray-100">
                      {{ selectedShareItem.file_name }}
                    </span>
                    <span
                      class="shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium"
                      :class="
                        selectedShareItem.share_kind === 'directory'
                          ? 'bg-indigo-50 text-indigo-600 dark:bg-indigo-500/15 dark:text-indigo-300'
                          : 'bg-gray-100 text-gray-600 dark:bg-gray-700 dark:text-gray-300'
                      "
                    >
                      {{ selectedShareItem.share_kind === "directory" ? "目录整站" : "单文件" }}
                    </span>
                    <span
                      class="shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium"
                      :class="
                        selectedShareItem.content_mode === 'live'
                          ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300'
                          : 'bg-slate-100 text-slate-600 dark:bg-slate-700 dark:text-slate-300'
                      "
                    >
                      {{ selectedShareItem.content_mode === "live" ? "实时" : "快照" }}
                    </span>
                    <span
                      v-if="selectedShareItem.access_mode === 'secret'"
                      class="shrink-0 rounded bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-700 dark:bg-amber-500/15 dark:text-amber-300"
                    >
                      密码
                    </span>
                  </div>
                  <div class="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-gray-500 dark:text-gray-400">
                    <span class="inline-flex max-w-[210px] items-center gap-1 truncate" :title="formatShareFolderTooltip(selectedShareItem)">
                      <svg class="h-3 w-3 shrink-0 opacity-70" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                        <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" />
                      </svg>
                      <span class="truncate">{{ formatShareFolder(selectedShareItem) }}</span>
                    </span>
                    <span class="text-gray-300 dark:text-gray-600">·</span>
                    <span class="shrink-0">{{ formatShareDateTime(selectedShareItem.created_at) }}</span>
                  </div>
                </div>

                <div v-else-if="draft.config.share_id" class="min-w-0 flex-1 space-y-0.5">
                  <div class="truncate font-semibold text-gray-800 dark:text-gray-200">
                    {{ draft.config.share_name || draft.config.share_id }}
                  </div>
                  <div class="text-[11px] text-amber-600 dark:text-amber-400">
                    {{ sharesLoading ? "正在核对分享信息…" : `未在当前有效分享列表中（#${draft.config.share_id.slice(0, 8)}）` }}
                  </div>
                </div>

                <span v-else class="text-gray-400 dark:text-gray-500">
                  -- 请选择有效分享链接 --
                </span>

                <svg
                  class="h-4 w-4 shrink-0 text-gray-400 transition-transform"
                  :class="shareDropdownOpen ? 'rotate-180 text-primary' : ''"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                >
                  <path d="m6 9 6 6 6-6" />
                </svg>
              </button>

              <!-- 自定义多行富信息下拉列表 -->
              <div
                v-if="shareDropdownOpen"
                data-testid="workbench-share-picker-menu"
                role="listbox"
                class="absolute left-0 right-0 z-30 mt-1 overflow-hidden rounded-xl border border-gray-200 bg-white shadow-xl dark:border-gray-700 dark:bg-gray-900"
              >
                <div
                  v-if="activeShares.length >= 4"
                  class="border-b border-gray-100 p-2 dark:border-gray-800"
                >
                  <input
                    v-model="shareSearchQuery"
                    type="text"
                    class="w-full rounded-lg border border-gray-200 bg-gray-50 px-2.5 py-1.5 text-[11px] text-gray-900 outline-none focus:border-primary focus:bg-white dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
                    placeholder="搜索文件名、所在文件夹或分享 ID…"
                  />
                </div>

                <div class="max-h-72 divide-y divide-gray-100 overflow-y-auto dark:divide-gray-800/80">
                  <div
                    v-if="sharesLoading && !activeShares.length"
                    class="px-3 py-5 text-center text-[11px] text-gray-400"
                  >
                    正在加载有效分享列表…
                  </div>
                  <div
                    v-else-if="!filteredActiveShares.length"
                    class="px-3 py-5 text-center text-[11px] text-gray-400"
                  >
                    {{ activeShares.length ? "没有匹配的分享记录" : "暂无生效中的文件或目录分享" }}
                  </div>

                  <button
                    v-for="item in filteredActiveShares"
                    :key="item.share_id"
                    type="button"
                    role="option"
                    :aria-selected="draft.config.share_id === item.share_id"
                    class="flex w-full items-start gap-2.5 px-3 py-2.5 text-left transition-colors"
                    :class="
                      draft.config.share_id === item.share_id
                        ? 'bg-primary/5 dark:bg-primary/15'
                        : 'hover:bg-gray-50 dark:hover:bg-gray-800/80'
                    "
                    @click="selectShareItem(item)"
                  >
                    <div class="min-w-0 flex-1 space-y-1">
                      <!-- 第 1 行：文件名 + 类型 / 同步模式 / 权限状态徽标 -->
                      <div class="flex flex-wrap items-center gap-1.5">
                        <span
                          class="max-w-[220px] truncate font-semibold"
                          :class="
                            draft.config.share_id === item.share_id
                              ? 'text-primary'
                              : 'text-gray-900 dark:text-gray-100'
                          "
                          :title="item.file_name"
                        >
                          {{ item.file_name }}
                        </span>
                        <span
                          class="shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium"
                          :class="
                            item.share_kind === 'directory'
                              ? 'bg-indigo-50 text-indigo-600 dark:bg-indigo-500/15 dark:text-indigo-300'
                              : 'bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-300'
                          "
                        >
                          {{ item.share_kind === "directory" ? "目录整站" : "单文件" }}
                        </span>
                        <span
                          class="shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium"
                          :class="
                            item.content_mode === 'live'
                              ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300'
                              : 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300'
                          "
                        >
                          {{ item.content_mode === "live" ? "实时" : "快照" }}
                        </span>
                        <span
                          v-if="item.access_mode === 'secret'"
                          class="shrink-0 rounded bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-700 dark:bg-amber-500/15 dark:text-amber-300"
                        >
                          加密
                        </span>
                        <span
                          v-if="item.source_missing"
                          class="shrink-0 rounded bg-rose-50 px-1.5 py-0.5 text-[10px] font-medium text-rose-600 dark:bg-rose-500/15 dark:text-rose-300"
                        >
                          源文件已移出
                        </span>
                        <span
                          v-else-if="item.source_changed"
                          class="shrink-0 rounded bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-700 dark:bg-amber-500/15 dark:text-amber-300"
                        >
                          源文件有更新
                        </span>
                      </div>

                      <!-- 第 2 行：来源空间 + 所在文件夹路径 -->
                      <div
                        class="flex items-center gap-1.5 text-[11px] text-gray-600 dark:text-gray-300"
                        :title="formatShareFolderTooltip(item)"
                      >
                        <svg class="h-3.5 w-3.5 shrink-0 text-gray-400" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
                          <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" />
                        </svg>
                        <span
                          class="shrink-0 rounded bg-gray-100 px-1.5 py-0.5 text-[10px] text-gray-500 dark:bg-gray-800 dark:text-gray-400"
                        >
                          {{ item.source_scope === "team" ? "团队空间" : "个人工作区" }}
                        </span>
                        <span class="truncate font-mono text-[11px]">
                          {{ formatShareFolder(item) }}
                        </span>
                      </div>

                      <!-- 第 3 行：分享时间 + 有效期 + 浏览次数 + 短 ID -->
                      <div class="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[10.5px] text-gray-400 dark:text-gray-500">
                        <span>分享于 {{ formatShareDateTime(item.created_at) }}</span>
                        <span>{{ formatShareExpiry(item.expires_at) }}</span>
                        <span v-if="(item.view_count || 0) > 0">浏览 {{ item.view_count }} 次</span>
                        <span class="font-mono opacity-80">#{{ item.share_id.slice(0, 8) }}</span>
                      </div>
                    </div>

                    <svg
                      v-if="draft.config.share_id === item.share_id"
                      class="mt-0.5 h-4 w-4 shrink-0 text-primary"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      stroke-width="2.5"
                    >
                      <path d="m5 12 5 5L20 7" />
                    </svg>
                  </button>
                </div>
              </div>

              <p
                v-if="!sharesLoading && sharesLoadFailed"
                class="flex items-center justify-between gap-2 rounded-lg bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-700 dark:bg-amber-950/40 dark:text-amber-300"
              >
                <span>分享列表加载失败，无法读取已有分享链接。</span>
                <button type="button" class="shrink-0 font-semibold text-primary hover:underline" @click="loadShares">
                  重试
                </button>
              </p>
              <p v-else-if="!sharesLoading && !activeShares.length" class="text-[11px] text-gray-400">
                暂无生效中的文件分享，可先在「工作空间」创建 HTML 文件或目录分享，或切换到右侧「粘贴自定义 URL」。
              </p>
            </div>

            <div v-else class="space-y-1.5">
              <label class="block font-semibold text-gray-700 dark:text-gray-200">网页地址（URL）</label>
              <input
                v-model="draft.config.url"
                type="url"
                class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs text-gray-900 outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
                placeholder="https://... 或 /s/你的分享ID"
              />
              <p class="text-[11px] text-gray-400">
                仅允许 https://、http:// 或站内 /s/ 分享路径。若对方站点禁止内嵌，将自动展示降级卡片。
              </p>
            </div>

            <div class="space-y-1.5">
              <label class="block font-semibold text-gray-700 dark:text-gray-200">容器高度</label>
              <select
                v-model="draft.config.height"
                class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs text-gray-900 outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
                @change="delete draft.height_px"
              >
                <option value="sm">紧凑（260px）</option>
                <option value="md">标准（380px，推荐）</option>
                <option value="lg">高展（520px，适合完整报表看板）</option>
              </select>
              <div v-if="draft.height_px" class="flex flex-wrap items-center justify-between gap-2 text-[11px] text-primary">
                <span>当前使用画布拖拽高度（{{ draft.height_px }}px）；切换档位或点击右侧按钮可恢复预设高度。</span>
                <button
                  type="button"
                  class="shrink-0 font-semibold underline hover:opacity-80"
                  @click="delete draft.height_px"
                >
                  恢复预设高度
                </button>
              </div>
            </div>

            <label class="flex cursor-pointer items-center gap-2">
              <input v-model="draft.config.clean_embed" type="checkbox" class="h-3.5 w-3.5 accent-primary" />
              <span class="text-gray-700 dark:text-gray-300">平台分享自动隐藏顶栏（?embed=1 纯净模式）</span>
            </label>
            <label class="flex cursor-pointer items-center gap-2">
              <input v-model="draft.config.hide_chrome" type="checkbox" class="h-3.5 w-3.5 accent-primary" />
              <span class="text-gray-700 dark:text-gray-300">隐藏卡片地址副条</span>
            </label>
          </template>

          <!-- 2. 数据指标卡 & 固化报表迷你图 -->
          <template v-else-if="draft.type === 'kpi' || draft.type === 'report_chart'">
            <div class="space-y-1.5">
              <div class="flex items-center justify-between">
                <label class="font-semibold text-gray-700 dark:text-gray-200">绑定固化报表</label>
                <button
                  type="button"
                  class="text-[11px] text-primary hover:underline"
                  @click="loadReports"
                >
                  {{ reportsLoading ? "加载中…" : "刷新列表" }}
                </button>
              </div>
              <select
                v-model="draft.config.report_id"
                class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs text-gray-900 outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
                @change="onSelectReport"
              >
                <option value="">-- 请选择有权限的固化报表 --</option>
                <option v-for="rpt in reports" :key="rpt.id" :value="rpt.id">
                  {{ rpt.title }}（{{ rpt.data_source }}）
                </option>
              </select>
              <p
                v-if="!reportsLoading && reportsLoadFailed"
                class="flex items-center justify-between gap-2 rounded-lg bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-700 dark:bg-amber-950/40 dark:text-amber-300"
              >
                <span>固化报表列表加载失败，请重试。</span>
                <button type="button" class="shrink-0 font-semibold text-primary hover:underline" @click="loadReports">
                  重试
                </button>
              </p>
              <p v-else-if="!reportsLoading && !reports.length" class="text-[11px] text-gray-400">
                当前暂无可用固化报表，可先在「数据门户」创建并执行一次固化报表。
              </p>
            </div>

            <div v-if="availableColumns.length" class="grid grid-cols-2 gap-2.5">
              <div class="space-y-1.5">
                <label class="block font-semibold text-gray-700 dark:text-gray-200">数值指标列</label>
                <select
                  v-model="draft.config.value_column"
                  class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                >
                  <option value="">自动识别首列数值</option>
                  <option v-for="col in availableColumns" :key="col.key" :value="col.key">
                    {{ col.label }} {{ col.numeric ? "(数值)" : "" }}
                  </option>
                </select>
              </div>
              <div v-if="draft.type === 'report_chart'" class="space-y-1.5">
                <label class="block font-semibold text-gray-700 dark:text-gray-200">维度标签列</label>
                <select
                  v-model="draft.config.label_column"
                  class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                >
                  <option value="">自动识别维度列</option>
                  <option v-for="col in availableColumns" :key="col.key" :value="col.key">
                    {{ col.label }}
                  </option>
                </select>
              </div>
            </div>

            <template v-if="draft.type === 'kpi'">
              <div class="grid grid-cols-2 gap-2.5">
                <div class="space-y-1.5">
                  <label class="block font-semibold text-gray-700 dark:text-gray-200">展示样式</label>
                  <select
                    v-model="draft.config.style"
                    class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                  >
                    <option value="spark">核心数字 + 趋势折线</option>
                    <option value="progress">核心数字 + 目标进度条</option>
                  </select>
                </div>
                <div class="space-y-1.5">
                  <label class="block font-semibold text-gray-700 dark:text-gray-200">取值方式</label>
                  <select
                    v-model="draft.config.aggregation"
                    class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                  >
                    <option value="first">首行（最新 / Top1 / 汇总）</option>
                    <option value="last">末行（适合时间正序报表）</option>
                    <option value="sum">全行求和（合计）</option>
                    <option value="avg">全行均值</option>
                  </select>
                </div>
              </div>

              <div class="grid grid-cols-3 gap-2.5">
                <div class="space-y-1.5">
                  <label class="block font-semibold text-gray-700 dark:text-gray-200">主题色</label>
                  <select
                    v-model="draft.config.accent"
                    class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                  >
                    <option value="blue">科技蓝</option>
                    <option value="emerald">翡翠绿</option>
                    <option value="amber">琥珀橙</option>
                    <option value="violet">紫罗兰</option>
                  </select>
                </div>
                <div class="space-y-1.5">
                  <label class="block font-semibold text-gray-700 dark:text-gray-200">单位（可选）</label>
                  <input
                    v-model="draft.config.unit"
                    type="text"
                    maxlength="24"
                    class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                    placeholder="元 / 单 / %"
                  />
                </div>
                <div class="space-y-1.5">
                  <label class="block font-semibold text-gray-700 dark:text-gray-200">目标值</label>
                  <input
                    v-model.number="draft.config.target_value"
                    type="number"
                    min="0"
                    step="any"
                    class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                    placeholder="进度条用"
                  />
                </div>
              </div>
            </template>

            <template v-else>
              <div class="grid grid-cols-2 gap-2.5">
                <div class="space-y-1.5">
                  <label class="block font-semibold text-gray-700 dark:text-gray-200">呈现形式</label>
                  <select
                    v-model="draft.config.chart_type"
                    class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                  >
                    <option value="bar">柱状对比图</option>
                    <option value="table">紧凑数据明细表</option>
                  </select>
                </div>
                <div class="space-y-1.5">
                  <label class="block font-semibold text-gray-700 dark:text-gray-200">最多展示条数</label>
                  <input
                    v-model.number="draft.config.max_items"
                    type="number"
                    min="3"
                    max="15"
                    class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                  />
                </div>
              </div>
            </template>
          </template>

          <!-- 3. 我的资源：勾选子项 -->
          <template v-else-if="draft.type === 'resources'">
            <div class="space-y-2">
              <label class="block font-semibold text-gray-700 dark:text-gray-200">勾选展示的资源项</label>
              <div class="grid grid-cols-2 gap-2">
                <label
                  v-for="res in availableResources"
                  :key="res.key"
                  class="flex cursor-pointer items-center gap-2 rounded-lg border border-gray-200 px-2.5 py-2 dark:border-gray-700"
                >
                  <input
                    type="checkbox"
                    class="h-3.5 w-3.5 accent-primary"
                    :checked="isResourceChecked(res.key)"
                    @change="toggleResourceKey(res.key, $event)"
                  />
                  <span>{{ res.label }}</span>
                </label>
              </div>
            </div>
          </template>

          <!-- 4. AI 快捷提问 -->
          <template v-else-if="draft.type === 'quick_ask'">
            <label class="flex cursor-pointer items-center gap-2">
              <input v-model="draft.config.show_input" type="checkbox" class="h-3.5 w-3.5 accent-primary" />
              <span class="text-gray-700 dark:text-gray-300">显示顶部快捷提问输入框</span>
            </label>
            <div class="space-y-1.5">
              <label class="block font-semibold text-gray-700 dark:text-gray-200">快捷指令胶囊（每行一条，最多 8 条）</label>
              <textarea
                v-model="promptsText"
                rows="4"
                class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs leading-relaxed outline-none focus:border-primary dark:border-gray-700 dark:bg-gray-800"
                placeholder="例如：总结今天的待办和异常任务"
              />
            </div>
          </template>

          <!-- 5. 快捷入口墙 -->
          <template v-else-if="draft.type === 'quick_links'">
            <div class="space-y-2">
              <div class="flex items-center justify-between">
                <label class="font-semibold text-gray-700 dark:text-gray-200">已有入口（{{ (draft.config.links || []).length }}）</label>
              </div>
              <div class="space-y-1.5">
                <div
                  v-for="(lk, idx) in draft.config.links || []"
                  :key="lk.id"
                  class="flex items-center justify-between gap-2 rounded-lg border border-gray-200 px-2.5 py-2 dark:border-gray-700"
                >
                  <div class="min-w-0 flex-1">
                    <div class="truncate font-semibold text-gray-800 dark:text-gray-100">{{ lk.name }}</div>
                    <div class="truncate text-[11px] text-gray-400">{{ lk.url }}</div>
                  </div>
                  <button
                    type="button"
                    class="rounded px-1.5 py-0.5 text-[11px] text-red-500 hover:bg-red-50 dark:hover:bg-red-950/40"
                    @click="removeQuickLink(idx)"
                  >
                    删除
                  </button>
                </div>
              </div>

              <div class="space-y-2 rounded-xl border border-dashed border-gray-200 p-3 dark:border-gray-700">
                <div class="font-semibold text-gray-700 dark:text-gray-200">新增快捷入口</div>
                <input
                  v-model="newLinkName"
                  type="text"
                  maxlength="40"
                  class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs dark:border-gray-700 dark:bg-gray-800"
                  placeholder="名称，如：Q4 复盘文档"
                />
                <input
                  v-model="newLinkUrl"
                  type="text"
                  class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs dark:border-gray-700 dark:bg-gray-800"
                  placeholder="站内路径（/dashboard/... 或 /s/...）或 https://..."
                />
                <input
                  v-model="newLinkSub"
                  type="text"
                  maxlength="60"
                  class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs dark:border-gray-700 dark:bg-gray-800"
                  placeholder="副标题说明（可选）"
                />
                <button
                  type="button"
                  class="rounded-lg bg-gray-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-gray-800 disabled:opacity-40 dark:bg-gray-100 dark:text-gray-900"
                  :disabled="!newLinkName.trim() || !newLinkUrl.trim()"
                  @click="appendQuickLink"
                >
                  + 添加到入口列表
                </button>
              </div>
            </div>
          </template>

          <!-- 6. 多指标通栏看板（Multi-KPI） -->
          <template v-else-if="draft.type === 'multi_kpi'">
            <div class="space-y-2">
              <div class="flex items-center justify-between">
                <label class="font-semibold text-gray-700 dark:text-gray-200">
                  已绑定指标（{{ (draft.config.metrics || []).length }}/{{ WORKBENCH_MAX_MULTI_KPI }}）
                </label>
                <button type="button" class="text-[11px] text-primary hover:underline" @click="loadReports">
                  {{ reportsLoading ? "加载中…" : "刷新报表列表" }}
                </button>
              </div>
              <p
                v-if="!reportsLoading && reportsLoadFailed"
                class="flex items-center justify-between gap-2 rounded-lg bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-700 dark:bg-amber-950/40 dark:text-amber-300"
              >
                <span>固化报表列表加载失败，请重试。</span>
                <button type="button" class="shrink-0 font-semibold text-primary hover:underline" @click="loadReports">
                  重试
                </button>
              </p>

              <div class="space-y-1.5">
                <div
                  v-for="(item, idx) in draft.config.metrics || []"
                  :key="item.id"
                  class="flex items-center justify-between gap-2 rounded-lg border border-gray-200 px-2.5 py-2 dark:border-gray-700"
                >
                  <div class="min-w-0 flex-1">
                    <div class="truncate font-semibold text-gray-800 dark:text-gray-100">{{ item.label || "未命名指标" }}</div>
                    <div class="truncate text-[11px] text-gray-400">
                      {{ resolveReportTitle(item.report_id) }} · {{ formatAggLabel(item.aggregation) }}
                    </div>
                  </div>
                  <button
                    type="button"
                    class="rounded px-1.5 py-0.5 text-[11px] text-red-500 hover:bg-red-50 dark:hover:bg-red-950/40"
                    @click="removeMultiKpi(idx)"
                  >
                    删除
                  </button>
                </div>
              </div>

              <div class="space-y-2 rounded-xl border border-dashed border-gray-200 p-3 dark:border-gray-700">
                <div class="font-semibold text-gray-700 dark:text-gray-200">新增通栏指标项</div>
                <select
                  v-model="newMkReportId"
                  class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs dark:border-gray-700 dark:bg-gray-800"
                  @change="onSelectNewMkReport"
                >
                  <option value="">-- 选择有权限的固化报表 --</option>
                  <option v-for="rpt in reports" :key="rpt.id" :value="rpt.id">
                    {{ rpt.title }}（{{ rpt.data_source }}）
                  </option>
                </select>
                <div class="grid grid-cols-2 gap-2">
                  <input
                    v-model="newMkLabel"
                    type="text"
                    maxlength="40"
                    class="rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs dark:border-gray-700 dark:bg-gray-800"
                    placeholder="展示名称（如：本月签约额）"
                  />
                  <input
                    v-model="newMkUnit"
                    type="text"
                    maxlength="24"
                    class="rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs dark:border-gray-700 dark:bg-gray-800"
                    placeholder="单位（可选，如：万元）"
                  />
                </div>
                <select
                  v-model="newMkAgg"
                  class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs dark:border-gray-700 dark:bg-gray-800"
                >
                  <option value="first">首行（最新 / Top1 / 汇总）</option>
                  <option value="last">末行（时间正序）</option>
                  <option value="sum">全行求和</option>
                  <option value="avg">全行均值</option>
                </select>
                <button
                  type="button"
                  class="rounded-lg bg-gray-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-gray-800 disabled:opacity-40 dark:bg-gray-100 dark:text-gray-900"
                  :disabled="!newMkReportId"
                  @click="appendMultiKpi"
                >
                  + 添加到通栏指标
                </button>
              </div>
            </div>
          </template>

          <!-- 7. 知识库直搜卡 -->
          <template v-else-if="draft.type === 'kb_search'">
            <div class="space-y-1.5">
              <label class="block font-semibold text-gray-700 dark:text-gray-200">每次返回最相关片段数（1~10）</label>
              <input
                v-model.number="draft.config.top_n"
                type="number"
                min="1"
                max="10"
                class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
              />
            </div>
          </template>

          <!-- 8. 场景与指令启动台 -->
          <template v-else-if="draft.type === 'scenario_launcher'">
            <div class="grid grid-cols-2 gap-2.5">
              <div class="space-y-1.5">
                <label class="block font-semibold text-gray-700 dark:text-gray-200">展示范围</label>
                <select
                  v-model="draft.config.mode"
                  class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                >
                  <option value="all">全部（斜杠指令 + 场景模板）</option>
                  <option value="commands">仅快捷斜杠指令</option>
                  <option value="scenarios">仅业务场景模板</option>
                </select>
              </div>
              <div class="space-y-1.5">
                <label class="block font-semibold text-gray-700 dark:text-gray-200">最多展示数量</label>
                <input
                  v-model.number="draft.config.limit"
                  type="number"
                  min="4"
                  max="12"
                  class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                />
              </div>
            </div>
          </template>

          <!-- 9. 收件箱 / 工作空间 / 定时任务 / 异动监控 -->
          <template v-else-if="draft.type === 'inbox_feed' || draft.type === 'workspace_recent' || draft.type === 'task_runner' || draft.type === 'metric_alert'">
            <div v-if="draft.type === 'workspace_recent'" class="space-y-1.5">
              <label class="block font-semibold text-gray-700 dark:text-gray-200">默认展示标签</label>
              <select
                v-model="draft.config.tab"
                class="w-full rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
              >
                <option value="shares">我的在线分享</option>
                <option value="files">个人工作区文件</option>
              </select>
            </div>
            <label v-if="draft.type === 'inbox_feed'" class="flex cursor-pointer items-center gap-2">
              <input v-model="draft.config.unread_only" type="checkbox" class="h-3.5 w-3.5 accent-primary" />
              <span class="text-gray-700 dark:text-gray-300">仅显示未读消息</span>
            </label>
            <div class="space-y-1.5">
              <label class="block font-semibold text-gray-700 dark:text-gray-200">最多展示条数（3~12）</label>
              <input
                v-model.number="draft.config.limit"
                type="number"
                min="3"
                max="12"
                class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
              />
            </div>
          </template>

          <!-- 10. 专注时钟 -->
          <template v-else-if="draft.type === 'focus_countdown'">
            <div class="space-y-1.5">
              <label class="block font-semibold text-gray-700 dark:text-gray-200">单轮专注时长（分钟，5~90）</label>
              <input
                v-model.number="draft.config.focus_minutes"
                type="number"
                min="5"
                max="90"
                class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
              />
            </div>
          </template>

          <!-- 11. 访问申请与审批 -->
          <template v-else-if="draft.type === 'access_requests'">
            <div class="space-y-1.5">
              <label class="block font-semibold text-gray-700 dark:text-gray-200">最多展示条数（3~20）</label>
              <input
                v-model.number="draft.config.limit"
                type="number"
                min="3"
                max="20"
                class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
              />
            </div>
            <p class="text-[11px] leading-relaxed text-gray-500 dark:text-gray-400">
              普通成员只会看到「我提交的」；管理员还会看到「待我审批」，并使用现有审批权限与通知。
            </p>
          </template>

          <!-- 12. 团队空间最近更新 -->
          <template v-else-if="draft.type === 'team_recent'">
            <div class="grid grid-cols-2 gap-2.5">
              <div class="space-y-1.5">
                <label class="block font-semibold text-gray-700 dark:text-gray-200">最多展示条数（3~12）</label>
                <input
                  v-model.number="draft.config.limit"
                  type="number"
                  min="3"
                  max="12"
                  class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                />
              </div>
              <div class="space-y-1.5">
                <label class="block font-semibold text-gray-700 dark:text-gray-200">最近天数（1~30）</label>
                <input
                  v-model.number="draft.config.days"
                  type="number"
                  min="1"
                  max="30"
                  class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
                />
              </div>
            </div>
            <p class="text-[11px] leading-relaxed text-gray-500 dark:text-gray-400">
              只扫描你有权限访问的团队空间；文件数量很多时会标记结果已被截断。
            </p>
          </template>

          <!-- 13. 我的收藏 -->
          <template v-else-if="draft.type === 'favorites'">
            <div class="space-y-1.5">
              <label class="block font-semibold text-gray-700 dark:text-gray-200">每类最多展示条数（3~20）</label>
              <input
                v-model.number="draft.config.limit"
                type="number"
                min="3"
                max="20"
                class="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs dark:border-gray-700 dark:bg-gray-800"
              />
            </div>
            <p class="text-[11px] leading-relaxed text-gray-500 dark:text-gray-400">
              汇总数据门户的报表收藏与知识库收藏；取消收藏仍走原有收藏接口。
            </p>
          </template>

          <p v-if="formError" class="rounded-lg bg-red-50 px-3 py-2 text-xs text-red-600 dark:bg-red-950/40 dark:text-red-300">
            {{ formError }}
          </p>
        </div>

        <div class="flex items-center justify-end gap-2 border-t border-gray-200 bg-gray-50 px-5 py-3 dark:border-gray-800 dark:bg-gray-900/70">
          <button
            type="button"
            :disabled="submitting"
            class="rounded-lg border border-gray-200 bg-white px-3.5 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-40 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
            @click="!submitting && $emit('close')"
          >
            取消
          </button>
          <button
            type="button"
            :disabled="submitting"
            class="rounded-lg bg-primary px-4 py-1.5 text-xs font-semibold text-white transition-opacity hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-60"
            @click="submit"
          >
            {{
              submitting
                ? "正在创建私密实时分享…"
                : isNew
                  ? "添加到工作台"
                  : "应用配置"
            }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue"
import Switch from "@/components/Switch.vue"
import axios from "@/utils/axios"
import { createFileShare, listFileShares, type FileShareItem } from "@/api/fileShare"
import { listTeamSpaces, type TeamSpace } from "@/api/fsTeam"
import { isTeamRootEntry } from "@/utils/workspaceTeamRoot"
import { isSafeWorkbenchQuickLinkUrl } from "@/utils/workbenchFavoriteLinks"
import {
  hasRawAuthorityAtSign,
  hasUnsafeUrlPath,
  isInternalShareUrl,
  isSameSiteNonShareUrl,
  isValidShareId,
} from "@/utils/workbenchUrl"
import {
  WORKBENCH_MAX_MULTI_KPI,
  WORKBENCH_MAX_QUICK_LINKS,
  WORKBENCH_SPAN_OPTIONS,
} from "@/constants/workbenchCatalog"
import type {
  WorkbenchPersonalResource,
  WorkbenchReportMetricSnapshot,
  WorkbenchWidget,
} from "@/types/workbench"

interface SavedReportOption {
  id: string
  title: string
  data_source: string
}

interface WorkspaceFsEntry {
  name: string
  path: string
  is_dir: boolean
  size?: number
  mtime?: number
  ref?: string | null
}

interface WorkspaceBreadcrumb {
  key: string
  label: string
  ref?: string | null
  path?: string
}

interface SelectedWorkspaceTarget {
  name: string
  path: string
  is_dir: boolean
  ref: string
  scope: "personal" | "team"
  teamSpaceId: string | null
  relPath: string
  displayPath: string
}

const props = defineProps<{
  visible: boolean
  widget: WorkbenchWidget | null
  isNew?: boolean
  availableResources: WorkbenchPersonalResource[]
  reportMetrics: Record<string, WorkbenchReportMetricSnapshot>
}>()

const emit = defineEmits<{
  (e: "close"): void
  (e: "save", widget: WorkbenchWidget): void
  (e: "prefetch-report", reportId: string): void
}>()

const draft = ref<WorkbenchWidget | null>(null)
const formError = ref("")
const submitting = ref(false)

/** 后端只存显式 true；关闭时删除字段，避免把 false 当成一次真实修改写进草稿/撤销栈。 */
function setHideHeader(enabled: boolean) {
  if (!draft.value) return
  if (enabled) draft.value.hide_header = true
  else delete draft.value.hide_header
}

const reports = ref<SavedReportOption[]>([])
const reportsLoading = ref(false)
const reportsLoadFailed = ref(false)
const shares = ref<FileShareItem[]>([])
const sharesLoading = ref(false)
const sharesLoadFailed = ref(false)
const shareDropdownOpen = ref(false)
const shareSearchQuery = ref("")
const shareDropdownRef = ref<HTMLElement | null>(null)

// 嵌入网页来源 Tab：workspace（直选工作空间文件/目录）| share（已有分享）| url（自定义外链）
const embedSourceTab = ref<"workspace" | "share" | "url">("share")
const wsScope = ref<"personal" | "team">("personal")
const wsTeamSpaces = ref<TeamSpace[]>([])
const wsActiveTeamSpace = ref<TeamSpace | null>(null)
const wsBreadcrumbs = ref<WorkspaceBreadcrumb[]>([])
const wsItems = ref<WorkspaceFsEntry[]>([])
const wsLoading = ref(false)
const wsLoadError = ref("")
const wsFilterQuery = ref("")
const selectedWsTarget = ref<SelectedWorkspaceTarget | null>(null)
let wsLoadSeq = 0
let wsTeamSpacesLoadSeq = 0
let submitSeq = 0
let sharesLoadSeq = 0
let reportsLoadSeq = 0
let sharesLoadPromise: Promise<void> = Promise.resolve()

const enabledTeamSpaces = computed(() =>
  wsTeamSpaces.value.filter((space) => space.status !== 0),
)

const filteredTeamSpaces = computed(() => {
  const kw = wsFilterQuery.value.trim().toLowerCase()
  if (!kw) return enabledTeamSpaces.value
  return enabledTeamSpaces.value.filter((s) => s.name.toLowerCase().includes(kw))
})

const filteredWsItems = computed(() => {
  const kw = wsFilterQuery.value.trim().toLowerCase()
  const visible = wsItems.value.filter(
    (entry) => !isTeamRootEntry(entry) && !entry.name.startsWith("."),
  )
  const sorted = [...visible].sort(
    (a, b) => Number(b.is_dir) - Number(a.is_dir) || a.name.localeCompare(b.name, "zh-CN"),
  )
  if (!kw) return sorted
  return sorted.filter((entry) => entry.name.toLowerCase().includes(kw))
})

const matchedExistingLiveShare = computed(() => {
  const target = selectedWsTarget.value
  if (!target || !target.relPath) return null
  const normTargetRel = target.relPath.replace(/^\/+|\/+$/g, "")
  return (
    activeShares.value.find((item) => {
      if (item.content_mode !== "live") return false
      const itemScope = item.source_scope === "team" ? "team" : "personal"
      if (itemScope !== target.scope) return false
      if (itemScope === "team" && String(item.team_space_id || "") !== String(target.teamSpaceId || "")) {
        return false
      }
      const itemRel = (item.rel_path || "").replace(/\\/g, "/").replace(/^\/+|\/+$/g, "")
      return itemRel === normTargetRel
    }) || null
  )
})

const promptsText = ref("")
const newLinkName = ref("")
const newLinkUrl = ref("")
const newLinkSub = ref("")
const newMkReportId = ref("")
const newMkLabel = ref("")
const newMkUnit = ref("")
const newMkAgg = ref<"first" | "last" | "sum" | "avg">("first")
const lastAutoTitle = ref("")

const activeShares = computed(() => shares.value.filter((item) => item.status === "active"))

const selectedShareItem = computed(() => {
  const sid = draft.value?.config?.share_id
  if (!sid) return null
  return activeShares.value.find((item) => item.share_id === sid) || null
})

const filteredActiveShares = computed(() => {
  const kw = shareSearchQuery.value.trim().toLowerCase()
  if (!kw) return activeShares.value
  return activeShares.value.filter((item) => {
    const haystack = [
      item.file_name,
      item.rel_path || "",
      item.share_id,
      item.source_scope === "team" ? "团队空间" : "个人工作区",
      item.share_kind === "directory" ? "目录整站" : "单文件",
      item.content_mode === "live" ? "实时" : "快照",
    ]
      .join(" ")
      .toLowerCase()
    return haystack.includes(kw)
  })
})

function formatShareFolder(item: FileShareItem): string {
  const normalized = (item.rel_path || "").replace(/\\/g, "/").replace(/^\/+|\/+$/g, "")
  if (!normalized) return "工作区根目录"
  if (item.share_kind === "directory") {
    return normalized
  }
  const lastSlash = normalized.lastIndexOf("/")
  if (lastSlash === -1) return "工作区根目录"
  return normalized.slice(0, lastSlash)
}

function formatShareFolderTooltip(item: FileShareItem): string {
  const scopeLabel = item.source_scope === "team" ? "团队空间" : "个人工作区"
  const rel = (item.rel_path || "").replace(/\\/g, "/").replace(/^\/+|\/+$/g, "")
  return rel ? `${scopeLabel} / ${rel}` : `${scopeLabel} / ${item.file_name}`
}

function formatShareDateTime(raw: string | null | undefined): string {
  if (!raw) return "未知时间"
  const d = new Date(raw)
  if (Number.isNaN(d.getTime())) return "未知时间"
  const pad = (n: number) => String(n).padStart(2, "0")
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function formatShareExpiry(raw: string | null | undefined): string {
  if (!raw) return "永久有效"
  const d = new Date(raw)
  if (Number.isNaN(d.getTime())) return "有效期未知"
  const pad = (n: number) => String(n).padStart(2, "0")
  const nowYear = new Date().getFullYear()
  const datePart =
    d.getFullYear() !== nowYear
      ? `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
      : `${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
  return `截止 ${datePart} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function toggleShareDropdown() {
  shareDropdownOpen.value = !shareDropdownOpen.value
  if (shareDropdownOpen.value) {
    shareSearchQuery.value = ""
    if (!shares.value.length && !sharesLoading.value) {
      void loadShares()
    }
  }
}

function selectShareItem(item: FileShareItem) {
  if (!draft.value) return
  draft.value.config.share_id = item.share_id
  draft.value.config.share_name = item.file_name
  draft.value.config.share_kind = item.share_kind || "file"
  draft.value.config.content_mode = item.content_mode || "snapshot"
  if (shouldAutoSyncTitle(draft.value.title, ["实时分享看板", "嵌入分享网页"])) {
    draft.value.title = item.file_name
  }
  lastAutoTitle.value = item.file_name
  shareDropdownOpen.value = false
  shareSearchQuery.value = ""
}

function clearSelectedShare() {
  if (!draft.value) return
  draft.value.config.share_id = ""
  draft.value.config.share_name = ""
  shareDropdownOpen.value = false
  shareSearchQuery.value = ""
}

function switchEmbedSourceTab(tab: "workspace" | "share" | "url") {
  embedSourceTab.value = tab
  shareDropdownOpen.value = false
  formError.value = ""
  if (!draft.value) return
  draft.value.config.source_mode = tab === "url" ? "url" : "share"
  if (tab === "workspace") {
    void ensureWsLoaded()
  }
}

async function loadWsTeamSpaces() {
  const seq = ++wsTeamSpacesLoadSeq
  try {
    const spaces = await listTeamSpaces()
    if (seq !== wsTeamSpacesLoadSeq) return
    wsTeamSpaces.value = spaces
  } catch {
    if (seq !== wsTeamSpacesLoadSeq) return
    wsTeamSpaces.value = []
  }
}

async function fetchWsDirectory(params: Record<string, string>) {
  const seq = ++wsLoadSeq
  wsLoading.value = true
  wsLoadError.value = ""
  try {
    const res = await axios.get("/api/v1/chat/fs/list", { params })
    if (seq !== wsLoadSeq) return
    const items = res.data?.data?.items
    wsItems.value = Array.isArray(items) ? (items as WorkspaceFsEntry[]) : []
  } catch (err: any) {
    if (seq !== wsLoadSeq) return
    wsItems.value = []
    wsLoadError.value = err?.response?.data?.detail || "目录读取失败，请稍后重试"
  } finally {
    if (seq === wsLoadSeq) {
      wsLoading.value = false
    }
  }
}

async function ensureWsLoaded() {
  void loadWsTeamSpaces()
  if (wsScope.value === "personal" && !wsBreadcrumbs.value.length && !wsItems.value.length && !wsLoading.value) {
    await fetchWsDirectory({ ref: "mine", prefer: "user_root" })
  }
}

function switchWsScope(scope: "personal" | "team") {
  if (wsScope.value === scope) return
  wsScope.value = scope
  wsBreadcrumbs.value = []
  wsActiveTeamSpace.value = null
  wsFilterQuery.value = ""
  wsLoadError.value = ""
  if (scope === "personal") {
    void fetchWsDirectory({ ref: "mine", prefer: "user_root" })
  } else {
    wsLoadSeq += 1
    wsLoading.value = false
    wsLoadError.value = ""
    wsItems.value = []
    void loadWsTeamSpaces()
  }
}

function enterWsTeamSpace(space: TeamSpace) {
  wsActiveTeamSpace.value = space
  wsFilterQuery.value = ""
  const rootRef = `team/${space.id}`
  wsBreadcrumbs.value = [{ key: rootRef, label: space.name, ref: rootRef }]
  void fetchWsDirectory({ ref: rootRef })
}

function enterWsDirectory(entry: WorkspaceFsEntry) {
  wsFilterQuery.value = ""
  const crumb: WorkspaceBreadcrumb = {
    key: entry.ref || entry.path,
    label: entry.name,
    ref: entry.ref,
    path: entry.path,
  }
  wsBreadcrumbs.value = [...wsBreadcrumbs.value, crumb]
  void fetchWsDirectory(entry.ref ? { ref: entry.ref } : { path: entry.path })
}

function navigateWsBreadcrumb(index: number) {
  wsFilterQuery.value = ""
  if (index < 0) {
    wsBreadcrumbs.value = []
    if (wsScope.value === "team") {
      wsLoadSeq += 1
      wsLoading.value = false
      wsLoadError.value = ""
      wsActiveTeamSpace.value = null
      wsItems.value = []
      return
    }
    void fetchWsDirectory({ ref: "mine", prefer: "user_root" })
    return
  }
  const target = wsBreadcrumbs.value[index]
  if (!target) return
  wsBreadcrumbs.value = wsBreadcrumbs.value.slice(0, index + 1)
  void fetchWsDirectory(target.ref ? { ref: target.ref } : { path: target.path || "" })
}

function refreshWsCurrentDir() {
  if (wsScope.value === "team" && !wsActiveTeamSpace.value) {
    wsTeamSpaces.value = []
    void loadWsTeamSpaces()
    return
  }
  const last = wsBreadcrumbs.value[wsBreadcrumbs.value.length - 1]
  if (!last) {
    void fetchWsDirectory({ ref: "mine", prefer: "user_root" })
    return
  }
  void fetchWsDirectory(last.ref ? { ref: last.ref } : { path: last.path || "" })
}

function parseRefToRelative(
  entry: WorkspaceFsEntry,
): { scope: "personal" | "team"; teamSpaceId: string | null; relPath: string } {
  const rawRef = String(entry.ref || "").replace(/\\/g, "/").replace(/^\/+|\/+$/g, "")
  if (rawRef.startsWith("mine/")) {
    return { scope: "personal", teamSpaceId: null, relPath: rawRef.slice(5) }
  }
  if (rawRef.startsWith("team/")) {
    const parts = rawRef.split("/")
    const spaceId = parts[1] || wsActiveTeamSpace.value?.id || null
    return { scope: "team", teamSpaceId: spaceId, relPath: parts.slice(2).join("/") }
  }
  const crumbSegments = wsBreadcrumbs.value
    .slice(wsScope.value === "team" ? 1 : 0)
    .map((c) => c.label)
  const fallbackRel = [...crumbSegments, entry.name].join("/")
  return {
    scope: wsScope.value,
    teamSpaceId: wsScope.value === "team" ? wsActiveTeamSpace.value?.id || null : null,
    relPath: fallbackRel,
  }
}

function pickWsTarget(entry: WorkspaceFsEntry) {
  const parsed = parseRefToRelative(entry)
  const scopePrefix =
    parsed.scope === "team"
      ? `团队空间 / ${wsActiveTeamSpace.value?.name || "团队"}`
      : "个人工作区"
  selectedWsTarget.value = {
    name: entry.name,
    path: entry.path,
    is_dir: entry.is_dir,
    ref: entry.ref || "",
    scope: parsed.scope,
    teamSpaceId: parsed.teamSpaceId,
    relPath: parsed.relPath,
    displayPath: `${scopePrefix} / ${parsed.relPath || entry.name}`,
  }
  formError.value = ""
  if (draft.value && shouldAutoSyncTitle(draft.value.title, ["实时分享看板", "嵌入分享网页"])) {
    draft.value.title = entry.name
    lastAutoTitle.value = entry.name
  }
}

function wsFileExtBadge(name: string): string {
  const idx = name.lastIndexOf(".")
  if (idx <= 0 || idx === name.length - 1) return ""
  const ext = name.slice(idx + 1).toLowerCase()
  if (ext.length > 5) return ""
  return ext
}

function wsFileExtBadgeClass(name: string): string {
  const ext = wsFileExtBadge(name)
  if (ext === "html" || ext === "htm") {
    return "bg-violet-50 text-violet-700 dark:bg-violet-500/15 dark:text-violet-300"
  }
  if (ext === "pdf") {
    return "bg-rose-50 text-rose-600 dark:bg-rose-500/15 dark:text-rose-300"
  }
  if (ext === "md" || ext === "txt") {
    return "bg-blue-50 text-blue-600 dark:bg-blue-500/15 dark:text-blue-300"
  }
  if (["png", "jpg", "jpeg", "svg", "webp", "gif"].includes(ext)) {
    return "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300"
  }
  return "bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400"
}

function formatWsSize(bytes?: number): string {
  if (!bytes || bytes <= 0) return "0 B"
  const units = ["B", "KB", "MB", "GB"]
  let val = bytes
  let idx = 0
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024
    idx += 1
  }
  return `${val >= 10 || idx === 0 ? Math.round(val) : val.toFixed(1)} ${units[idx]}`
}

function formatWsMtime(sec?: number): string {
  if (!sec || !Number.isFinite(sec)) return ""
  const d = new Date(sec * 1000)
  if (Number.isNaN(d.getTime())) return ""
  const pad = (n: number) => String(n).padStart(2, "0")
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

const availableColumns = computed(() => {
  const rid = draft.value?.config?.report_id
  if (!rid) return []
  return props.reportMetrics[rid]?.columns || []
})

async function loadReports() {
  const seq = ++reportsLoadSeq
  reportsLoading.value = true
  reportsLoadFailed.value = false
  try {
    const res = await axios.get("/api/portal/saved-reports", { params: { scope: "all" } })
    if (seq !== reportsLoadSeq) return
    reports.value = (res.data?.data || []) as SavedReportOption[]
  } catch {
    if (seq !== reportsLoadSeq) return
    reportsLoadFailed.value = true
  } finally {
    if (seq === reportsLoadSeq) reportsLoading.value = false
  }
}

async function loadShares() {
  const seq = ++sharesLoadSeq
  sharesLoading.value = true
  sharesLoadFailed.value = false
  const currentPromise = (async () => {
    try {
      const res = await listFileShares({ include_revoked: false })
      if (seq !== sharesLoadSeq) return
      shares.value = res.items || []
    } catch {
      if (seq !== sharesLoadSeq) return
      sharesLoadFailed.value = true
    } finally {
      if (seq === sharesLoadSeq) sharesLoading.value = false
    }
  })()
  sharesLoadPromise = currentPromise
  await currentPromise
}

watch(
  () => [props.visible, props.widget] as const,
  ([visible, widget]) => {
    submitSeq += 1
    formError.value = ""
    submitting.value = false
    shareDropdownOpen.value = false
    shareSearchQuery.value = ""
    sharesLoadFailed.value = false
    reportsLoadFailed.value = false
    selectedWsTarget.value = null
    wsScope.value = "personal"
    wsActiveTeamSpace.value = null
    wsBreadcrumbs.value = []
    wsItems.value = []
    wsFilterQuery.value = ""
    wsLoadError.value = ""
    wsLoadSeq += 1
    wsTeamSpacesLoadSeq += 1
    wsLoading.value = false
    if (!visible || !widget) {
      sharesLoadSeq += 1
      sharesLoading.value = false
      reportsLoadSeq += 1
      reportsLoading.value = false
      draft.value = null
      return
    }
    const copy: WorkbenchWidget = JSON.parse(JSON.stringify(widget))
    copy.config = copy.config || {}
    if (copy.hide_header !== true) delete copy.hide_header
    lastAutoTitle.value = copy.config.share_name || copy.config.report_title || ""
    if (copy.type === "embed_web") {
      copy.config.source_mode = copy.config.source_mode || (copy.config.share_id ? "share" : "url")
      copy.config.height = copy.config.height || "md"
      if (copy.config.clean_embed === undefined) copy.config.clean_embed = true
      if (copy.config.source_mode === "url" && copy.config.url) {
        embedSourceTab.value = "url"
      } else if (copy.config.share_id) {
        embedSourceTab.value = "share"
      } else {
        embedSourceTab.value = "workspace"
        copy.config.source_mode = "share"
      }
      void loadShares()
      if (embedSourceTab.value === "workspace") {
        void ensureWsLoaded()
      }
    } else if (copy.type === "kpi" || copy.type === "report_chart" || copy.type === "multi_kpi") {
      if (copy.type === "kpi" && !copy.config.aggregation) {
        copy.config.aggregation = "first"
      }
      if (copy.type === "multi_kpi") {
        copy.config.metrics = copy.config.metrics || []
        newMkReportId.value = ""
        newMkLabel.value = ""
        newMkUnit.value = ""
        newMkAgg.value = "first"
      }
      void loadReports()
      if (copy.config.report_id) emit("prefetch-report", copy.config.report_id)
    } else if (copy.type === "quick_ask") {
      if (copy.config.show_input === undefined) copy.config.show_input = true
      promptsText.value = (copy.config.prompts || []).join("\n")
    } else if (copy.type === "quick_links") {
      copy.config.links = copy.config.links || []
      newLinkName.value = ""
      newLinkUrl.value = ""
      newLinkSub.value = ""
    }
    draft.value = copy
  },
  { immediate: true },
)

function shouldAutoSyncTitle(currentTitle: string, defaults: string[]): boolean {
  const trimmed = currentTitle.trim()
  if (!trimmed) return true
  if (lastAutoTitle.value && trimmed === lastAutoTitle.value) return true
  return defaults.some((d) => trimmed === d || trimmed.startsWith(d))
}

function onSelectReport() {
  if (!draft.value) return
  const rid = draft.value.config.report_id
  // 切换报表时清空上一张表的列绑定，避免残留失效列名
  draft.value.config.value_column = ""
  draft.value.config.label_column = ""
  if (!rid) return
  const found = reports.value.find((r) => r.id === rid)
  if (found) {
    draft.value.config.report_title = found.title
    if (shouldAutoSyncTitle(draft.value.title, ["核心", "报表趋势概览", "固化报表"])) {
      draft.value.title = found.title
    }
    lastAutoTitle.value = found.title
  }
  emit("prefetch-report", rid)
}

function isResourceChecked(key: string): boolean {
  const keys = draft.value?.config?.visible_keys
  if (!keys || !keys.length) return true
  return keys.includes(key)
}

function toggleResourceKey(key: string, event?: Event) {
  if (!draft.value) return
  const current = draft.value.config.visible_keys?.length
    ? [...draft.value.config.visible_keys]
    : props.availableResources.map((r) => r.key)
  const exists = current.includes(key)
  const next = exists ? current.filter((k) => k !== key) : [...current, key]
  if (!next.length) {
    // 至少保留一项：此刻 vdom 重建时 checkbox 的 DOM 已先行取消勾选，需手动还原，
    // 否则响应式数据没变、DOM 却被浏览器改了，后续勾选会出现反向状态。
    if (event?.target instanceof HTMLInputElement) event.target.checked = true
    return
  }
  draft.value.config.visible_keys = next
}

function appendQuickLink(): boolean {
  if (!draft.value) return false
  const name = newLinkName.value.trim()
  const url = newLinkUrl.value.trim()
  if (!name || !url) return false
  const links = [...(draft.value.config.links || [])]
  if (links.length >= WORKBENCH_MAX_QUICK_LINKS) {
    formError.value = `单个快捷入口卡片最多添加 ${WORKBENCH_MAX_QUICK_LINKS} 条链接`
    return false
  }
  if (!isSafeWorkbenchQuickLinkUrl(url)) {
    formError.value =
      "快捷入口仅支持 2048 字符以内的站内路径（/dashboard/...、/s/...）或不含账号密码的 https:// / http:// 地址"
    return false
  }
  formError.value = ""
  links.push({
    id: `lk-${Date.now().toString(36)}`,
    name,
    subtitle: newLinkSub.value.trim(),
    url,
    icon: "link",
    open_in_new_tab: /^https?:\/\//i.test(url),
  })
  draft.value.config.links = links
  newLinkName.value = ""
  newLinkUrl.value = ""
  newLinkSub.value = ""
  return true
}

function removeQuickLink(index: number) {
  if (!draft.value?.config.links) return
  draft.value.config.links = draft.value.config.links.filter((_, idx) => idx !== index)
}

function onSelectNewMkReport() {
  const found = reports.value.find((r) => r.id === newMkReportId.value)
  if (found && !newMkLabel.value.trim()) {
    newMkLabel.value = found.title
  }
}

function appendMultiKpi(): boolean {
  if (!draft.value || !newMkReportId.value) return false
  const metrics = [...(draft.value.config.metrics || [])]
  if (metrics.length >= WORKBENCH_MAX_MULTI_KPI) {
    formError.value = `多指标通栏卡片最多绑定 ${WORKBENCH_MAX_MULTI_KPI} 个指标`
    return false
  }
  const found = reports.value.find((r) => r.id === newMkReportId.value)
  metrics.push({
    id: `mk-${Date.now().toString(36)}`,
    label: newMkLabel.value.trim() || found?.title || "业务指标",
    report_id: newMkReportId.value,
    aggregation: newMkAgg.value,
    unit: newMkUnit.value.trim(),
  })
  draft.value.config.metrics = metrics
  emit("prefetch-report", newMkReportId.value)
  newMkReportId.value = ""
  newMkLabel.value = ""
  newMkUnit.value = ""
  newMkAgg.value = "first"
  formError.value = ""
  return true
}

function resolveReportTitle(reportId?: string): string {
  if (!reportId) return "未选择报表"
  const found = reports.value.find((r) => r.id === reportId)
  if (found?.title) return found.title
  const snapTitle = props.reportMetrics[reportId]?.title
  return snapTitle || `报表 ${reportId.slice(0, 8)}`
}

function formatAggLabel(agg?: string): string {
  switch (agg) {
    case "last":
      return "末行"
    case "sum":
      return "求和"
    case "avg":
      return "均值"
    default:
      return "首行"
  }
}

function removeMultiKpi(index: number) {
  if (!draft.value?.config.metrics) return
  draft.value.config.metrics = draft.value.config.metrics.filter((_, idx) => idx !== index)
}

function normalizeBoundedInt(raw: unknown, fallback: number, min: number, max: number): number {
  if (raw === "" || raw === null || raw === undefined || typeof raw === "boolean") {
    return fallback
  }
  const n = Number(raw)
  return Number.isFinite(n) ? Math.max(min, Math.min(max, Math.round(n))) : fallback
}

async function submit() {
  if (!draft.value || submitting.value) return
  const targetDraft = draft.value
  const requestSeq = ++submitSeq
  const startEmbedTab = targetDraft.type === "embed_web" ? embedSourceTab.value : null
  formError.value = ""
  const stillCurrent = () =>
    props.visible &&
    draft.value === targetDraft &&
    requestSeq === submitSeq &&
    (startEmbedTab === null || embedSourceTab.value === startEmbedTab)

  if (targetDraft.type === "embed_web") {
    if (embedSourceTab.value === "url") {
      targetDraft.config.source_mode = "url"
      const rawUrl = (targetDraft.config.url || "").trim()
      targetDraft.config.url = rawUrl
      if (!rawUrl) {
        formError.value = "请输入要嵌入的网页地址"
        return
      }
      if (rawUrl.length > 2048) {
        formError.value = "嵌入网页地址长度不能超过 2048 个字符"
        return
      }
      if (hasUnsafeUrlPath(rawUrl)) {
        formError.value = "链接地址不能包含 .. 路径段或反斜杠"
        return
      }
      if (!/^(\/s\/|\/share\/|https?:\/\/)/i.test(rawUrl)) {
        formError.value = "嵌入网页仅支持 https://、http:// 或站内 /s/ 分享路径"
        return
      }
      if (rawUrl.startsWith("/") && !isInternalShareUrl(rawUrl, window.location.origin)) {
        formError.value = "站内路径仅支持 /s/ 或 /share/ 分享链接"
        return
      }
      if (/^https?:\/\//i.test(rawUrl)) {
        if (hasRawAuthorityAtSign(rawUrl)) {
          formError.value = "外部网页地址不能包含账号密码或 @"
          return
        }
        try {
          const parsed = new URL(rawUrl)
          if (!parsed.hostname) {
            formError.value = "请输入格式正确的网页地址"
            return
          }
          if (parsed.username || parsed.password) {
            formError.value = "外部网页地址不能包含账号密码或 @"
            return
          }
          if (isSameSiteNonShareUrl(rawUrl, window.location.origin)) {
            formError.value = "为避免页面循环嵌套，本站域名下仅支持嵌入 /s/ 分享链接"
            return
          }
        } catch {
          formError.value = "请输入格式正确的网页地址"
          return
        }
      }
      targetDraft.config.share_id = ""
      targetDraft.config.share_name = ""
      targetDraft.config.share_kind = ""
      targetDraft.config.content_mode = ""
    } else if (embedSourceTab.value === "workspace") {
      targetDraft.config.source_mode = "share"
      targetDraft.config.url = ""
      const wsTarget = selectedWsTarget.value
      if (!wsTarget) {
        formError.value = "请先选择一个工作空间文件或目录，或切换到「已有分享链接」"
        return
      }
      submitting.value = true
      try {
        // 还在拉分享列表时不能判定「没有已存在的实时分享」，否则会重复创建。
        while (sharesLoading.value) {
          await sharesLoadPromise
          if (!stillCurrent()) return
        }
        if (sharesLoadFailed.value) {
          formError.value = "分享列表加载失败，请刷新后重试，避免重复创建分享"
          return
        }
        if (selectedWsTarget.value !== wsTarget) {
          formError.value = "已选择的文件或目录发生变化，请重新确认"
          return
        }
        const existing = matchedExistingLiveShare.value
        if (existing) {
          targetDraft.config.share_id = existing.share_id
          targetDraft.config.share_name = existing.file_name
          targetDraft.config.share_kind = existing.share_kind || (wsTarget.is_dir ? "directory" : "file")
          targetDraft.config.content_mode = existing.content_mode || "live"
        } else {
          const created = await createFileShare({
            path: wsTarget.path,
            access_mode: "secret",
            content_mode: "live",
            expiry: { mode: "permanent" },
            watermark_enabled: false,
          })
          if (!stillCurrent() || selectedWsTarget.value !== wsTarget) return
          shares.value = [created, ...shares.value.filter((s) => s.share_id !== created.share_id)]
          targetDraft.config.share_id = created.share_id
          targetDraft.config.share_name = created.file_name || wsTarget.name
          targetDraft.config.share_kind = created.share_kind || (wsTarget.is_dir ? "directory" : "file")
          targetDraft.config.content_mode = created.content_mode || "live"
        }
      } catch (err: any) {
        if (stillCurrent()) {
          formError.value =
            err?.response?.data?.detail || "自动创建实时分享失败，请确认该文件或目录允许分享"
        }
        return
      } finally {
        if (requestSeq === submitSeq) submitting.value = false
      }
    } else {
      targetDraft.config.source_mode = "share"
      targetDraft.config.url = ""
      if (!targetDraft.config.share_id) {
        formError.value = "请选择一条已有的文件或目录分享链接，或切换到其他来源"
        return
      }
      const shareId = String(targetDraft.config.share_id).trim()
      if (!isValidShareId(shareId)) {
        formError.value = "分享 ID 格式无效，请重新选择分享链接"
        return
      }
      targetDraft.config.share_id = shareId
    }
  }

  if (targetDraft.type === "kpi") {
    const rawTarget = targetDraft.config.target_value as unknown
    if (rawTarget === "" || rawTarget === null || rawTarget === undefined) {
      targetDraft.config.target_value = null
    } else {
      const num = Number(rawTarget)
      targetDraft.config.target_value = Number.isFinite(num) && num > 0 ? num : null
    }
  }

  if (targetDraft.type === "report_chart") {
    targetDraft.config.max_items = normalizeBoundedInt(targetDraft.config.max_items, 7, 3, 15)
  }

  if (targetDraft.type === "quick_ask") {
    targetDraft.config.prompts = promptsText.value
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean)
      .slice(0, 8)
  }

  if (targetDraft.type === "quick_links") {
    const hasName = Boolean(newLinkName.value.trim())
    const hasUrl = Boolean(newLinkUrl.value.trim())
    if (hasName && hasUrl) {
      // 用户填完名称与地址直接点「应用配置」时自动并入，不丢弃输入
      if (!appendQuickLink()) return
    } else if (hasName || hasUrl) {
      formError.value = "请补全快捷入口的名称和地址，或清空后再保存"
      return
    }
  }

  if (targetDraft.type === "multi_kpi" && newMkReportId.value) {
    if (!appendMultiKpi()) return
  }

  if (targetDraft.type === "kb_search") {
    targetDraft.config.top_n = normalizeBoundedInt(targetDraft.config.top_n, 4, 1, 10)
  } else if (targetDraft.type === "scenario_launcher") {
    targetDraft.config.limit = normalizeBoundedInt(targetDraft.config.limit, 6, 4, 12)
  } else if (
    targetDraft.type === "inbox_feed" ||
    targetDraft.type === "workspace_recent" ||
    targetDraft.type === "task_runner" ||
    targetDraft.type === "metric_alert"
  ) {
    const fallback = targetDraft.type === "inbox_feed" ? 6 : 5
    targetDraft.config.limit = normalizeBoundedInt(targetDraft.config.limit, fallback, 3, 12)
  } else if (targetDraft.type === "focus_countdown") {
    targetDraft.config.focus_minutes = normalizeBoundedInt(targetDraft.config.focus_minutes, 25, 5, 90)
  } else if (targetDraft.type === "access_requests" || targetDraft.type === "favorites") {
    const fallback = targetDraft.type === "access_requests" ? 5 : 6
    targetDraft.config.limit = normalizeBoundedInt(targetDraft.config.limit, fallback, 3, 20)
  } else if (targetDraft.type === "team_recent") {
    targetDraft.config.limit = normalizeBoundedInt(targetDraft.config.limit, 8, 3, 12)
    targetDraft.config.days = normalizeBoundedInt(targetDraft.config.days, 7, 1, 30)
  }

  if (!stillCurrent()) return
  emit("save", targetDraft)
}

function onDrawerKeydown(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) return
  if (event.key === "Escape" && props.visible) {
    if (submitting.value) return
    if (shareDropdownOpen.value) {
      event.stopPropagation()
      shareDropdownOpen.value = false
      return
    }
    emit("close")
  }
}

function onDocumentClick(event: MouseEvent) {
  if (!shareDropdownOpen.value) return
  const root = shareDropdownRef.value
  if (root && event.target instanceof Node && !root.contains(event.target)) {
    shareDropdownOpen.value = false
  }
}

onMounted(() => {
  window.addEventListener("keydown", onDrawerKeydown)
  document.addEventListener("mousedown", onDocumentClick)
})
onBeforeUnmount(() => {
  window.removeEventListener("keydown", onDrawerKeydown)
  document.removeEventListener("mousedown", onDocumentClick)
})
</script>
