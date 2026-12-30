<template>
  <Teleport to="body">
    <div
      v-if="show"
      class="fixed inset-0 z-[200] flex items-center justify-center bg-black/40 backdrop-blur-sm p-4"
      @click.self="emit('close')"
    >
      <div
        class="bg-white dark:bg-gray-800 w-full max-w-lg rounded-2xl shadow-2xl overflow-hidden flex flex-col border border-gray-100 dark:border-gray-700 animate-fade-in-up"
        :class="windowWidth < 640 ? 'h-[80vh]' : 'max-h-[85vh]'"
      >
        <!-- Header -->
        <div class="px-6 py-4 border-b border-gray-100 dark:border-gray-700 flex justify-between items-center bg-gray-50/50 dark:bg-gray-800/50">
          <div class="flex items-center space-x-2">
            <div class="p-1.5 bg-primary/10 rounded-lg text-primary">
              <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
              </svg>
            </div>
            <h3 class="text-base font-bold text-gray-800 dark:text-gray-100 uppercase tracking-widest">使用指南</h3>
          </div>
          <button type="button" aria-label="关闭使用指南" @click="emit('close')" class="p-2 hover:bg-gray-200 dark:hover:bg-gray-700 rounded-full transition-colors text-gray-400">
            <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M6 18L18 6M6 6l12 12" /></svg>
          </button>
        </div>

        <!-- Body -->
        <div class="flex-1 overflow-y-auto p-6 space-y-8 custom-scrollbar">
          <!-- Intro -->
          <section>
            <h4 class="text-xs font-bold text-primary uppercase tracking-widest mb-3 flex items-center">
              <span class="w-1.5 h-1.5 rounded-full bg-primary mr-2"></span>
              系统简介
            </h4>
            <p class="text-sm text-gray-600 dark:text-gray-400 leading-relaxed font-medium">
              欢迎使用<b>本智能体平台</b>。本系统是一个集成多模型能力的 AI 助手，旨在通过自然语言交互，帮助您高效完成<b>通用咨询问答</b>、数据查询分析、私有文档检索及 复杂业务流程处理。
            </p>
          </section>

          <!-- Interaction -->
          <section>
            <h4 class="text-xs font-bold text-primary uppercase tracking-widest mb-4 flex items-center">
              <span class="w-1.5 h-1.5 rounded-full bg-primary mr-2"></span>
              如何交互
            </h4>
            <div class="grid grid-cols-1 gap-3">
              <div class="p-3 bg-gray-50 dark:bg-gray-900/50 rounded-xl border border-gray-100 dark:border-gray-800 flex items-start space-x-3">
                <div class="px-2 py-1 bg-white dark:bg-gray-800 border border-gray-200 dark:border-gray-700 rounded text-xs font-mono text-primary font-bold">/</div>
                <div>
                  <div class="text-[11px] font-bold text-gray-800 dark:text-gray-200 uppercase mb-0.5">快捷指令</div>
                  <p class="text-[10px] text-gray-500 mb-2">Web 端支持<b>直接点击</b>快捷按钮；移动端输入斜杠 <span class="font-mono text-primary">/</span> 即可快速唤起。</p>
                  <p class="text-[10px] text-gray-500 mb-2"><span class="font-mono text-primary">{{ datasetPortalSlashCommand }}</span> 会基于与 ChatBI 相同的数据集目录，由 AI 生成我的数据门户与可点击追问按钮。</p>
                  <div class="flex flex-wrap gap-1.5">
                    <span class="px-1.5 py-0.5 bg-primary/5 dark:bg-primary-dark/30 text-primary dark:text-primary text-[9px] rounded border border-primary/10 dark:border-primary-dark font-medium">{{ datasetPortalSlashCommand }}</span>
                    <span class="px-1.5 py-0.5 bg-primary/5 dark:bg-primary-dark/30 text-primary dark:text-primary text-[9px] rounded border border-primary/10 dark:border-primary-dark font-medium">/new</span>
                    <span class="px-1.5 py-0.5 bg-primary/5 dark:bg-primary-dark/30 text-primary dark:text-primary text-[9px] rounded border border-primary/10 dark:border-primary-dark font-medium">/history</span>
                  </div>
                </div>
              </div>
              <div class="p-3 bg-gray-50 dark:bg-gray-900/50 rounded-xl border border-gray-100 dark:border-gray-800 flex items-start space-x-3">
                <div class="px-2 py-1 bg-white dark:bg-gray-800 border border-gray-200 dark:border-gray-700 rounded text-xs font-mono text-primary font-bold">@</div>
                <div>
                  <div class="text-[11px] font-bold text-gray-800 dark:text-gray-200 uppercase mb-0.5">引用文件与目录</div>
                  <p class="text-[10px] text-gray-500 mb-2">输入 <span class="font-mono text-primary">@</span> 选择工作区文件或目录；<b>Tab 进入目录、Enter 选定</b>，选中后挂载到本轮对话作为上下文。</p>
                  <div class="flex flex-wrap gap-1.5">
                    <span class="px-1.5 py-0.5 bg-primary/5 dark:bg-primary-dark/30 text-primary dark:text-primary text-[9px] rounded border border-primary/10 dark:border-primary-dark font-medium">@产品路线图.pdf</span>
                    <span class="px-1.5 py-0.5 bg-primary/5 dark:bg-primary-dark/30 text-primary dark:text-primary text-[9px] rounded border border-primary/10 dark:border-primary-dark font-medium">@客户项目/</span>
                  </div>
                </div>
              </div>
            </div>
          </section>

          <!-- Features -->
          <section>
            <h4 class="text-xs font-bold text-primary uppercase tracking-widest mb-4 flex items-center">
              <span class="w-1.5 h-1.5 rounded-full bg-primary mr-2"></span>
              支持功能与示例 (点击可复制)
            </h4>
            <div class="space-y-4">
              <div class="group">
                <div class="flex items-start space-x-3 mb-2">
                  <div class="p-2 bg-primary/5 dark:bg-primary-dark/20 rounded-lg text-primary">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 10h.01M12 10h.01M16 10h.01M9 16H5a2 2 0 01-2-2V6a2 2 0 012-2h14a2 2 0 012 2v8a2 2 0 01-2 2h-5l-5 5v-5z" /></svg>
                  </div>
                  <div>
                    <div class="text-sm font-bold text-gray-800 dark:text-gray-200">通用聊天问答</div>
                    <p class="text-[11px] text-gray-500 leading-relaxed">具备强大的语言理解能力，支持日常答疑、方案编写及代码建议。</p>
                  </div>
                </div>
                <div
                  class="ml-9 p-2.5 bg-gray-50 dark:bg-gray-900/50 rounded-lg border border-dashed border-gray-200 dark:border-gray-700 relative group/item cursor-pointer hover:border-primary/50 hover:bg-primary/5 transition-all"
                >
                  <p class="text-[10px] text-gray-600 dark:text-gray-400 italic pr-12" @click="emit('copy', '帮我写一个关于机房节能降耗的宣传文案。', 'help_chat')">“帮我写一个关于机房节能降耗的宣传文案。”</p>
                  <div class="absolute right-2 top-2.5 flex items-center space-x-2">
                    <button
                      @click="tryQuestion('帮我写一个关于机房节能降耗的宣传文案。')"
                      class="px-1.5 py-0.5 bg-primary text-white text-[9px] rounded opacity-0 group-hover/item:opacity-100 hover:scale-105 transition-all flex items-center shadow-sm"
                    >
                      试一试
                    </button>
                    <div class="transition-all duration-300">
                      <svg v-if="copiedId === 'help_chat'" class="w-3.5 h-3.5 text-emerald-500 scale-110" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="3" d="M5 13l4 4L19 7" /></svg>
                      <svg v-else @click="emit('copy', '帮我写一个关于机房节能降耗的宣传文案。', 'help_chat')" class="w-3 h-3 text-gray-400 opacity-0 group-hover/item:opacity-100 cursor-copy" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z" /></svg>
                    </div>
                  </div>
                </div>
              </div>

              <div class="group">
                <div class="flex items-start space-x-3 mb-2">
                  <div class="p-2 bg-primary/5 dark:bg-primary-dark/20 rounded-lg text-primary">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z" /></svg>
                  </div>
                  <div>
                    <div class="text-sm font-bold text-gray-800 dark:text-gray-200">ChatBI 数据分析</div>
                    <p class="text-[11px] text-gray-500 leading-relaxed">支持自然语言查询数据库。您可以问：</p>
                  </div>
                </div>
                <div
                  class="ml-9 p-2.5 bg-gray-50 dark:bg-gray-900/50 rounded-lg border border-dashed border-gray-200 dark:border-gray-700 relative group/item cursor-pointer hover:border-primary/50 hover:bg-primary/5 transition-all"
                >
                  <p class="text-[10px] text-gray-600 dark:text-gray-400 italic pr-12" @click="emit('copy', '查询上海区域所有机房的剩余机柜数', 'help_bi')">“查询上海区域所有机房的剩余机柜数”</p>
                  <div class="absolute right-2 top-2.5 flex items-center space-x-2">
                    <button
                      @click="tryQuestion('查询上海区域所有机房的剩余机柜数')"
                      class="px-1.5 py-0.5 bg-primary text-white text-[9px] rounded opacity-0 group-hover/item:opacity-100 hover:scale-105 transition-all flex items-center shadow-sm"
                    >
                      试一试
                    </button>
                    <div class="transition-all duration-300">
                      <svg v-if="copiedId === 'help_bi'" class="w-3.5 h-3.5 text-emerald-500 scale-110" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="3" d="M5 13l4 4L19 7" /></svg>
                      <svg v-else @click="emit('copy', '查询上海区域所有机房的剩余机柜数', 'help_bi')" class="w-3 h-3 text-gray-400 opacity-0 group-hover/item:opacity-100 cursor-copy" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z" /></svg>
                    </div>
                  </div>
                </div>
              </div>

              <div class="group">
                <div class="flex items-start space-x-3 mb-2">
                  <div class="p-2 bg-emerald-50 dark:bg-emerald-900/20 rounded-lg text-emerald-500">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.253m0-13C13.168 5.477 14.754 5 16.5 5S19.832 5.477 21 6.253v13C19.832 18.477 18.246 18 16.5 18c-1.746 0-3.332.477-4.5 1.253" /></svg>
                  </div>
                  <div>
                    <div class="text-sm font-bold text-gray-800 dark:text-gray-200">知识库问答</div>
                    <p class="text-[11px] text-gray-500 leading-relaxed">基于私有文档提供精准问答。您可以问：</p>
                  </div>
                </div>
                <div
                  class="ml-9 p-2.5 bg-gray-50 dark:bg-gray-900/50 rounded-lg border border-dashed border-gray-200 dark:border-gray-700 relative group/item cursor-pointer hover:border-primary/50 hover:bg-primary/5 transition-all"
                >
                  <p class="text-[10px] text-gray-600 dark:text-gray-400 italic pr-12" @click="emit('copy', '本周的 CS 和 ops 工单有哪些？', 'help_kb')">“本周的 CS 和 ops 工单有哪些？”</p>
                  <div class="absolute right-2 top-2.5 flex items-center space-x-2">
                    <button
                      @click="tryQuestion('本周的 CS 和 ops 工单有哪些？')"
                      class="px-1.5 py-0.5 bg-primary text-white text-[9px] rounded opacity-0 group-hover/item:opacity-100 hover:scale-105 transition-all flex items-center shadow-sm"
                    >
                      试一试
                    </button>
                    <div class="transition-all duration-300">
                      <svg v-if="copiedId === 'help_kb'" class="w-3.5 h-3.5 text-emerald-500 scale-110" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="3" d="M5 13l4 4L19 7" /></svg>
                      <svg v-else @click="emit('copy', '本周的 CS 和 ops 工单有哪些？', 'help_kb')" class="w-3 h-3 text-gray-400 opacity-0 group-hover/item:opacity-100 cursor-copy" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z" /></svg>
                    </div>
                  </div>
                </div>
              </div>

              <div class="group">
                <div class="flex items-start space-x-3 mb-2">
                  <div class="p-2 bg-amber-50 dark:bg-amber-900/20 rounded-lg text-amber-500">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 11H5m14 0a2 2 0 012 2v6a2 2 0 01-2 2H5a2 2 0 01-2-2v-6a2 2 0 012-2m14 0V9a2 2 0 00-2-2M5 11V9a2 2 0 012-2m0 0V5a2 2 0 012-2h6a2 2 0 012 2v2M7 7h10" /></svg>
                  </div>
                  <div>
                    <div class="text-sm font-bold text-gray-800 dark:text-gray-200">多步任务执行</div>
                    <p class="text-[11px] text-gray-500 leading-relaxed">支持处理复杂逻辑。您可以问：</p>
                  </div>
                </div>
                <div
                  class="ml-9 p-2.5 bg-gray-50 dark:bg-gray-900/50 rounded-lg border border-dashed border-gray-200 dark:border-gray-700 relative group/item cursor-pointer hover:border-primary/50 hover:bg-primary/5 transition-all"
                >
                  <p class="text-[10px] text-gray-600 dark:text-gray-400 italic pr-12" @click="emit('copy', '查询最近 1 小时的网络延迟报警，并写一封邮件告知运维团队。', 'help_task')">“查询最近 1 小时的网络延迟报警，并写一封邮件告知运维团队。”</p>
                  <div class="absolute right-2 top-2.5 flex items-center space-x-2">
                    <button
                      @click="tryQuestion('查询最近 1 小时的网络延迟报警，并写一封邮件告知运维团队。')"
                      class="px-1.5 py-0.5 bg-primary text-white text-[9px] rounded opacity-0 group-hover/item:opacity-100 hover:scale-105 transition-all flex items-center shadow-sm"
                    >
                      试一试
                    </button>
                    <div class="transition-all duration-300">
                      <svg v-if="copiedId === 'help_task'" class="w-3.5 h-3.5 text-emerald-500 scale-110" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="3" d="M5 13l4 4L19 7" /></svg>
                      <svg v-else @click="emit('copy', '查询最近 1 小时的网络延迟报警，并写一封邮件告知运维团队。', 'help_task')" class="w-3 h-3 text-gray-400 opacity-0 group-hover/item:opacity-100 cursor-copy" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z" /></svg>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </section>

          <!-- Typical Scenarios -->
          <section>
            <h4 class="text-xs font-bold text-primary uppercase tracking-widest mb-4 flex items-center">
              <span class="w-1.5 h-1.5 rounded-full bg-primary mr-2"></span>
              常见场景 (点击可复制)
            </h4>
            <div class="space-y-2.5">
              <div
                class="p-3 bg-gradient-to-r from-gray-50 to-white dark:from-gray-900/30 dark:to-gray-800 rounded-xl border border-gray-100 dark:border-gray-700 relative group/scenario cursor-pointer hover:border-primary/50 hover:shadow-md transition-all"
              >
                <div class="text-[11px] font-bold text-gray-700 dark:text-gray-300 flex items-center mb-1">
                  <span class="w-1 h-1 bg-gray-400 rounded-full mr-2"></span>
                  故障排查
                </div>
                <p class="text-[10px] text-gray-500 pr-16" @click="emit('copy', '查看 B7 机房最近的所有高压报警，并给出可能的根本原因分析。', 'help_scenario_fault')">“查看 B7 机房最近的所有高压报警，并给出可能的根本原因分析。”</p>
                <div class="absolute right-3 top-1/2 -translate-y-1/2 flex items-center space-x-2">
                  <button
                    @click="tryQuestion('查看 B7 机房最近的所有高压报警，并给出可能的根本原因分析。')"
                    class="px-1.5 py-0.5 bg-primary text-white text-[9px] rounded opacity-0 group-hover/scenario:opacity-100 hover:scale-105 transition-all shadow-sm"
                  >
                    试一试
                  </button>
                  <div class="transition-all duration-300">
                    <svg v-if="copiedId === 'help_scenario_fault'" class="w-4 h-4 text-emerald-500 scale-110" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="3" d="M5 13l4 4L19 7" /></svg>
                    <svg v-else @click="emit('copy', '查看 B7 机房最近的所有高压报警，并给出可能的根本原因分析。', 'help_scenario_fault')" class="w-3.5 h-3.5 text-gray-400 opacity-0 group-hover/scenario:opacity-100 cursor-copy" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z" /></svg>
                  </div>
                </div>
              </div>
              <div
                class="p-3 bg-gradient-to-r from-gray-50 to-white dark:from-gray-900/30 dark:to-gray-800 rounded-xl border border-gray-100 dark:border-gray-700 relative group/scenario cursor-pointer hover:border-primary/50 hover:shadow-md transition-all"
              >
                <div class="text-[11px] font-bold text-gray-700 dark:text-gray-300 flex items-center mb-1">
                  <span class="w-1 h-1 bg-gray-400 rounded-full mr-2"></span>
                  数据巡检
                </div>
                <p class="text-[10px] text-gray-500 pr-16" @click="emit('copy', '统计各机房昨天的监控指标数据量，并进行分析。', 'help_scenario_inspect')">“统计各机房昨天的监控指标数据量，并进行分析。”</p>
                <div class="absolute right-3 top-1/2 -translate-y-1/2 flex items-center space-x-2">
                  <button
                    @click="tryQuestion('统计各机房昨天的监控指标数据量，并进行分析。')"
                    class="px-1.5 py-0.5 bg-primary text-white text-[9px] rounded opacity-0 group-hover/scenario:opacity-100 hover:scale-105 transition-all shadow-sm"
                  >
                    试一试
                  </button>
                  <div class="transition-all duration-300">
                    <svg v-if="copiedId === 'help_scenario_inspect'" class="w-4 h-4 text-emerald-500 scale-110" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="3" d="M5 13l4 4L19 7" /></svg>
                    <svg v-else @click="emit('copy', '统计各机房昨天的监控指标数据量，并进行分析。', 'help_scenario_inspect')" class="w-3.5 h-3.5 text-gray-400 opacity-0 group-hover/scenario:opacity-100 cursor-copy" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z" /></svg>
                  </div>
                </div>
              </div>
              <div
                class="p-3 bg-gradient-to-r from-gray-50 to-white dark:from-gray-900/30 dark:to-gray-800 rounded-xl border border-gray-100 dark:border-gray-700 relative group/scenario cursor-pointer hover:border-primary/50 hover:shadow-md transition-all"
              >
                <div class="text-[11px] font-bold text-gray-700 dark:text-gray-300 flex items-center mb-1">
                  <span class="w-1 h-1 bg-gray-400 rounded-full mr-2"></span>
                  合规审计
                </div>
                <p class="text-[10px] text-gray-500 pr-16" @click="emit('copy', '查找 2024 年 Q4 季度的所有变更审批记录，汇总为表格。', 'help_scenario_audit')">“查找 2024 年 Q4 季度的所有变更审批记录，汇总为表格。”</p>
                <div class="absolute right-3 top-1/2 -translate-y-1/2 flex items-center space-x-2">
                  <button
                    @click="tryQuestion('查找 2024 年 Q4 季度的所有变更审批记录，汇总为表格。')"
                    class="px-1.5 py-0.5 bg-primary text-white text-[9px] rounded opacity-0 group-hover/scenario:opacity-100 hover:scale-105 transition-all shadow-sm"
                  >
                    试一试
                  </button>
                  <div class="transition-all duration-300">
                    <svg v-if="copiedId === 'help_scenario_audit'" class="w-4 h-4 text-emerald-500 scale-110" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="3" d="M5 13l4 4L19 7" /></svg>
                    <svg v-else @click="emit('copy', '查找 2024 年 Q4 季度的所有变更审批记录，汇总为表格。', 'help_scenario_audit')" class="w-3.5 h-3.5 text-gray-400 opacity-0 group-hover/scenario:opacity-100 cursor-copy" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z" /></svg>
                  </div>
                </div>
              </div>
            </div>
          </section>
        </div>

        <!-- Footer -->
        <div class="px-6 py-4 border-t border-gray-100 dark:border-gray-700 bg-gray-50 dark:bg-gray-800/50 flex justify-end">
          <button
            @click="emit('close')"
            class="px-6 py-2 bg-primary text-white text-xs font-bold uppercase tracking-widest rounded-xl hover:opacity-90 transition-all shadow-lg shadow-primary/20"
            :style="{ backgroundColor: 'var(--primary-color, #1677ff)' }"
          >
            我明白了
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
defineProps<{
  show: boolean;
  windowWidth: number;
  copiedId: string | null;
  datasetPortalSlashCommand: string;
}>();

const emit = defineEmits<{
  (e: "close"): void;
  (e: "copy", text: string, id: string): void;
  (e: "quick-question", question: string): void;
}>();

const tryQuestion = (question: string) => {
  emit("quick-question", question);
  emit("close");
};
</script>
