<template>
  <div class="space-y-4 px-3 py-3.5 pb-10 sm:space-y-5 sm:px-0 sm:py-0 sm:pb-12">
    <!-- Header -->
    <header class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex min-w-0 items-center gap-2.5">
        <h1 class="min-w-0 truncate text-xl font-bold tracking-tight text-gray-900 dark:text-slate-100 sm:text-2xl">
          Token 统计分析
        </h1>
        <span class="hidden shrink-0 items-center whitespace-nowrap rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-semibold text-gray-500 tabular-nums dark:bg-slate-800 dark:text-slate-400 sm:inline-flex">
          {{ rangeLabel }}
        </span>
      </div>

      <div class="flex shrink-0 items-center gap-2">
        <!-- 时间范围：日历面板（任意区间 + 快捷项），选中即刷新三份数据 -->
        <DateRangePicker v-model="dateRange" :max-days="90" quiet @change="onRangeChange" />

        <button
          v-if="activeTab === 'token'"
          type="button"
          :disabled="loading || (agentData.length === 0 && userData.length === 0)"
          class="inline-flex h-9 items-center justify-center gap-1.5 whitespace-nowrap rounded-xl border border-gray-200 bg-white px-2.5 text-xs font-semibold text-gray-700 shadow-sm transition-all opacity-[0.55] hover:border-primary/40 hover:text-primary hover:opacity-100 focus-visible:opacity-100 [@media(hover:none)]:opacity-100 active:scale-95 disabled:cursor-not-allowed disabled:opacity-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 sm:px-3"
          title="导出当前区间算力账单 CSV"
          @click="exportTokenCsv"
        >
          <svg class="h-4 w-4 text-primary dark:text-primary-bright" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 3v12m0 0l-4-4m4 4l4-4M4 19h16" />
          </svg>
          <span class="hidden sm:inline">导出 CSV</span>
        </button>

        <button
          type="button"
          :disabled="loading"
          class="inline-flex h-9 items-center justify-center gap-1.5 whitespace-nowrap rounded-xl border border-gray-200 bg-white px-2.5 text-sm font-medium text-gray-700 shadow-sm transition-all opacity-[0.55] hover:border-primary/40 hover:bg-gray-50 hover:opacity-100 focus-visible:opacity-100 [@media(hover:none)]:opacity-100 active:scale-95 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800 sm:px-3.5"
          @click="refreshAll"
        >
          <svg
            class="h-4 w-4 text-primary dark:text-primary-bright"
            :class="{ 'animate-spin': loading }"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
          >
            <path
              stroke-linecap="round"
              stroke-linejoin="round"
              stroke-width="2.2"
              d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"
            />
          </svg>
          <span class="hidden sm:inline">刷新</span>
        </button>
      </div>
    </header>

    <!-- 二级 Tab：两个 Tab 共用页头同一个时间选择器，切 Tab 不重置区间 -->
    <div class="flex flex-wrap items-center justify-between gap-2 border-b border-gray-200 dark:border-slate-800">
      <div class="flex items-center gap-1">
        <button
          v-for="tab in statsTabs"
          :key="tab.key"
          type="button"
          class="-mb-px inline-flex items-center gap-2 whitespace-nowrap border-b-2 px-3.5 py-2.5 text-sm transition-colors"
          :class="
            activeTab === tab.key
              ? tab.key === 'image'
                ? 'border-amber-500 font-bold text-gray-900 dark:text-slate-100'
                : 'border-primary font-bold text-gray-900 dark:text-slate-100'
              : 'border-transparent text-gray-500 hover:text-gray-800 dark:text-slate-400 dark:hover:text-slate-200'
          "
          @click="activeTab = tab.key"
        >
          <span>{{ tab.label }}</span>
          <span
            v-if="tab.key === 'token' && summaryData.total_tokens > 0"
            class="rounded-full px-2 py-0.5 text-[11px] font-semibold tabular-nums"
            :class="
              activeTab === 'token'
                ? 'bg-primary/10 text-primary dark:bg-primary/20 dark:text-primary-bright'
                : 'bg-slate-100 text-gray-500 dark:bg-slate-800 dark:text-slate-400'
            "
          >
            {{ formatTokenCompact(summaryData.total_tokens) }}
          </span>
        </button>
      </div>

      <button
        v-if="activeTab === 'token'"
        type="button"
        class="mb-1.5 inline-flex items-center gap-1 whitespace-nowrap rounded-lg border border-gray-200 bg-white px-2.5 py-1 text-xs font-semibold text-gray-700 transition-colors hover:border-primary/40 hover:text-primary dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
        @click="openRecordsDrawer('')"
      >
        <span>逐条消耗明细</span>
        <span aria-hidden="true">→</span>
      </button>
    </div>

    <template v-if="activeTab === 'token'">
      <!-- 第 1 层：算力脉搏带（主角双色结构卡 + 3 张紧凑指标卡，防折行） -->
      <section class="grid grid-cols-2 gap-3 xl:grid-cols-[minmax(300px,1.85fr)_repeat(3,minmax(0,1fr))]">
        <!-- Token 主角卡 -->
        <div
          class="ts-hero relative col-span-2 flex min-w-0 flex-col justify-between gap-2.5 overflow-hidden rounded-[14px] border border-[#dce8fc] bg-gradient-to-br from-[#f5f9ff] to-white px-4 py-3.5 pl-[18px] shadow-sm dark:border-blue-500/30 dark:from-[#132038] dark:to-[#111827] xl:col-span-1"
        >
          <div class="flex min-w-0 items-center justify-between gap-2">
            <span class="truncate whitespace-nowrap text-xs font-semibold text-gray-500 dark:text-slate-400">
              Token 总消耗
            </span>
            <span class="inline-flex shrink-0 items-center whitespace-nowrap rounded-full bg-primary/10 px-2 py-0.5 text-[11px] font-semibold text-primary tabular-nums dark:bg-primary/20 dark:text-primary-bright">
              入 {{ promptRatio }}% · 出 {{ completionRatio }}%
            </span>
          </div>

          <div class="flex min-w-0 items-end justify-between gap-2.5">
            <div
              class="shrink-0 whitespace-nowrap text-[31px] font-bold leading-none tracking-tight text-gray-900 tabular-nums dark:text-slate-100 sm:text-[34px]"
              :title="formatTokenFull(summaryData.total_tokens)"
            >
              {{ formatTokenCompact(summaryData.total_tokens) }}
            </div>
            <div class="shrink-0 whitespace-nowrap text-right text-[11.5px] leading-relaxed text-gray-400 tabular-nums dark:text-slate-400">
              <div v-if="shouldShowTokenFullHint(summaryData.total_tokens)">
                精确 <strong class="font-semibold text-gray-700 dark:text-slate-200">{{ formatTokenFull(summaryData.total_tokens) }}</strong>
              </div>
              <div>
                日均 <strong class="font-semibold text-gray-700 dark:text-slate-200">{{ formatTokenCompact(dailyAvgTokens) }}</strong>
              </div>
            </div>
          </div>

          <div class="space-y-1.5 border-t border-dashed border-gray-200/80 pt-2 dark:border-slate-700/80">
            <div class="flex items-center justify-between gap-2 whitespace-nowrap text-[11.5px] tabular-nums">
              <span class="font-semibold text-primary dark:text-primary-bright" :title="formatTokenFull(summaryData.prompt_tokens)">
                输入 {{ formatTokenCompact(summaryData.prompt_tokens) }}
              </span>
              <span
                v-if="summaryData.legacy_tokens > 0"
                class="truncate text-[11px] text-amber-700 dark:text-amber-300"
                :title="formatTokenFull(summaryData.legacy_tokens)"
              >
                未拆分 {{ formatTokenCompact(summaryData.legacy_tokens) }}
              </span>
              <span class="font-semibold text-rose-600 dark:text-rose-400" :title="formatTokenFull(summaryData.completion_tokens)">
                输出 {{ formatTokenCompact(summaryData.completion_tokens) }}
              </span>
            </div>
            <div class="flex h-1.5 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
              <span class="h-full bg-primary transition-all duration-300" :style="{ width: `${promptRatio}%` }"></span>
              <span class="h-full bg-rose-500 transition-all duration-300" :style="{ width: `${completionRatio}%` }"></span>
            </div>
          </div>
        </div>

        <!-- 次级卡 1：对话交互 -->
        <div class="ts-mini">
          <div class="ts-mini-head">
            <span class="ts-mini-label">
              <svg class="h-3.5 w-3.5 shrink-0 text-primary" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" d="M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.418-4.03 8-9 8a9.863 9.863 0 01-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8z" />
              </svg>
              <span class="truncate">对话交互</span>
            </span>
          </div>
          <div class="ts-mini-val">{{ formatNumber(summaryData.calls) }}</div>
          <div class="ts-mini-foot">
            <span>会话发起次数</span>
            <span class="shrink-0 tabular-nums">日均 {{ formatNumber(dailyAvgCalls) }} 次</span>
          </div>
        </div>

        <!-- 次级卡 2：均次消耗 -->
        <div class="ts-mini">
          <div class="ts-mini-head">
            <span class="ts-mini-label">
              <svg class="h-3.5 w-3.5 shrink-0 text-amber-600 dark:text-amber-400" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z" />
              </svg>
              <span class="truncate">均次消耗</span>
            </span>
          </div>
          <div class="ts-mini-val" :title="formatTokenFull(summaryData.avg_tokens)">
            {{ formatTokenCompact(summaryData.avg_tokens) }}<span class="ml-0.5 text-xs font-semibold text-gray-400">/ 次</span>
          </div>
          <div class="ts-mini-foot">
            <span class="truncate">{{ peakTrendDay ? `峰值 ${peakTrendDay.date.slice(5)}` : 'Token / 会话' }}</span>
            <span v-if="peakTrendDay" class="shrink-0 tabular-nums">{{ formatTokenCompact(peakTrendDay.total) }}</span>
          </div>
        </div>

        <!-- 次级卡 3：活跃智能体 / 用户（点击直达逐条明细） -->
        <button
          type="button"
          class="ts-mini col-span-2 cursor-pointer text-left hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-md xl:col-span-1"
          @click="openRecordsDrawer('')"
        >
          <div class="ts-mini-head">
            <span class="ts-mini-label">
              <svg class="h-3.5 w-3.5 shrink-0 text-emerald-600 dark:text-emerald-400" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" d="M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0z" />
              </svg>
              <span class="truncate">{{ userInfo?.role === 'admin' ? '活跃智能体 / 用户' : '活跃智能体' }}</span>
            </span>
            <span class="shrink-0 whitespace-nowrap text-[11px] font-semibold text-primary dark:text-primary-bright">明细 →</span>
          </div>
          <div class="ts-mini-val">
            {{ agentData.length }}<span v-if="userInfo?.role === 'admin'" class="ml-1 text-xs font-semibold text-gray-400">/ {{ userData.length }} 人</span><span v-else class="ml-0.5 text-xs font-semibold text-gray-400">个</span>
          </div>
          <div class="ts-mini-foot">
            <span>区间内有 Token 记录</span>
            <span class="shrink-0">点此查逐条账单</span>
          </div>
        </button>
      </section>

      <!-- 第 2 层：趋势分析主画布（输入/输出堆叠、交互频次、均次消耗三视角） -->
      <div class="ts-card">
        <div class="ts-card-head">
          <div class="flex min-w-0 items-center gap-2">
            <h2 class="ts-card-title">消耗趋势分析</h2>
            <span class="hidden shrink-0 whitespace-nowrap rounded-full bg-slate-100 px-2 py-0.5 text-[10.5px] font-semibold text-gray-500 tabular-nums dark:bg-slate-800 dark:text-slate-400 sm:inline-flex">
              {{ rangeLabel }}
            </span>
          </div>

          <div
            class="inline-flex shrink-0 items-center gap-0.5 rounded-lg bg-slate-100 p-0.5 dark:bg-slate-800"
            role="tablist"
            aria-label="Token 趋势视角"
          >
            <button
              v-for="tab in TREND_TABS"
              :key="tab.key"
              type="button"
              role="tab"
              :aria-selected="trendTab === tab.key"
              class="whitespace-nowrap rounded-md px-2.5 py-1 text-[11.5px] font-semibold transition-all"
              :class="
                trendTab === tab.key
                  ? 'bg-white text-primary shadow-xs dark:bg-slate-900 dark:text-primary-bright'
                  : 'text-gray-500 hover:text-gray-800 dark:text-slate-400 dark:hover:text-slate-200'
              "
              @click="trendTab = tab.key"
            >
              {{ tab.label }}
            </button>
          </div>
        </div>

        <div class="p-4 sm:p-5">
          <!-- 摘要提示条 -->
          <div class="mb-3 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs text-gray-500 tabular-nums dark:text-slate-400">
            <template v-if="trendTab === 'stack'">
              <span class="inline-flex items-center gap-1.5"><span class="h-2 w-2 rounded-full bg-primary"></span>输入 Token</span>
              <span class="inline-flex items-center gap-1.5"><span class="h-2 w-2 rounded-full bg-rose-500"></span>输出 Token</span>
              <span v-if="peakTrendDay">单日峰值 <strong class="font-semibold text-gray-900 dark:text-slate-100">{{ formatTokenCompact(peakTrendDay.total) }}</strong>（{{ peakTrendDay.date }}）</span>
            </template>
            <template v-else-if="trendTab === 'calls'">
              <span class="inline-flex items-center gap-1.5">
                <span class="h-2 w-2 rounded-full bg-emerald-500"></span>
                每日对话交互次数 · 峰值 <strong class="font-semibold text-gray-900 dark:text-slate-100">{{ formatNumber(peakCalls) }} 次</strong>
              </span>
              <!-- 人数仅为管理员视角补充：普通用户只统计自己，人数恒为 1 -->
              <span v-if="userTrendEnabled" class="inline-flex items-center gap-1.5">
                <span class="h-2 w-2 rounded-full bg-sky-600"></span>
                每日交互人数 · 峰值 <strong class="font-semibold text-gray-900 dark:text-slate-100">{{ formatNumber(peakUsers) }} 人</strong>
              </span>
            </template>
            <template v-else>
              <span class="inline-flex items-center gap-1.5">
                <span class="h-2 w-2 rounded-full bg-amber-500"></span>
                每日均次消耗 · 峰值 <strong class="font-semibold text-amber-700 dark:text-amber-300">{{ formatTokenCompact(peakDailyAvgTokens) }} / 次</strong>（快速发现上下文膨胀）
              </span>
            </template>
          </div>

          <div class="relative flex h-64 w-full items-center justify-center sm:h-80">
            <!-- 加载中不能复用"暂无数据"：首屏会把"还在请求"显示成"确实没有数据" -->
            <div v-if="loading && trendData.length === 0" class="text-sm text-gray-400 dark:text-slate-500">
              加载中…
            </div>
            <div v-else-if="trendData.length === 0" class="text-sm text-gray-400 dark:text-slate-500">
              暂无趋势数据
            </div>
            <v-chart v-else class="h-full w-full" :option="trendChartOption" autoresize />
          </div>
        </div>
      </div>

      <!-- 第 3 层：智能体算力消耗排行（淘汰环形饼图，占比双色条直接合表，支持搜索/排序/点击查明细） -->
      <div class="ts-card">
        <div class="ts-card-head">
          <div class="flex min-w-0 items-center gap-2">
            <h2 class="ts-card-title">智能体算力消耗排行</h2>
            <span class="hidden shrink-0 whitespace-nowrap rounded-full bg-slate-100 px-2 py-0.5 text-[10.5px] font-semibold text-gray-500 dark:bg-slate-800 dark:text-slate-400 sm:inline-flex">
              占比合一 · 点击查明细
            </span>
          </div>
          <div class="relative flex items-center">
            <svg class="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-gray-400" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
              <circle cx="11" cy="11" r="8" />
              <path stroke-linecap="round" d="M21 21l-4.35-4.35" />
            </svg>
            <input
              v-model="agentSearch"
              type="text"
              placeholder="筛选智能体…"
              class="h-8 w-40 rounded-lg border border-gray-200 bg-slate-50 pl-8 pr-2.5 text-xs text-gray-700 outline-none transition-colors focus:border-primary focus:bg-white dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:focus:bg-slate-900 sm:w-48"
            />
          </div>
        </div>

        <div class="p-4 pt-3 sm:p-5 sm:pt-3">
          <div v-if="loading && agentData.length === 0" class="py-10 text-center text-sm text-gray-400 dark:text-slate-500">
            加载中…
          </div>
          <div v-else-if="agentData.length === 0" class="py-10 text-center text-sm text-gray-400 dark:text-slate-500">
            暂无明细数据
          </div>
          <div v-else-if="sortedAgentRows.length === 0" class="py-8 text-center text-xs text-gray-400 dark:text-slate-500">
            没有匹配「{{ agentSearch }}」的智能体
          </div>
          <template v-else>
            <!-- 桌面宽表 -->
            <div class="hidden overflow-x-auto md:block">
              <table class="w-full min-w-[620px] border-collapse text-sm">
                <thead>
                  <tr class="border-b border-gray-100 text-[11px] font-semibold text-gray-400 dark:border-slate-800 dark:text-slate-400">
                    <th class="pb-2.5 pr-3.5 text-left">智能体</th>
                    <th class="pb-2.5 pr-3.5 text-right">
                      <button type="button" class="ts-sort-btn" :class="{ 'is-active': agentSortKey === 'calls' }" @click="toggleAgentSort('calls')">
                        交互 {{ sortIcon(agentSortKey, agentSortDir, 'calls') }}
                      </button>
                    </th>
                    <th class="pb-2.5 pr-3.5 text-right">
                      <button type="button" class="ts-sort-btn" :class="{ 'is-active': agentSortKey === 'prompt' }" @click="toggleAgentSort('prompt')">
                        输入 {{ sortIcon(agentSortKey, agentSortDir, 'prompt') }}
                      </button>
                    </th>
                    <th class="pb-2.5 pr-3.5 text-right">
                      <button type="button" class="ts-sort-btn" :class="{ 'is-active': agentSortKey === 'completion' }" @click="toggleAgentSort('completion')">
                        输出 {{ sortIcon(agentSortKey, agentSortDir, 'completion') }}
                      </button>
                    </th>
                    <th class="pb-2.5 pr-3.5 text-right">
                      <button type="button" class="ts-sort-btn" :class="{ 'is-active': agentSortKey === 'avg' }" @click="toggleAgentSort('avg')">
                        均次 {{ sortIcon(agentSortKey, agentSortDir, 'avg') }}
                      </button>
                    </th>
                    <th class="pb-2.5 text-right">
                      <button type="button" class="ts-sort-btn" :class="{ 'is-active': agentSortKey === 'total' }" @click="toggleAgentSort('total')">
                        合计 / 占比 {{ sortIcon(agentSortKey, agentSortDir, 'total') }}
                      </button>
                    </th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-gray-50 text-[12.5px] dark:divide-slate-800/80">
                  <tr
                    v-for="row in sortedAgentRows"
                    :key="row.agent_id"
                    class="cursor-pointer transition-colors hover:bg-slate-50/80 dark:hover:bg-slate-800/50"
                    @click="openRecordsDrawer(row.name)"
                  >
                    <td class="py-2.5 pr-3.5">
                      <div class="flex min-w-0 items-center gap-2.5">
                        <span class="grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-primary/10 text-xs font-bold text-primary dark:bg-primary/20 dark:text-primary-bright">
                          {{ row.initial }}
                        </span>
                        <span class="max-w-[14rem] truncate font-semibold text-gray-900 dark:text-slate-100" :title="row.name">
                          {{ row.name }}
                        </span>
                      </div>
                    </td>
                    <td class="py-2.5 pr-3.5 text-right text-gray-700 tabular-nums dark:text-slate-300">{{ formatNumber(row.calls) }}</td>
                    <td class="py-2.5 pr-3.5 text-right text-primary tabular-nums dark:text-primary-bright" :title="formatTokenFull(row.prompt)">
                      {{ formatTokenCompact(row.prompt) }}
                    </td>
                    <td class="py-2.5 pr-3.5 text-right text-rose-600 tabular-nums dark:text-rose-400" :title="formatTokenFull(row.completion)">
                      {{ formatTokenCompact(row.completion) }}
                    </td>
                    <td class="py-2.5 pr-3.5 text-right text-gray-500 tabular-nums dark:text-slate-400" :title="formatTokenFull(row.avg)">
                      {{ formatTokenCompact(row.avg) }}
                    </td>
                    <td class="py-2.5 text-right">
                      <div class="flex items-center justify-end gap-2" :title="`占总消耗 ${row.share.toFixed(1)}%`">
                        <div class="flex h-1.5 w-24 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                          <span class="h-full bg-primary" :style="{ width: `${row.promptShareWidth}%` }"></span>
                          <span class="h-full bg-rose-500" :style="{ width: `${row.completionShareWidth}%` }"></span>
                        </div>
                        <strong class="min-w-[50px] text-right font-semibold text-gray-900 tabular-nums dark:text-slate-100" :title="formatTokenFull(row.total)">
                          {{ formatTokenCompact(row.total) }}
                        </strong>
                        <span class="min-w-[38px] text-right text-[11px] text-gray-400 tabular-nums dark:text-slate-400">
                          {{ row.share.toFixed(1) }}%
                        </span>
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>

            <!-- 移动端智能体卡片流 -->
            <div class="flex flex-col gap-2.5 md:hidden">
              <button
                v-for="row in sortedAgentRows"
                :key="row.agent_id"
                type="button"
                class="flex w-full flex-col gap-2 rounded-xl border border-gray-100 bg-slate-50/70 p-3 text-left transition-colors active:bg-slate-100 dark:border-slate-800 dark:bg-slate-800/40"
                @click="openRecordsDrawer(row.name)"
              >
                <div class="flex items-center justify-between gap-2">
                  <span class="truncate text-[13px] font-semibold text-gray-900 dark:text-slate-100">{{ row.name }}</span>
                  <span class="inline-flex shrink-0 whitespace-nowrap rounded-full bg-primary/10 px-2 py-0.5 text-[11px] font-semibold text-primary tabular-nums dark:bg-primary/20 dark:text-primary-bright">
                    {{ formatTokenCompact(row.total) }} · {{ row.share.toFixed(1) }}%
                  </span>
                </div>
                <div class="grid grid-cols-3 gap-2 text-[11px] text-gray-400 tabular-nums dark:text-slate-400">
                  <div>
                    <div>输入</div>
                    <div class="mt-0.5 text-[12.5px] font-semibold text-primary dark:text-primary-bright">{{ formatTokenCompact(row.prompt) }}</div>
                  </div>
                  <div>
                    <div>输出</div>
                    <div class="mt-0.5 text-[12.5px] font-semibold text-rose-600 dark:text-rose-400">{{ formatTokenCompact(row.completion) }}</div>
                  </div>
                  <div>
                    <div>交互 / 均次</div>
                    <div class="mt-0.5 text-[12.5px] font-semibold text-gray-800 dark:text-slate-100">{{ formatNumber(row.calls) }} · {{ formatTokenCompact(row.avg) }}</div>
                  </div>
                </div>
              </button>
            </div>
          </template>
        </div>
      </div>

      <!-- 第 4 层：系统用户算力审计账单（仅管理员可见） -->
      <div v-if="userInfo?.role === 'admin'" class="ts-card">
        <div class="ts-card-head">
          <div class="flex min-w-0 items-center gap-2">
            <h2 class="ts-card-title">系统用户算力审计账单</h2>
            <span class="shrink-0 whitespace-nowrap rounded-full bg-slate-100 px-2 py-0.5 text-[10.5px] font-semibold text-gray-500 tabular-nums dark:bg-slate-800 dark:text-slate-400">
              共 {{ userData.length }} 人
            </span>
          </div>
          <div class="relative flex items-center">
            <svg class="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-gray-400" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
              <circle cx="11" cy="11" r="8" />
              <path stroke-linecap="round" d="M21 21l-4.35-4.35" />
            </svg>
            <input
              v-model="userSearch"
              type="search"
              placeholder="搜索账号或姓名…"
              class="h-8 w-40 rounded-lg border border-gray-200 bg-slate-50 pl-8 pr-2.5 text-xs text-gray-700 outline-none transition-colors focus:border-primary focus:bg-white dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:focus:bg-slate-900 sm:w-48"
            />
          </div>
        </div>

        <div class="p-4 pt-3 sm:p-5 sm:pt-3">
          <div v-if="loading && userData.length === 0" class="py-10 text-center text-sm text-gray-400 dark:text-slate-500">
            加载中…
          </div>
          <div v-else-if="userData.length === 0" class="py-10 text-center text-sm text-gray-400 dark:text-slate-500">
            暂无用户审计账单
          </div>
          <div v-else-if="sortedUserRows.length === 0" class="py-8 text-center text-xs text-gray-400 dark:text-slate-500">
            没有匹配「{{ userSearch }}」的用户
          </div>
          <template v-else>
            <!-- 桌面宽表 -->
            <div class="hidden overflow-x-auto md:block">
              <table class="w-full min-w-[640px] border-collapse text-sm">
                <thead>
                  <tr class="border-b border-gray-100 text-[11px] font-semibold text-gray-400 dark:border-slate-800 dark:text-slate-400">
                    <th class="pb-2.5 pr-3.5 text-left">用户 / 账号</th>
                    <th class="pb-2.5 pr-3.5 text-right">
                      <button type="button" class="ts-sort-btn" :class="{ 'is-active': userSortKey === 'calls' }" @click="toggleUserSort('calls')">
                        交互 {{ sortIcon(userSortKey, userSortDir, 'calls') }}
                      </button>
                    </th>
                    <th class="pb-2.5 pr-3.5 text-right">
                      <button type="button" class="ts-sort-btn" :class="{ 'is-active': userSortKey === 'prompt' }" @click="toggleUserSort('prompt')">
                        输入 {{ sortIcon(userSortKey, userSortDir, 'prompt') }}
                      </button>
                    </th>
                    <th class="pb-2.5 pr-3.5 text-right">
                      <button type="button" class="ts-sort-btn" :class="{ 'is-active': userSortKey === 'completion' }" @click="toggleUserSort('completion')">
                        输出 {{ sortIcon(userSortKey, userSortDir, 'completion') }}
                      </button>
                    </th>
                    <th class="pb-2.5 pr-3.5 text-right">
                      <button type="button" class="ts-sort-btn" :class="{ 'is-active': userSortKey === 'avg' }" @click="toggleUserSort('avg')">
                        均次 {{ sortIcon(userSortKey, userSortDir, 'avg') }}
                      </button>
                    </th>
                    <th class="pb-2.5 text-right">
                      <button type="button" class="ts-sort-btn" :class="{ 'is-active': userSortKey === 'total' }" @click="toggleUserSort('total')">
                        合计 / 占比 {{ sortIcon(userSortKey, userSortDir, 'total') }}
                      </button>
                    </th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-gray-50 text-[12.5px] dark:divide-slate-800/80">
                  <tr
                    v-for="row in sortedUserRows"
                    :key="row.username"
                    class="transition-colors hover:bg-slate-50/80 dark:hover:bg-slate-800/50"
                  >
                    <td class="py-2.5 pr-3.5">
                      <div class="flex min-w-0 items-center gap-2.5">
                        <span class="grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-primary/10 text-[11px] font-bold text-primary dark:bg-primary/20 dark:text-primary-bright">
                          {{ userInitialOf(row.real_name || row.username, 'U') }}
                        </span>
                        <div class="min-w-0">
                          <div class="truncate font-semibold text-gray-900 dark:text-slate-100">{{ row.real_name || row.username }}</div>
                          <div v-if="row.real_name && row.real_name !== row.username" class="truncate font-mono text-[11px] text-gray-400 dark:text-slate-400">
                            {{ row.username }}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td class="py-2.5 pr-3.5 text-right text-gray-700 tabular-nums dark:text-slate-300">{{ formatNumber(row.calls) }}</td>
                    <td class="py-2.5 pr-3.5 text-right text-primary tabular-nums dark:text-primary-bright" :title="formatTokenFull(row.prompt)">
                      {{ formatTokenCompact(row.prompt) }}
                    </td>
                    <td class="py-2.5 pr-3.5 text-right text-rose-600 tabular-nums dark:text-rose-400" :title="formatTokenFull(row.completion)">
                      {{ formatTokenCompact(row.completion) }}
                    </td>
                    <td class="py-2.5 pr-3.5 text-right text-gray-500 tabular-nums dark:text-slate-400" :title="formatTokenFull(row.avg)">
                      {{ formatTokenCompact(row.avg) }}
                    </td>
                    <td class="py-2.5 text-right">
                      <div class="flex items-center justify-end gap-2">
                        <div class="flex h-1.5 w-24 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                          <span class="h-full bg-primary" :style="{ width: `${row.promptRatioWidth}%` }"></span>
                          <span class="h-full bg-rose-500" :style="{ width: `${row.completionRatioWidth}%` }"></span>
                        </div>
                        <strong class="min-w-[50px] text-right font-semibold text-gray-900 tabular-nums dark:text-slate-100" :title="formatTokenFull(row.total)">
                          {{ formatTokenCompact(row.total) }}
                        </strong>
                        <span class="min-w-[38px] text-right text-[11px] text-gray-400 tabular-nums dark:text-slate-400">
                          {{ row.ratio }}%
                        </span>
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>

            <!-- 移动端用户账单卡片流 -->
            <div class="flex flex-col gap-2.5 md:hidden">
              <div
                v-for="row in sortedUserRows"
                :key="row.username"
                class="flex flex-col gap-2 rounded-xl border border-gray-100 bg-slate-50/70 p-3 dark:border-slate-800 dark:bg-slate-800/40"
              >
                <div class="flex items-center justify-between gap-2">
                  <div class="flex min-w-0 items-center gap-2">
                    <span class="grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-primary/10 text-[11px] font-bold text-primary dark:bg-primary/20 dark:text-primary-bright">
                      {{ userInitialOf(row.real_name || row.username, 'U') }}
                    </span>
                    <div class="min-w-0">
                      <div class="truncate text-[13px] font-semibold text-gray-900 dark:text-slate-100">{{ row.real_name || row.username }}</div>
                      <div class="truncate font-mono text-[10.5px] text-gray-400 dark:text-slate-400">{{ row.username }}</div>
                    </div>
                  </div>
                  <span class="inline-flex shrink-0 whitespace-nowrap rounded-full bg-primary/10 px-2 py-0.5 text-[11px] font-semibold text-primary tabular-nums dark:bg-primary/20 dark:text-primary-bright">
                    {{ formatTokenCompact(row.total) }} · {{ row.ratio }}%
                  </span>
                </div>
                <div class="grid grid-cols-3 gap-2 text-[11px] text-gray-400 tabular-nums dark:text-slate-400">
                  <div>
                    <div>输入</div>
                    <div class="mt-0.5 text-[12.5px] font-semibold text-primary dark:text-primary-bright">{{ formatTokenCompact(row.prompt) }}</div>
                  </div>
                  <div>
                    <div>输出</div>
                    <div class="mt-0.5 text-[12.5px] font-semibold text-rose-600 dark:text-rose-400">{{ formatTokenCompact(row.completion) }}</div>
                  </div>
                  <div>
                    <div>交互 / 均次</div>
                    <div class="mt-0.5 text-[12.5px] font-semibold text-gray-800 dark:text-slate-100">{{ formatNumber(row.calls) }} · {{ formatTokenCompact(row.avg) }}</div>
                  </div>
                </div>
              </div>
            </div>
          </template>
        </div>
      </div>
    </template>

    <!-- 图片用量：独立的聚合端点，数据源是轨迹的 meta_info.image_usage -->
    <ImageUsagePanel
      v-else
      :date-range="dateRange"
      :range-label="rangeLabel"
      :refresh-tick="refreshTick"
      :is-admin="userInfo?.role === 'admin'"
    />

    <!-- 逐条消耗明细抽屉（懒加载后端 /token-stats/records） -->
    <TokenRecordsDrawer
      :open="recordsDrawerOpen"
      :date-range="dateRange"
      :range-label="rangeLabel"
      :initial-agent-name="recordsDrawerAgent"
      @close="recordsDrawerOpen = false"
    />
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, computed } from "vue";
import axios from "../utils/axios";
import DateRangePicker from "@/components/common/DateRangePicker.vue";
import ImageUsagePanel from "@/components/usage/ImageUsagePanel.vue";
import TokenRecordsDrawer from "@/components/usage/TokenRecordsDrawer.vue";
import { addDays, formatDayKey } from "@/utils/dateRange";
import { useToast } from "@/composables/useToast";
import { userInitialOf } from "@/utils/userInitial";
import {
  formatTokenCompact,
  formatTokenFull,
  shouldShowTokenFullHint,
} from "@/utils/tokenFormat";
import VChart from "vue-echarts";
import { use } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { BarChart, LineChart } from "echarts/charts";
import {
  TooltipComponent,
  GridComponent,
} from "echarts/components";

use([
  CanvasRenderer,
  BarChart,
  LineChart,
  TooltipComponent,
  GridComponent,
]);

const { showToast } = useToast();

const API_BASE = "";
const userInfo = ref<any>(null);

const statsTabs = [
  { key: "token", label: "大模型 Token" },
  { key: "image", label: "图片用量" },
] as const;
const activeTab = ref<"token" | "image">("token");

type TrendTabKey = "stack" | "calls" | "avg";
const TREND_TABS: Array<{ key: TrendTabKey; label: string }> = [
  { key: "stack", label: "输入 / 输出堆叠" },
  { key: "calls", label: "交互频次" },
  { key: "avg", label: "均次消耗" },
];
const trendTab = ref<TrendTabKey>("stack");

/** 页头「刷新」按钮同样要刷新图片 Tab：递增这个计数交给子组件监听 */
const refreshTick = ref(0);
const loading = ref(false);

/** 统计区间：默认最近 7 天（含今天），由日历面板改写 */
const dateRange = ref({
  start: formatDayKey(addDays(new Date(), -6)),
  end: formatDayKey(new Date()),
});

const rangeLabel = computed(() => {
  const { start, end } = dateRange.value;
  return start === end ? start : `${start} ~ ${end}`;
});

// 数据源
const trendData = ref<any[]>([]);
const agentData = ref<any[]>([]);
const userData = ref<any[]>([]);

// 搜索与排序
type MetricSortKey = "total" | "prompt" | "completion" | "avg" | "calls";
const agentSearch = ref("");
const agentSortKey = ref<MetricSortKey>("total");
const agentSortDir = ref<"desc" | "asc">("desc");
const userSearch = ref("");
const userSortKey = ref<MetricSortKey>("total");
const userSortDir = ref<"desc" | "asc">("desc");

// 逐条明细抽屉
const recordsDrawerOpen = ref(false);
const recordsDrawerAgent = ref("");
const openRecordsDrawer = (agentName = "") => {
  recordsDrawerAgent.value = agentName;
  recordsDrawerOpen.value = true;
};

/** 优先用 input+output；无分项时回退 history.total_tokens */
const effectiveAgentTokens = (row: {
  prompt_tokens?: number;
  completion_tokens?: number;
  total_tokens?: number;
}) => {
  const prompt = row.prompt_tokens || 0;
  const completion = row.completion_tokens || 0;
  const breakdown = prompt + completion;
  if (breakdown > 0) return breakdown;
  return row.total_tokens || 0;
};

// 头部汇总：与时段筛选一致，优先从 agents 接口聚合
const summaryData = computed(() => {
  let prompt_tokens = 0;
  let completion_tokens = 0;
  let raw_total = 0;
  let calls = 0;

  const rows = agentData.value?.length ? agentData.value : trendData.value;
  if (rows?.length) {
    for (const row of rows) {
      prompt_tokens += row.prompt_tokens || 0;
      completion_tokens += row.completion_tokens || 0;
      raw_total += row.total_tokens || 0;
      calls += row.calls || 0;
    }
  }

  const breakdown_total = prompt_tokens + completion_tokens;
  const legacy_tokens = Math.max(0, raw_total - breakdown_total);
  const total_tokens = breakdown_total > 0 ? breakdown_total : raw_total;
  const avg_tokens = calls > 0 ? Math.round(total_tokens / calls) : 0;

  return {
    prompt_tokens,
    completion_tokens,
    total_tokens,
    legacy_tokens,
    calls,
    avg_tokens,
  };
});

const promptRatio = computed(() => {
  const sum = summaryData.value.prompt_tokens + summaryData.value.completion_tokens;
  if (sum <= 0) return 0;
  return Math.round((summaryData.value.prompt_tokens / sum) * 100);
});
const completionRatio = computed(() => {
  const sum = summaryData.value.prompt_tokens + summaryData.value.completion_tokens;
  if (sum <= 0) return 0;
  return 100 - promptRatio.value;
});

const trendDayCount = computed(() => Math.max(trendData.value.length, 1));
const dailyAvgTokens = computed(() => Math.round(summaryData.value.total_tokens / trendDayCount.value));
const dailyAvgCalls = computed(() => Math.round(summaryData.value.calls / trendDayCount.value));

const peakTrendDay = computed(() => {
  if (!trendData.value.length) return null;
  let best: { date: string; total: number } | null = null;
  for (const item of trendData.value) {
    const total = effectiveAgentTokens(item);
    if (!best || total > best.total) {
      best = { date: String(item.date || ""), total };
    }
  }
  return best;
});

const peakCalls = computed(() =>
  (trendData.value || []).reduce((m, item) => Math.max(m, Number(item.calls || 0)), 0),
);

/**
 * 「交互人数」线只在管理员视角出现：普通用户本来就被后端过滤成「只有自己」，
 * 人数恒为 1，这条线对他没有信息量。前端也兜一层，不依赖后端行为。
 */
const userTrendEnabled = computed(() => userInfo.value?.role === "admin");

const peakUsers = computed(() =>
  (trendData.value || []).reduce((m, item) => Math.max(m, Number(item.users || 0)), 0),
);

const peakDailyAvgTokens = computed(() =>
  (trendData.value || []).reduce((m, item) => {
    const calls = Number(item.calls || 0);
    if (calls <= 0) return m;
    return Math.max(m, Math.round(effectiveAgentTokens(item) / calls));
  }, 0),
);

const toggleAgentSort = (key: MetricSortKey) => {
  if (agentSortKey.value === key) {
    agentSortDir.value = agentSortDir.value === "desc" ? "asc" : "desc";
  } else {
    agentSortKey.value = key;
    agentSortDir.value = "desc";
  }
};

const toggleUserSort = (key: MetricSortKey) => {
  if (userSortKey.value === key) {
    userSortDir.value = userSortDir.value === "desc" ? "asc" : "desc";
  } else {
    userSortKey.value = key;
    userSortDir.value = "desc";
  }
};

const sortIcon = (activeKey: MetricSortKey, dir: "desc" | "asc", key: MetricSortKey) => {
  if (activeKey !== key) return "↕";
  return dir === "desc" ? "↓" : "↑";
};

const sortedAgentRows = computed(() => {
  const q = agentSearch.value.trim().toLowerCase();
  const sumTokens = summaryData.value.total_tokens || 1;
  return (agentData.value || [])
    .map((agent) => {
      const prompt = Number(agent.prompt_tokens || 0);
      const completion = Number(agent.completion_tokens || 0);
      const total = effectiveAgentTokens(agent);
      const calls = Number(agent.calls || 0);
      const avg = calls > 0 ? Math.round(total / calls) : 0;
      const share = (total / sumTokens) * 100;
      const breakdown = prompt + completion;
      const inRatio = breakdown > 0 ? prompt / breakdown : 1;
      const name = String(agent.name || agent.agent_id || "未命名智能体");
      return {
        agent_id: agent.agent_id || name,
        name,
        initial: Array.from(name)[0]?.toUpperCase() || "A",
        calls,
        prompt,
        completion,
        total,
        avg,
        share,
        promptShareWidth: Number((share * inRatio).toFixed(1)),
        completionShareWidth: Number((share * (1 - inRatio)).toFixed(1)),
      };
    })
    .filter((row) => !q || row.name.toLowerCase().includes(q))
    .sort((a, b) => {
      const diff = a[agentSortKey.value] - b[agentSortKey.value];
      return agentSortDir.value === "desc" ? -diff : diff;
    });
});

const sortedUserRows = computed(() => {
  const q = userSearch.value.trim().toLowerCase();
  return (userData.value || [])
    .map((u) => {
      const prompt = Number(u.prompt_tokens || 0);
      const completion = Number(u.completion_tokens || 0);
      const total = effectiveAgentTokens(u);
      const calls = Number(u.calls || 0);
      const avg = calls > 0 ? Math.round(total / calls) : 0;
      const ratio = Number(u.ratio || 0);
      const breakdown = prompt + completion;
      const inRatio = breakdown > 0 ? prompt / breakdown : 1;
      return {
        username: String(u.username || ""),
        real_name: String(u.real_name || ""),
        calls,
        prompt,
        completion,
        total,
        avg,
        ratio,
        promptRatioWidth: Number((ratio * inRatio).toFixed(1)),
        completionRatioWidth: Number((ratio * (1 - inRatio)).toFixed(1)),
      };
    })
    .filter(
      (row) =>
        !q ||
        row.username.toLowerCase().includes(q) ||
        row.real_name.toLowerCase().includes(q),
    )
    .sort((a, b) => {
      const diff = a[userSortKey.value] - b[userSortKey.value];
      return userSortDir.value === "desc" ? -diff : diff;
    });
});

const formatNumber = (num: number) => {
  if (num === undefined || num === null) return "0";
  return num.toString().replace(/\B(?=(\d{3})+(?!\d))/g, ",");
};

const exportTokenCsv = () => {
  const esc = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const lines: string[] = [];
  lines.push(["维度", "名称", "账号", "交互次数", "输入 Token", "输出 Token", "合计 Token", "均次 Token", "占比(%)"].map(esc).join(","));
  for (const row of sortedAgentRows.value) {
    lines.push(["智能体", row.name, "", row.calls, row.prompt, row.completion, row.total, row.avg, row.share.toFixed(2)].map(esc).join(","));
  }
  if (userInfo.value?.role === "admin") {
    for (const row of sortedUserRows.value) {
      lines.push(["用户", row.real_name || row.username, row.username, row.calls, row.prompt, row.completion, row.total, row.avg, row.ratio].map(esc).join(","));
    }
  }
  const blob = new Blob(["\ufeff" + lines.join("\n")], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `token-stats-${dateRange.value.start}_${dateRange.value.end}.csv`;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  URL.revokeObjectURL(url);
  showToast("已导出当前区间 Token 账单 CSV", "success");
};

// 区间切换（日历选完即触发）
const onRangeChange = () => {
  refreshAll();
};

let statsRequestVersion = 0;

const refreshAll = async () => {
  const requestVersion = ++statsRequestVersion;
  refreshTick.value += 1;
  loading.value = true;
  try {
    // 三个接口共用同一个区间
    const { start, end } = dateRange.value;
    const rangeParams = { start_date: start, end_date: end };

    const isAdmin = userInfo.value?.role === "admin";
    const [trendRes, agentRes, userRes] = await Promise.all([
      axios.get(`${API_BASE}/api/portal/dashboard/token-stats/trends`, {
        params: rangeParams,
      }),
      axios.get(`${API_BASE}/api/portal/dashboard/token-stats/agents`, {
        params: rangeParams,
      }),
      isAdmin
        ? axios.get(`${API_BASE}/api/portal/dashboard/token-stats/users`, {
            params: rangeParams,
          })
        : Promise.resolve(null),
    ]);

    if (requestVersion !== statsRequestVersion) return;

    trendData.value = trendRes.data;
    agentData.value = agentRes.data;
    if (userRes) userData.value = userRes.data;
  } catch (error) {
    if (requestVersion !== statsRequestVersion) return;
    console.error("Failed to load token statistics:", error);
    trendData.value = [];
    agentData.value = [];
    userData.value = [];
    showToast("加载 Token 统计失败，请稍后重试", "error");
  } finally {
    if (requestVersion === statsRequestVersion) loading.value = false;
  }
};

const trendChartOption = computed(() => {
  if (!trendData.value || trendData.value.length === 0) return {};

  const dates = trendData.value.map((item) => String(item.date || "").slice(5));
  const promptTokens = trendData.value.map((item) => Number(item.prompt_tokens || 0));
  const completionTokens = trendData.value.map((item) => Number(item.completion_tokens || 0));
  const calls = trendData.value.map((item) => Number(item.calls || 0));
  const dailyAvgs = trendData.value.map((item) => {
    const c = Number(item.calls || 0);
    return c > 0 ? Math.round(effectiveAgentTokens(item) / c) : 0;
  });

  const baseGrid = { left: 8, right: 14, top: 14, bottom: 22, containLabel: true };
  const baseTooltip = {
    trigger: "axis",
    backgroundColor: "rgba(255, 255, 255, 0.96)",
    borderWidth: 1,
    borderColor: "#e5e9f0",
    textStyle: { color: "#334155", fontSize: 12 },
  };
  const baseXAxis = {
    type: "category",
    data: dates,
    axisLine: { lineStyle: { color: "#e5e9f0" } },
    axisTick: { show: false },
    axisLabel: { color: "#94a3b8", fontSize: 10.5 },
  };

  if (trendTab.value === "stack") {
    return {
      animationDuration: 350,
      tooltip: baseTooltip,
      grid: baseGrid,
      xAxis: baseXAxis,
      yAxis: {
        type: "value",
        splitLine: { lineStyle: { type: "dashed", color: "#edf2f7" } },
        axisLabel: {
          color: "#94a3b8",
          fontSize: 10,
          formatter: (v: number) => formatTokenCompact(v),
        },
      },
      series: [
        {
          name: "输入 Token",
          type: "bar",
          stack: "tokens",
          barMaxWidth: 28,
          itemStyle: { color: "#1677ff", borderRadius: [0, 0, 2, 2] },
          data: promptTokens,
        },
        {
          name: "输出 Token",
          type: "bar",
          stack: "tokens",
          barMaxWidth: 28,
          itemStyle: { color: "#e11d48", borderRadius: [4, 4, 0, 0] },
          data: completionTokens,
        },
      ],
    };
  }

  if (trendTab.value === "calls") {
    // 人数与次数差一个数量级（次数几十、人数个位数），同轴会让人数线贴底，
    // 所以人数单独挂右轴；非管理员不画（其人数恒为 1）。
    const users = trendData.value.map((item) => Number(item.users || 0));
    const callsSeries = {
      name: "对话交互次数",
      type: "line",
      smooth: true,
      showSymbol: dates.length <= 14,
      symbolSize: 6,
      data: calls,
      lineStyle: { width: 2.2, color: "#059669" },
      itemStyle: { color: "#059669" },
      areaStyle: {
        color: {
          type: "linear",
          x: 0, y: 0, x2: 0, y2: 1,
          colorStops: [
            { offset: 0, color: "rgba(5, 150, 105, 0.20)" },
            { offset: 1, color: "rgba(5, 150, 105, 0)" },
          ],
        },
      },
    };
    const usersSeries = {
      name: "交互人数",
      type: "line",
      yAxisIndex: 1,
      smooth: true,
      showSymbol: dates.length <= 14,
      symbolSize: 6,
      data: users,
      // 不填面积：频次已有渐变面积，两块面积叠在一起会互相遮挡
      lineStyle: { width: 2, color: "#0284c7" },
      itemStyle: { color: "#0284c7" },
    };
    return {
      animationDuration: 350,
      tooltip: baseTooltip,
      grid: baseGrid,
      xAxis: { ...baseXAxis, boundaryGap: false },
      yAxis: userTrendEnabled.value ? [
        {
          type: "value",
          minInterval: 1,
          splitLine: { lineStyle: { type: "dashed", color: "#edf2f7" } },
          axisLabel: { color: "#94a3b8", fontSize: 10 },
        },
        {
          type: "value",
          minInterval: 1,
          splitLine: { show: false },
          axisLabel: { color: "#0284c7", fontSize: 10 },
        },
      ] : {
        type: "value",
        minInterval: 1,
        splitLine: { lineStyle: { type: "dashed", color: "#edf2f7" } },
        axisLabel: { color: "#94a3b8", fontSize: 10 },
      },
      series: userTrendEnabled.value ? [callsSeries, usersSeries] : [callsSeries],
    };
  }

  return {
    animationDuration: 350,
    tooltip: baseTooltip,
    grid: baseGrid,
    xAxis: { ...baseXAxis, boundaryGap: false },
    yAxis: {
      type: "value",
      splitLine: { lineStyle: { type: "dashed", color: "#edf2f7" } },
      axisLabel: {
        color: "#94a3b8",
        fontSize: 10,
        formatter: (v: number) => formatTokenCompact(v),
      },
    },
    series: [
      {
        name: "均次 Token 消耗",
        type: "line",
        smooth: true,
        showSymbol: dates.length <= 14,
        symbolSize: 6,
        data: dailyAvgs,
        lineStyle: { width: 2.2, color: "#d97706" },
        itemStyle: { color: "#d97706" },
        areaStyle: {
          color: {
            type: "linear",
            x: 0, y: 0, x2: 0, y2: 1,
            colorStops: [
              { offset: 0, color: "rgba(217, 119, 6, 0.22)" },
              { offset: 1, color: "rgba(217, 119, 6, 0)" },
            ],
          },
        },
      },
    ],
  };
});

const loadUserInfo = () => {
  const stored = localStorage.getItem("user_info");
  if (!stored) return;
  try {
    userInfo.value = JSON.parse(stored);
  } catch (error) {
    console.error("解析本地用户信息失败", error);
  }
};

onMounted(() => {
  loadUserInfo();
  refreshAll();
});
</script>

<style scoped>
.ts-hero::before {
  content: "";
  position: absolute;
  left: 0;
  top: 13px;
  bottom: 13px;
  width: 3.5px;
  border-radius: 0 3px 3px 0;
  background: #1677ff;
}
.ts-mini {
  @apply flex min-w-0 flex-col justify-between gap-2 rounded-[14px] border border-[#e5e9f0] bg-white px-3.5 py-3 shadow-sm transition-all duration-150 dark:border-slate-800 dark:bg-slate-900;
}
.ts-mini-head {
  @apply flex min-w-0 items-center justify-between gap-1.5;
}
.ts-mini-label {
  @apply flex min-w-0 items-center gap-1.5 whitespace-nowrap text-xs font-semibold text-gray-500 dark:text-slate-400;
}
.ts-mini-val {
  @apply whitespace-nowrap text-[21px] font-bold leading-tight tracking-tight text-gray-900 tabular-nums dark:text-slate-100 sm:text-[23px];
}
.ts-mini-foot {
  @apply flex min-w-0 items-center justify-between gap-1.5 whitespace-nowrap text-[11px] text-gray-400 dark:text-slate-400;
}
.ts-card {
  @apply overflow-hidden rounded-2xl border border-[#e5e9f0] bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900;
}
.ts-card-head {
  @apply flex flex-wrap items-center justify-between gap-2.5 border-b border-gray-100 px-4 py-3 dark:border-slate-800 sm:px-5;
}
.ts-card-title {
  @apply truncate text-sm font-bold text-gray-900 dark:text-slate-100;
}
.ts-sort-btn {
  @apply inline-flex items-center gap-1 whitespace-nowrap text-[11px] font-semibold text-gray-400 transition-colors hover:text-primary dark:text-slate-400 dark:hover:text-primary-bright;
}
.ts-sort-btn.is-active {
  @apply text-primary dark:text-primary-bright;
}
</style>
