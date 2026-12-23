<template>
  <teleport to="body">
    <div
      v-if="open"
      class="cmg-mask fixed inset-0 z-[135] flex items-center justify-center bg-slate-900/55 p-0 backdrop-blur-[2px] md:p-4"
      @click.self="handleClose"
    >
      <div
        ref="dialogRef"
        role="dialog"
        aria-modal="true"
        aria-labelledby="context-guide-modal-title"
        tabindex="-1"
        class="cmg-modal flex h-[100dvh] w-screen flex-col overflow-hidden bg-white shadow-2xl focus:outline-none md:h-[min(92vh,900px)] md:w-[min(1200px,100%)] md:rounded-2xl"
        @keydown="handleDialogKeydown"
      >
        <!-- 头部 -->
        <div class="flex shrink-0 items-center gap-3 border-b border-gray-200 bg-white px-4 py-3 sm:px-5">
          <div class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-blue-200 bg-gradient-to-br from-blue-50 to-violet-50 text-blue-600">
            <svg class="h-5 w-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <circle cx="12" cy="12" r="9" />
              <path d="M12 8v4l3 2" />
            </svg>
          </div>
          <div class="min-w-0 flex-1">
            <h2 id="context-guide-modal-title" class="text-[15.5px] font-bold text-slate-900">
              上下文管理 · 14 项参数一图看懂
            </h2>
            <p class="mt-0.5 text-xs text-slate-500">
              所有参数都作用于<strong class="font-semibold text-slate-700">单个聊天会话（Session）</strong>；点任意编号、常见痛点或胶囊目录，即可看懂作用并一键定位到配置项。
            </p>
          </div>
          <button
            ref="closeBtnRef"
            type="button"
            class="ml-auto flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-700 focus:outline-none focus:ring-2 focus:ring-blue-500/40"
            aria-label="关闭可视化说明"
            @click="handleClose"
          >
            <svg class="h-4 w-4" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
              <path fill-rule="evenodd" d="M4.293 4.293a1 1 0 011.414 0L10 8.586l4.293-4.293a1 1 0 111.414 1.414L11.414 10l4.293 4.293a1 1 0 01-1.414 1.414L10 11.414l-4.293 4.293a1 1 0 01-1.414-1.414L8.586 10 4.293 5.707a1 1 0 010-1.414z" clip-rule="evenodd" />
            </svg>
          </button>
        </div>

        <!-- 页签栏 -->
        <div
          role="tablist"
          aria-label="上下文管理可视化说明页签"
          class="flex shrink-0 gap-1.5 overflow-x-auto border-b border-gray-200 bg-white px-4 pt-1.5 sm:px-5"
        >
          <button
            v-for="(tab, idx) in CONTEXT_GUIDE_TABS"
            :key="tab.id"
            :id="`cmg-tab-${tab.id}`"
            type="button"
            role="tab"
            :aria-selected="activeTab === tab.id ? 'true' : 'false'"
            :aria-controls="`cmg-panel-${tab.id}`"
            :tabindex="activeTab === tab.id ? 0 : -1"
            class="-mb-px inline-flex shrink-0 items-center gap-1.5 border-b-[2.5px] px-3 py-2 text-[13px] whitespace-nowrap transition-colors"
            :class="tabButtonClass(tab.id)"
            @click="switchTab(tab.id)"
            @keydown="handleTabKeydown($event, idx)"
          >
            <span>{{ tab.label }}</span>
            <span
              class="rounded-full px-1.5 py-0.5 text-[10.5px] font-bold leading-none"
              :class="tabBadgeClass(tab.id)"
            >{{ tab.badge }}</span>
          </button>
        </div>

        <!-- 独立滚动内容区 -->
        <div ref="bodyRef" class="min-h-0 flex-1 overflow-y-auto bg-slate-100/80 p-3.5 sm:p-5">
          <!-- ==================== TAB 1：全景一张图 ==================== -->
          <section
            v-show="activeTab === 'overview'"
            id="cmg-panel-overview"
            role="tabpanel"
            aria-labelledby="cmg-tab-overview"
          >
            <!-- 双模式引导卡：上层选模式，下层内嵌区放当前模式的子选项与说明，一眼看出主从层级 -->
            <div class="mb-3.5 rounded-xl border border-gray-200 bg-white p-3 shadow-sm">
              <!-- 上层：模式切换 + 辅助提示 / 播放控制 -->
              <div class="flex flex-wrap items-center justify-between gap-2 border-b border-gray-100 pb-2.5">
                <div class="inline-flex shrink-0 gap-0.5 rounded-lg bg-slate-100 p-0.5" role="group" aria-label="引导模式">
                  <button
                    type="button"
                    class="rounded-md px-3 py-1 text-xs font-semibold transition-all"
                    :class="guideMode === 'trouble' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500 hover:text-slate-800'"
                    :aria-pressed="guideMode === 'trouble' ? 'true' : 'false'"
                    @click="setGuideMode('trouble')"
                  >
                    按遇到的问题找参数
                  </button>
                  <button
                    type="button"
                    class="rounded-md px-3 py-1 text-xs font-semibold transition-all"
                    :class="guideMode === 'story' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500 hover:text-slate-800'"
                    :aria-pressed="guideMode === 'story' ? 'true' : 'false'"
                    @click="setGuideMode('story')"
                  >
                    看一次会话全过程
                  </button>
                </div>

                <span v-if="guideMode === 'trouble'" class="text-[11.5px] text-slate-400">
                  在下方选择一个常见现象，自动高亮对应参数
                </span>

                <div v-else class="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    class="rounded-lg border border-blue-200 bg-blue-50 px-2.5 py-1 text-xs font-semibold text-blue-700 transition-colors hover:bg-blue-100"
                    @click="toggleStoryPlay"
                  >
                    {{ isPlaying ? '暂停' : '自动播一遍' }}
                  </button>
                  <button
                    type="button"
                    class="rounded-lg border border-gray-200 bg-white px-2 py-1 text-xs text-slate-600 transition-colors hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
                    :disabled="storyIndex <= 0"
                    @click="selectStoryStep(storyIndex - 1)"
                  >
                    上一步
                  </button>
                  <button
                    type="button"
                    class="rounded-lg border border-gray-200 bg-white px-2 py-1 text-xs text-slate-600 transition-colors hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
                    :disabled="storyIndex >= CONTEXT_GUIDE_STORIES.length - 1"
                    @click="selectStoryStep(storyIndex + 1)"
                  >
                    下一步
                  </button>
                  <button
                    type="button"
                    class="rounded-lg border border-gray-200 bg-white px-2 py-1 text-xs text-slate-600 transition-colors hover:bg-slate-50"
                    @click="replayStory"
                  >
                    重播
                  </button>
                  <span class="font-mono text-[11px] text-slate-400">{{ storyIndex + 1 }}/{{ CONTEXT_GUIDE_STORIES.length }}</span>
                </div>
              </div>

              <!-- 下层内嵌区：当前模式的子选项 + 对应说明 -->
              <div class="mt-2.5 rounded-lg border border-slate-200/80 bg-slate-50/80 p-2.5">
                <!-- 模式 A 子选项：常见痛点 -->
                <div v-if="guideMode === 'trouble'" class="flex flex-wrap items-center gap-1.5">
                  <span class="mr-0.5 text-[11.5px] font-semibold text-slate-500">常见现象：</span>
                  <button
                    v-for="t in CONTEXT_GUIDE_TROUBLES"
                    :key="t.id"
                    type="button"
                    class="rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors"
                    :class="activeTroubleId === t.id
                      ? 'border-slate-900 bg-slate-900 text-white shadow-sm'
                      : 'border-gray-200 bg-white text-slate-700 hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700'"
                    @click="applyTrouble(t.id)"
                  >
                    {{ t.label }}
                  </button>
                </div>

                <!-- 模式 B 子选项：4 幕步骤 -->
                <div v-else class="flex flex-wrap items-center gap-1.5">
                  <span class="mr-0.5 text-[11.5px] font-semibold text-slate-500">演练步骤：</span>
                  <template v-for="(s, idx) in CONTEXT_GUIDE_STORIES" :key="s.index">
                    <button
                      type="button"
                      class="rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors"
                      :class="storyIndex === s.index
                        ? 'border-blue-600 bg-blue-600 text-white font-semibold shadow-sm'
                        : 'border-gray-200 bg-white text-slate-700 hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700'"
                      @click="selectStoryStep(s.index)"
                    >
                      {{ s.pillLabel }}
                    </button>
                    <span
                      v-if="idx < CONTEXT_GUIDE_STORIES.length - 1"
                      class="text-xs font-bold text-slate-300"
                      aria-hidden="true"
                    >→</span>
                  </template>
                </div>

                <div
                  class="mt-2 rounded-lg border-l-[3px] bg-white px-3 py-1.5 text-xs leading-relaxed text-slate-700 shadow-sm"
                  :class="guideMode === 'trouble' ? 'border-slate-800' : 'border-blue-600'"
                >
                  {{ activeGuideCaption }}
                </div>
              </div>
            </div>

            <!-- 主体两栏 -->
            <div class="grid grid-cols-1 items-start gap-3.5 lg:grid-cols-[minmax(0,1.35fr)_minmax(310px,0.85fr)]">
              <!-- 左：全景解剖图（全部 14 项上墙） -->
              <div class="flex flex-col gap-3" :class="{ 'cmg-spotlight-dim': activeKeys.length > 0 }">
                <!-- 区域 A：单个聊天会话（Session）的记忆空间 -->
                <div class="rounded-2xl border-[1.5px] border-blue-200 bg-gradient-to-b from-blue-50/60 via-white to-white p-3.5">
                  <div class="mb-2.5 flex flex-wrap items-center justify-between gap-2">
                    <div class="text-[13.5px] font-bold text-blue-800">
                      单个聊天会话（Session）里，AI 一次能记住的全部内容
                    </div>
                    <div class="flex flex-wrap gap-1.5">
                      <button
                        type="button"
                        class="cmg-hl-target inline-flex items-center gap-1.5 rounded-lg border border-blue-200 bg-white px-2.5 py-1 text-[11.5px] font-semibold text-slate-800 hover:bg-blue-50"
                        :class="hlClass(['agent_context_max_tokens'], 'budget')"
                        :aria-current="isKeyActive('agent_context_max_tokens') ? 'true' : undefined"
                        @click="toggleSingleKey('agent_context_max_tokens')"
                      >
                        <span class="cmg-num bg-blue-600 text-white">1</span>
                        <span>会话容量兜底</span>
                        <span class="cmg-unit bg-blue-100 text-blue-700">64k token</span>
                      </button>
                      <button
                        type="button"
                        class="cmg-hl-target inline-flex items-center gap-1.5 rounded-lg border border-blue-200 bg-white px-2.5 py-1 text-[11.5px] font-semibold text-slate-800 hover:bg-blue-50"
                        :class="hlClass(['agent_max_context_messages'], 'budget')"
                        :aria-current="isKeyActive('agent_max_context_messages') ? 'true' : undefined"
                        @click="toggleSingleKey('agent_max_context_messages')"
                      >
                        <span class="cmg-num bg-blue-600 text-white">2</span>
                        <span>最多带几条消息</span>
                        <span class="cmg-unit bg-slate-200 text-slate-700">60 条</span>
                      </button>
                    </div>
                  </div>

                  <!-- 真实会话消息条列 -->
                  <div class="flex min-h-[78px] items-stretch gap-1.5 overflow-x-auto rounded-xl border border-gray-200 bg-slate-50 p-2">
                    <div
                      v-for="(msg, idx) in currentStoryMsgs"
                      :key="`${overviewMsgIndex}-${idx}`"
                      class="flex min-w-[82px] flex-1 flex-col justify-between gap-1 rounded-lg border p-2 text-[11px] transition-all"
                      :class="storyMsgBlockClass(msg.kind)"
                    >
                      <b class="block font-semibold">{{ msg.title }}</b>
                      <small class="block text-[10px] leading-snug opacity-80">{{ msg.sub }}</small>
                    </div>
                  </div>

                  <!-- 历史压缩控制带（③ ④ ⑤） -->
                  <div class="mt-2.5 flex flex-wrap items-center gap-1.5 rounded-xl border border-violet-200 bg-violet-50/70 px-2.5 py-2 text-[11.5px] text-violet-800">
                    <b class="font-semibold">会话装不下早期对话时：</b>
                    <button
                      type="button"
                      class="cmg-hl-target inline-flex items-center gap-1 rounded-lg border border-violet-200 bg-white px-2 py-0.5 font-semibold text-slate-800 hover:bg-violet-100/70"
                      :class="hlClass(['agent_context_compaction_enabled'], 'compaction')"
                      :aria-current="isKeyActive('agent_context_compaction_enabled') ? 'true' : undefined"
                      @click="toggleSingleKey('agent_context_compaction_enabled')"
                    >
                      <span class="cmg-num bg-violet-600 text-white">3</span>
                      <span>压缩开关：{{ displayShortState('agent_context_compaction_enabled') }}</span>
                    </button>
                    <span aria-hidden="true">→</span>
                    <button
                      type="button"
                      class="cmg-hl-target inline-flex items-center gap-1 rounded-lg border border-violet-200 bg-white px-2 py-0.5 font-semibold text-slate-800 hover:bg-violet-100/70"
                      :class="hlClass(['agent_context_llm_summary_enabled'], 'compaction')"
                      :aria-current="isKeyActive('agent_context_llm_summary_enabled') ? 'true' : undefined"
                      @click="toggleSingleKey('agent_context_llm_summary_enabled')"
                    >
                      <span class="cmg-num bg-violet-600 text-white">5</span>
                      <span>摘要方式：{{ displayShortState('agent_context_llm_summary_enabled') === '关闭' ? '确定性摘录' : 'LLM 语义总结' }}</span>
                    </button>
                    <span aria-hidden="true">→</span>
                    <button
                      type="button"
                      class="cmg-hl-target inline-flex items-center gap-1 rounded-lg border border-violet-200 bg-white px-2 py-0.5 font-semibold text-slate-800 hover:bg-violet-100/70"
                      :class="hlClass(['agent_context_compaction_max_chars'], 'compaction')"
                      :aria-current="isKeyActive('agent_context_compaction_max_chars') ? 'true' : undefined"
                      @click="toggleSingleKey('agent_context_compaction_max_chars')"
                    >
                      <span class="cmg-num bg-violet-600 text-white">4</span>
                      <span>摘要卡上限：{{ displayValueOf('agent_context_compaction_max_chars') }}</span>
                    </button>
                  </div>
                </div>

                <!-- 区域 B：工具结果三条路（⑥~⑪） -->
                <div class="rounded-2xl border-[1.5px] border-orange-200 bg-gradient-to-b from-orange-50/60 via-white to-white p-3.5">
                  <div class="mb-2.5 flex flex-wrap items-center justify-between gap-2">
                    <div class="text-[13.5px] font-bold text-orange-800">
                      会话中调用工具查回结果（如 MCP 查订单表），分三条路走：
                    </div>
                    <span class="text-[11.5px] text-slate-500">页面显示 / 当前轮喂给 AI / 下一轮追问，三条路互不干扰</span>
                  </div>

                  <div class="flex flex-col gap-2">
                    <!-- 路 1：页面展示 -->
                    <button
                      type="button"
                      class="cmg-hl-target w-full rounded-xl border border-gray-200 bg-white px-3 py-2.5 text-left hover:border-orange-300"
                      :class="hlClass(['tool_log_display_max_chars'], 'tools')"
                      :aria-current="isKeyActive('tool_log_display_max_chars') ? 'true' : undefined"
                      @click="toggleSingleKey('tool_log_display_max_chars')"
                    >
                      <div class="flex flex-wrap items-center gap-1.5">
                        <span class="rounded-md bg-sky-100 px-1.5 py-0.5 text-[10.5px] font-bold text-sky-700">路 1 · 给用户看</span>
                        <span class="cmg-num bg-orange-600 text-white">6</span>
                        <b class="text-[12.5px] text-slate-900">执行过程展示上限</b>
                        <span class="cmg-unit bg-orange-100 text-orange-700">默认 4000 字符</span>
                        <span class="text-[11.5px] text-slate-500">只裁聊天界面「执行过程」里显示的字数，<strong class="font-semibold text-slate-700">完全不影响 AI 看到的数据</strong></span>
                      </div>
                    </button>

                    <!-- 路 2：当前轮两道安检门 -->
                    <div class="rounded-xl border border-gray-200 bg-white px-3 py-2.5">
                      <div class="mb-2 flex flex-wrap items-center gap-1.5">
                        <span class="rounded-md bg-orange-100 px-1.5 py-0.5 text-[10.5px] font-bold text-orange-700">路 2 · 当前轮喂给 AI</span>
                        <b class="text-[12.5px] text-slate-900">按先后过两道安检门</b>
                        <span class="text-[11.5px] text-slate-500">（执行顺序：<strong class="font-semibold text-slate-700">先 ⑪ 字符兜底 → 后 ⑩ token 上限</strong>，两者独立）</span>
                      </div>
                      <div class="grid grid-cols-1 items-stretch gap-1.5 sm:grid-cols-[minmax(0,1fr)_18px_minmax(0,1fr)_18px_minmax(0,0.82fr)]">
                        <button
                          type="button"
                          class="cmg-hl-target flex flex-col gap-1 rounded-xl border-[1.5px] border-orange-200 bg-orange-50/50 p-2.5 text-left"
                          :class="hlClass(['tool_result_hard_max_chars'], 'tools')"
                          :aria-current="isKeyActive('tool_result_hard_max_chars') ? 'true' : undefined"
                          @click="toggleSingleKey('tool_result_hard_max_chars')"
                        >
                          <div class="flex items-center gap-1.5 text-[11.5px] font-bold text-slate-900">
                            <span class="cmg-num bg-orange-600 text-white">11</span>
                            <span>安检 1 · 平台字符兜底</span>
                          </div>
                          <div><span class="cmg-unit bg-orange-100 text-orange-700">默认 1000k 字符</span></div>
                          <small class="text-[10.5px] leading-snug text-slate-500">防异常超大返回撑爆内存（仅平台包装工具）</small>
                          <span class="mt-auto self-start rounded-md border border-red-200 bg-red-50 px-1.5 py-0.5 text-[10px] font-bold text-red-700">超了直接剪掉 · 不写文件</span>
                        </button>
                        <div class="flex items-center justify-center font-bold text-slate-400 max-sm:rotate-90" aria-hidden="true">→</div>
                        <button
                          type="button"
                          class="cmg-hl-target flex flex-col gap-1 rounded-xl border-[1.5px] border-teal-200 bg-teal-50/50 p-2.5 text-left"
                          :class="hlClass(['agentscope_tool_result_limit'], 'tools')"
                          :aria-current="isKeyActive('agentscope_tool_result_limit') ? 'true' : undefined"
                          @click="toggleSingleKey('agentscope_tool_result_limit')"
                        >
                          <div class="flex items-center gap-1.5 text-[11.5px] font-bold text-slate-900">
                            <span class="cmg-num bg-teal-600 text-white">10</span>
                            <span>安检 2 · 框架 token 上限</span>
                          </div>
                          <div><span class="cmg-unit bg-blue-100 text-blue-700">默认 64k token</span></div>
                          <small class="text-[10.5px] leading-snug text-slate-500">未超直接进 AI 上下文；超了保留前段 + 卸载尾部</small>
                          <span class="mt-auto self-start rounded-md border border-teal-200 bg-teal-50 px-1.5 py-0.5 text-[10px] font-bold text-teal-700">尾部存工作区文件 · 可回读</span>
                        </button>
                        <div class="flex items-center justify-center font-bold text-slate-400 max-sm:rotate-90" aria-hidden="true">→</div>
                        <button
                          type="button"
                          class="cmg-hl-target flex flex-col gap-1 rounded-xl border border-dashed border-slate-300 bg-slate-50 p-2.5 text-left"
                          :class="hlClass(['agentscope_tool_result_limit'], 'tools')"
                          @click="toggleSingleKey('agentscope_tool_result_limit')"
                        >
                          <div class="text-[11.5px] font-bold text-slate-800">tool_result.txt</div>
                          <small class="text-[10.5px] leading-snug text-slate-500">上下文只留文件路径提示，AI 需要看后面数据时自己调工具读文件。</small>
                        </button>
                      </div>
                    </div>

                    <!-- 路 3：下一轮追问 -->
                    <div class="rounded-xl border border-gray-200 bg-white px-3 py-2.5">
                      <div class="mb-2 flex flex-wrap items-center gap-1.5">
                        <span class="rounded-md bg-emerald-100 px-1.5 py-0.5 text-[10.5px] font-bold text-emerald-700">路 3 · 下一轮追问时</span>
                        <b class="text-[12.5px] text-slate-900">把上一轮工具结果带进下一轮会话记忆（三把尺子）</b>
                      </div>
                      <div class="grid grid-cols-1 gap-2 sm:grid-cols-3">
                        <button
                          type="button"
                          class="cmg-hl-target rounded-lg border border-gray-200 bg-slate-50 p-2 text-left hover:border-orange-300"
                          :class="hlClass(['tool_run_text_plain_max_chars'], 'tools')"
                          :aria-current="isKeyActive('tool_run_text_plain_max_chars') ? 'true' : undefined"
                          @click="toggleSingleKey('tool_run_text_plain_max_chars')"
                        >
                          <div class="mb-1 flex items-center gap-1.5 text-[11.5px] font-bold text-slate-900">
                            <span class="cmg-num bg-orange-600 text-white">7</span>
                            <span>单条普通结果</span>
                          </div>
                          <span class="cmg-unit bg-orange-100 text-orange-700">默认 8000 字符</span>
                          <small class="mt-1 block text-[10.5px] leading-snug text-slate-500">查单、SQL、API 等普通结果，每条最多带入这么多字</small>
                        </button>
                        <button
                          type="button"
                          class="cmg-hl-target rounded-lg border border-gray-200 bg-slate-50 p-2 text-left hover:border-orange-300"
                          :class="hlClass(['tool_run_text_catalog_max_chars'], 'tools')"
                          :aria-current="isKeyActive('tool_run_text_catalog_max_chars') ? 'true' : undefined"
                          @click="toggleSingleKey('tool_run_text_catalog_max_chars')"
                        >
                          <div class="mb-1 flex items-center gap-1.5 text-[11.5px] font-bold text-slate-900">
                            <span class="cmg-num bg-orange-600 text-white">8</span>
                            <span>清单类结果</span>
                          </div>
                          <span class="cmg-unit bg-orange-100 text-orange-700">默认 8000 字符</span>
                          <small class="mt-1 block text-[10.5px] leading-snug text-slate-500">技能/数据集/知识库列表，按整条裁防 AI 误判“不存在”</small>
                        </button>
                        <button
                          type="button"
                          class="cmg-hl-target rounded-lg border border-gray-200 bg-slate-50 p-2 text-left hover:border-orange-300"
                          :class="hlClass(['tool_run_text_total_max_chars'], 'tools')"
                          :aria-current="isKeyActive('tool_run_text_total_max_chars') ? 'true' : undefined"
                          @click="toggleSingleKey('tool_run_text_total_max_chars')"
                        >
                          <div class="mb-1 flex items-center gap-1.5 text-[11.5px] font-bold text-slate-900">
                            <span class="cmg-num bg-orange-600 text-white">9</span>
                            <span>一轮合计上限</span>
                          </div>
                          <span class="cmg-unit bg-orange-100 text-orange-700">默认 32000 字符</span>
                          <small class="mt-1 block text-[10.5px] leading-snug text-slate-500">一轮里所有工具加起来的总额度；超了靠后的整条跳过</small>
                        </button>
                      </div>
                    </div>
                  </div>
                </div>

                <!-- 区域 C：技能目录（⑫~⑭） -->
                <div class="rounded-2xl border-[1.5px] border-cyan-200 bg-gradient-to-b from-cyan-50/60 via-white to-white p-3.5">
                  <div class="mb-2.5 flex flex-wrap items-center justify-between gap-2">
                    <div class="text-[13.5px] font-bold text-cyan-800">
                      每轮 system prompt 里的可用技能目录（[Available Skills Catalog]）
                    </div>
                    <span class="text-[11.5px] text-slate-500">先保名称 + skill_id，再用余量补描述</span>
                  </div>
                  <div class="flex flex-wrap gap-1.5">
                    <button
                      v-for="p in paramsByGroup('skills')"
                      :key="p.key"
                      type="button"
                      class="cmg-hl-target inline-flex items-center gap-1.5 rounded-lg border border-cyan-200 bg-white px-2.5 py-1 text-[11.5px] font-semibold text-slate-800 hover:bg-cyan-50"
                      :class="hlClass([p.key], 'skills')"
                      :aria-current="isKeyActive(p.key) ? 'true' : undefined"
                      @click="toggleSingleKey(p.key)"
                    >
                      <span class="cmg-num text-white" :class="badgeBgClass(p.badgeTone)">{{ p.num }}</span>
                      <span>{{ p.shortLabel }}：{{ displayValueOf(p.key) }}</span>
                    </button>
                  </div>
                  <p class="mt-2 px-0.5 text-[11px] leading-relaxed text-slate-500">
                    两遍预算：先放「名称 + skill_id」的最小行，再按顺序用剩余预算回填 description；仍放不下的条目会提示模型用
                    <code class="rounded bg-white/80 px-1 text-[10.5px]">list_available_skills(keyword=...)</code>
                    搜索。未列出 ≠ 不存在。
                  </p>
                </div>

                <!-- 进阶小字 -->
                <p class="px-1 text-[11px] leading-relaxed text-slate-400">
                  补充：AgentScope 框架内部另有默认约 80% 模型窗口的上下文压缩触发线，不在本页配置；本页 14 项控制平台侧历史预算、摘要、技能目录与工具结果配额。
                </p>

                <!-- 未知键兜底（若 configSchema.ts 未来新增尚未补充图解的键） -->
                <div
                  v-if="unregisteredKeys.length"
                  class="rounded-xl border border-dashed border-amber-300 bg-amber-50/60 p-3 text-xs text-amber-900"
                >
                  <b class="font-semibold">其余未添加图解的配置项：</b>
                  <span class="ml-1 font-mono">{{ unregisteredKeys.join('、') }}</span>
                  <span class="ml-1 text-amber-700">（暂未添加图解，仍可在配置页正常编辑）</span>
                </div>
              </div>

              <!-- 右：一屏全览（紧凑 14 项胶囊网格 + 大白话解释卡） -->
              <div class="flex flex-col gap-2.5 lg:sticky lg:top-0">
                <div class="rounded-xl border border-gray-200 bg-white p-3 shadow-sm">
                  <div class="mb-2 flex flex-wrap items-center justify-between gap-1">
                    <b class="text-xs font-bold text-slate-900">全部 14 项参数速选</b>
                    <span class="text-[11px] text-slate-400">点胶囊联动左图与下方说明</span>
                  </div>
                  <div class="flex flex-col gap-2">
                    <div v-for="grp in CONTEXT_GUIDE_GROUPS" :key="grp.id">
                      <div class="mb-1 flex items-center gap-1.5 text-[10.5px] font-bold text-slate-500">
                        <span class="h-2 w-2 rounded-full" :class="grp.dotClass" />
                        <span>{{ grp.compactLabel }}</span>
                      </div>
                      <div class="flex flex-wrap gap-1.5">
                        <button
                          v-for="p in paramsByGroup(grp.id)"
                          :key="p.key"
                          type="button"
                          class="inline-flex items-center gap-1 rounded-lg border py-0.5 pl-1 pr-2 text-[11.5px] transition-colors"
                          :class="chipClass(p)"
                          :aria-pressed="isKeyActive(p.key) ? 'true' : 'false'"
                          @click="toggleSingleKey(p.key)"
                        >
                          <span class="cmg-num-sm text-white" :class="badgeBgClass(p.badgeTone)">{{ p.num }}</span>
                          <span>{{ p.shortLabel }}</span>
                        </button>
                      </div>
                    </div>
                  </div>
                </div>

                <!-- 大白话解释卡 / 多参数协同说明 -->
                <div class="rounded-2xl border-[1.5px] border-blue-200 bg-white p-3.5 shadow-sm">
                  <template v-if="selectedSingleParam">
                    <div class="flex flex-wrap items-center gap-1.5">
                      <span class="cmg-num text-white" :class="badgeBgClass(selectedSingleParam.badgeTone)">{{ selectedSingleParam.num }}</span>
                      <h4 class="text-sm font-bold text-slate-900">{{ selectedSingleParam.title }}</h4>
                      <span class="cmg-unit" :class="unitBadgeClass(selectedSingleParam.unitType)">{{ selectedSingleParam.unit }}</span>
                    </div>
                    <div class="mt-1.5 flex flex-wrap items-center gap-1.5">
                      <code class="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-700">{{ selectedSingleParam.key }}</code>
                      <span class="text-[11px] text-slate-400">所属：{{ selectedSingleParam.groupLabel }}</span>
                    </div>
                    <div class="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg bg-slate-50 px-2.5 py-1.5 text-[11.5px] text-slate-500">
                      <span>默认：<b class="font-mono text-slate-800">{{ selectedSingleParam.defaultDisplay }}</b></span>
                      <span>
                        当前页：<b class="font-mono text-slate-800">{{ displayValueOf(selectedSingleParam.key) }}</b>
                        <span
                          v-if="isKeyUnsaved(selectedSingleParam.key)"
                          class="ml-1 rounded border border-amber-200 bg-amber-50 px-1 text-[10px] font-bold text-amber-700"
                        >未保存</span>
                        <span
                          v-else-if="!isKeyLoaded(selectedSingleParam.key)"
                          class="ml-1 rounded border border-gray-200 bg-gray-100 px-1 text-[10px] font-semibold text-gray-500"
                        >未加载</span>
                      </span>
                    </div>
                    <p class="mt-2 text-[12.5px] leading-relaxed text-slate-800">
                      {{ selectedSingleParam.plain }}
                    </p>
                    <div class="mt-2 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                      <div class="rounded-lg border border-emerald-200 bg-emerald-50/70 p-2 text-[11px] leading-snug text-emerald-900">
                        <b class="mb-0.5 block">▲ 调大 / 开启</b>
                        {{ selectedSingleParam.tuneUp }}
                      </div>
                      <div class="rounded-lg border border-amber-200 bg-amber-50/70 p-2 text-[11px] leading-snug text-amber-900">
                        <b class="mb-0.5 block">▼ 调小 / 关闭</b>
                        {{ selectedSingleParam.tuneDown }}
                      </div>
                    </div>
                    <div class="mt-2 rounded-lg border border-red-200 bg-red-50/70 px-2.5 py-1.5 text-[11px] leading-snug text-red-900">
                      {{ selectedSingleParam.myth }}
                    </div>
                    <button
                      type="button"
                      class="mt-2.5 inline-flex w-full items-center justify-center gap-1.5 rounded-lg border border-blue-200 bg-blue-50 px-3 py-1.5 text-xs font-semibold text-blue-700 transition-colors hover:border-blue-400 hover:bg-blue-100"
                      @click="handleLocate(selectedSingleParam.key)"
                    >
                      <span>去配置页定位这一项 ↗</span>
                    </button>
                  </template>

                  <template v-else-if="activeKeys.length > 1">
                    <div class="text-[13.5px] font-bold text-slate-900">
                      {{ activeBundleTitle || `已协同高亮 ${activeKeys.length} 项参数` }}
                    </div>
                    <p class="mt-1 text-xs text-slate-500">
                      点击下方任意一项，可查看完整调参说明并一键定位到配置页：
                    </p>
                    <div class="mt-2 flex flex-col gap-1.5">
                      <button
                        v-for="key in activeKeys"
                        :key="key"
                        type="button"
                        class="flex w-full items-start gap-2 rounded-lg border border-gray-200 bg-slate-50 p-2 text-left transition-colors hover:border-blue-300 hover:bg-blue-50/60"
                        @click="toggleSingleKey(key)"
                      >
                        <span
                          v-if="CONTEXT_GUIDE_PARAM_MAP[key]"
                          class="cmg-num mt-0.5 text-white"
                          :class="badgeBgClass(CONTEXT_GUIDE_PARAM_MAP[key].badgeTone)"
                        >{{ CONTEXT_GUIDE_PARAM_MAP[key].num }}</span>
                        <div class="min-w-0 flex-1">
                          <div class="flex flex-wrap items-center gap-1.5">
                            <b class="text-xs font-semibold text-slate-900">{{ CONTEXT_GUIDE_PARAM_MAP[key]?.title || key }}</b>
                            <span
                              v-if="CONTEXT_GUIDE_PARAM_MAP[key]"
                              class="cmg-unit"
                              :class="unitBadgeClass(CONTEXT_GUIDE_PARAM_MAP[key].unitType)"
                            >{{ displayValueOf(key) }}</span>
                          </div>
                          <small class="mt-0.5 block text-[11px] leading-snug text-slate-500">{{ CONTEXT_GUIDE_PARAM_MAP[key]?.plain }}</small>
                        </div>
                      </button>
                    </div>
                  </template>

                  <div v-else class="text-xs leading-relaxed text-slate-500">
                    点击左图任意带编号的模块，或上方 14 项胶囊按钮，这里会用大白话告诉你它管什么、调大调小会怎样，并支持一键定位到对应配置项。
                  </div>
                </div>
              </div>
            </div>
          </section>

          <!-- ==================== TAB 2：上下文预算 ==================== -->
          <section
            v-show="activeTab === 'budget'"
            id="cmg-panel-budget"
            role="tabpanel"
            aria-labelledby="cmg-tab-budget"
          >
            <div class="grid grid-cols-1 items-start gap-4 lg:grid-cols-[minmax(0,1.25fr)_minmax(300px,0.75fr)]">
              <div class="flex flex-col gap-3.5">
                <!-- 会话容量来源 + 聊天端同名水位线 -->
                <div class="rounded-2xl border border-gray-200 bg-white p-4 shadow-sm">
                  <div class="mb-2.5 flex flex-wrap items-center gap-2">
                    <span class="cmg-num bg-blue-600 text-white">1</span>
                    <h3 class="text-sm font-bold text-slate-900">单个聊天会话最多能装多少内容？（什么时候用模型窗口、什么时候用 ①）</h3>
                  </div>
                  <div class="mb-2.5 flex flex-wrap gap-1.5">
                    <button
                      type="button"
                      class="rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors"
                      :class="budgetMode === 'model' ? 'border-blue-600 bg-blue-600 text-white font-semibold' : 'border-gray-200 bg-slate-50 text-slate-700 hover:border-blue-300'"
                      @click="budgetMode = 'model'"
                    >
                      情况 A：智能体显式指定 / 输入框切换了 128k 模型
                    </button>
                    <button
                      type="button"
                      class="rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors"
                      :class="budgetMode === 'fallback' ? 'border-blue-600 bg-blue-600 text-white font-semibold' : 'border-gray-200 bg-slate-50 text-slate-700 hover:border-blue-300'"
                      @click="budgetMode = 'fallback'"
                    >
                      情况 B：使用系统默认模型 / 模型窗口未登记
                    </button>
                  </div>

                  <div
                    class="mb-2 rounded-xl border px-3 py-2 text-xs leading-relaxed"
                    :class="budgetMode === 'model' ? 'border-emerald-200 bg-emerald-50 text-emerald-900' : 'border-blue-200 bg-blue-50 text-blue-900'"
                  >
                    <template v-if="budgetMode === 'model'">
                      <b>当前优先采用该模型自带窗口（128k token）</b> —— 来源为智能体显式指定或输入框切换且已登记窗口，① <code class="font-mono">agent_context_max_tokens</code> 此时休眠。
                    </template>
                    <template v-else>
                      <b>走「系统默认模型」（即使注册表已登记窗口）或模型未登记窗口时，由 ① <code class="font-mono">agent_context_max_tokens</code> 直接生效（默认 64k token）</b>。
                    </template>
                  </div>

                  <div class="flex flex-wrap justify-between gap-2 text-[11.5px] text-slate-500">
                    <span>{{ budgetMode === 'model' ? '当前会话总窗口：128k token（来自显式指定模型的登记窗口）' : '当前会话总窗口：64k token（来自 ① 上下文 Token 预算）' }}</span>
                    <span>与聊天输入框「上下文使用」面板的红线 / 玫红虚线口径一致</span>
                  </div>

                  <!-- 带水位线的条 -->
                  <div
                    class="cmg-hl-target relative my-2 py-6"
                    :class="hlClass(['agent_context_max_tokens'], 'budget')"
                  >
                    <div class="flex h-10 overflow-hidden rounded-xl border border-slate-300 bg-slate-100 text-[11px] font-bold">
                      <div class="flex items-center justify-center bg-slate-300 px-1 text-slate-700 transition-all" :style="{ width: budgetMode === 'model' ? '7%' : '12.5%' }">固定 8k</div>
                      <div class="flex items-center justify-center bg-gradient-to-r from-blue-400 to-blue-600 px-1 text-white transition-all" :style="{ width: budgetMode === 'model' ? '52%' : '55%' }">
                        {{ budgetMode === 'model' ? '已用历史 66k' : '已用历史 35k' }}
                      </div>
                      <div class="flex items-center justify-center bg-blue-50 px-1 text-blue-700 transition-all" :style="{ width: budgetMode === 'model' ? '28.5%' : '20%' }">
                        {{ budgetMode === 'model' ? '剩余历史 38k' : '剩余 13k' }}
                      </div>
                      <div class="cmg-stripe flex items-center justify-center px-1 text-slate-600 transition-all" style="width: 12.5%">
                        {{ budgetMode === 'model' ? '输出预留 16k' : '输出预留 8k' }}
                      </div>
                    </div>
                    <!-- 玫红虚线：自动压缩触发线 -->
                    <div
                      class="pointer-events-none absolute top-4 bottom-4 border-l-2 border-dashed border-rose-500 transition-all"
                      :style="{ left: budgetMode === 'model' ? '78%' : '75%' }"
                    >
                      <span class="absolute -top-5 left-0 -translate-x-1/2 whitespace-nowrap rounded border border-rose-200 bg-rose-50 px-1.5 py-0.5 text-[10.5px] font-bold text-rose-600">
                        自动压缩触发线 {{ budgetMode === 'model' ? '104k' : '48k' }}
                      </span>
                    </div>
                    <!-- 红色实线：请求输入上限 -->
                    <div
                      class="pointer-events-none absolute top-4 bottom-4 border-l-2 border-red-600"
                      style="left: 87.5%"
                    >
                      <span class="absolute -bottom-5 left-0 -translate-x-[82%] whitespace-nowrap rounded border border-red-200 bg-red-50 px-1.5 py-0.5 text-[10.5px] font-bold text-red-600">
                        请求输入上限 {{ budgetMode === 'model' ? '112k' : '56k' }}
                      </span>
                    </div>
                  </div>

                  <p class="mt-2 text-[11.5px] leading-relaxed text-slate-500">
                    <b class="text-slate-700">两条线怎么看：</b>① <b class="text-red-600">红色实线「请求输入上限」</b>= 总窗口减去「输出预留」；② <b class="text-rose-600">玫红虚线「自动压缩触发线」</b>= 扣除固定开销（系统指令/工具定义）后的历史预算红线，对话越过它就触发「历史压缩」。
                  </p>
                </div>

                <!-- Token vs 条数双闸门 -->
                <div class="rounded-2xl border border-gray-200 bg-white p-4 shadow-sm">
                  <div class="mb-2.5 flex flex-wrap items-center gap-2">
                    <span class="cmg-num bg-blue-600 text-white">2</span>
                    <h3 class="text-sm font-bold text-slate-900">Token 容量与消息条数两把尺子，谁先撞线谁截断最早历史</h3>
                  </div>
                  <div class="mb-2.5 flex flex-wrap gap-1.5">
                    <button
                      type="button"
                      class="rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors"
                      :class="wallMode === 'short-many' ? 'border-blue-600 bg-blue-600 text-white font-semibold' : 'border-gray-200 bg-slate-50 text-slate-700 hover:border-blue-300'"
                      @click="wallMode = 'short-many'"
                    >
                      场景 A：快问快答聊了 65 条短消息
                    </button>
                    <button
                      type="button"
                      class="rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors"
                      :class="wallMode === 'long-few' ? 'border-blue-600 bg-blue-600 text-white font-semibold' : 'border-gray-200 bg-slate-50 text-slate-700 hover:border-blue-300'"
                      @click="wallMode = 'long-few'"
                    >
                      场景 B：只聊了 12 条，但每条贴了长文档
                    </button>
                  </div>
                  <p class="text-xs text-slate-700">
                    <template v-if="wallMode === 'short-many'">
                      本会话已有 <b>65 条</b>短消息（Token 仅占 12%）→ 先撞上 <b>② 历史消息条数上限（60 条）</b>！最早的第 1~5 条被移出窗口：
                    </template>
                    <template v-else>
                      本会话仅 <b>12 条</b>消息（远未到 ② 60 条），但每条都很长 → 先撞上 <b>Token 自动压缩触发线</b>！最早的第 1~4 条被压缩或移出：
                    </template>
                  </p>
                  <div
                    class="cmg-hl-target mt-2 flex flex-wrap gap-1 rounded-xl border border-gray-200 bg-slate-50 p-2.5"
                    :class="hlClass(['agent_max_context_messages'], 'budget')"
                  >
                    <template v-if="wallMode === 'short-many'">
                      <span
                        v-for="n in 65"
                        :key="`m-${n}`"
                        class="flex h-5 w-6 items-center justify-center rounded font-mono text-[9.5px] font-bold"
                        :class="n <= 5
                          ? 'border border-dashed border-red-300 bg-red-100 text-red-700 line-through opacity-75'
                          : 'border border-blue-300 bg-blue-100 text-blue-800'"
                      >{{ n }}</span>
                    </template>
                    <template v-else>
                      <span
                        v-for="n in 12"
                        :key="`l-${n}`"
                        class="flex h-6 items-center justify-center rounded px-2 font-mono text-[10px] font-bold"
                        :class="n <= 4
                          ? 'border border-dashed border-red-300 bg-red-100 text-red-700 line-through opacity-75'
                          : (n === 5 ? 'border border-amber-300 bg-amber-100 text-amber-800' : 'border border-blue-300 bg-blue-100 text-blue-800')"
                      >第{{ n }}条</span>
                    </template>
                  </div>
                  <div class="mt-2 flex flex-wrap gap-3 text-[11px] text-slate-500">
                    <span>蓝色 = 本次会发给 AI 看的历史消息</span>
                    <span>红色划线 = 超出上限的早期消息（开启「历史压缩」时会转成摘要卡）</span>
                  </div>
                </div>
              </div>

              <!-- 右侧参数卡 -->
              <div class="flex flex-col gap-2.5">
                <div class="text-xs font-bold text-slate-600">本组参数卡（点击高亮左侧对应位置）</div>
                <div
                  v-for="p in paramsByGroup('budget')"
                  :key="p.key"
                  role="button"
                  tabindex="0"
                  :aria-pressed="isKeyActive(p.key) ? 'true' : 'false'"
                  class="cursor-pointer rounded-xl border-[1.5px] bg-white p-3 transition-all focus:outline-none focus:ring-2 focus:ring-blue-500/35"
                  :class="isKeyActive(p.key) ? 'border-blue-600 ring-2 ring-blue-500/15' : 'border-gray-200 hover:border-blue-300'"
                  @click="toggleSingleKey(p.key)"
                  @keydown.enter.self="toggleSingleKey(p.key)"
                  @keydown.space.self.prevent="toggleSingleKey(p.key)"
                >
                  <div class="flex flex-wrap items-center gap-1.5">
                    <span class="cmg-num text-white" :class="badgeBgClass(p.badgeTone)">{{ p.num }}</span>
                    <b class="text-[13px] text-slate-900">{{ p.title }}</b>
                    <span class="cmg-unit" :class="unitBadgeClass(p.unitType)">{{ p.unit }}</span>
                    <span v-if="isKeyUnsaved(p.key)" class="rounded border border-amber-200 bg-amber-50 px-1 text-[10px] font-bold text-amber-700">未保存</span>
                    <span v-else-if="!isKeyLoaded(p.key)" class="rounded border border-gray-200 bg-gray-100 px-1 text-[10px] font-semibold text-gray-500">未加载</span>
                  </div>
                  <div class="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-slate-500">
                    <code class="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-slate-700">{{ p.key }}</code>
                    <span>默认 <b class="font-mono text-slate-800">{{ p.defaultDisplay }}</b> · 当前 <b class="font-mono text-slate-800">{{ displayValueOf(p.key) }}</b></span>
                  </div>
                  <p class="mt-1.5 text-xs leading-relaxed text-slate-700">{{ p.plain }}</p>
                  <div class="mt-1.5 border-t border-dashed border-gray-200 pt-1.5 text-[11px] leading-snug text-slate-500">
                    ▲ {{ p.tuneUp }}<br />▼ {{ p.tuneDown }}
                  </div>
                  <div class="mt-2 flex justify-end">
                    <button
                      type="button"
                      class="rounded-md border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-[11px] font-semibold text-blue-700 hover:bg-blue-100"
                      @click.stop="handleLocate(p.key)"
                    >
                      去配置页定位 ↗
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </section>

          <!-- ==================== TAB 3：历史压缩 ==================== -->
          <section
            v-show="activeTab === 'compaction'"
            id="cmg-panel-compaction"
            role="tabpanel"
            aria-labelledby="cmg-tab-compaction"
          >
            <div class="grid grid-cols-1 items-start gap-4 lg:grid-cols-[minmax(0,1.25fr)_minmax(300px,0.75fr)]">
              <div class="flex flex-col gap-3.5">
                <div class="rounded-2xl border border-gray-200 bg-white p-4 shadow-sm">
                  <div class="mb-2.5 flex flex-wrap items-center gap-1.5">
                    <span class="cmg-num bg-violet-600 text-white">3</span>
                    <span class="cmg-num bg-violet-600 text-white">5</span>
                    <h3 class="text-sm font-bold text-slate-900">会话超过预算了：切换 3 种组合，直接看 AI 眼前留住了什么</h3>
                  </div>
                  <div class="mb-3 flex flex-wrap gap-1.5">
                    <button
                      type="button"
                      class="rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors"
                      :class="compactionMode === 'llm' ? 'border-violet-600 bg-violet-600 text-white font-semibold' : 'border-gray-200 bg-slate-50 text-slate-700 hover:border-violet-300'"
                      @click="compactionMode = 'llm'"
                    >
                      ③开 + ⑤开：AI 语义摘要（默认推荐）
                    </button>
                    <button
                      type="button"
                      class="rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors"
                      :class="compactionMode === 'det' ? 'border-violet-600 bg-violet-600 text-white font-semibold' : 'border-gray-200 bg-slate-50 text-slate-700 hover:border-violet-300'"
                      @click="compactionMode = 'det'"
                    >
                      ③开 + ⑤关：机械首尾摘录
                    </button>
                    <button
                      type="button"
                      class="rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors"
                      :class="compactionMode === 'off' ? 'border-violet-600 bg-violet-600 text-white font-semibold' : 'border-gray-200 bg-slate-50 text-slate-700 hover:border-violet-300'"
                      @click="compactionMode = 'off'"
                    >
                      ③关：不压缩，直接丢弃
                    </button>
                  </div>

                  <div class="grid grid-cols-1 items-stretch gap-2 sm:grid-cols-[1fr_22px_1fr]">
                    <div class="flex flex-col gap-1.5 rounded-xl border border-gray-200 bg-slate-50 p-2.5">
                      <div class="flex items-center justify-between text-[11.5px] font-bold text-slate-600">
                        <span>本会话原始记录（已超预算）</span>
                        <span>共 8 轮</span>
                      </div>
                      <div class="rounded-lg border border-gray-200 bg-white p-2 text-[11.5px] leading-snug">
                        <b class="block text-[11px] text-slate-500">第 1 轮 · 用户</b>
                        查华东区 Q3 订单，排除测试账号。
                      </div>
                      <div class="rounded-lg border border-gray-200 bg-white p-2 text-[11.5px] leading-snug">
                        <b class="block text-[11px] text-slate-500">第 2 轮 · AI + 工具</b>
                        查出 1,240 笔，异常退单集中在「星辰物流」与「海川贸易」。
                      </div>
                      <div class="rounded-lg border border-gray-200 bg-white p-2 text-[11.5px] leading-snug">
                        <b class="block text-[11px] text-slate-500">第 3~5 轮 · 讨论</b>
                        确认星辰物流因接口重试重复下单 18 次，金额 42.6 万。
                      </div>
                      <div class="rounded-lg border border-blue-200 bg-blue-50 p-2 text-[11.5px] leading-snug text-blue-900">
                        <b class="block text-[11px] text-blue-700">第 6~8 轮 · 最近对话</b>
                        现在帮我按月份出汇报表格，并标出重点跟进项。
                      </div>
                    </div>

                    <div class="flex items-center justify-center font-bold text-violet-600 max-sm:rotate-90" aria-hidden="true">→</div>

                    <div
                      class="cmg-hl-target flex flex-col gap-1.5 rounded-xl border border-gray-200 bg-slate-50 p-2.5"
                      :class="hlClass(['agent_context_compaction_enabled', 'agent_context_llm_summary_enabled'], 'compaction')"
                    >
                      <template v-if="compactionMode === 'llm'">
                        <div class="flex items-center justify-between text-[11.5px] font-bold text-slate-600">
                          <span>AI 实际看到的上下文</span>
                          <span class="text-violet-700">保留记忆 + 省空间</span>
                        </div>
                        <div class="rounded-lg border-[1.5px] border-violet-500 bg-violet-50 p-2 text-[11.5px] leading-snug text-violet-950">
                          <b class="block text-[11px] text-violet-700">✨ AI 语义摘要卡（自动插入最前）</b>
                          用户排查华东区 Q3 订单（排除测试账号），共 1,240 笔；异常退单主要为「星辰物流」（接口重试重复下单 18 次，42.6 万）与「海川贸易」。
                        </div>
                        <div class="rounded-lg border border-blue-200 bg-blue-50 p-2 text-[11.5px] leading-snug text-blue-900">
                          <b class="block text-[11px] text-blue-700">第 6~8 轮 · 最近对话（原样保留）</b>
                          现在帮我按月份出汇报表格，并标出重点跟进项。
                        </div>
                        <p class="mt-auto text-[11px] text-slate-500">
                          若摘要模型偶尔超时或失败，会自动降级为确定性摘录，不会让对话报错。
                        </p>
                      </template>
                      <template v-else-if="compactionMode === 'det'">
                        <div class="flex items-center justify-between text-[11.5px] font-bold text-slate-600">
                          <span>AI 实际看到的上下文</span>
                          <span class="text-amber-700">零额外模型成本</span>
                        </div>
                        <div class="rounded-lg border-[1.5px] border-amber-300 bg-amber-50 p-2 text-[11.5px] leading-snug text-amber-950">
                          <b class="block text-[11px] text-amber-800">✂️ 确定性首尾摘录卡（不调 LLM）</b>
                          [第1轮] 查华东区 Q3 订单，排除测试账号…<br />
                          [第2轮] 查出 1,240 笔，异常退单集中在「星辰物流」…<br />
                          [第3~5轮] 确认星辰物流因接口重试重复下单 18 次…
                        </div>
                        <div class="rounded-lg border border-blue-200 bg-blue-50 p-2 text-[11.5px] leading-snug text-blue-900">
                          <b class="block text-[11px] text-blue-700">第 6~8 轮 · 最近对话（原样保留）</b>
                          现在帮我按月份出汇报表格，并标出重点跟进项。
                        </div>
                      </template>
                      <template v-else>
                        <div class="flex items-center justify-between text-[11.5px] font-bold text-slate-600">
                          <span>AI 实际看到的上下文</span>
                          <span class="text-red-600">早期记忆清空</span>
                        </div>
                        <div class="rounded-lg border border-dashed border-red-300 bg-red-50 p-2 text-[11.5px] leading-snug text-red-900 line-through opacity-85">
                          <b class="block text-[11px]">第 1~5 轮（直接丢弃）</b>
                          华东区口径、星辰物流 42.6 万等结论全部消失，AI 不再记得！
                        </div>
                        <div class="rounded-lg border border-blue-200 bg-blue-50 p-2 text-[11.5px] leading-snug text-blue-900">
                          <b class="block text-[11px] text-blue-700">第 6~8 轮 · 最近对话（原样保留）</b>
                          现在帮我按月份出汇报表格，并标出重点跟进项。
                        </div>
                        <p class="mt-auto text-[11px] text-red-600">
                          此时 AI 可能会反问：“请问您要查哪个区域的订单？重点跟进项是什么？”
                        </p>
                      </template>
                    </div>
                  </div>
                </div>

                <!-- 摘录正文长度上限对比 -->
                <div
                  class="cmg-hl-target rounded-2xl border border-gray-200 bg-white p-4 shadow-sm"
                  :class="hlClass(['agent_context_compaction_max_chars'], 'compaction')"
                >
                  <div class="mb-2.5 flex flex-wrap items-center gap-2">
                    <span class="cmg-num bg-violet-600 text-white">4</span>
                    <h3 class="text-sm font-bold text-slate-900">摘录正文长度上限（单条旧消息最多占「总额 ÷ 8」）</h3>
                  </div>
                  <div class="mb-2.5 flex flex-wrap gap-1.5">
                    <button
                      v-for="len in [1200, 4000, 8000]"
                      :key="len"
                      type="button"
                      class="rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors"
                      :class="compactionLen === len ? 'border-violet-600 bg-violet-600 text-white font-semibold' : 'border-gray-200 bg-slate-50 text-slate-700 hover:border-violet-300'"
                      @click="compactionLen = len"
                    >
                      设为 {{ len }} 字{{ len === 4000 ? '（默认推荐）' : (len === 1200 ? '（偏紧）' : '（宽松）') }}
                    </button>
                  </div>
                  <div
                    class="rounded-xl border p-3 text-xs leading-relaxed"
                    :class="compactionLen === 1200 ? 'border-amber-300 bg-amber-50 text-amber-950' : 'border-violet-300 bg-violet-50 text-violet-950'"
                  >
                    <template v-if="compactionLen === 1200">
                      <b class="mb-0.5 block">单条配额仅约 150 字符（偏短）</b>
                      “查出 1,240 笔，异常退单集中在星辰物流，金额为 42.6 万，原因系接口重… [被截断]” — 关键结论容易切在半句上。
                    </template>
                    <template v-else-if="compactionLen === 4000">
                      <b class="mb-0.5 block">单条配额约 500 字符（默认推荐）</b>
                      完整保留背景、核心数据（1,240 笔 / 星辰物流 18 次 / 42.6 万）与后续待办，既清晰又不占过多空间。
                    </template>
                    <template v-else>
                      <b class="mb-0.5 block">单条配额约 1000 字符（宽松）</b>
                      可保留更多长段落细节，适合单轮工具结论非常长的复杂排查；但超过 8000 后摘要本身也会挤占新对话空间。
                    </template>
                  </div>
                </div>
              </div>

              <!-- 右侧参数卡 -->
              <div class="flex flex-col gap-2.5">
                <div class="text-xs font-bold text-slate-600">本组参数卡（点击高亮左侧对应位置）</div>
                <div
                  v-for="p in paramsByGroup('compaction')"
                  :key="p.key"
                  role="button"
                  tabindex="0"
                  :aria-pressed="isKeyActive(p.key) ? 'true' : 'false'"
                  class="cursor-pointer rounded-xl border-[1.5px] bg-white p-3 transition-all focus:outline-none focus:ring-2 focus:ring-violet-500/35"
                  :class="isKeyActive(p.key) ? 'border-violet-600 ring-2 ring-violet-500/15' : 'border-gray-200 hover:border-violet-300'"
                  @click="toggleSingleKey(p.key)"
                  @keydown.enter.self="toggleSingleKey(p.key)"
                  @keydown.space.self.prevent="toggleSingleKey(p.key)"
                >
                  <div class="flex flex-wrap items-center gap-1.5">
                    <span class="cmg-num text-white" :class="badgeBgClass(p.badgeTone)">{{ p.num }}</span>
                    <b class="text-[13px] text-slate-900">{{ p.title }}</b>
                    <span class="cmg-unit" :class="unitBadgeClass(p.unitType)">{{ p.unit }}</span>
                    <span v-if="isKeyUnsaved(p.key)" class="rounded border border-amber-200 bg-amber-50 px-1 text-[10px] font-bold text-amber-700">未保存</span>
                    <span v-else-if="!isKeyLoaded(p.key)" class="rounded border border-gray-200 bg-gray-100 px-1 text-[10px] font-semibold text-gray-500">未加载</span>
                  </div>
                  <div class="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-slate-500">
                    <code class="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-slate-700">{{ p.key }}</code>
                    <span>默认 <b class="font-mono text-slate-800">{{ p.defaultDisplay }}</b> · 当前 <b class="font-mono text-slate-800">{{ displayValueOf(p.key) }}</b></span>
                  </div>
                  <p class="mt-1.5 text-xs leading-relaxed text-slate-700">{{ p.plain }}</p>
                  <div class="mt-1.5 border-t border-dashed border-gray-200 pt-1.5 text-[11px] leading-snug text-slate-500">
                    ▲ {{ p.tuneUp }}<br />▼ {{ p.tuneDown }}
                  </div>
                  <div class="mt-2 flex justify-end">
                    <button
                      type="button"
                      class="rounded-md border border-violet-200 bg-violet-50 px-2.5 py-0.5 text-[11px] font-semibold text-violet-700 hover:bg-violet-100"
                      @click.stop="handleLocate(p.key)"
                    >
                      去配置页定位 ↗
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </section>

          <!-- ==================== TAB 4：工具结果配额 ==================== -->
          <section
            v-show="activeTab === 'tools'"
            id="cmg-panel-tools"
            role="tabpanel"
            aria-labelledby="cmg-tab-tools"
          >
            <div class="grid grid-cols-1 items-start gap-4 lg:grid-cols-[minmax(0,1.25fr)_minmax(300px,0.75fr)]">
              <div class="flex flex-col gap-3.5">
                <!-- 样本选择器：⑪ → ⑩ → ⑥ -->
                <div class="rounded-2xl border border-gray-200 bg-white p-4 shadow-sm">
                  <div class="mb-2.5 flex flex-wrap items-center gap-1.5">
                    <span class="cmg-num bg-orange-600 text-white">11</span>
                    <span class="cmg-num bg-teal-600 text-white">10</span>
                    <span class="cmg-num bg-orange-600 text-white">6</span>
                    <h3 class="text-sm font-bold text-slate-900">拿同一份 MCP 工具返回值，切换大小看「当前轮」与「页面展示」怎么处理</h3>
                  </div>
                  <div class="mb-3 flex flex-wrap gap-1.5">
                    <button
                      type="button"
                      class="rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors"
                      :class="toolSample === 'small' ? 'border-orange-600 bg-orange-600 text-white font-semibold' : 'border-gray-200 bg-slate-50 text-slate-700 hover:border-orange-300'"
                      @click="toolSample = 'small'"
                    >
                      样本 1：小结果（3,000 字）
                    </button>
                    <button
                      type="button"
                      class="rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors"
                      :class="toolSample === 'large' ? 'border-orange-600 bg-orange-600 text-white font-semibold' : 'border-gray-200 bg-slate-50 text-slate-700 hover:border-orange-300'"
                      @click="toolSample = 'large'"
                    >
                      样本 2：大结果（180,000 字 ≈ 90k token）
                    </button>
                    <button
                      type="button"
                      class="rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors"
                      :class="toolSample === 'huge' ? 'border-orange-600 bg-orange-600 text-white font-semibold' : 'border-gray-200 bg-slate-50 text-slate-700 hover:border-orange-300'"
                      @click="toolSample = 'huge'"
                    >
                      样本 3：异常超大（1,500,000 字）
                    </button>
                  </div>

                  <!-- 当前轮三色去向条 -->
                  <div
                    class="cmg-hl-target mb-3 rounded-xl border border-gray-200 bg-slate-50 p-3"
                    :class="hlClass(['tool_result_hard_max_chars', 'agentscope_tool_result_limit'], 'tools')"
                  >
                    <p class="text-xs leading-relaxed text-slate-800">
                      <template v-if="toolSample === 'small'">
                        <b>MCP 返回 3,000 字符（≈ 1.5k token）</b> → ⑪ 字符兜底（100 万）<b>通过</b> → ⑩ token 上限（64k）<b>通过</b>！
                      </template>
                      <template v-else-if="toolSample === 'large'">
                        <b>MCP 返回 180,000 字符（≈ 90k token）</b> → 先过 ⑪ 平台 100 万字兜底（<b>未超，完整放行</b>）→ 再过 ⑩ AgentScope 64k token 上限（<b>超了，自动拆分</b>）：
                      </template>
                      <template v-else>
                        <b>MCP 异常返回 1,500,000 字符</b> → 先撞上 <b>⑪ 平台 100 万字兜底</b>（多出的 50 万字直接剪掉丢弃、不写文件）→ 留下的 100 万字再过 <b>⑩ 64k token 上限</b>（前段进上下文 + 尾部存文件）：
                      </template>
                    </p>
                    <div class="mt-2 flex h-7 overflow-hidden rounded-lg border border-slate-300 bg-white text-[11px] font-bold text-white">
                      <template v-if="toolSample === 'small'">
                        <div class="flex w-full items-center justify-center bg-blue-500 px-2">100% 完整直接进入 AI 上下文（无需写文件）</div>
                      </template>
                      <template v-else-if="toolSample === 'large'">
                        <div class="flex items-center justify-center bg-blue-500 px-2" style="width: 68%">前 64k token 直接进上下文</div>
                        <div class="flex items-center justify-center bg-teal-600 px-2" style="width: 32%">尾部写入 tool_result.txt</div>
                      </template>
                      <template v-else>
                        <div class="flex items-center justify-center bg-blue-500 px-1.5" style="width: 24%">前 64k 进上下文</div>
                        <div class="flex items-center justify-center bg-teal-600 px-1.5" style="width: 43%">中间存 tool_result.txt</div>
                        <div class="flex items-center justify-center bg-red-500 px-1.5" style="width: 33%">超 100 万字直接丢弃</div>
                      </template>
                    </div>
                  </div>

                  <!-- 聊天界面执行过程模拟 -->
                  <div
                    class="cmg-hl-target rounded-xl border border-gray-200 bg-white p-3 text-xs"
                    :class="hlClass(['tool_log_display_max_chars'], 'tools')"
                  >
                    <div class="mb-1.5 flex items-center justify-between font-semibold text-slate-700">
                      <span>聊天界面「执行过程」卡片（受 ⑥ {{ displayValueOf('tool_log_display_max_chars') }} 控制）</span>
                      <span :class="toolSample === 'small' ? 'text-emerald-600' : 'text-amber-600'">
                        {{ toolSample === 'small' ? '完整展示' : '界面折叠展示' }}
                      </span>
                    </div>
                    <pre class="overflow-x-auto rounded-lg border border-gray-200 bg-slate-50 p-2 font-mono text-[11px] leading-relaxed text-slate-700">{{ toolUiPreviewText }}</pre>
                    <span
                      v-if="toolSample !== 'small'"
                      class="mt-1.5 inline-flex items-center rounded-md border border-blue-200 bg-blue-50 px-2 py-0.5 text-[11px] font-semibold text-blue-700"
                    >
                      查看完整输出（仅界面截断，不影响 AI 看到的 64k + 文件）
                    </span>
                  </div>

                  <div class="mt-2.5 rounded-lg border border-dashed border-slate-300 bg-slate-50/70 px-3 py-2 text-[11px] leading-relaxed text-slate-500">
                    <b class="text-slate-700">单位换算参考：</b>中文约 1.5~2 字符 ≈ 1 token，英文/JSON 约 3~4 字符 ≈ 1 token（所以 ⑪ 按字符、⑩ 按 token 是两把不同的尺子）。<br />
                    <b class="text-slate-700">适用范围提醒：</b>⑪ 平台字符兜底只对平台包装工具（MCP / API / 脚本 / 内置）生效；Read / Grep / Bash 等原生工具成功返回时跳过 ⑪，直接走 ⑩。
                  </div>
                </div>

                <!-- 下一轮追问：⑦ ⑧ ⑨ 积木块 -->
                <div class="rounded-2xl border border-gray-200 bg-white p-4 shadow-sm">
                  <div class="mb-2 flex flex-wrap items-center gap-1.5">
                    <span class="cmg-num bg-orange-600 text-white">7</span>
                    <span class="cmg-num bg-orange-600 text-white">8</span>
                    <span class="cmg-num bg-orange-600 text-white">9</span>
                    <h3 class="text-sm font-bold text-slate-900">到了下一轮追问：上一轮的多个工具结果怎么带进会话记忆？</h3>
                  </div>
                  <p class="mb-2.5 text-xs leading-relaxed text-slate-500">
                    假设上一轮 AI 调了 4 个工具，下面展示 <b class="text-slate-700">⑦ 单条上限（8000）</b>、<b class="text-slate-700">⑧ 清单上限（8000）</b>、<b class="text-slate-700">⑨ 合计上限（32000）</b> 的配合（总字数超 32000 时，第 4 个工具整条跳过，不会把 JSON 拦腰截断）：
                  </p>
                  <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <div
                      class="cmg-hl-target rounded-xl border border-amber-200 bg-amber-50/70 p-2.5 text-[11px] text-amber-900"
                      :class="hlClass(['tool_run_text_plain_max_chars'], 'tools')"
                    >
                      <b class="mb-0.5 block text-xs">工具 1 · 订单明细（普通）</b>
                      原始 14,000 字 → 过 <b>⑦ 8000 字</b><br />保留前 8,000 字
                    </div>
                    <div
                      class="cmg-hl-target rounded-xl border border-amber-200 bg-amber-50/70 p-2.5 text-[11px] text-amber-900"
                      :class="hlClass(['tool_run_text_catalog_max_chars'], 'tools')"
                    >
                      <b class="mb-0.5 block text-xs">工具 2 · 数据集列表（清单）</b>
                      原始 11,000 字 → 过 <b>⑧ 8000 字</b><br />按完整条目保留 8,000 字
                    </div>
                    <div
                      class="cmg-hl-target rounded-xl border border-emerald-200 bg-emerald-50/70 p-2.5 text-[11px] text-emerald-900"
                      :class="hlClass(['tool_run_text_plain_max_chars'], 'tools')"
                    >
                      <b class="mb-0.5 block text-xs">工具 3 · 汇总指标（普通）</b>
                      原始 7,500 字 → 未超 ⑦<br />完整保留 7,500 字（累计 23,500）
                    </div>
                    <div
                      class="cmg-hl-target rounded-xl border border-dashed border-red-300 bg-red-50/70 p-2.5 text-[11px] text-red-900"
                      :class="hlClass(['tool_run_text_total_max_chars'], 'tools')"
                    >
                      <b class="mb-0.5 block text-xs">工具 4 · 历史日志（普通）</b>
                      原需 9,000 字 → 会超 <b>⑨ 合计 32,000</b><br />整条跳过（提示“另有 1 条未保留”）
                    </div>
                  </div>
                </div>
              </div>

              <!-- 右侧 6 张参数卡 -->
              <div class="flex flex-col gap-2.5">
                <div class="text-xs font-bold text-slate-600">本组参数卡（点击高亮左侧对应位置）</div>
                <div
                  v-for="p in paramsByGroup('tools')"
                  :key="p.key"
                  role="button"
                  tabindex="0"
                  :aria-pressed="isKeyActive(p.key) ? 'true' : 'false'"
                  class="cursor-pointer rounded-xl border-[1.5px] bg-white p-3 transition-all focus:outline-none focus:ring-2 focus:ring-orange-500/35"
                  :class="isKeyActive(p.key) ? 'border-orange-500 ring-2 ring-orange-500/15' : 'border-gray-200 hover:border-orange-300'"
                  @click="toggleSingleKey(p.key)"
                  @keydown.enter.self="toggleSingleKey(p.key)"
                  @keydown.space.self.prevent="toggleSingleKey(p.key)"
                >
                  <div class="flex flex-wrap items-center gap-1.5">
                    <span class="cmg-num text-white" :class="badgeBgClass(p.badgeTone)">{{ p.num }}</span>
                    <b class="text-[13px] text-slate-900">{{ p.title }}</b>
                    <span class="cmg-unit" :class="unitBadgeClass(p.unitType)">{{ p.unit }}</span>
                    <span v-if="isKeyUnsaved(p.key)" class="rounded border border-amber-200 bg-amber-50 px-1 text-[10px] font-bold text-amber-700">未保存</span>
                    <span v-else-if="!isKeyLoaded(p.key)" class="rounded border border-gray-200 bg-gray-100 px-1 text-[10px] font-semibold text-gray-500">未加载</span>
                  </div>
                  <div class="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-slate-500">
                    <code class="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-slate-700">{{ p.key }}</code>
                    <span>默认 <b class="font-mono text-slate-800">{{ p.defaultDisplay }}</b> · 当前 <b class="font-mono text-slate-800">{{ displayValueOf(p.key) }}</b></span>
                  </div>
                  <p class="mt-1.5 text-xs leading-relaxed text-slate-700">{{ p.plain }}</p>
                  <div class="mt-1.5 border-t border-dashed border-gray-200 pt-1.5 text-[11px] leading-snug text-slate-500">
                    ▲ {{ p.tuneUp }}<br />▼ {{ p.tuneDown }}
                  </div>
                  <div class="mt-2 flex justify-end">
                    <button
                      type="button"
                      class="rounded-md border border-orange-200 bg-orange-50 px-2.5 py-0.5 text-[11px] font-semibold text-orange-700 hover:bg-orange-100"
                      @click.stop="handleLocate(p.key)"
                    >
                      去配置页定位 ↗
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </section>

          <!-- ==================== TAB 5：技能目录 ==================== -->
          <section
            v-show="activeTab === 'skills'"
            id="cmg-panel-skills"
            role="tabpanel"
            aria-labelledby="cmg-tab-skills"
          >
            <div class="grid grid-cols-1 items-start gap-3.5 lg:grid-cols-[minmax(0,1.35fr)_minmax(310px,0.85fr)]">
              <div class="flex flex-col gap-3">
                <div class="rounded-2xl border-[1.5px] border-cyan-200 bg-gradient-to-b from-cyan-50/60 via-white to-white p-3.5">
                  <div class="mb-2.5 flex flex-wrap items-center justify-between gap-2">
                    <div class="text-[13.5px] font-bold text-cyan-800">
                      每轮 system prompt 的技能目录：两遍预算怎么裁
                    </div>
                    <span class="text-[11.5px] text-slate-500">先保名字 + skill_id → 再回填 description → 超出提示搜索</span>
                  </div>

                  <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <button
                      type="button"
                      class="cmg-hl-target rounded-xl border border-cyan-200 bg-white p-2.5 text-left hover:border-cyan-400"
                      :class="hlClass(['skill_catalog_max_chars'], 'skills')"
                      :aria-current="isKeyActive('skill_catalog_max_chars') ? 'true' : undefined"
                      @click="toggleSingleKey('skill_catalog_max_chars')"
                    >
                      <div class="mb-1 flex flex-wrap items-center gap-1.5 text-[11.5px] font-bold text-slate-900">
                        <span class="cmg-num text-white" :class="badgeBgClass('skills')">12</span>
                        <span>Pass A · 先保最小行</span>
                      </div>
                      <div class="text-[11.5px] leading-relaxed text-slate-600">
                        每条只放 <code class="rounded bg-slate-100 px-1 text-[10.5px]">- 名称（skill_id: id，scope）</code>；
                        整个目录含标题、条目与末尾提示，上限是
                        <b class="font-mono text-slate-800">{{ displayValueOf('skill_catalog_max_chars') }}</b>。
                      </div>
                    </button>

                    <button
                      type="button"
                      class="cmg-hl-target rounded-xl border border-cyan-200 bg-white p-2.5 text-left hover:border-cyan-400"
                      :class="hlClass(['skill_catalog_desc_chars'], 'skills')"
                      :aria-current="isKeyActive('skill_catalog_desc_chars') ? 'true' : undefined"
                      @click="toggleSingleKey('skill_catalog_desc_chars')"
                    >
                      <div class="mb-1 flex flex-wrap items-center gap-1.5 text-[11.5px] font-bold text-slate-900">
                        <span class="cmg-num text-white" :class="badgeBgClass('skills')">13</span>
                        <span>Pass B · 再用余量回填描述</span>
                      </div>
                      <div class="text-[11.5px] leading-relaxed text-slate-600">
                        按顺序给已保住的条目补 description，单条最多
                        <b class="font-mono text-slate-800">{{ displayValueOf('skill_catalog_desc_chars') }}</b>；
                        放不下就保留仅名称 + skill_id，不会丢技能名。
                      </div>
                    </button>
                  </div>

                  <button
                    type="button"
                    class="cmg-hl-target mt-2 w-full rounded-xl border border-cyan-200 bg-white p-2.5 text-left hover:border-cyan-400"
                    :class="hlClass(['skill_catalog_max_entries'], 'skills')"
                    :aria-current="isKeyActive('skill_catalog_max_entries') ? 'true' : undefined"
                    @click="toggleSingleKey('skill_catalog_max_entries')"
                  >
                    <div class="mb-1 flex flex-wrap items-center gap-1.5 text-[11.5px] font-bold text-slate-900">
                      <span class="cmg-num text-white" :class="badgeBgClass('skills')">14</span>
                      <span>条数上限 · 最多让模型看到多少条</span>
                    </div>
                    <div class="text-[11.5px] leading-relaxed text-slate-600">
                      最多列 <b class="font-mono text-slate-800">{{ displayValueOf('skill_catalog_max_entries') }}</b>；
                      超出的条目会显示「另有 N 个未列出」，并提示模型用
                      <code class="rounded bg-slate-100 px-1 text-[10.5px]">list_available_skills(keyword=...)</code>
                      搜索。未列出 ≠ 不存在，实际条数还受 ⑫ 总预算约束。
                    </div>
                  </button>
                </div>

                <p class="px-1 text-[11px] leading-relaxed text-slate-400">
                  技能目录只是「目录」，不把每份 SKILL.md 全文塞进 system prompt；模型选中后仍要调用
                  <code>read_skill_instruction(skill_id)</code> 读全文。配置从下一轮对话起生效，无需重启。
                </p>
              </div>

              <div class="flex flex-col gap-2.5">
                <div class="text-xs font-bold text-slate-600">本组参数卡（点击高亮左侧对应位置）</div>
                <div
                  v-for="p in paramsByGroup('skills')"
                  :key="p.key"
                  role="button"
                  tabindex="0"
                  :aria-pressed="isKeyActive(p.key) ? 'true' : 'false'"
                  class="cursor-pointer rounded-xl border-[1.5px] bg-white p-3 transition-all focus:outline-none focus:ring-2 focus:ring-cyan-500/35"
                  :class="isKeyActive(p.key) ? 'border-cyan-500 ring-2 ring-cyan-500/15' : 'border-gray-200 hover:border-cyan-300'"
                  @click="toggleSingleKey(p.key)"
                  @keydown.enter.self="toggleSingleKey(p.key)"
                  @keydown.space.self.prevent="toggleSingleKey(p.key)"
                >
                  <div class="flex flex-wrap items-center gap-1.5">
                    <span class="cmg-num text-white" :class="badgeBgClass(p.badgeTone)">{{ p.num }}</span>
                    <b class="text-[13px] text-slate-900">{{ p.title }}</b>
                    <span class="cmg-unit" :class="unitBadgeClass(p.unitType)">{{ p.unit }}</span>
                    <span v-if="isKeyUnsaved(p.key)" class="rounded border border-amber-200 bg-amber-50 px-1 text-[10px] font-bold text-amber-700">未保存</span>
                    <span v-else-if="!isKeyLoaded(p.key)" class="rounded border border-gray-200 bg-gray-100 px-1 text-[10px] font-semibold text-gray-500">未加载</span>
                  </div>
                  <div class="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-slate-500">
                    <code class="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-slate-700">{{ p.key }}</code>
                    <span>默认 <b class="font-mono text-slate-800">{{ p.defaultDisplay }}</b> · 当前 <b class="font-mono text-slate-800">{{ displayValueOf(p.key) }}</b></span>
                  </div>
                  <p class="mt-1.5 text-xs leading-relaxed text-slate-700">{{ p.plain }}</p>
                  <div class="mt-1.5 border-t border-dashed border-gray-200 pt-1.5 text-[11px] leading-snug text-slate-500">
                    ▲ {{ p.tuneUp }}<br />▼ {{ p.tuneDown }}
                  </div>
                  <div class="mt-2 flex justify-end">
                    <button
                      type="button"
                      class="rounded-md border border-cyan-200 bg-cyan-50 px-2.5 py-0.5 text-[11px] font-semibold text-cyan-700 hover:bg-cyan-100"
                      @click.stop="handleLocate(p.key)"
                    >
                      去配置页定位 ↗
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </section>
        </div>

        <!-- 底部图例与口径声明 -->
        <div class="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-1.5 border-t border-gray-200 bg-white px-4 py-2 text-[11.5px] text-slate-500 sm:px-5">
          <div class="flex flex-wrap items-center gap-3">
            <span class="inline-flex items-center gap-1.5"><i class="h-2 w-2 rounded-full bg-blue-600" />上下文预算（①②）</span>
            <span class="inline-flex items-center gap-1.5"><i class="h-2 w-2 rounded-full bg-violet-600" />历史压缩（③④⑤）</span>
            <span class="inline-flex items-center gap-1.5"><i class="h-2 w-2 rounded-full bg-orange-600" />工具字符配额（⑥⑦⑧⑨⑪）</span>
            <span class="inline-flex items-center gap-1.5"><i class="h-2 w-2 rounded-full bg-teal-600" />框架 token 上限（⑩）</span>
            <span class="inline-flex items-center gap-1.5"><i class="h-2 w-2 rounded-full bg-cyan-600" />技能目录（⑫⑬⑭）</span>
          </div>
          <span class="ml-auto text-[11px] text-slate-400">图中数值为示意；实际运行时窗口/水位线以当前会话模型和运行时为准（弹层只读）</span>
        </div>
      </div>
    </div>
  </teleport>
</template>

<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import {
  CONTEXT_GUIDE_GROUPS,
  CONTEXT_GUIDE_PARAM_MAP,
  CONTEXT_GUIDE_PARAMS,
  CONTEXT_GUIDE_STORIES,
  CONTEXT_GUIDE_TABS,
  CONTEXT_GUIDE_TROUBLES,
  formatGuideConfigValue,
  listUnregisteredAgentContextKeys,
  type ContextGuideGroupId,
  type ContextGuideParamDef,
  type ContextGuideStoryMsg,
  type ContextGuideTabId,
  type ContextGuideTroubleDef,
  type ContextGuideUnitType,
} from '@/constants/contextManagementGuide'

const props = withDefaults(
  defineProps<{
    open: boolean
    /** 当前配置页的表单编辑态值（含未保存） */
    configValues?: Record<string, string | undefined>
    /** 当前配置页已保存的原始值，用于判断未保存状态 */
    originalValues?: Record<string, string | undefined>
    /** 当前配置页已加载到的键列表 */
    loadedKeys?: string[]
  }>(),
  {
    configValues: () => ({}),
    originalValues: () => ({}),
    loadedKeys: () => [],
  },
)

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'locate', key: string): void
}>()

const dialogRef = ref<HTMLElement | null>(null)
const closeBtnRef = ref<HTMLButtonElement | null>(null)
const bodyRef = ref<HTMLElement | null>(null)
const previousFocusedEl = ref<HTMLElement | null>(null)

const activeTab = ref<ContextGuideTabId>('overview')
const guideMode = ref<'trouble' | 'story'>('trouble')
const activeTroubleId = ref<ContextGuideTroubleDef['id'] | null>('forgot')
const storyIndex = ref(0)
const isPlaying = ref(false)
let playTimer: number | null = null
let previousBodyOverflow: string | null = null

const activeKeys = ref<string[]>([])
const activeBundleTitle = ref('')

// Tab 2 / 3 / 4 本地只读交互演示状态
const budgetMode = ref<'model' | 'fallback'>('model')
const wallMode = ref<'short-many' | 'long-few'>('short-many')
const compactionMode = ref<'llm' | 'det' | 'off'>('llm')
const compactionLen = ref<number>(4000)
const toolSample = ref<'small' | 'large' | 'huge'>('large')

const loadedKeySet = computed(() => new Set(props.loadedKeys || []))
const unregisteredKeys = computed(() => listUnregisteredAgentContextKeys())

const selectedSingleParam = computed<ContextGuideParamDef | null>(() => {
  if (activeKeys.value.length !== 1) return null
  const firstKey = activeKeys.value[0]
  return firstKey ? (CONTEXT_GUIDE_PARAM_MAP[firstKey] || null) : null
})

const overviewMsgIndex = computed(() => {
  if (guideMode.value === 'story') return storyIndex.value
  const trouble = CONTEXT_GUIDE_TROUBLES.find((t) => t.id === activeTroubleId.value)
  return trouble ? trouble.storyMsgIndex : 0
})

const currentStoryMsgs = computed<ContextGuideStoryMsg[]>(() => {
  const story = CONTEXT_GUIDE_STORIES[overviewMsgIndex.value] ?? CONTEXT_GUIDE_STORIES[0]
  return story ? story.msgs : []
})

const activeGuideCaption = computed(() => {
  if (guideMode.value === 'trouble') {
    if (!activeTroubleId.value) {
      return '当前正在单独查看某项参数；也可点击上方常见现象，一次高亮关联的一组参数。'
    }
    const trouble = CONTEXT_GUIDE_TROUBLES.find((t) => t.id === activeTroubleId.value)
    return trouble ? trouble.caption : ''
  }
  const story = CONTEXT_GUIDE_STORIES[storyIndex.value] ?? CONTEXT_GUIDE_STORIES[0]
  return story ? story.caption : ''
})

const toolUiPreviewText = computed(() => {
  if (toolSample.value === 'small') {
    return '{"region": "华东", "count": 42, "rows": [ ... 共 3,000 字，未超过展示上限，直接全部显示 ... ]}'
  }
  if (toolSample.value === 'large') {
    return '{"region": "华东", "count": 1240, "rows": [ ... 仅展示前 4,000 字 ... ]\n… [日志预览已截断]'
  }
  return '{"region": "全国全量导出", "rows": [ ... 界面依然清爽，只显示前 4,000 字 ... ]\n… [日志预览已截断]'
})

const paramsByGroup = (group: ContextGuideGroupId): ContextGuideParamDef[] =>
  CONTEXT_GUIDE_PARAMS.filter((p) => p.group === group)

const isKeyLoaded = (key: string): boolean => loadedKeySet.value.has(key)

const isKeyUnsaved = (key: string): boolean => {
  if (!isKeyLoaded(key)) return false
  const cur = String(props.configValues?.[key] ?? '')
  const orig = String(props.originalValues?.[key] ?? '')
  return cur !== orig
}

const displayValueOf = (key: string): string => {
  const p = CONTEXT_GUIDE_PARAM_MAP[key]
  if (!p) return String(props.configValues?.[key] ?? '')
  if (!isKeyLoaded(key)) return p.defaultDisplay
  return formatGuideConfigValue(p, props.configValues?.[key])
}

const displayShortState = (key: string): string => {
  const val = displayValueOf(key)
  if (val === '（空）') return '未设'
  return val === '关闭' ? '关闭' : '开启'
}

const isKeyActive = (key: string): boolean => activeKeys.value.includes(key)

const hlClass = (keys: string[], tone: 'budget' | 'compaction' | 'tools' | 'skills') => {
  const matched = keys.some((k) => activeKeys.value.includes(k))
  if (!matched) return ''
  if (tone === 'compaction') return 'cmg-hl-on cmg-hl-compaction'
  if (tone === 'tools') return 'cmg-hl-on cmg-hl-tools'
  if (tone === 'skills') return 'cmg-hl-on cmg-hl-skills'
  return 'cmg-hl-on cmg-hl-budget'
}

const badgeBgClass = (tone: ContextGuideParamDef['badgeTone']) => {
  if (tone === 'compaction') return 'bg-violet-600'
  if (tone === 'tools') return 'bg-orange-600'
  if (tone === 'tools-token') return 'bg-teal-600'
  if (tone === 'skills') return 'bg-cyan-600'
  return 'bg-blue-600'
}

const unitBadgeClass = (unitType: ContextGuideUnitType) => {
  if (unitType === 'token') return 'bg-blue-100 text-blue-700'
  if (unitType === 'char') return 'bg-orange-100 text-orange-700'
  if (unitType === 'toggle') return 'bg-emerald-100 text-emerald-700'
  return 'bg-slate-200 text-slate-700'
}

const tabButtonClass = (id: ContextGuideTabId) => {
  if (activeTab.value !== id) {
    return 'border-transparent text-slate-500 hover:text-slate-800'
  }
  if (id === 'compaction') return 'border-violet-600 font-bold text-slate-900'
  if (id === 'tools') return 'border-orange-600 font-bold text-slate-900'
  if (id === 'skills') return 'border-cyan-600 font-bold text-slate-900'
  return 'border-blue-600 font-bold text-slate-900'
}

const tabBadgeClass = (id: ContextGuideTabId) => {
  if (activeTab.value !== id) return 'bg-slate-100 text-slate-500'
  if (id === 'compaction') return 'bg-violet-100 text-violet-700'
  if (id === 'tools') return 'bg-orange-100 text-orange-700'
  if (id === 'skills') return 'bg-cyan-100 text-cyan-700'
  return 'bg-blue-100 text-blue-700'
}

const chipClass = (p: ContextGuideParamDef) => {
  if (!isKeyActive(p.key)) {
    return 'border-gray-200 bg-slate-50 text-slate-700 hover:border-blue-300 hover:bg-blue-50/70'
  }
  if (p.group === 'compaction') return 'border-violet-600 bg-violet-50 font-semibold text-violet-800'
  if (p.group === 'tools') return 'border-orange-600 bg-orange-50 font-semibold text-orange-800'
  if (p.group === 'skills') return 'border-cyan-600 bg-cyan-50 font-semibold text-cyan-800'
  return 'border-blue-600 bg-blue-50 font-semibold text-blue-800'
}

const storyMsgBlockClass = (kind: ContextGuideStoryMsg['kind']) => {
  if (kind === 'sys') return 'border-slate-300 bg-slate-100 text-slate-700'
  if (kind === 'summary') return 'border-[1.5px] border-violet-500 bg-gradient-to-br from-violet-50 to-purple-100/70 text-violet-900'
  if (kind === 'recent') return 'border-blue-300 bg-blue-50 text-blue-900'
  if (kind === 'curr') return 'border-[1.5px] border-orange-400 bg-orange-50 text-orange-950'
  if (kind === 'out-reserve') return 'cmg-stripe border-dashed border-slate-400 text-slate-600'
  return 'border-slate-200 bg-white text-slate-700'
}

const stopPlay = () => {
  if (playTimer !== null) {
    window.clearTimeout(playTimer)
    playTimer = null
  }
  isPlaying.value = false
}

const prefersReducedMotion = (): boolean => {
  if (typeof window === 'undefined' || !window.matchMedia) return false
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

const applyTrouble = (id: ContextGuideTroubleDef['id']) => {
  stopPlay()
  activeTroubleId.value = id
  const found = CONTEXT_GUIDE_TROUBLES.find((t) => t.id === id)
  if (!found) return
  activeKeys.value = [...found.keys]
  activeBundleTitle.value = found.title
}

const applyStory = (index: number) => {
  const clamped = Math.max(0, Math.min(CONTEXT_GUIDE_STORIES.length - 1, index))
  storyIndex.value = clamped
  const story = CONTEXT_GUIDE_STORIES[clamped]
  if (!story) return
  activeKeys.value = [...story.keys]
  activeBundleTitle.value = story.title
}

const selectStoryStep = (index: number) => {
  stopPlay()
  applyStory(index)
}

const setGuideMode = (mode: 'trouble' | 'story') => {
  stopPlay()
  guideMode.value = mode
  if (mode === 'trouble') {
    applyTrouble(activeTroubleId.value || 'forgot')
  } else {
    applyStory(storyIndex.value)
  }
}

const scheduleNextStory = () => {
  const delay = prefersReducedMotion() ? 1800 : 3200
  playTimer = window.setTimeout(() => {
    if (storyIndex.value >= CONTEXT_GUIDE_STORIES.length - 1) {
      stopPlay()
      return
    }
    applyStory(storyIndex.value + 1)
    scheduleNextStory()
  }, delay)
}

const toggleStoryPlay = () => {
  if (isPlaying.value) {
    stopPlay()
    return
  }
  isPlaying.value = true
  if (storyIndex.value >= CONTEXT_GUIDE_STORIES.length - 1) {
    applyStory(0)
  } else {
    applyStory(storyIndex.value)
  }
  scheduleNextStory()
}

const replayStory = () => {
  stopPlay()
  applyStory(0)
  isPlaying.value = true
  scheduleNextStory()
}

const toggleSingleKey = (key: string) => {
  stopPlay()
  activeTroubleId.value = null
  activeBundleTitle.value = ''
  if (activeKeys.value.length === 1 && activeKeys.value[0] === key) {
    activeKeys.value = []
    return
  }
  activeKeys.value = [key]
}

const switchTab = (tab: ContextGuideTabId) => {
  stopPlay()
  activeTab.value = tab
  if (bodyRef.value) bodyRef.value.scrollTop = 0
  // 切换页签时保留当前已选中的单参数；若当前未选或为多选则选中目标页签首项
  if (activeKeys.value.length === 1) {
    if (tab === 'overview') activeTroubleId.value = null
    return
  }
  activeBundleTitle.value = ''
  if (tab === 'budget') activeKeys.value = ['agent_context_max_tokens']
  else if (tab === 'compaction') activeKeys.value = ['agent_context_compaction_enabled']
  else if (tab === 'tools') activeKeys.value = ['tool_result_hard_max_chars']
  else if (tab === 'skills') activeKeys.value = ['skill_catalog_max_chars']
  else if (guideMode.value === 'trouble') applyTrouble(activeTroubleId.value || 'forgot')
  else applyStory(storyIndex.value)
}

const handleTabKeydown = (event: KeyboardEvent, currentIdx: number) => {
  if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return
  event.preventDefault()
  const nextIdx =
    (currentIdx + (event.key === 'ArrowRight' ? 1 : CONTEXT_GUIDE_TABS.length - 1)) %
    CONTEXT_GUIDE_TABS.length
  const nextTab = CONTEXT_GUIDE_TABS[nextIdx]
  if (!nextTab) return
  switchTab(nextTab.id)
  nextTick(() => {
    document.getElementById(`cmg-tab-${nextTab.id}`)?.focus()
  })
}

const handleClose = () => {
  stopPlay()
  emit('close')
}

const handleLocate = (key: string) => {
  stopPlay()
  // 主动跳去定位目标配置项：不再把焦点拉回顶部触发按钮，避免与 scrollIntoView 抢滚动
  previousFocusedEl.value = null
  emit('locate', key)
}

const handleWindowKeydown = (event: KeyboardEvent) => {
  if (!props.open || event.defaultPrevented) return
  if (event.key === 'Escape') {
    event.preventDefault()
    handleClose()
  }
}

const lockBodyScroll = () => {
  if (typeof document === 'undefined' || previousBodyOverflow !== null) return
  previousBodyOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
}

const unlockBodyScroll = () => {
  if (typeof document === 'undefined' || previousBodyOverflow === null) return
  document.body.style.overflow = previousBodyOverflow
  previousBodyOverflow = null
}

const handleDialogKeydown = (event: KeyboardEvent) => {
  if (event.key === 'Escape') {
    event.preventDefault()
    handleClose()
    return
  }
  if (event.key !== 'Tab' || !dialogRef.value) return
  const focusables = Array.from(
    dialogRef.value.querySelectorAll<HTMLElement>(
      'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((el) => el.getClientRects().length > 0)
  if (!focusables.length) return
  const first = focusables[0]
  const last = focusables[focusables.length - 1]
  if (!first || !last) return
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first.focus()
  }
}

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      previousFocusedEl.value = document.activeElement as HTMLElement | null
      activeTab.value = 'overview'
      guideMode.value = 'trouble'
      applyTrouble('forgot')
      lockBodyScroll()
      window.addEventListener('keydown', handleWindowKeydown)
      nextTick(() => {
        closeBtnRef.value?.focus()
      })
    } else {
      stopPlay()
      unlockBodyScroll()
      window.removeEventListener('keydown', handleWindowKeydown)
      nextTick(() => {
        previousFocusedEl.value?.focus?.({ preventScroll: true })
        previousFocusedEl.value = null
      })
    }
  },
)

onUnmounted(() => {
  stopPlay()
  unlockBodyScroll()
  window.removeEventListener('keydown', handleWindowKeydown)
})
</script>

<style scoped>
.cmg-num {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 19px;
  height: 19px;
  border-radius: 9999px;
  font-size: 10.5px;
  font-weight: 800;
  flex-shrink: 0;
  line-height: 1;
}

.cmg-num-sm {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 17px;
  height: 17px;
  border-radius: 9999px;
  font-size: 10px;
  font-weight: 800;
  flex-shrink: 0;
  line-height: 1;
}

.cmg-unit {
  font-size: 10px;
  font-weight: 700;
  border-radius: 5px;
  padding: 1px 6px;
  white-space: nowrap;
}

.cmg-stripe {
  background: repeating-linear-gradient(
    -45deg,
    #f8fafc,
    #f8fafc 6px,
    #eef2f7 6px,
    #eef2f7 12px
  );
}

.cmg-hl-target {
  transition: box-shadow 0.2s ease, border-color 0.2s ease, opacity 0.2s ease, transform 0.2s ease;
}

.cmg-spotlight-dim .cmg-hl-target {
  opacity: 0.42;
}

.cmg-spotlight-dim .cmg-hl-target.cmg-hl-on {
  opacity: 1;
}

.cmg-hl-on {
  position: relative;
  z-index: 3;
  transform: translateY(-1px);
}

.cmg-hl-budget {
  border-color: #2563eb !important;
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.25);
}

.cmg-hl-compaction {
  border-color: #7c3aed !important;
  box-shadow: 0 0 0 3px rgba(124, 58, 237, 0.25);
}

.cmg-hl-tools {
  border-color: #ea580c !important;
  box-shadow: 0 0 0 3px rgba(234, 88, 12, 0.25);
}

.cmg-hl-skills {
  border-color: #0891b2 !important;
  box-shadow: 0 0 0 3px rgba(8, 145, 178, 0.25);
}

@media (prefers-reduced-motion: reduce) {
  .cmg-modal *,
  .cmg-hl-target {
    transition: none !important;
    animation: none !important;
  }
}
</style>
