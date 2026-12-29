<template>
  <Teleport to="body">
    <div
      v-if="visible"
      data-testid="workbench-new-view-modal"
      class="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-3 sm:p-5 backdrop-blur-[2px]"
      @click.self="$emit('close')"
    >
      <div
        class="flex max-h-[90vh] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-2xl dark:border-gray-800 dark:bg-gray-900"
        role="dialog"
        aria-modal="true"
        aria-label="新建工作台视图并预览模板"
      >
        <!-- 顶栏 -->
        <div class="flex items-start justify-between gap-3 border-b border-gray-200 px-5 py-4 dark:border-gray-800">
          <div>
            <h3 class="text-base font-bold text-gray-900 dark:text-gray-100">
              新建工作台视图 · 选择模板
            </h3>
            <p class="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
              左侧切换系统模板或我的模板，右侧即时预览 12 栏卡片排布效果；创建后随时可自由增删与拖拽调整
            </p>
          </div>
          <button
            type="button"
            class="rounded-lg p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-800 dark:hover:text-gray-200"
            aria-label="关闭模板选择弹窗"
            @click="$emit('close')"
          >
            <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </div>

        <!-- 主体：左选模板 / 右看 12 栏实时预览 -->
        <div class="flex min-h-0 flex-1 flex-col overflow-hidden lg:flex-row">
          <!-- 左侧模板列表 -->
          <div class="flex w-full shrink-0 flex-col border-b border-gray-200 bg-gray-50/60 dark:border-gray-800 dark:bg-gray-950/40 lg:w-[340px] lg:border-b-0 lg:border-r">
            <!-- 模板来源：系统模板 / 我的模板 -->
            <div class="flex gap-1 border-b border-gray-200/80 px-4 pt-3 dark:border-gray-800">
              <button
                type="button"
                data-testid="template-source-system"
                class="rounded-t-lg border-b-2 px-2.5 py-1.5 text-[11.5px] font-semibold transition-colors"
                :class="
                  templateSource === 'system'
                    ? 'border-primary text-primary'
                    : 'border-transparent text-gray-500 hover:text-gray-800 dark:text-gray-400 dark:hover:text-gray-200'
                "
                @click="selectTemplateSource('system')"
              >
                系统模板
              </button>
              <button
                type="button"
                data-testid="template-source-mine"
                class="rounded-t-lg border-b-2 px-2.5 py-1.5 text-[11.5px] font-semibold transition-colors"
                :class="
                  templateSource === 'mine'
                    ? 'border-primary text-primary'
                    : 'border-transparent text-gray-500 hover:text-gray-800 dark:text-gray-400 dark:hover:text-gray-200'
                "
                @click="selectTemplateSource('mine')"
              >
                我的模板
                <span class="ml-1 rounded-full bg-gray-100 px-1.5 py-0.5 text-[10px] tabular-nums text-gray-500 dark:bg-gray-800 dark:text-gray-400">
                  {{ availableMyTemplates.length }}
                </span>
              </button>
            </div>

            <!-- 分类筛选 -->
            <div
              v-if="templateSource === 'system'"
              class="flex flex-wrap gap-1.5 border-b border-gray-200/80 px-4 py-3 dark:border-gray-800"
            >
              <button
                v-for="cat in CATEGORY_TABS"
                :key="cat.key"
                type="button"
                class="rounded-full px-2.5 py-1 text-[11px] font-medium transition-colors"
                :class="
                  activeCategory === cat.key
                    ? 'bg-gray-900 text-white dark:bg-primary dark:text-white'
                    : 'bg-white text-gray-600 ring-1 ring-gray-200 hover:text-gray-900 dark:bg-gray-800 dark:text-gray-300 dark:ring-gray-700'
                "
                @click="selectCategory(cat.key)"
              >
                {{ cat.label }}
              </button>
            </div>

            <!-- 模板卡片滚动列 -->
            <div class="max-h-56 space-y-2 overflow-y-auto p-3 lg:max-h-none lg:flex-1">
              <template v-if="templateSource === 'system'">
                <button
                  v-for="opt in filteredPresets"
                  :key="opt.key"
                  type="button"
                  :data-testid="`preset-option-${opt.key}`"
                  class="group w-full rounded-xl border p-3 text-left transition-all"
                  :class="
                    selectedPreset === opt.key
                      ? 'border-primary bg-white shadow-sm ring-2 ring-primary/15 dark:bg-gray-900'
                      : 'border-gray-200/80 bg-white/80 hover:border-gray-300 hover:bg-white dark:border-gray-800 dark:bg-gray-900/60 dark:hover:border-gray-700'
                  "
                  @click="selectPreset(opt)"
                >
                  <div class="flex items-center justify-between gap-2">
                    <div class="flex min-w-0 items-center gap-2">
                      <span
                        class="h-2 w-2 shrink-0 rounded-full"
                        :class="accentDotClass(opt.accent)"
                      />
                      <span
                        class="truncate text-[13px] font-semibold"
                        :class="
                          selectedPreset === opt.key
                            ? 'text-primary'
                            : 'text-gray-900 dark:text-gray-100'
                        "
                      >
                        {{ opt.name }}
                      </span>
                    </div>
                    <span
                      class="shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium"
                      :class="accentBadgeClass(opt.accent)"
                    >
                      {{ opt.badge }}
                    </span>
                  </div>
                  <p class="mt-1.5 line-clamp-2 text-[11px] leading-relaxed text-gray-500 dark:text-gray-400">
                    {{ opt.description }}
                  </p>
                  <div class="mt-2 flex items-center justify-between text-[10.5px] text-gray-400">
                    <span class="truncate">{{ opt.suitableFor }}</span>
                    <span class="shrink-0 font-medium text-gray-500 dark:text-gray-400">
                      {{ presetWidgetCount(opt.key) === 0 ? "空白画布" : `${presetWidgetCount(opt.key)} 张卡片` }}
                    </span>
                  </div>
                </button>
              </template>
              <template v-else>
                <div
                  v-if="myTemplatesLoading"
                  data-testid="my-template-loading"
                  class="rounded-xl border border-dashed border-gray-200 bg-white/70 px-4 py-8 text-center text-[11.5px] text-gray-400 dark:border-gray-700 dark:bg-gray-900/50"
                >
                  正在加载我的模板…
                </div>
                <div
                  v-else-if="myTemplatesError"
                  data-testid="my-template-error"
                  class="rounded-xl border border-red-100 bg-red-50/70 px-4 py-4 text-[11px] leading-relaxed text-red-600 dark:border-red-900/50 dark:bg-red-950/30 dark:text-red-300"
                >
                  <p>{{ myTemplatesError }}</p>
                  <button
                    type="button"
                    data-testid="my-template-retry"
                    class="mt-2.5 rounded-lg border border-red-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-red-600 transition-colors hover:bg-red-50 dark:border-red-800/70 dark:bg-red-950/40 dark:text-red-300 dark:hover:bg-red-900/40"
                    @click="emit('retry-templates')"
                  >
                    重试
                  </button>
                </div>
                <div
                  v-else-if="!availableMyTemplates.length"
                  data-testid="my-template-empty"
                  class="rounded-xl border border-dashed border-gray-200 bg-white/70 px-4 py-8 text-center dark:border-gray-700 dark:bg-gray-900/50"
                >
                  <p class="text-[12px] font-medium text-gray-500 dark:text-gray-300">还没有我的模板</p>
                  <p class="mt-1 text-[11px] leading-relaxed text-gray-400">
                    进入编辑态后点「存为我的模板」，把当前视图保存下来。
                  </p>
                </div>
                <template v-else>
                  <div
                    v-for="tpl in availableMyTemplates"
                    :key="tpl.id"
                    class="flex items-start gap-1"
                  >
                    <button
                      type="button"
                      :data-testid="`my-template-option-${tpl.id}`"
                      class="min-w-0 flex-1 rounded-xl border p-3 text-left transition-all"
                      :disabled="Boolean(tpl.invalid)"
                      :class="
                        selectedMyTemplateId === tpl.id
                          ? 'border-primary bg-white shadow-sm ring-2 ring-primary/15 dark:bg-gray-900'
                          : 'border-gray-200/80 bg-white/80 hover:border-gray-300 hover:bg-white disabled:cursor-not-allowed disabled:opacity-50 dark:border-gray-800 dark:bg-gray-900/60 dark:hover:border-gray-700'
                      "
                      @click="selectMyTemplate(tpl)"
                    >
                      <div class="flex items-center justify-between gap-2">
                        <span
                          class="truncate text-[13px] font-semibold"
                          :class="
                            selectedMyTemplateId === tpl.id
                              ? 'text-primary'
                              : 'text-gray-900 dark:text-gray-100'
                          "
                        >
                          {{ tpl.name }}
                        </span>
                        <span class="shrink-0 rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-medium text-primary">
                          个人
                        </span>
                      </div>
                      <div class="mt-1.5 flex items-center justify-between text-[10.5px] text-gray-400">
                        <span>我的模板</span>
                        <span v-if="tpl.invalid" class="font-medium text-red-500 dark:text-red-400">
                          模板数据异常，暂不可用
                        </span>
                        <span v-else>{{ tpl.widgets.length }} 张卡片</span>
                      </div>
                    </button>
                    <button
                      type="button"
                      class="shrink-0 rounded-lg px-1.5 py-1 text-[10px] text-gray-400 transition-colors hover:bg-red-50 hover:text-red-600 dark:hover:bg-red-950/30"
                      :aria-label="`删除我的模板 ${tpl.name}`"
                      @click.stop="emit('delete-template', tpl.id)"
                    >
                      删除
                    </button>
                  </div>
                </template>
              </template>
            </div>
          </div>

          <!-- 右侧：实时 12 栏可视预览 + 视图命名 -->
          <div class="flex min-h-0 flex-1 flex-col overflow-y-auto p-5">
            <!-- 视图命名与模板摘要 -->
            <div class="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
              <div class="min-w-0 flex-1 space-y-1.5">
                <div class="flex items-center justify-between gap-2">
                  <label
                    for="workbench-new-view-name-input"
                    class="inline-flex items-center gap-1.5 text-xs font-semibold text-gray-800 dark:text-gray-100"
                  >
                    <span>视图名称</span>
                    <span
                      v-if="isDuplicateName"
                      class="rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-medium text-amber-700 ring-1 ring-amber-200/80 dark:bg-amber-500/15 dark:text-amber-300 dark:ring-amber-500/30"
                    >
                      与已有视图重名，建议修改
                    </span>
                    <span
                      v-else
                      class="rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-medium text-primary"
                    >
                      可自定义修改
                    </span>
                  </label>
                  <span class="text-[10.5px] tabular-nums text-gray-400">
                    {{ viewName.length }}/32
                  </span>
                </div>
                <div class="relative flex items-center">
                  <svg
                    class="pointer-events-none absolute left-3 h-3.5 w-3.5 text-primary"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="2"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    aria-hidden="true"
                  >
                    <path d="M12 20h9" />
                    <path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z" />
                  </svg>
                  <input
                    id="workbench-new-view-name-input"
                    ref="viewNameInputRef"
                    v-model="viewName"
                    type="text"
                    maxlength="32"
                    class="w-full rounded-xl border-2 py-2 pl-9 pr-8 text-xs font-semibold text-gray-900 shadow-2xs outline-none transition-all dark:text-gray-100"
                    :class="
                      isDuplicateName
                        ? 'border-amber-400 bg-amber-50/40 ring-2 ring-amber-400/15 focus:border-amber-500 focus:bg-white dark:border-amber-500/70 dark:bg-amber-950/20 dark:focus:bg-gray-800'
                        : 'border-primary/55 bg-primary/[0.03] ring-2 ring-primary/10 hover:border-primary/80 focus:border-primary focus:bg-white focus:ring-primary/20 dark:border-primary/60 dark:bg-primary/10 dark:focus:bg-gray-800'
                    "
                    placeholder="输入自定义视图名称，例如：经营看板"
                    @input="userEditedName = true"
                    @keydown.enter="handleNameEnter"
                  />
                  <button
                    v-if="viewName"
                    type="button"
                    class="absolute right-2 rounded-md p-1 text-gray-400 hover:bg-gray-200/70 hover:text-gray-600 dark:hover:bg-gray-700 dark:hover:text-gray-200"
                    title="清空重填"
                    aria-label="清空视图名称"
                    @click="clearAndFocusName"
                  >
                    <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                      <path d="M18 6 6 18M6 6l12 12" />
                    </svg>
                  </button>
                </div>
              </div>
              <div class="shrink-0 rounded-xl border border-gray-200/80 bg-gray-50/80 px-3 py-2 text-[11px] dark:border-gray-800 dark:bg-gray-800/50">
                <div class="font-semibold text-gray-800 dark:text-gray-100">
                  {{ currentTemplateMeta.name }}
                </div>
                <div class="mt-0.5 text-gray-500 dark:text-gray-400">
                  {{ currentTemplateMeta.suitableFor }}
                </div>
              </div>
            </div>

            <!-- 可视化 12 栏微缩画布预览 -->
            <div class="mt-4 space-y-2">
              <div class="flex items-center justify-between">
                <span class="text-xs font-semibold text-gray-700 dark:text-gray-200">
                  布局效果预览（12 栏网格）
                </span>
                <span class="text-[11px] text-gray-400">
                  {{
                    previewWidgets.length
                      ? `共 ${previewWidgets.length} 个预设组件 · 创建后可随意拖拽缩放`
                      : "空白画布 · 创建后可自由添加组件"
                  }}
                </span>
              </div>

              <div
                data-testid="workbench-preset-preview-stage"
                class="rounded-2xl border border-slate-200/90 bg-[#f6f8fc] p-3.5 shadow-inner dark:border-gray-800 dark:bg-gray-950/70"
              >
                <!-- 模拟工作台微型顶栏 -->
                <div class="mb-3 flex items-center justify-between border-b border-slate-200/80 pb-2 dark:border-gray-800">
                  <div class="flex items-center gap-2">
                    <span class="text-[11px] font-bold text-slate-800 dark:text-slate-100">我的工作台</span>
                    <div class="inline-flex items-center gap-1 rounded-full bg-[#e9eef6] p-0.5 text-[9.5px] dark:bg-gray-800">
                      <span class="rounded-full px-2 py-0.5 text-slate-500 dark:text-slate-400">
                        {{ primaryExistingViewName }}
                      </span>
                      <span class="rounded-full bg-white px-2 py-0.5 font-semibold text-primary shadow-2xs dark:bg-gray-700 dark:text-white">
                        {{ viewName.trim() || suggestUniqueName(currentTemplateMeta.defaultViewName) }}
                      </span>
                    </div>
                  </div>
                  <div class="flex items-center gap-1.5 text-[9.5px] text-slate-400">
                    <span class="rounded bg-white px-1.5 py-0.5 ring-1 ring-slate-200 dark:bg-gray-800 dark:ring-gray-700">自定义工作台</span>
                  </div>
                </div>

                <!-- 空白画布预览态 -->
                <div
                  v-if="!previewWidgets.length"
                  class="flex min-h-[240px] flex-col items-center justify-center rounded-xl border-2 border-dashed border-slate-300/90 bg-white/70 p-6 text-center dark:border-gray-700 dark:bg-gray-900/40"
                >
                  <div class="flex h-10 w-10 items-center justify-center rounded-xl bg-slate-100 text-slate-400 dark:bg-gray-800">
                    <svg class="h-5 w-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
                      <path d="M12 5v14M5 12h14" />
                    </svg>
                  </div>
                  <p class="mt-2.5 text-xs font-semibold text-slate-700 dark:text-slate-200">
                    空白 12 栏自由画布
                  </p>
                  <p class="mt-1 max-w-xs text-[11px] text-slate-400">
                    创建后会自动进入编辑态，点击「添加组件」即可从 24 款数据卡、网页嵌入、AI 与运维组件中随心拼装。
                  </p>
                </div>

                <!-- 12 栏语义化微缩卡片网格 -->
                <div v-else class="grid grid-cols-12 gap-2.5">
                  <div
                    v-for="widget in previewWidgets"
                    :key="widget.id"
                    :class="previewColSpanClass(widget.span)"
                    class="flex flex-col overflow-hidden rounded-xl border border-slate-200/80 bg-white p-2.5 shadow-2xs dark:border-gray-800 dark:bg-gray-900"
                  >
                    <!-- 卡片微缩头 -->
                    <div class="flex items-center justify-between gap-1.5">
                      <div class="flex min-w-0 items-center gap-1.5">
                        <span
                          class="h-2 w-2 shrink-0 rounded-sm"
                          :class="widgetToneClass(widget.type)"
                        />
                        <span class="truncate text-[10.5px] font-semibold text-slate-800 dark:text-slate-100">
                          {{ widget.title }}
                        </span>
                      </div>
                      <span class="shrink-0 rounded bg-slate-100 px-1 py-0.5 text-[9px] text-slate-400 dark:bg-gray-800">
                        {{ spanRatioLabel(widget.span) }}
                      </span>
                    </div>

                    <!-- 按组件类型绘制高辨识微缩示意图 -->
                    <div class="mt-2 flex-1">
                      <!-- multi_kpi：多指标通栏 4 格 -->
                      <div v-if="widget.type === 'multi_kpi'" class="grid grid-cols-4 gap-1.5">
                        <div
                          v-for="(m, idx) in ['GMV', '订单量', '转化率', '活跃用户']"
                          :key="m"
                          class="rounded-lg bg-slate-50 px-2 py-1.5 dark:bg-gray-800/80"
                        >
                          <div class="text-[9px] text-slate-400">{{ m }}</div>
                          <div class="mt-0.5 text-[11px] font-bold text-slate-800 dark:text-slate-100">
                            {{ ['¥128.4w', '4,892', '18.6%', '2,340'][idx] }}
                          </div>
                          <div class="mt-1 h-1 w-10 rounded-full" :class="idx === 2 ? 'bg-amber-400' : 'bg-emerald-400'" />
                        </div>
                      </div>

                      <!-- kpi：单指标 + 折线/进度 -->
                      <div v-else-if="widget.type === 'kpi'" class="space-y-1.5">
                        <div class="flex items-baseline justify-between">
                          <span class="text-sm font-bold text-slate-900 dark:text-white">86.4%</span>
                          <span class="rounded bg-emerald-50 px-1 text-[9px] font-medium text-emerald-600 dark:bg-emerald-500/15 dark:text-emerald-300">+6.2%</span>
                        </div>
                        <div v-if="widget.config?.style === 'progress'" class="h-1.5 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-gray-800">
                          <div class="h-full w-4/5 rounded-full bg-emerald-500" />
                        </div>
                        <svg v-else class="h-5 w-full text-blue-500" viewBox="0 0 120 24" fill="none">
                          <path d="M2 20 L24 14 L48 16 L72 8 L96 10 L118 4" stroke="currentColor" stroke-width="2" stroke-linecap="round" />
                        </svg>
                      </div>

                      <!-- embed_web：带微型地址栏的嵌入看板 -->
                      <div v-else-if="widget.type === 'embed_web'" class="space-y-1.5">
                        <div class="flex items-center gap-1 rounded bg-slate-100 px-1.5 py-0.5 text-[9px] text-slate-400 dark:bg-gray-800">
                          <span class="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                          <span class="truncate font-mono">/s/live-dashboard?embed=1</span>
                        </div>
                        <div
                          class="grid grid-cols-3 gap-1.5 rounded-lg bg-gradient-to-br from-violet-50/90 to-blue-50/70 p-2 dark:from-violet-950/30 dark:to-blue-950/20"
                          :class="widget.config?.height === 'lg' ? 'h-24' : 'h-16'"
                        >
                          <div class="col-span-2 flex items-end gap-1 rounded bg-white/80 p-1.5 dark:bg-gray-900/70">
                            <span class="h-4 w-2.5 rounded-t bg-violet-400/80" />
                            <span class="h-7 w-2.5 rounded-t bg-violet-500/80" />
                            <span class="h-5 w-2.5 rounded-t bg-blue-400/80" />
                            <span class="h-9 w-2.5 rounded-t bg-blue-500/80" />
                            <span class="h-6 w-2.5 rounded-t bg-indigo-400/80" />
                          </div>
                          <div class="space-y-1 rounded bg-white/80 p-1.5 dark:bg-gray-900/70">
                            <div class="h-1.5 w-8 rounded bg-slate-200 dark:bg-gray-700" />
                            <div class="h-3 w-full rounded bg-violet-200/70 dark:bg-violet-800/50" />
                            <div class="h-1.5 w-6 rounded bg-slate-200 dark:bg-gray-700" />
                          </div>
                        </div>
                      </div>

                      <!-- report_chart：柱状对比图 / 明细表 -->
                      <div v-else-if="widget.type === 'report_chart'" class="space-y-1.5">
                        <template v-if="widget.config?.chart_type === 'table'">
                          <div v-for="r in 3" :key="r" class="flex items-center justify-between rounded bg-slate-50 px-2 py-1 text-[9px] dark:bg-gray-800/70">
                            <span class="h-1.5 w-16 rounded bg-slate-300 dark:bg-gray-600" />
                            <span class="h-1.5 w-10 rounded bg-blue-300 dark:bg-blue-700" />
                          </div>
                        </template>
                        <div v-else class="space-y-1.5 pt-0.5">
                          <div v-for="(w, idx) in ['w-11/12', 'w-4/5', 'w-3/5']" :key="idx" class="flex items-center gap-1.5">
                            <span class="h-1.5 w-6 shrink-0 rounded bg-slate-200 dark:bg-gray-700" />
                            <div class="h-2 flex-1 rounded-full bg-slate-100 dark:bg-gray-800">
                              <div class="h-full rounded-full bg-blue-500/80" :class="w" />
                            </div>
                          </div>
                        </div>
                      </div>

                      <!-- kb_search：搜索输入框 + 命中片段 -->
                      <div v-else-if="widget.type === 'kb_search'" class="space-y-1.5">
                        <div class="flex items-center justify-between rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-[9px] text-slate-400 dark:border-gray-700 dark:bg-gray-800">
                          <span>输入关键词检索已授权知识库…</span>
                          <span class="rounded bg-primary/15 px-1 text-primary">搜</span>
                        </div>
                        <div class="space-y-1">
                          <div class="h-1.5 w-4/5 rounded bg-slate-200 dark:bg-gray-700" />
                          <div class="h-1.5 w-3/5 rounded bg-slate-100 dark:bg-gray-800" />
                        </div>
                      </div>

                      <!-- quick_ask：提问输入框 + 胶囊 -->
                      <div v-else-if="widget.type === 'quick_ask'" class="space-y-1.5">
                        <div class="rounded-md border border-blue-200/80 bg-blue-50/40 px-2 py-1 text-[9px] text-slate-400 dark:border-blue-900/50 dark:bg-blue-950/20">
                          向 AI 助手提问…
                        </div>
                        <div class="flex flex-wrap gap-1">
                          <span class="rounded-full bg-slate-100 px-1.5 py-0.5 text-[8.5px] text-slate-500 dark:bg-gray-800">周报总结</span>
                          <span class="rounded-full bg-slate-100 px-1.5 py-0.5 text-[8.5px] text-slate-500 dark:bg-gray-800">异常排查</span>
                        </div>
                      </div>

                      <!-- task_runner / metric_alert：状态点 + 操作按钮 -->
                      <div v-else-if="widget.type === 'task_runner' || widget.type === 'metric_alert'" class="space-y-1.5">
                        <div v-for="r in 2" :key="r" class="flex items-center justify-between rounded bg-slate-50 px-2 py-1 dark:bg-gray-800/70">
                          <div class="flex items-center gap-1.5">
                            <span
                              class="h-1.5 w-1.5 rounded-full"
                              :class="widget.type === 'metric_alert' && r === 1 ? 'bg-amber-500' : 'bg-emerald-500'"
                            />
                            <span class="h-1.5 w-20 rounded bg-slate-300 dark:bg-gray-600" />
                          </div>
                          <span class="rounded bg-white px-1.5 py-0.5 text-[8.5px] text-primary ring-1 ring-slate-200 dark:bg-gray-700 dark:ring-gray-600">
                            {{ widget.type === "task_runner" ? "执行" : "巡检" }}
                          </span>
                        </div>
                      </div>

                      <!-- token_quota：迷你圆环进度 -->
                      <div v-else-if="widget.type === 'token_quota'" class="flex items-center gap-2.5 py-0.5">
                        <div class="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border-4 border-emerald-500/80 border-r-slate-200 text-[9px] font-bold text-slate-700 dark:border-r-gray-700 dark:text-slate-200">
                          34%
                        </div>
                        <div class="space-y-1">
                          <div class="h-1.5 w-16 rounded bg-slate-300 dark:bg-gray-600" />
                          <div class="h-1.5 w-12 rounded bg-slate-200 dark:bg-gray-700" />
                        </div>
                      </div>

                      <!-- connector_health：引擎绿灯列 -->
                      <div v-else-if="widget.type === 'connector_health'" class="space-y-1">
                        <div v-for="s in ['知识库', '主模型', 'MCP']" :key="s" class="flex items-center justify-between text-[9px] text-slate-500">
                          <span>{{ s }}</span>
                          <span class="inline-flex items-center gap-1 text-emerald-600">
                            <span class="h-1.5 w-1.5 rounded-full bg-emerald-500" />正常
                          </span>
                        </div>
                      </div>

                      <!-- focus_countdown：番茄钟 + 倒计时 -->
                      <div v-else-if="widget.type === 'focus_countdown'" class="flex items-center justify-between rounded-lg bg-amber-50/70 px-2.5 py-2 dark:bg-amber-950/25">
                        <div>
                          <div class="font-mono text-sm font-bold text-amber-700 dark:text-amber-300">25:00</div>
                          <div class="text-[8.5px] text-amber-600/80">距评审 7 天</div>
                        </div>
                        <span class="rounded-md bg-amber-500 px-1.5 py-0.5 text-[9px] font-semibold text-white">专注</span>
                      </div>

                      <div v-else-if="widget.type === 'access_requests'" class="space-y-1.5">
                        <div v-for="r in 2" :key="r" class="flex items-center justify-between rounded bg-slate-50 px-2 py-1 dark:bg-gray-800/70">
                          <div class="flex items-center gap-1.5">
                            <span class="h-4 w-4 rounded-full bg-amber-100 text-center text-[8px] font-semibold leading-4 text-amber-700">审</span>
                            <span class="h-1.5 w-16 rounded bg-slate-300 dark:bg-gray-600" />
                          </div>
                          <span class="rounded bg-amber-50 px-1.5 py-0.5 text-[8.5px] font-medium text-amber-700">通过</span>
                        </div>
                      </div>

                      <div v-else-if="widget.type === 'team_recent'" class="space-y-1.5">
                        <div v-for="r in 3" :key="r" class="flex items-center gap-1.5 rounded bg-slate-50 px-2 py-1 dark:bg-gray-800/70">
                          <span class="h-4 w-4 rounded-md bg-emerald-100 dark:bg-emerald-950/50" />
                          <div class="space-y-1">
                            <div class="h-1.5 w-20 rounded bg-slate-300 dark:bg-gray-600" />
                            <div class="h-1 w-14 rounded bg-slate-200 dark:bg-gray-700" />
                          </div>
                        </div>
                      </div>

                      <div v-else-if="widget.type === 'favorites'" class="space-y-1.5">
                        <div v-for="r in 3" :key="r" class="flex items-center justify-between rounded bg-slate-50 px-2 py-1 dark:bg-gray-800/70">
                          <span class="h-1.5 w-20 rounded bg-slate-300 dark:bg-gray-600" />
                          <span class="text-[9px] text-violet-500">★</span>
                        </div>
                      </div>

                      <!-- notes / inbox_feed / workspace_recent / feed / attention / markdown_note / others -->
                      <div v-else-if="widget.type === 'quick_links' || widget.type === 'resources' || widget.type === 'scenario_launcher'" class="grid grid-cols-2 gap-1.5">
                        <div v-for="c in 4" :key="c" class="rounded-md bg-slate-50 px-1.5 py-1.5 dark:bg-gray-800/80">
                          <div class="h-1.5 w-10 rounded bg-slate-300 dark:bg-gray-600" />
                        </div>
                      </div>

                      <div v-else class="space-y-1.5 pt-0.5">
                        <div class="flex items-center gap-1.5">
                          <span class="h-1.5 w-1.5 rounded-full bg-slate-300 dark:bg-gray-600" />
                          <span class="h-1.5 w-4/5 rounded bg-slate-200 dark:bg-gray-700" />
                        </div>
                        <div class="flex items-center gap-1.5">
                          <span class="h-1.5 w-1.5 rounded-full bg-slate-300 dark:bg-gray-600" />
                          <span class="h-1.5 w-3/5 rounded bg-slate-200 dark:bg-gray-700" />
                        </div>
                        <div class="flex items-center gap-1.5">
                          <span class="h-1.5 w-1.5 rounded-full bg-slate-200 dark:bg-gray-700" />
                          <span class="h-1.5 w-2/3 rounded bg-slate-100 dark:bg-gray-800" />
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            </div>

            <!-- 包含组件清单胶囊 -->
            <div v-if="previewWidgets.length" class="mt-4 space-y-1.5">
              <div class="text-[11px] font-semibold text-gray-600 dark:text-gray-300">包含组件</div>
              <div class="flex flex-wrap gap-1.5">
                <span
                  v-for="w in previewWidgets"
                  :key="w.id"
                  class="inline-flex items-center gap-1 rounded-lg border border-gray-200 bg-gray-50 px-2 py-1 text-[11px] text-gray-700 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
                >
                  <span class="h-1.5 w-1.5 rounded-full" :class="widgetToneClass(w.type)" />
                  <span>{{ w.title }}</span>
                  <span class="text-[10px] text-gray-400">({{ spanRatioLabel(w.span) }})</span>
                </span>
              </div>
            </div>
          </div>
        </div>

        <!-- 底部操作栏 -->
        <div class="flex items-center justify-between gap-3 border-t border-gray-200 bg-gray-50/70 px-5 py-3.5 dark:border-gray-800 dark:bg-gray-900/80">
          <div class="text-xs text-gray-500 dark:text-gray-400">
            <template v-if="canConfirm">
              将创建视图
              <span class="font-semibold text-gray-800 dark:text-gray-100">
                「{{ viewName.trim() || suggestUniqueName(currentTemplateMeta.defaultViewName) }}」
              </span>
              · {{ previewWidgets.length ? `${previewWidgets.length} 个组件` : "空白画布" }}
            </template>
            <span v-else class="text-amber-600 dark:text-amber-400">
              {{
                myTemplatesLoading
                  ? "正在加载我的模板，请稍候…"
                  : myTemplatesError
                    ? "我的模板加载失败，请点击左侧重试或切换系统模板"
                    : "请先选择一个可用的我的模板"
              }}
            </span>
          </div>
          <div class="flex items-center gap-2">
            <button
              type="button"
              class="rounded-lg border border-gray-200 bg-white px-3.5 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
              @click="$emit('close')"
            >
              取消
            </button>
            <button
              type="button"
              data-testid="workbench-new-view-confirm"
              class="rounded-lg bg-primary px-4 py-1.5 text-xs font-semibold text-white hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="!canConfirm"
              @click="confirm"
            >
              使用此模板创建
            </button>
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue"
import {
  WORKBENCH_PRESET_OPTIONS,
  buildPresetWidgets,
  type WorkbenchPresetCategory,
  type WorkbenchPresetKey,
  type WorkbenchPresetOption,
} from "@/constants/workbenchCatalog"
import type {
  WorkbenchTemplate,
  WorkbenchWidget,
  WorkbenchWidgetSpan,
  WorkbenchWidgetType,
} from "@/types/workbench"

const props = defineProps<{
  visible: boolean
  existingNames?: string[]
  myTemplates?: WorkbenchTemplate[]
  myTemplatesLoading?: boolean
  myTemplatesError?: string
}>()

const emit = defineEmits<{
  (e: "close"): void
  (e: "create", payload: { name: string; preset?: WorkbenchPresetKey; widgets?: WorkbenchWidget[] }): void
  (e: "delete-template", templateId: number): void
  (e: "retry-templates"): void
}>()

type TemplateSource = "system" | "mine"

const CATEGORY_TABS: ReadonlyArray<{ key: WorkbenchPresetCategory; label: string }> = [
  { key: "all", label: "全部" },
  { key: "general", label: "效率综合" },
  { key: "data", label: "数据看板" },
  { key: "knowledge", label: "知识与 AI" },
  { key: "ops", label: "研发运维" },
  { key: "blank", label: "自由搭建" },
]

const activeCategory = ref<WorkbenchPresetCategory>("all")
const selectedPreset = ref<WorkbenchPresetKey>("mixed")
const templateSource = ref<TemplateSource>("system")
const selectedMyTemplateId = ref<number | null>(null)
const viewName = ref("")
const userEditedName = ref(false)
const viewNameInputRef = ref<HTMLInputElement | null>(null)

const normalizedExistingSet = computed(
  () => new Set((props.existingNames || []).map((n) => n.trim().toLowerCase()).filter(Boolean)),
)

const primaryExistingViewName = computed(() => props.existingNames?.[0]?.trim() || "日常总览")

const isDuplicateName = computed(() => {
  const trimmed = viewName.value.trim().toLowerCase()
  return Boolean(trimmed && normalizedExistingSet.value.has(trimmed))
})

function suggestUniqueName(base: string): string {
  const clean = (base.trim() || "自定义视图").slice(0, 32)
  if (!normalizedExistingSet.value.has(clean.toLowerCase())) return clean
  for (let i = 2; i <= 20; i += 1) {
    const candidate = appendSuffixWithinLimit(clean, ` ${i}`)
    if (!normalizedExistingSet.value.has(candidate.toLowerCase())) return candidate
  }
  return appendSuffixWithinLimit(clean, ` ${Date.now().toString().slice(-2)}`)
}

function appendSuffixWithinLimit(base: string, suffix: string): string {
  const maxLength = 32
  return `${base.slice(0, Math.max(1, maxLength - suffix.length))}${suffix}`.trimEnd()
}

function clearAndFocusName() {
  viewName.value = ""
  userEditedName.value = true
  void nextTick(() => viewNameInputRef.value?.focus())
}

const filteredPresets = computed(() => {
  if (activeCategory.value === "all") return WORKBENCH_PRESET_OPTIONS
  return WORKBENCH_PRESET_OPTIONS.filter((opt) => opt.category === activeCategory.value)
})

const currentPresetMeta = computed<WorkbenchPresetOption>(() => {
  return (
    WORKBENCH_PRESET_OPTIONS.find((opt) => opt.key === selectedPreset.value) ||
    WORKBENCH_PRESET_OPTIONS[0]!
  )
})

const availableMyTemplates = computed(() => props.myTemplates || [])
const selectableMyTemplates = computed(() =>
  availableMyTemplates.value.filter((tpl) => !tpl.invalid),
)
const selectedMyTemplate = computed(() => {
  if (props.myTemplatesLoading || Boolean(props.myTemplatesError)) return null
  return selectableMyTemplates.value.find((tpl) => tpl.id === selectedMyTemplateId.value) || null
})
const canConfirm = computed(
  () =>
    templateSource.value === "system" ||
    (!props.myTemplatesLoading && !props.myTemplatesError && Boolean(selectedMyTemplate.value)),
)

const currentTemplateMeta = computed(() => {
  if (templateSource.value === "mine") {
    const tpl = selectedMyTemplate.value
    return {
      name: tpl?.name || "我的模板",
      suitableFor: tpl ? "来自我的模板，创建后仍可继续编辑" : "还没有选中的模板",
      defaultViewName: tpl?.name || "我的视图",
    }
  }
  const preset = currentPresetMeta.value
  return {
    name: preset.name,
    suitableFor: preset.suitableFor,
    defaultViewName: preset.defaultViewName,
  }
})

// 切换系统模板 / 我的模板时同步预览；这里不缓存，编辑中的模板随 props 更新。
const previewWidgets = computed<WorkbenchWidget[]>(() =>
  templateSource.value === "mine"
    ? selectedMyTemplate.value?.widgets || []
    : buildPresetWidgets(selectedPreset.value),
)

const presetCountsMap = computed<Record<string, number>>(() => {
  const map: Record<string, number> = {}
  for (const opt of WORKBENCH_PRESET_OPTIONS) {
    map[opt.key] = buildPresetWidgets(opt.key).length
  }
  return map
})

function presetWidgetCount(key: WorkbenchPresetKey): number {
  return presetCountsMap.value[key] ?? 0
}

function selectCategory(cat: WorkbenchPresetCategory) {
  activeCategory.value = cat
  const list = filteredPresets.value
  if (list.length && !list.some((opt) => opt.key === selectedPreset.value)) {
    const first = list[0]
    if (first) selectPreset(first)
  }
}

function selectPreset(opt: WorkbenchPresetOption) {
  templateSource.value = "system"
  selectedPreset.value = opt.key
  if (!userEditedName.value) {
    viewName.value = suggestUniqueName(opt.defaultViewName)
  }
}

function selectTemplateSource(source: TemplateSource) {
  if (source === "system") {
    templateSource.value = "system"
    if (!userEditedName.value) {
      viewName.value = suggestUniqueName(currentPresetMeta.value.defaultViewName)
    }
    return
  }
  templateSource.value = "mine"
  if (props.myTemplatesLoading || props.myTemplatesError) {
    selectedMyTemplateId.value = null
    return
  }
  if (selectedMyTemplate.value) {
    if (!userEditedName.value) {
      viewName.value = suggestUniqueName(selectedMyTemplate.value.name)
    }
    return
  }
  const first = selectableMyTemplates.value[0]
  if (first) selectMyTemplate(first)
}

function selectMyTemplate(tpl: WorkbenchTemplate) {
  templateSource.value = "mine"
  selectedMyTemplateId.value = tpl.id
  if (!userEditedName.value) {
    viewName.value = suggestUniqueName(tpl.name)
  }
}

watch(
  () => [props.myTemplates, props.myTemplatesLoading, props.myTemplatesError] as const,
  () => {
    if (templateSource.value !== "mine") return
    if (props.myTemplatesLoading || props.myTemplatesError) {
      selectedMyTemplateId.value = null
      return
    }
    if (selectedMyTemplate.value) return
    const first = selectableMyTemplates.value[0]
    if (first) selectMyTemplate(first)
  },
)

watch(
  () => props.visible,
  (visible) => {
    if (visible) {
      activeCategory.value = "all"
      selectedPreset.value = "mixed"
      templateSource.value = "system"
      selectedMyTemplateId.value = null
      userEditedName.value = false
      const initial = WORKBENCH_PRESET_OPTIONS.find((opt) => opt.key === "mixed")
      viewName.value = suggestUniqueName(initial?.defaultViewName || "综合工作台")
      void nextTick(() => {
        viewNameInputRef.value?.focus()
        viewNameInputRef.value?.select()
      })
    }
  },
)

function confirm() {
  if (!canConfirm.value) return
  if (templateSource.value === "mine") {
    const tpl = selectedMyTemplate.value
    if (!tpl) return
    const finalName = viewName.value.trim() || suggestUniqueName(tpl.name)
    emit("create", {
      name: finalName,
      widgets: JSON.parse(JSON.stringify(tpl.widgets)) as WorkbenchWidget[],
    })
    return
  }
  const finalName = viewName.value.trim() || suggestUniqueName(currentPresetMeta.value.defaultViewName)
  emit("create", { name: finalName, preset: selectedPreset.value })
}

function handleNameEnter(event: KeyboardEvent) {
  // 中文输入法选词时的回车不应直接提交。用 keydown 判定，并兼容部分浏览器
  // 在 IME 确认键上仍返回 keyCode=229 的行为。
  if (event.isComposing || event.keyCode === 229) return
  confirm()
}

function previewColSpanClass(span: WorkbenchWidgetSpan): string {
  switch (span) {
    case 3:
      return "col-span-6 sm:col-span-3"
    case 4:
      return "col-span-6 sm:col-span-4"
    case 6:
      return "col-span-12 sm:col-span-6"
    case 8:
      return "col-span-12 sm:col-span-8"
    case 12:
      return "col-span-12"
    default:
      return "col-span-6 sm:col-span-4"
  }
}

function spanRatioLabel(span: WorkbenchWidgetSpan): string {
  switch (span) {
    case 3:
      return "1/4"
    case 4:
      return "1/3"
    case 6:
      return "1/2"
    case 8:
      return "2/3"
    case 12:
      return "整行"
    default:
      return `${span}/12`
  }
}

function accentDotClass(accent: WorkbenchPresetOption["accent"]): string {
  switch (accent) {
    case "violet":
      return "bg-violet-500"
    case "emerald":
      return "bg-emerald-500"
    case "amber":
      return "bg-amber-500"
    case "rose":
      return "bg-rose-500"
    case "slate":
      return "bg-slate-400"
    default:
      return "bg-blue-500"
  }
}

function accentBadgeClass(accent: WorkbenchPresetOption["accent"]): string {
  switch (accent) {
    case "violet":
      return "bg-violet-50 text-violet-700 dark:bg-violet-500/15 dark:text-violet-300"
    case "emerald":
      return "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300"
    case "amber":
      return "bg-amber-50 text-amber-700 dark:bg-amber-500/15 dark:text-amber-300"
    case "rose":
      return "bg-rose-50 text-rose-700 dark:bg-rose-500/15 dark:text-rose-300"
    case "slate":
      return "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300"
    default:
      return "bg-blue-50 text-blue-700 dark:bg-blue-500/15 dark:text-blue-300"
  }
}

function widgetToneClass(type: WorkbenchWidgetType): string {
  switch (type) {
    case "kpi":
    case "multi_kpi":
    case "report_chart":
    case "token_quota":
      return "bg-blue-500"
    case "embed_web":
    case "favorites":
      return "bg-violet-500"
    case "metric_alert":
    case "attention":
    case "connector_health":
      return "bg-rose-500"
    case "task_runner":
    case "workspace_recent":
    case "team_recent":
      return "bg-emerald-500"
    case "focus_countdown":
    case "notes":
    case "markdown_note":
    case "access_requests":
      return "bg-amber-500"
    default:
      return "bg-indigo-500"
  }
}

function onKeydown(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) return
  if (event.key === "Escape" && props.visible) {
    emit("close")
  }
}

onMounted(() => window.addEventListener("keydown", onKeydown))
onBeforeUnmount(() => window.removeEventListener("keydown", onKeydown))
</script>
