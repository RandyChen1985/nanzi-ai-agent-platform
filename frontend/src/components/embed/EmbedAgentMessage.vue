<template>
  <div
    class="flex justify-start items-start group/msg"
    :class="{ 'space-x-2': !hideChatAvatar }"
  >
    <!-- Agent Avatar (Clickable for Settings) -->
    <div v-if="!hideChatAvatar" class="relative group">
      <div
        class="relative w-8 h-8 rounded-full flex items-center justify-center flex-shrink-0 text-white shadow-sm overflow-hidden cursor-pointer hover:ring-2 hover:ring-primary/30 active:scale-95 transition-all duration-150"
        :class="msg.isThinking ? 'ring-2 ring-primary/35' : ''"
        @click.stop="emit('open-settings')"
        title="点击配置主题"
      >
        <img
          :src="avatarSrc"
          class="w-full h-full object-cover"
          alt="NanZi AI agent"
          @error="emit('avatar-error', $event)"
        />
      </div>
    </div>
    <div class="w-full min-w-0" :class="hideChatAvatar ? 'max-w-full' : 'max-w-[90%]'">
      <!-- Agent Name (Smart Status Capsule) -->
      <div class="mb-1 flex items-center" :class="hideChatAvatar ? 'ml-0' : 'ml-1'">
        <div
          class="flex items-center space-x-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-medium transition-all duration-300 ease-out border"
          :class="msg.agentName || msg.agentDisplayName
            ? 'bg-gray-50/90 dark:bg-gray-800/80 border-gray-200/70 dark:border-gray-700/70 text-gray-700 dark:text-gray-300 shadow-[0_1px_2px_rgba(0,0,0,0.02)] opacity-100 translate-y-0'
            : msg.isThinking
              ? 'bg-gray-50/70 border-gray-200/50 text-gray-400 dark:bg-gray-800/50 dark:border-gray-700/50 dark:text-gray-500 opacity-100 translate-y-0'
              : 'opacity-0 translate-y-1 bg-transparent border-transparent'"
        >
          <!-- Text：调度占位（三点跳动）→ 智能体名（淡入轻微上滑） -->
          <Transition name="slide-fade" mode="out-in">
            <span
              v-if="msg.agentDisplayName || msg.agentName"
              :key="`agent-${msg.agentDisplayName || msg.agentName}`"
              class="inline-flex items-center space-x-1.5"
            >
              <span class="w-1.5 h-1.5 rounded-full bg-primary/70 shrink-0"></span>
              <span class="text-gray-800 dark:text-gray-200 font-medium">{{ msg.agentDisplayName || msg.agentName }}</span>
              <span v-if="msg.agentName" class="text-gray-400 dark:text-gray-500 font-normal">{{ String(msg.agentName || '').startsWith('sys_') ? '· 系统指令' : '· 为您服务' }}</span>
            </span>
            <span v-else key="dispatch-placeholder" class="inline-flex items-center text-gray-400 dark:text-gray-500">
              <span class="w-1.5 h-1.5 rounded-full bg-gray-300 dark:bg-gray-600 animate-pulse shrink-0 mr-1.5"></span>
              智能体正在分配调度中
              <span class="inline-flex ml-0.5" aria-hidden="true">
                <span class="animate-bounce-dot font-bold" style="animation-delay: 0s">.</span>
                <span class="animate-bounce-dot font-bold" style="animation-delay: 0.15s">.</span>
                <span class="animate-bounce-dot font-bold" style="animation-delay: 0.3s">.</span>
              </span>
            </span>
          </Transition>
        </div>
      </div>
      <div
        class="text-sm leading-relaxed transition-all duration-300 relative group/bubble"
        :class="[
          `markdown-theme-${markdownTheme || 'default'}`,
          { 'message-borderless': hideMessageBorder },
          visibleStreamBody(msg) || msg.groundingBlocked || msg.businessConfirmation || msg.userQuestion || (msg.processTimeline && msg.processTimeline.length > 0)
            ? [
                'px-4 py-3 rounded-2xl rounded-tl-sm shadow-none border border-gray-100 dark:border-gray-700 border-l-4 border-l-primary/60 dark:border-l-primary/40 min-h-[46px]',
                msg.isThinking
                  ? 'bg-slate-50/80 dark:bg-slate-800/80'
                  : 'bg-white dark:bg-gray-800',
              ]
            : 'min-h-0 bg-transparent',
        ]"
      >
        <ReusableResultNotice
          v-if="msg.reusableResultStatus?.status === 'reused'"
          :origin-name="msg.reusableResultStatus.originName"
        />
        <ChatExecutionTimeline
          v-model="msg.isThoughtExpanded"
          :timeline="msg.processTimeline"
          :logs="msg.logs"
          :reasoning-content="msg.reasoningContent"
          :process-narration="msg.processNarration"
          :process-narration-pending="msg.processNarrationPending"
          :is-thinking="msg.isThinking"
          :has-answer="Boolean(visibleStreamBody(msg))"
          :expand-thoughts="expandThoughts"
          :reasoning-density="reasoningDensity"
          :thinking-text="msg.thinkingText"
          :duration="msg.thoughtDuration"
          :prompt-tokens="msg.prompt_tokens"
          :completion-tokens="msg.completion_tokens"
          :skill-summary="getSkillFlowSummaryForMessage(msg, messages)"
          :skill-badges="getSkillFlowBadgesForMessage(msg, messages)"
          :suppress-permission-logs="Boolean(msg.pendingPermission)"
          :tool-timeout-seconds="msg.agentMaxToolcallTimeoutSeconds"
          full-output-enabled
          dark-mode
          @stop="emit('stop-generation')"
          @view-tool-output="emit('view-tool-output', $event)"
        />
        <!-- 生图/改图进行中的占位：图落地后这里自动消失（工具项不再是 pending）。
             放在时间线下方、正文上方，与最终图片的位置一致，所以不会来回跳。 -->
        <ImageGenerationPlaceholder :spec="imagePlaceholderFor(msg)" />
        <ToolPermissionCard
          v-if="msg.pendingPermission"
          :payload="msg.pendingPermission"
          @submit="(confirmed, scope) => emit('confirm-permission', confirmed, scope)"
          @revoke="emit('revoke-permission')"
          @discard="emit('discard-permission')"
          @expire="emit('expire-permission')"
        />
        <!-- External Tool Execution -->
        <div
          v-if="msg.pendingExternalExecution"
          class="mt-3 rounded-lg border border-sky-200 dark:border-primary-dark/50 bg-sky-50/80 dark:bg-primary-dark/20 p-3 text-xs transition-all"
        >
          <div class="flex items-start gap-2">
            <div class="mt-0.5 flex h-6 w-6 flex-shrink-0 items-center justify-center rounded-md bg-sky-100 dark:bg-primary-dark/40 text-primary-dark dark:text-sky-300">
              <svg class="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10 6H6a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-4M14 4h6m0 0v6m0-6L10 14" />
              </svg>
            </div>
            <div class="min-w-0 flex-1">
              <!-- Card Header with Toggle -->
              <div
                class="flex items-center justify-between gap-2 cursor-pointer select-none group"
                :title="(msg.pendingExternalExecution.expanded ?? (msg.pendingExternalExecution.status === 'pending')) ? '点击收起' : '点击展开'"
                @click="msg.pendingExternalExecution.expanded = !(msg.pendingExternalExecution.expanded ?? (msg.pendingExternalExecution.status === 'pending'))"
              >
                <div class="flex min-w-0 flex-1 items-center gap-2">
                  <div class="font-bold text-primary-dark dark:text-sky-100 shrink-0">
                    {{ msg.pendingExternalExecution.title || '外部工具执行' }}
                  </div>
                  <!-- Collapsed summary preview -->
                  <span
                    v-if="!(msg.pendingExternalExecution.expanded ?? (msg.pendingExternalExecution.status === 'pending')) && (msg.pendingExternalExecution.tool_call?.name || msg.pendingExternalExecution.details)"
                    class="min-w-0 flex-1 truncate text-[11px] text-primary-dark/70 dark:text-sky-200/70 font-normal"
                  >
                    {{ msg.pendingExternalExecution.tool_call?.name ? `${msg.pendingExternalExecution.tool_call.name}${msg.pendingExternalExecution.tool_call.args ? ': ' + JSON.stringify(msg.pendingExternalExecution.tool_call.args) : ''}` : msg.pendingExternalExecution.details }}
                  </span>
                </div>
                <div class="flex items-center gap-1.5 shrink-0">
                  <span class="rounded-full px-2 py-0.5 text-[10px] font-bold uppercase bg-sky-100 text-primary-dark dark:bg-primary-dark/40 dark:text-sky-300">
                    {{ formatExternalExecutionStatus(msg.pendingExternalExecution.status) }}
                  </span>
                  <!-- Fold/Unfold Arrow -->
                  <button
                    type="button"
                    class="flex h-5 w-5 items-center justify-center rounded text-primary hover:text-primary-dark dark:text-primary dark:hover:text-sky-200 transition-colors"
                    :aria-label="(msg.pendingExternalExecution.expanded ?? (msg.pendingExternalExecution.status === 'pending')) ? '收起执行' : '展开执行'"
                    @click.stop="msg.pendingExternalExecution.expanded = !(msg.pendingExternalExecution.expanded ?? (msg.pendingExternalExecution.status === 'pending'))"
                  >
                    <svg
                      class="h-3.5 w-3.5 transition-transform duration-200"
                      :class="{ 'rotate-180': !(msg.pendingExternalExecution.expanded ?? (msg.pendingExternalExecution.status === 'pending')) }"
                      fill="none"
                      stroke="currentColor"
                      viewBox="0 0 24 24"
                    >
                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="m19 15-7-7-7 7" />
                    </svg>
                  </button>
                </div>
              </div>

              <!-- Expanded Content -->
              <div v-show="msg.pendingExternalExecution.expanded ?? (msg.pendingExternalExecution.status === 'pending')" class="mt-2">
                <div class="text-primary-dark/80 dark:text-sky-200/80 break-words">
                  {{ msg.pendingExternalExecution.details }}
                </div>
                <div
                  v-if="msg.pendingExternalExecution.tool_call?.name"
                  class="mt-2 rounded-md bg-white/70 dark:bg-gray-950/30 border border-sky-100 dark:border-primary-dark/40 p-2 font-mono text-[10px] text-gray-600 dark:text-gray-300 overflow-x-auto max-h-56 overflow-y-auto"
                >
                  <div class="font-semibold text-primary-dark dark:text-sky-200 mb-0.5">{{ msg.pendingExternalExecution.tool_call.name }}</div>
                  <pre v-if="msg.pendingExternalExecution.tool_call.args" class="whitespace-pre-wrap break-all font-mono">{{ JSON.stringify(msg.pendingExternalExecution.tool_call.args, null, 2) }}</pre>
                </div>
                <div v-if="msg.pendingExternalExecution.status === 'pending'" class="mt-3 space-y-2">
                  <textarea
                    v-model="msg.pendingExternalExecution.outputDraft"
                    rows="4"
                    placeholder="在此粘贴客户端执行该工具后的输出结果..."
                    class="w-full rounded-md border border-sky-200 dark:border-primary-dark bg-white/90 dark:bg-gray-950/40 px-3 py-2 text-xs text-gray-700 dark:text-gray-200"
                  />
                  <button
                    @click="emit('submit-external-execution')"
                    :disabled="msg.pendingExternalExecution.isSubmitting"
                    class="inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-xs font-bold text-white shadow-sm hover:bg-primary-dark disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    提交结果并继续
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
        <GroundingBlockedCard
          v-if="msg.groundingBlocked"
          class="mt-2"
          :payload="msg.groundingBlocked"
          :disabled="isProcessing"
          @action="(action) => emit('grounding-action', msg.groundingBlocked, action)"
        />
        <!-- Main Content -->
        <div v-if="visibleStreamBody(msg) && !msg.groundingBlocked" class="relative group/content mt-2">
          <!-- Floating Copy Button (Moved here to avoid overlap) -->
          <button
            v-if="!msg.datasetNavigation?.groups?.length"
            @click="emit('copy-message', visibleStreamBody(msg))"
            class="absolute -top-1 -right-1 p-1.5 text-gray-400 bg-white/90 dark:bg-gray-700/90 hover:bg-gray-100 dark:hover:bg-gray-600 hover:text-primary rounded-md opacity-0 group-hover/content:opacity-100 transition-all z-10 shadow-sm border border-gray-100 dark:border-gray-600"
            title="复制内容"
            aria-label="复制这条回复"
          >
            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z"></path></svg>
          </button>
          <AgentHandoffNotice v-if="msg.agentHandoff" :handoff="msg.agentHandoff" />
          <div
            v-if="msg.omittedColumns?.length"
            class="mb-2 inline-flex max-w-full items-start gap-1.5 rounded-lg border border-amber-200 bg-amber-50/80 px-2.5 py-1.5 text-[11px] font-medium leading-relaxed text-amber-800 dark:border-amber-900/50 dark:bg-amber-950/30 dark:text-amber-300"
          >
            <svg class="mt-0.5 h-3.5 w-3.5 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
            </svg>
            <span>
              以下字段你没有查看权限，结果中已省略：
              <b class="font-mono">{{ msg.omittedColumns.join('、') }}</b>
            </span>
          </div>
          <div
            v-if="msg.metadataScopeNotice"
            class="mb-2 inline-flex max-w-full items-start gap-1.5 rounded-lg border border-amber-200 bg-amber-50/80 px-2.5 py-1.5 text-[11px] font-medium leading-relaxed text-amber-800 dark:border-amber-900/50 dark:bg-amber-950/30 dark:text-amber-300"
          >
            <svg class="mt-0.5 h-3.5 w-3.5 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01M4.515 19h14.97a1 1 0 00.864-1.503l-7.485-12.97a1 1 0 00-1.728 0L3.651 17.497A1 1 0 004.515 19z" />
            </svg>
            <span>
              {{ msg.metadataScopeNotice.message || '你选择的数据集已被该智能体绑定的数据集覆盖，本次查询使用的是绑定范围。' }}
            </span>
          </div>
          <div
            v-if="msg.permissionNotice?.row_filter_applied && !msg.chatbiInsight"
            class="mb-2 inline-flex max-w-full items-start gap-1.5 rounded-lg border border-emerald-100 bg-emerald-50/70 px-2.5 py-1.5 text-[11px] font-medium leading-relaxed text-emerald-700 dark:border-emerald-900/50 dark:bg-emerald-950/30 dark:text-emerald-300"
          >
            <svg class="mt-0.5 h-3.5 w-3.5 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z" />
            </svg>
            <span>{{ msg.permissionNotice.message || '已按你的数据权限自动过滤结果' }}</span>
          </div>
          <!-- 提问轮补全正文：拆成「任务进度 / 待你确认」两个小节，默认展开、可收起 -->
          <template
            v-if="questionBodyParts(msg) && !msg.groundingBlocked && !msg.datasetNavigation?.groups?.length"
          >
            <UserQuestionBodyBlock
              v-if="questionBodyParts(msg)?.progress"
              label="任务进度"
              tone="progress"
              :text="questionBodyParts(msg)?.progress || ''"
              :collapsed="msg.userQuestionProgressCollapsed === true"
              @toggle="toggleUserQuestionBodyBlock(msg, 'progress')"
            />
            <UserQuestionBodyBlock
              label="待你确认"
              tone="pending"
              :text="questionBodyParts(msg)?.question || ''"
              :collapsed="msg.userQuestionPendingCollapsed === true"
              @toggle="toggleUserQuestionBodyBlock(msg, 'pending')"
            />
          </template>
          <MessageRenderer
            v-else-if="!msg.groundingBlocked && !msg.datasetNavigation?.groups?.length"
            :content="visibleStreamBody(msg)"
            :theme="markdownTheme"
            :conversation-id="conversationId"
            :is-streaming="isProcessing && isLastAgentMessage"
            :enable-browser-open="true"
            :quick-context="quickContext"
            :hide-quick-buttons="!!msg.businessConfirmation || !!msg.userQuestion"
            @quick-question="(payload) => emit('quick-question', payload)"
            @show-citation="(payload) => emit('show-citation', payload)"
            @open-canvas="emit('open-canvas', $event)"
            @preview-generated-file="emit('preview-generated-file', $event)"
            @open-browser-url="emit('open-browser-url', $event)"
          />
          <ErrorDetailCard
            v-if="msg.errorDetail?.rawError"
            :raw-error="msg.errorDetail.rawError"
            :ai-status="msg.errorDetail.aiStatus"
          />
          <DatasetCapabilityMenu
            v-if="msg.datasetNavigation"
            :payload="msg.datasetNavigation"
            @quick-question="(payload, action) => emit('quick-question', payload, action)"
            @record-question-click="(payload) => emit('record-dataset-question-click', msg.datasetNavigation, payload)"
            @clear-question-click="(payload) => emit('clear-dataset-question-click', msg.datasetNavigation, payload)"
            @refresh="emit('refresh-dataset-menu')"
            @execute-saved-report="emit('execute-saved-report', $event)"
          />
          <!-- Typewriter Cursor -->
          <span
            v-if="isProcessing && isLastAgentMessage && !msg.isThinking"
            class="inline-block w-1.5 h-4 ml-1 bg-primary/60 animate-pulse-fast align-middle rounded-sm"
            :style="{ backgroundColor: 'var(--primary-color, #1677ff)' }"
          ></span>
        </div>

        <BusinessConfirmationCard
          v-if="msg.businessConfirmation"
          :payload="msg.businessConfirmation"
          :disabled="isProcessing"
          @submit="(payload) => emit('submit-business-confirmation', payload)"
        />

        <UserQuestionCard
          v-if="msg.userQuestion"
          :payload="msg.userQuestion"
          :disabled="isProcessing"
          :summary-rendered="Boolean(questionBodyParts(msg))"
          @submit="(payload) => emit('submit-user-question', payload)"
          @option-action="emit('user-question-option-action', $event)"
        />

        <!-- AI Stalled Thinking Prompt (Moved out to be sibling to msg.content) -->
        <div
          v-if="isProcessing && isLastAgentMessage && showStalledPrompt"
          class="mt-2"
        >
          <span
            class="inline-flex items-center space-x-1.5 px-2.5 py-1 rounded-full bg-primary/20 dark:bg-primary-dark/55 border border-primary/20 dark:border-primary-dark/50 text-[11px] text-primary dark:text-primary-hover select-none animate-fade-in align-middle backdrop-blur-sm shadow-sm"
          >
            <svg class="w-3 h-3 text-primary animate-spin flex-shrink-0" fill="none" viewBox="0 0 24 24">
              <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="3"></circle>
              <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
            </svg>
            <span>AI 还在思考，请稍后</span>
            <span class="inline-flex space-x-0.5 ml-0.5">
              <span class="animate-bounce-dot text-primary font-bold" style="animation-delay: 0s">.</span>
              <span class="animate-bounce-dot text-primary font-bold" style="animation-delay: 0.15s">.</span>
              <span class="animate-bounce-dot text-primary font-bold" style="animation-delay: 0.3s">.</span>
            </span>
          </span>
        </div>
      </div>
      <!-- Agent Message Actions (Overlay/Bottom) -->
      <ChatBIInsightPanel
        v-if="msg.chatbiInsight || (msg.citations && msg.citations.length)"
        :meta="msg.chatbiInsight"
        :citations="msg.citations"
        @open-citation="(payload) => emit('open-citation-popover', payload)"
      />
      <ChatBIMetadataGuide
        v-if="msg.chatbiMetadataGuide"
        :guide="msg.chatbiMetadataGuide"
        @select="(payload) => emit('quick-question', payload)"
      />
      <div
        v-if="!(isProcessing && isLastAgentMessage)"
        class="flex min-w-0 max-w-full flex-nowrap items-center space-x-2 overflow-x-auto sm:overflow-x-visible overflow-y-hidden sm:overflow-y-visible mt-1 scrollbar-hide"
      >
        <!-- Time -->
        <span v-if="msg.timestamp" class="text-[10px] text-gray-400 dark:text-gray-500 select-none mr-1 whitespace-nowrap shrink-0">{{ formatBubbleTime(msg.timestamp) }}</span>
        <!-- 复制 (纯图标 + 自定义 Tooltip) -->
        <div class="group relative inline-flex items-center justify-center">
          <button
            @click="emit('copy-message', visibleStreamBody(msg))"
            class="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-gray-400 hover:text-primary transition-colors hover:bg-gray-100 dark:hover:bg-gray-800 dark:text-gray-400 dark:hover:text-primary-active"
            aria-label="复制"
          >
            <svg
              class="w-3.5 h-3.5"
              fill="none"
              stroke="currentColor"
              stroke-width="1.75"
              viewBox="0 0 24 24"
            >
              <path
                stroke-linecap="round"
                stroke-linejoin="round"
                d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z"
              />
            </svg>
          </button>
          <div class="pointer-events-none absolute top-full left-1/2 -translate-x-1/2 mt-1.5 opacity-0 group-hover:opacity-100 transition-all duration-150 hidden sm:flex flex-col items-center z-50 transform -translate-y-0.5 group-hover:translate-y-0">
            <div class="w-1.5 h-1.5 bg-gray-900/90 dark:bg-gray-800/95 rotate-45 -mb-0.5"></div>
            <div class="rounded-md bg-gray-900/90 dark:bg-gray-800/95 px-2 py-0.5 text-[10px] font-medium text-white shadow-lg backdrop-blur-sm whitespace-nowrap">
              复制
            </div>
          </div>
        </div>

        <!-- 重新生成 (纯图标 + 自定义 Tooltip) -->
        <div
          v-if="isRegenerateTarget && !isProcessing"
          class="group relative inline-flex items-center justify-center"
        >
          <button
            @click="emit('regenerate')"
            class="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-gray-400 hover:text-primary transition-colors hover:bg-gray-100 dark:hover:bg-gray-800 dark:text-gray-400 dark:hover:text-primary-active"
            aria-label="重新生成"
          >
            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" stroke-width="1.75" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
            </svg>
          </button>
          <div class="pointer-events-none absolute top-full left-1/2 -translate-x-1/2 mt-1.5 opacity-0 group-hover:opacity-100 transition-all duration-150 hidden sm:flex flex-col items-center z-50 transform -translate-y-0.5 group-hover:translate-y-0">
            <div class="w-1.5 h-1.5 bg-gray-900/90 dark:bg-gray-800/95 rotate-45 -mb-0.5"></div>
            <div class="rounded-md bg-gray-900/90 dark:bg-gray-800/95 px-2 py-0.5 text-[10px] font-medium text-white shadow-lg backdrop-blur-sm whitespace-nowrap">
              重新生成
            </div>
          </div>
        </div>

        <!-- 点赞点踩移到重新生成后面 (纯图标 + 自定义 Tooltip) -->
        <template v-if="!hideEmbedLikeDislike">
          <!-- 点赞 -->
          <div class="group relative inline-flex items-center justify-center">
            <button
              @click="emit('feedback', 'up')"
              class="flex h-7 w-7 shrink-0 items-center justify-center rounded-md transition-colors hover:bg-green-50 dark:hover:bg-green-900/20 text-gray-400 hover:text-green-500"
              :class="msg.feedback === 'up' ? 'text-green-500 bg-green-50 dark:bg-green-900/20' : ''"
              aria-label="很有帮助"
            >
              <svg
                class="w-3.5 h-3.5"
                fill="none"
                stroke="currentColor"
                stroke-width="1.75"
                viewBox="0 0 24 24"
              >
                <path
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  d="M14 10h4.708C19.712 10 20.5 10.743 20.5 11.658c0 .354-.05.7-.145 1.03l-1.921 6.641C18.232 20.141 17.514 21 16.5 21H8.5c-1.105 0-2-.895-2-2v-8c0-.55.224-1.05.586-1.414l5-5c.381-.381 1-.381 1.381 0L14 5v5z"
                />
              </svg>
            </button>
            <div class="pointer-events-none absolute top-full left-1/2 -translate-x-1/2 mt-1.5 opacity-0 group-hover:opacity-100 transition-all duration-150 hidden sm:flex flex-col items-center z-50 transform -translate-y-0.5 group-hover:translate-y-0">
              <div class="w-1.5 h-1.5 bg-gray-900/90 dark:bg-gray-800/95 rotate-45 -mb-0.5"></div>
              <div class="rounded-md bg-gray-900/90 dark:bg-gray-800/95 px-2 py-0.5 text-[10px] font-medium text-white shadow-lg backdrop-blur-sm whitespace-nowrap">
                很有帮助
              </div>
            </div>
          </div>

          <!-- 点踩 -->
          <div class="group relative inline-flex items-center justify-center">
            <button
              @click="emit('feedback', 'down')"
              class="flex h-7 w-7 shrink-0 items-center justify-center rounded-md transition-colors hover:bg-red-50 dark:hover:bg-red-900/20 text-gray-400 hover:text-red-500"
              :class="msg.feedback === 'down' ? 'text-red-500 bg-red-50 dark:bg-red-900/20' : ''"
              aria-label="回答不准确"
            >
              <svg
                class="w-3.5 h-3.5"
                fill="none"
                stroke="currentColor"
                stroke-width="1.75"
                viewBox="0 0 24 24"
              >
                <path
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  d="M10 14H5.292C4.288 14 3.5 13.257 3.5 12.342c0-.354.05-.7.145-1.03l1.921-6.641C5.768 3.859 6.486 3 7.5 3h8c1.105 0 2 .895 2 2v8c0 .55-.224 1.05-.586 1.414l-5 5c-.381.381-1 .381-1.381 0L10 19v-5z"
                />
              </svg>
            </button>
            <div class="pointer-events-none absolute top-full left-1/2 -translate-x-1/2 mt-1.5 opacity-0 group-hover:opacity-100 transition-all duration-150 hidden sm:flex flex-col items-center z-50 transform -translate-y-0.5 group-hover:translate-y-0">
              <div class="w-1.5 h-1.5 bg-gray-900/90 dark:bg-gray-800/95 rotate-45 -mb-0.5"></div>
              <div class="rounded-md bg-gray-900/90 dark:bg-gray-800/95 px-2 py-0.5 text-[10px] font-medium text-white shadow-lg backdrop-blur-sm whitespace-nowrap">
                回答不准确
              </div>
            </div>
          </div>
        </template>

        <!-- 数据 / 文件 -->
        <div class="hidden sm:block shrink-0">
          <MessageActionMenus
            mode="data"
            :has-conversation-data-file="hasConversationDataFile"
            :reusable-result-id="msg.reusableResultStatus?.resultId"
            :has-conversation-reusable-result="hasConversationReusableResult"
            :has-conversation-artifact="hasConversationArtifact"
            :conversation-reusable-count="conversationReusableResultCount"
            :conversation-artifact-count="conversationArtifactCount"
            :reusable-count="reusableCount"
            :artifact-count="artifactCount"
            @open-reusable-results="emit('open-reusable-results')"
            @open-artifacts="emit('open-artifacts')"
          />
        </div>
        <!-- 数据 / 文件（移动端）：有徽标进抽屉看数据；没有徽标但能看调用统计则退回「查看调用详情」；两者都没有则仍进抽屉 -->
        <button
          v-if="hasConversationDataFile"
          type="button"
          class="sm:hidden flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium text-gray-500 transition-colors hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800"
          :aria-label="mobileDataAriaLabel"
          @click="handleMobileDataClick"
        >
          <span aria-hidden="true">▤</span>
          <span v-if="reusableCount > 0" class="rounded-full bg-primary px-1.5 py-0.5 text-[9px] font-semibold leading-none text-white">数据 {{ reusableCount }}</span>
          <span v-if="artifactCount > 0" class="rounded-full bg-primary px-1.5 py-0.5 text-[9px] font-semibold leading-none text-white">文件 {{ artifactCount }}</span>
        </button>
        <!-- Token 消耗（移动端）：操作栏右侧还有空位，直接给出「圆柱图标 + 数据」，
             不重复「用量」二字（空间紧，图标已表意）；点击与桌面一致打开调用明细。 -->
        <button
          v-if="hasMessageTokenStats"
          type="button"
          class="sm:hidden flex shrink-0 items-center gap-1 whitespace-nowrap rounded-md px-1 py-1 text-[11px] font-medium text-gray-500 transition-colors hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800"
          :aria-label="`查看本次调用 Token 用量：${getMessageTokenAmount(msg)}`"
          @click="emit('open-stats')"
        >
          <svg class="w-3.5 h-3.5 shrink-0 text-gray-400 dark:text-gray-500" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">
            <ellipse cx="12" cy="5" rx="9" ry="3" />
            <path d="M3 5v14a9 3 0 0 0 18 0V5" />
            <path d="M3 12a9 3 0 0 0 18 0" />
          </svg>
          <span>{{ getMessageTokenAmount(msg) }}</span>
        </button>
        <!-- Token 消耗（桌面）：移动端不占操作栏这段位置，能力见上方移动端按钮与操作抽屉 -->
        <button
          v-if="msg.prompt_tokens !== undefined || msg.completion_tokens !== undefined || msg.total_tokens !== undefined"
          @click="emit('open-stats')"
          class="hidden sm:flex shrink-0 items-center space-x-1 text-[11px] text-gray-500 dark:text-gray-400 hover:text-primary dark:hover:text-primary-active hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors rounded px-1.5 py-1 select-none cursor-pointer"
          :title="getMessageTokenTooltip(msg)"
        >
          <svg class="w-3.5 h-3.5 shrink-0 text-gray-400 dark:text-gray-500" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">
            <ellipse cx="12" cy="5" rx="9" ry="3" />
            <path d="M3 5v14a9 3 0 0 0 18 0V5" />
            <path d="M3 12a9 3 0 0 0 18 0" />
          </svg>
          <span>用量 {{ getMessageTokenAmount(msg) }}</span>
        </button>
        <!-- 业务扩展与更多操作（桌面：保持完整宽度，随操作栏滚动；移动端改由操作抽屉承载）
             下面两个继续分析组件在本页恒传 is-mobile=false：它们的触发按钮已被 hidden sm:flex
             隐藏，移动端形态不可达，没必要为每条消息多挂一个打不开的抽屉壳。
             （调试页 AgentDebug 没有统一操作抽屉，仍按真实宽度传值。） -->
        <div class="hidden sm:flex shrink-0 items-center space-x-1">
          <ChatBIContinueAnalysis
            v-if="msg.chatbiInsight?.actions?.length && checkRole(msg, 'agent') && !msg.isThinking"
            :actions="msg.chatbiInsight.actions"
            :is-mobile="false"
            :result-id="msg.chatbiInsight.result_id"
            @select="(query) => emit('chatbi-continue-select', query)"
            @action="(action) => emit('chatbi-result-action', action)"
          />
          <MessageContinueAnalysis
            v-if="checkRole(msg, 'agent') && isGeneralAgent && !msg.chatbiInsight?.actions?.length && !msg.isThinking && visibleStreamBody(msg)"
            :is-mobile="false"
            @select="(query) => emit('quick-question', query, 'send', visibleStreamBody(msg))"
          />
          <MessageActionMenus
            mode="more"
            :show-data-on-mobile="true"
            :has-conversation-data-file="hasConversationDataFile"
            :reusable-result-id="msg.reusableResultStatus?.resultId"
            :has-conversation-reusable-result="hasConversationReusableResult"
            :has-conversation-artifact="hasConversationArtifact"
            :conversation-reusable-count="conversationReusableResultCount"
            :conversation-artifact-count="conversationArtifactCount"
            :can-export="Boolean(msg.trace_id)"
            :has-trace="Boolean(msg.trace_id)"
            :reusable-count="reusableCount"
            :artifact-count="artifactCount"
            :has-token-stats="msg.prompt_tokens !== undefined || msg.completion_tokens !== undefined"
            :can-save-report="canSaveGoldenReportFromMessage(msg) && checkRole(msg, 'agent') && !msg.isThinking"
            @export-data="msg.trace_id && emit('export-data', 'xlsx')"
            @open-reusable-results="emit('open-reusable-results')"
            @open-artifacts="emit('open-artifacts')"
            @open-trace="msg.trace_id && emit('open-trace')"
            @open-stats="emit('open-stats')"
            @save-report="emit('save-report')"
          />
        </div>
        <!-- 移动端：⋯ 更多（打开底部操作抽屉） -->
        <button
          v-if="hasMobileSheetContent"
          type="button"
          class="sm:hidden flex min-h-8 shrink-0 items-center gap-1 whitespace-nowrap rounded-md px-2 py-1 text-[11px] font-medium text-gray-500 transition-colors hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800"
          aria-haspopup="dialog"
          :aria-expanded="mobileActionsOpen"
          @click="emit('open-mobile-actions', null)"
        >⋯ 更多</button>
      </div>
      <!-- 移动端操作抽屉（Teleport 到 body，不参与操作栏布局） -->
      <MobileActionSheet
        :open="mobileActionsOpen"
        title="更多操作"
        @close="emit('close-mobile-actions')"
      >
        <MobileMessageActionsSheet
          :focus="mobileActionsFocus"
          :has-conversation-data-file="hasConversationDataFile"
          :reusable-count="reusableCount"
          :artifact-count="artifactCount"
          :has-reusable-result-entry="hasConversationReusableResult"
          :has-artifact-entry="hasConversationArtifact"
          :conversation-reusable-count="conversationReusableResultCount"
          :conversation-artifact-count="conversationArtifactCount"
          :can-export="Boolean(msg.trace_id)"
          :has-trace="Boolean(msg.trace_id)"
          :has-token-stats="msg.prompt_tokens !== undefined || msg.completion_tokens !== undefined"
          :token-label="getMessageTokenAmount(msg)"
          :can-save-report="canSaveGoldenReportFromMessage(msg) && checkRole(msg, 'agent') && !msg.isThinking"
          :chatbi-actions="msg.chatbiInsight?.actions || []"
          :show-generic-continue="checkRole(msg, 'agent') && isGeneralAgent && !msg.chatbiInsight?.actions?.length && !msg.isThinking && Boolean(visibleStreamBody(msg))"
          @export-data="msg.trace_id && emit('export-data', 'xlsx')"
          @open-reusable-results="emit('open-reusable-results')"
          @open-artifacts="emit('open-artifacts')"
          @open-trace="msg.trace_id && emit('open-trace')"
          @open-stats="emit('open-stats')"
          @save-report="emit('save-report')"
          @continue-analysis="(query) => emit('quick-question', query, 'send', visibleStreamBody(msg))"
          @chatbi-action="(action) => emit('sheet-chatbi-action', action)"
          @close="emit('close-mobile-actions')"
        />
      </MobileActionSheet>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from "vue";
import MessageRenderer from "@/components/MessageRenderer.vue";
import ChatExecutionTimeline from "@/components/chat/ChatExecutionTimeline.vue";
import ImageGenerationPlaceholder from "@/components/chat/ImageGenerationPlaceholder.vue";
import ToolPermissionCard from "@/components/chat/ToolPermissionCard.vue";
import GroundingBlockedCard from "@/components/GroundingBlockedCard.vue";
import BusinessConfirmationCard from "@/components/BusinessConfirmationCard.vue";
import UserQuestionCard from "@/components/UserQuestionCard.vue";
import UserQuestionBodyBlock from "@/components/chat/UserQuestionBodyBlock.vue";
import DatasetCapabilityMenu from "@/components/chatbi/DatasetCapabilityMenu.vue";
import ChatBIInsightPanel from "@/components/chatbi/ChatBIInsightPanel.vue";
import ChatBIContinueAnalysis from "@/components/chatbi/ChatBIContinueAnalysis.vue";
import ChatBIMetadataGuide from "@/components/chatbi/ChatBIMetadataGuide.vue";
import AgentHandoffNotice from "@/components/chat/AgentHandoffNotice.vue";
import MobileActionSheet from "@/components/chat/MobileActionSheet.vue";
import MobileMessageActionsSheet from "@/components/chat/MobileMessageActionsSheet.vue";
import MessageContinueAnalysis from "@/components/chat/MessageContinueAnalysis.vue";
import MessageActionMenus from "@/components/chat/MessageActionMenus.vue";
import ReusableResultNotice from "@/components/chat/ReusableResultNotice.vue";
import ErrorDetailCard from "@/components/chat/ErrorDetailCard.vue";
import type { ChatBIInsightAction } from "@/types/chatbiInsight";
import type {
  GroundingBlockedAction,
  GroundingBlockedPayload,
} from "@/utils/agentscopeSseHandlers";
import { formatExternalExecutionStatus } from "@/utils/agentscopeSseHandlers";
import { resolveImagePlaceholder } from "@/utils/imageGenerationPlaceholder";
import { canSaveGoldenReportFromMessage } from "@/utils/toolLogDisplay";
import type {
  Message,
  QuickQuestionContext,
  QuickQuestionPayload,
} from "@/types/embedChat";
import type { MarkdownTheme } from "@/types/markdownTheme";
import {
  checkRole,
  formatBubbleTime,
  getMessageTokenAmount,
  getMessageTokenTooltip,
  getSkillFlowBadgesForMessage,
  getSkillFlowSummaryForMessage,
  questionBodyParts,
  toggleUserQuestionBodyBlock,
  visibleStreamBody,
} from "@/utils/embed/messageHelpers";

const props = defineProps<{
  msg: Message;
  messages: Message[];
  isLastAgentMessage: boolean;
  /** 仅当这条消息就是父组件当前最后一条 agent 消息（对象引用相等）时才显示「重新生成」 */
  isRegenerateTarget: boolean;
  isProcessing: boolean;
  showStalledPrompt: boolean;
  conversationId: string;
  hideChatAvatar: boolean;
  hideMessageBorder: boolean;
  hideEmbedLikeDislike: boolean;
  markdownTheme: MarkdownTheme;
  expandThoughts: boolean;
  reasoningDensity: "detailed" | "standard" | "compact" | "off";
  avatarSrc: string;
  hasConversationDataFile: boolean;
  hasConversationReusableResult: boolean;
  hasConversationArtifact: boolean;
  conversationReusableResultCount: number;
  conversationArtifactCount: number;
  reusableCount: number;
  artifactCount: number;
  isGeneralAgent: boolean;
  quickContext?: QuickQuestionContext;
  mobileActionsOpen: boolean;
  mobileActionsFocus: "data" | null;
}>();

const emit = defineEmits<{
  (e: "open-settings"): void;
  (e: "avatar-error", event: Event): void;
  (e: "stop-generation"): void;
  (e: "view-tool-output", payload: any): void;
  (e: "confirm-permission", confirmed: boolean, scope?: "once" | "session"): void;
  (e: "revoke-permission"): void;
  (e: "discard-permission"): void;
  (e: "expire-permission"): void;
  (e: "submit-external-execution"): void;
  (
    e: "grounding-action",
    payload: GroundingBlockedPayload | undefined,
    action: GroundingBlockedAction,
  ): void;
  (e: "copy-message", content: string): void;
  (
    e: "quick-question",
    content: string | QuickQuestionPayload,
    action?: "send" | "fill",
    sourceContent?: string,
  ): void;
  (e: "show-citation", payload: { id: string; anchor?: HTMLElement }): void;
  (e: "open-canvas", payload: any): void;
  (e: "preview-generated-file", payload: { url: string; name: string }): void;
  (e: "open-browser-url", url: string): void;
  (e: "record-dataset-question-click", nav: any, payload: any): void;
  (e: "clear-dataset-question-click", nav: any, payload: any): void;
  (e: "refresh-dataset-menu"): void;
  (e: "execute-saved-report", payload: any): void;
  (e: "submit-business-confirmation", payload: any): void;
  (e: "submit-user-question", payload: any): void;
  (e: "user-question-option-action", payload: any): void;
  (e: "open-citation-popover", payload: { citation: any; event: MouseEvent }): void;
  (e: "regenerate"): void;
  (e: "feedback", type: "up" | "down"): void;
  (e: "open-reusable-results"): void;
  (e: "open-artifacts"): void;
  (e: "open-stats"): void;
  (e: "chatbi-continue-select", query: string): void;
  (e: "chatbi-result-action", action: ChatBIInsightAction): void;
  (e: "export-data", format: string): void;
  (e: "open-trace"): void;
  (e: "save-report"): void;
  (e: "open-mobile-actions", focus: "data" | null): void;
  (e: "close-mobile-actions"): void;
  (e: "sheet-chatbi-action", action: ChatBIInsightAction): void;
}>();

/**
 * 这条消息此刻是否还在出图：在就返回占位参数，否则 null（组件自己 v-if 掉）。
 *
 * 纯派生、不含计时——秒表由占位组件内部走。放在渲染期调用，工具项状态一翻
 * （从 pending 变成完成/失败）就自动重算，占位随之撤掉，不需要额外的收尾逻辑。
 */
const imagePlaceholderFor = (msg: Message) => {
  // 等用户批准权限时工具还没真正开始跑：这里写「正在绘制」就是假话，
  // 用户真正该看的是下面那张权限卡。
  if (msg.pendingPermission) return null;
  return resolveImagePlaceholder(msg.processTimeline);
};

/** 本条消息是否带数据 / 文件徽标（与「▤ 数据」按钮上两个徽标同条件）。 */
const hasMessageDataBadge = computed(() => props.reusableCount > 0 || props.artifactCount > 0);

/** 本条消息是否有 token 统计（与桌面「用量」按钮同条件，决定「查看调用详情」弹层有没有内容）。 */
const hasMessageTokenStats = computed(
  () =>
    props.msg.prompt_tokens !== undefined ||
    props.msg.completion_tokens !== undefined ||
    props.msg.total_tokens !== undefined,
);

/** 「▤ 数据」该不该进操作抽屉：有数据 / 文件徽标，或连调用统计都没有（抽屉里至少还有会话级数据入口）。 */
const shouldOpenMobileDataSheet = computed(
  () => hasMessageDataBadge.value || !hasMessageTokenStats.value,
);

/** 「▤ 数据」点击分派：其余情况退回「查看调用详情」，避免点开一个没有数据可看的空抽屉。 */
const handleMobileDataClick = () => {
  if (shouldOpenMobileDataSheet.value) {
    emit("open-mobile-actions", "data");
    return;
  }
  emit("open-stats");
};

/** 与 handleMobileDataClick 同源，保证「说的」和「做的」一致。 */
const mobileDataAriaLabel = computed(() =>
  shouldOpenMobileDataSheet.value ? "查看本会话的数据和文件" : "查看本次调用详情",
);

/** 抽屉里至少有一组内容时，「⋯ 更多」才出现（对齐桌面 MessageActionMenus 的 hasMore 语义）。 */
const hasMobileSheetContent = computed(() =>
  Boolean(
    props.hasConversationDataFile ||
      props.msg.chatbiInsight?.actions?.length ||
      (checkRole(props.msg, "agent") &&
        props.isGeneralAgent &&
        !props.msg.chatbiInsight?.actions?.length &&
        !props.msg.isThinking &&
        visibleStreamBody(props.msg)) ||
      props.msg.trace_id ||
      props.msg.prompt_tokens !== undefined ||
      props.msg.completion_tokens !== undefined ||
      (canSaveGoldenReportFromMessage(props.msg) &&
        checkRole(props.msg, "agent") &&
        !props.msg.isThinking),
  ),
);
</script>

<style scoped>
.slide-fade-enter-active,
.slide-fade-leave-active {
  transition: all 0.2s ease-out;
}
.slide-fade-enter-from {
  opacity: 0;
  transform: translateY(5px);
}
.slide-fade-leave-to {
  opacity: 0;
  transform: translateY(-5px);
}
</style>
<style scoped src="@/styles/embedChatMarkdown.css"></style>
