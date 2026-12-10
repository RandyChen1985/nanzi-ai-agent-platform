<template>
  <div class="space-y-6">
    <!-- Header -->
    <div class="flex items-center justify-between border-b border-gray-100 pb-4">
      <div>
        <h3 class="text-lg font-semibold text-gray-800">消息通知配置</h3>
        <p class="text-sm text-gray-500 mt-1">配置您在平台内的个人消息通知通道，支持钉钉、企微机器人以及 SMTP 邮件发送。</p>
      </div>
      <button 
        @click="refreshAll"
        :disabled="loading"
        class="inline-flex items-center px-3 py-1.5 text-xs font-medium text-primary bg-primary/5 hover:bg-primary/10 active:bg-primary/20 rounded-lg transition-colors duration-200 disabled:opacity-50"
      >
        <svg v-if="loading" class="animate-spin -ml-1 mr-1.5 h-3.5 w-3.5 text-primary" fill="none" viewBox="0 0 24 24">
          <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
          <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
        </svg>
        刷新配置
      </button>
    </div>

    <!-- Main Container -->
    <div v-if="loading && Object.keys(configs).length === 0" class="flex flex-col items-center justify-center py-12">
      <svg class="animate-spin h-8 w-8 text-primary" fill="none" viewBox="0 0 24 24">
        <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
        <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
      </svg>
      <span class="text-sm text-gray-500 mt-4">正在加载通知配置...</span>
    </div>

    <div v-else class="space-y-6">
      <!-- 1. DingTalk Config Card -->
      <div class="bg-white border border-gray-100 rounded-xl p-6 shadow-sm hover:shadow-md transition-all duration-300">
        <div
          class="flex cursor-pointer select-none items-center justify-between rounded-lg -mx-2 px-2 py-1 hover:bg-gray-50/80 transition-colors"
          role="button"
          :aria-expanded="isCardExpanded('dingtalk')"
          @click="toggleChannelCard('dingtalk')"
        >
          <div class="flex items-center space-x-3">
            <div class="p-2 bg-primary/5 rounded-lg text-primary">
              <!-- Dingtalk Icon (using SVG) -->
              <svg class="h-6 w-6" fill="currentColor" viewBox="0 0 24 24">
                <path d="M12.012 2C6.488 2 2 6.488 2 12.012c0 5.524 4.488 10.012 10.012 10.012 5.524 0 10.012-4.488 10.012-10.012C22.024 6.488 17.536 2 12.012 2zm3.328 14.88h-6.68c-.372 0-.672-.3-.672-.672 0-.256.148-.488.38-.6l6.68-3.232c.332-.16.736.008.868.344.032.088.048.18.048.272 0 .372-.3.672-.672.672l-5.632.008 5.632 2.544c.336.152.484.552.332.888-.112.248-.364.4-.64.4zm.008-5.36h-6.68c-.372 0-.672-.3-.672-.672 0-.256.148-.488.38-.6l6.68-3.232c.332-.16.736.008.868.344.032.088.048.18.048.272 0 .372-.3.672-.672.672l-5.632.008 5.632 2.544c.336.152.484.552.332.888-.112.248-.364.4-.64.4z"/>
              </svg>
            </div>
            <div>
              <div class="flex items-center">
                <h4 class="font-medium text-gray-800">钉钉群机器人通知</h4>
                <button
                  type="button"
                  class="ml-1.5 inline-flex items-center justify-center w-4 h-4 rounded-full text-gray-400 hover:text-primary hover:bg-primary/5 transition-colors cursor-pointer focus:outline-none"
                  title="查看配置指引与资源获取"
                  aria-label="查看配置指引与资源获取"
                  @click.stop="openGuide('dingtalk')"
                >
                  <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8.228 9c.549-1.165 2.03-2 3.772-2 2.21 0 4 1.343 4 3 0 1.4-1.278 2.575-3.006 2.907-.542.104-.994.54-.994 1.093m0 3h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                  </svg>
                </button>
              </div>
              <p class="text-xs text-gray-400 mt-0.5">申请审批、报警等结果推送至钉钉群自定义机器人。</p>
            </div>
          </div>
          <div class="flex items-center gap-3">
            <span
              v-if="channelDirty.dingtalk"
              class="px-1.5 py-0.5 text-[9.5px] font-bold text-amber-700 bg-amber-100 rounded"
              title="该渠道有改动尚未保存"
            >未保存</span>
            <span
              class="text-[11px] text-gray-400"
              :title="`dingtalk：${groupCounts.dingtalk.enabled} 个启用，共 ${groupCounts.dingtalk.total} 个`"
            >{{ groupCounts.dingtalk.enabled }}/{{ groupCounts.dingtalk.total }} 个群</span>
            <span
              v-if="groupCounts.dingtalk.total > 0"
              class="px-2 py-0.5 text-[10px] font-bold rounded-full border whitespace-nowrap"
              :class="channelBadge('dingtalk').tone === 'ok' ? 'bg-emerald-50 text-emerald-600 border-emerald-100' : 'bg-amber-50 text-amber-700 border-amber-200'"
              :title="channelBadge('dingtalk').reason"
            >{{ channelBadge('dingtalk').label }}</span>
            <svg
              class="w-4 h-4 shrink-0 text-gray-400 transition-transform duration-200"
              :class="isCardExpanded('dingtalk') ? 'rotate-180' : ''"
              fill="none" stroke="currentColor" viewBox="0 0 24 24"
            ><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" /></svg>
          </div>
        </div>

        <!-- DingTalk Form (Transition Expand) -->
        <div v-show="isCardExpanded('dingtalk')" class="mt-5 border-t border-gray-50 pt-4">
          <NotificationChannelGroups
            ref="dingtalkEditor"
            channel-type="dingtalk"
            label="钉钉"
            webhook-placeholder="https://oapi.dingtalk.com/robot/send?access_token=..."
            :supports-secret="true"
            hint="钉钉群 → 智能群助手 → 添加机器人 → 自定义 → 复制 Webhook 地址。若机器人启用了「加签」，请填写 SEC 开头的密钥。"
            @show-toast="showToast"
            @changed="(counts: ChannelCounts) => (groupCounts.dingtalk = counts)"
            @saved="fetchChannelReadiness"
            @dirty="(d: boolean) => setChannelDirty('dingtalk', d)"
          />
        </div>
      </div>

      <!-- 2. WeChat Work Config Card -->
      <div class="bg-white border border-gray-100 rounded-xl p-6 shadow-sm hover:shadow-md transition-all duration-300">
        <div
          class="flex cursor-pointer select-none items-center justify-between rounded-lg -mx-2 px-2 py-1 hover:bg-gray-50/80 transition-colors"
          role="button"
          :aria-expanded="isCardExpanded('wechat_work')"
          @click="toggleChannelCard('wechat_work')"
        >
          <div class="flex items-center space-x-3">
            <div class="p-2 bg-green-50 rounded-lg text-green-600">
              <!-- WeChat Icon -->
              <svg class="h-6 w-6" fill="currentColor" viewBox="0 0 24 24">
                <path d="M8.22 2c-4.12 0-7.46 3-7.46 6.7 0 2.22 1.13 4.2 2.91 5.38L2.73 17c-.1.25.04.53.3.6a.6.6 0 0 0 .28-.01l3.05-1.52c.6.14 1.22.21 1.86.21 4.12 0 7.46-3 7.46-6.7S12.34 2 8.22 2zm6.26 8.35c.19 0 .37.01.56.03.35-2.73-2.02-5.18-5.32-5.18-3.7 0-6.7 2.46-6.7 5.5 0 1.84.97 3.47 2.48 4.45L4.54 18c-.08.2.03.43.23.49.08.02.16.01.23-.02l2.67-1.33c.53.13 1.09.2 1.67.2.22 0 .43-.01.65-.02-.13-.37-.2-.76-.2-1.17 0-3.2 2.66-5.8 5.92-5.8z"/>
              </svg>
            </div>
            <div>
              <div class="flex items-center">
                <h4 class="font-medium text-gray-800">企业微信群机器人通知</h4>
                <button
                  type="button"
                  class="ml-1.5 inline-flex items-center justify-center w-4 h-4 rounded-full text-gray-400 hover:text-green-600 hover:bg-green-50 transition-colors cursor-pointer focus:outline-none"
                  title="查看配置指引与资源获取"
                  aria-label="查看配置指引与资源获取"
                  @click.stop="openGuide('wechat_work')"
                >
                  <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8.228 9c.549-1.165 2.03-2 3.772-2 2.21 0 4 1.343 4 3 0 1.4-1.278 2.575-3.006 2.907-.542.104-.994.54-.994 1.093m0 3h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                  </svg>
                </button>
              </div>
              <p class="text-xs text-gray-400 mt-0.5">将平台通知推送至企微群的自定义小助手。</p>
            </div>
          </div>
          <div class="flex items-center gap-3">
            <span
              v-if="channelDirty.wechat_work"
              class="px-1.5 py-0.5 text-[9.5px] font-bold text-amber-700 bg-amber-100 rounded"
              title="该渠道有改动尚未保存"
            >未保存</span>
            <span
              class="text-[11px] text-gray-400"
              :title="`wechat_work：${groupCounts.wechat_work.enabled} 个启用，共 ${groupCounts.wechat_work.total} 个`"
            >{{ groupCounts.wechat_work.enabled }}/{{ groupCounts.wechat_work.total }} 个群</span>
            <span
              v-if="groupCounts.wechat_work.total > 0"
              class="px-2 py-0.5 text-[10px] font-bold rounded-full border whitespace-nowrap"
              :class="channelBadge('wechat_work').tone === 'ok' ? 'bg-emerald-50 text-emerald-600 border-emerald-100' : 'bg-amber-50 text-amber-700 border-amber-200'"
              :title="channelBadge('wechat_work').reason"
            >{{ channelBadge('wechat_work').label }}</span>
            <svg
              class="w-4 h-4 shrink-0 text-gray-400 transition-transform duration-200"
              :class="isCardExpanded('wechat_work') ? 'rotate-180' : ''"
              fill="none" stroke="currentColor" viewBox="0 0 24 24"
            ><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" /></svg>
          </div>
        </div>

        <!-- WeChat Work Form -->
        <div v-show="isCardExpanded('wechat_work')" class="mt-5 border-t border-gray-50 pt-4">
          <NotificationChannelGroups
            ref="wechatWorkEditor"
            channel-type="wechat_work"
            label="企微"
            webhook-placeholder="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=..."
            :supports-secret="false"
            hint="企业微信群 → 群机器人 → 添加 → 复制 Webhook 地址。企业微信机器人不支持加签。"
            @show-toast="showToast"
            @changed="(counts: ChannelCounts) => (groupCounts.wechat_work = counts)"
            @saved="fetchChannelReadiness"
            @dirty="(d: boolean) => setChannelDirty('wechat_work', d)"
          />
        </div>
      </div>

      <!-- 3. Feishu Config Card -->
      <div class="bg-white border border-gray-100 rounded-xl p-6 shadow-sm hover:shadow-md transition-all duration-300">
        <div
          class="flex cursor-pointer select-none items-center justify-between rounded-lg -mx-2 px-2 py-1 hover:bg-gray-50/80 transition-colors"
          role="button"
          :aria-expanded="isCardExpanded('feishu')"
          @click="toggleChannelCard('feishu')"
        >
          <div class="flex items-center space-x-3">
            <div class="p-2 bg-cyan-50 rounded-lg text-cyan-700 dark:text-cyan-300">
              <!-- Feishu Icon (Paper plane / Lark icon) -->
              <svg class="h-6 w-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 19l9 2-9-18-9 18 9-2zm0 0v-8" />
              </svg>
            </div>
            <div>
              <div class="flex items-center">
                <h4 class="font-medium text-gray-800">飞书群机器人通知</h4>
                <button
                  type="button"
                  class="ml-1.5 inline-flex items-center justify-center w-4 h-4 rounded-full text-gray-400 hover:text-primary hover:bg-cyan-50 transition-colors cursor-pointer focus:outline-none"
                  title="查看配置指引与资源获取"
                  aria-label="查看配置指引与资源获取"
                  @click.stop="openGuide('feishu')"
                >
                  <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8.228 9c.549-1.165 2.03-2 3.772-2 2.21 0 4 1.343 4 3 0 1.4-1.278 2.575-3.006 2.907-.542.104-.994.54-.994 1.093m0 3h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                  </svg>
                </button>
              </div>
              <p class="text-xs text-gray-400 mt-0.5">申请审批、任务执行与巡检结果推送至飞书自定义机器人。</p>
            </div>
          </div>
          <div class="flex items-center gap-3">
            <span
              v-if="channelDirty.feishu"
              class="px-1.5 py-0.5 text-[9.5px] font-bold text-amber-700 bg-amber-100 rounded"
              title="该渠道有改动尚未保存"
            >未保存</span>
            <span
              class="text-[11px] text-gray-400"
              :title="`feishu：${groupCounts.feishu.enabled} 个启用，共 ${groupCounts.feishu.total} 个`"
            >{{ groupCounts.feishu.enabled }}/{{ groupCounts.feishu.total }} 个群</span>
            <span
              v-if="groupCounts.feishu.total > 0"
              class="px-2 py-0.5 text-[10px] font-bold rounded-full border whitespace-nowrap"
              :class="channelBadge('feishu').tone === 'ok' ? 'bg-emerald-50 text-emerald-600 border-emerald-100' : 'bg-amber-50 text-amber-700 border-amber-200'"
              :title="channelBadge('feishu').reason"
            >{{ channelBadge('feishu').label }}</span>
            <svg
              class="w-4 h-4 shrink-0 text-gray-400 transition-transform duration-200"
              :class="isCardExpanded('feishu') ? 'rotate-180' : ''"
              fill="none" stroke="currentColor" viewBox="0 0 24 24"
            ><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" /></svg>
          </div>
        </div>

        <!-- Feishu Form -->
        <div v-show="isCardExpanded('feishu')" class="mt-5 border-t border-gray-50 pt-4">
          <NotificationChannelGroups
            ref="feishuEditor"
            channel-type="feishu"
            label="飞书"
            webhook-placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/..."
            :supports-secret="true"
            hint="飞书群 → 设置 → 群机器人 → 添加自定义机器人 → 复制 Webhook 地址。启用「签名校验」时填写密钥。"
            @show-toast="showToast"
            @changed="(counts: ChannelCounts) => (groupCounts.feishu = counts)"
            @saved="fetchChannelReadiness"
            @dirty="(d: boolean) => setChannelDirty('feishu', d)"
          />
        </div>
      </div>

      <!-- 4. SMTP Email Config Card -->
      <div class="bg-white border border-gray-100 rounded-xl p-6 shadow-sm hover:shadow-md transition-all duration-300">
        <div
          class="flex cursor-pointer select-none items-center justify-between rounded-lg -mx-2 px-2 py-1 hover:bg-gray-50/80 transition-colors"
          role="button"
          :aria-expanded="isCardExpanded('email')"
          @click="toggleChannelCard('email')"
        >
          <div class="flex items-center space-x-3">
            <div class="p-2 bg-orange-50 rounded-lg text-orange-500">
              <!-- Email Icon -->
              <svg class="h-6 w-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 8l7.89 5.26a2 2 0 002.22 0L21 8M5 19h14a2 2 0 002-2V7a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z"/>
              </svg>
            </div>
            <div>
              <div class="flex items-center">
                <h4 class="font-medium text-gray-800">邮件通知 (SMTP)</h4>
                <button
                  type="button"
                  class="ml-1.5 inline-flex items-center justify-center w-4 h-4 rounded-full text-gray-400 hover:text-orange-500 hover:bg-orange-50 transition-colors cursor-pointer focus:outline-none"
                  title="查看配置指引与资源获取"
                  aria-label="查看配置指引与资源获取"
                  @click.stop="openGuide('email')"
                >
                  <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8.228 9c.549-1.165 2.03-2 3.772-2 2.21 0 4 1.343 4 3 0 1.4-1.278 2.575-3.006 2.907-.542.104-.994.54-.994 1.093m0 3h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                  </svg>
                </button>
              </div>
              <p class="text-xs text-gray-400 mt-0.5">绑定第三方 SMTP 服务器进行系统报警和申请邮件投递。</p>
            </div>
          </div>
          <div class="flex items-center gap-3">
            <span
              v-if="configs.email.is_enabled"
              class="px-2 py-0.5 text-[10px] font-bold rounded-full border whitespace-nowrap"
              :class="channelBadge('email').tone === 'ok' ? 'bg-emerald-50 text-emerald-600 border-emerald-100' : 'bg-amber-50 text-amber-700 border-amber-200'"
              :title="channelBadge('email').reason"
            >{{ channelBadge('email').label }}</span>
            <!-- 必须 stop：这个开关在折叠头内部，点击会冒泡到 toggleChannelCard，
                 而 <label> 包 <input> 还会额外向 input 转发一次合成 click，
                 结果是「点一下开关，卡片跟着收起」 -->
            <label class="relative inline-flex items-center cursor-pointer" @click.stop>
              <input type="checkbox" v-model="configs.email.is_enabled" class="sr-only peer" @change="onToggleChannel('email')">
              <div class="w-11 h-6 bg-gray-200 peer-focus:outline-none rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:border-gray-300 after:border after:rounded-full after:h-5 after:w-5 after:transition-all peer-checked:bg-orange-500"></div>
            </label>
            <svg
              class="w-4 h-4 shrink-0 text-gray-400 transition-transform duration-200"
              :class="isCardExpanded('email') ? 'rotate-180' : ''"
              fill="none" stroke="currentColor" viewBox="0 0 24 24"
            ><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" /></svg>
          </div>
        </div>

        <!-- Email SMTP Form -->
        <!-- 折叠用 v-show、开关态用 v-if：两者语义不同，不能合成一个条件 -->
        <div v-show="isCardExpanded('email')">
        <div v-if="configs.email.is_enabled" class="mt-6 border-t border-gray-50 pt-4 space-y-4">
          <!-- 邮件服务来源：默认走平台统一配置 -->
          <div>
            <label class="block text-xs font-semibold text-gray-500 uppercase mb-1.5">邮件服务来源</label>
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <label
                class="flex items-start space-x-2.5 p-3 rounded-lg border cursor-pointer transition-colors"
                :class="configs.email.smtp_source === 'global' ? 'border-orange-400 bg-orange-50/50' : 'border-gray-200 hover:border-gray-300'"
              >
                <input
                  type="radio"
                  value="global"
                  v-model="configs.email.smtp_source"
                  class="mt-0.5 h-4 w-4 text-orange-500 focus:ring-orange-500/30 cursor-pointer"
                />
                <span class="flex-1 min-w-0">
                  <span class="block text-sm font-medium text-gray-800">使用全局邮件服务（推荐）</span>
                  <span class="block text-[11px] text-gray-400 mt-0.5">由平台统一配置，无需在此填写服务器信息</span>
                </span>
              </label>
              <label
                class="flex items-start space-x-2.5 p-3 rounded-lg border cursor-pointer transition-colors"
                :class="configs.email.smtp_source === 'custom' ? 'border-orange-400 bg-orange-50/50' : 'border-gray-200 hover:border-gray-300'"
              >
                <input
                  type="radio"
                  value="custom"
                  v-model="configs.email.smtp_source"
                  class="mt-0.5 h-4 w-4 text-orange-500 focus:ring-orange-500/30 cursor-pointer"
                />
                <span class="flex-1 min-w-0">
                  <span class="block text-sm font-medium text-gray-800">使用自定义 SMTP</span>
                  <span class="block text-[11px] text-gray-400 mt-0.5">自行填写专属 SMTP 服务器与授权码</span>
                </span>
              </label>
            </div>
          </div>

          <!-- 全局概览：只展示服务器与发件人，绝不显示密码 -->
          <div v-if="configs.email.smtp_source !== 'custom'" class="rounded-lg border border-gray-200 bg-gray-50/70 p-3.5 space-y-2">
            <!-- 已启用（判据来自 /auth/me，全角色可用） -->
            <template v-if="mailServiceAvailable !== false">
              <!-- 明细需系统配置权限；普通用户读不到，只给中性说明，
                   既不说假话，也不把内网 SMTP 中继地址暴露给所有登录用户 -->
              <template v-if="globalEmailDetail">
                <div class="flex items-center justify-between text-xs">
                  <span class="text-gray-500">SMTP 服务器</span>
                  <span class="font-mono text-gray-800">{{ globalEmailDetail.host }}:{{ globalEmailDetail.port }}</span>
                </div>
                <div class="flex items-center justify-between text-xs">
                  <span class="text-gray-500">加密方式</span>
                  <span class="font-mono text-gray-800">{{ globalEmailDetail.security }}</span>
                </div>
                <div class="flex items-center justify-between text-xs">
                  <span class="text-gray-500">发件人</span>
                  <span class="font-mono text-gray-800 truncate ml-3">{{ globalEmailDetail.senderName }} &lt;{{ globalEmailDetail.from }}&gt;</span>
                </div>
              </template>
              <p v-else class="text-xs text-gray-600 leading-relaxed">
                {{
                  mailServiceAvailable === true
                    ? '已由平台统一配置，无需在此填写服务器信息。'
                    : '暂时无法确认平台邮件服务状态，可先点「测试连通性」验证。'
                }}
              </p>
              <p class="text-[11px] text-gray-400 pt-0.5">以上由平台统一管理，如需调整请联系管理员。</p>
            </template>
            <p v-else class="text-xs text-amber-600 leading-relaxed">
              平台尚未启用邮件服务，请联系管理员配置，或改用自定义 SMTP。
            </p>
          </div>

          <!-- 自定义 SMTP 明细 -->
          <template v-if="configs.email.smtp_source === 'custom'">
            <div class="grid grid-cols-1 md:grid-cols-4 gap-4">
              <div class="md:col-span-2">
                <label class="block text-xs font-semibold text-gray-500 uppercase mb-1.5">SMTP 服务地址</label>
                <input 
                  type="text" 
                  v-model="configs.email.smtp_host"
                  placeholder="smtp.example.com"
                  class="w-full text-sm px-3.5 py-2 border border-gray-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500/20 focus:border-orange-500 placeholder-gray-300"
                />
              </div>
              <div>
                <label class="block text-xs font-semibold text-gray-500 uppercase mb-1.5">端口</label>
                <input 
                  type="number" 
                  v-model="configs.email.smtp_port"
                  placeholder="465"
                  class="w-full text-sm px-3.5 py-2 border border-gray-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500/20 focus:border-orange-500 placeholder-gray-300"
                />
              </div>
              <!-- 加密方式：与「系统配置 › 邮件服务 › email_smtp_security」同一套枚举。
                   缺了它，25 端口（内网免认证中继/老式服务器）会被后端按「非 465 即
                   STARTTLS」推断成 starttls，而 starttls 失败即报错、绝不降级，于是
                   测试必然失败——用户既无法表达「这台服务器不加密」，
                   也无法表达「它支持 STARTTLS 但不在 465」。 -->
              <div>
                <label class="block text-xs font-semibold text-gray-500 uppercase mb-1.5">加密方式</label>
                <select
                  v-model="smtpSecurity"
                  class="w-full text-sm px-3 py-2 border border-gray-200 rounded-lg bg-white focus:outline-none focus:ring-2 focus:ring-orange-500/20 focus:border-orange-500 cursor-pointer"
                >
                  <option value="ssl">SSL/TLS</option>
                  <option value="starttls">STARTTLS</option>
                  <option value="none">不加密</option>
                </select>
              </div>
            </div>

            <p class="text-[11px] text-gray-400 -mt-1">
              加密方式要与端口匹配：SSL/TLS 常用 465，STARTTLS 常用 587，不加密（明文）常用 25。
              未手动选择时按端口自动推断（465 → SSL/TLS，其余 → STARTTLS）。
            </p>
            <p
              v-if="smtpSecurity === 'none' && customSmtpHasCredentials"
              class="text-[11px] text-amber-600 -mt-1"
            >
              不加密模式下，账号与授权码会以明文经过网络；仅建议用于可信内网中继或免认证出口。
            </p>

            <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div>
                <label class="block text-xs font-semibold text-gray-500 uppercase mb-1.5">发件人账号/邮箱</label>
                <input 
                  type="email" 
                  v-model="configs.email.smtp_user"
                  placeholder="user@example.com"
                  class="w-full text-sm px-3.5 py-2 border border-gray-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500/20 focus:border-orange-500 placeholder-gray-300"
                />
              </div>
              <div>
                <label class="block text-xs font-semibold text-gray-500 uppercase mb-1.5">授权码/密码</label>
                <input 
                  type="password" 
                  v-model="configs.email.smtp_password"
                  placeholder="填写您的邮箱授权码或密码"
                  class="w-full text-sm px-3.5 py-2 border border-gray-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500/20 focus:border-orange-500 placeholder-gray-300"
                />
              </div>
            </div>

            <div>
              <label class="block text-xs font-semibold text-gray-500 uppercase mb-1.5">发件人显示昵称</label>
              <input 
                type="text" 
                v-model="configs.email.sender_name"
                placeholder="AI Agent"
                class="w-full text-sm px-3.5 py-2 border border-gray-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500/20 focus:border-orange-500 placeholder-gray-300"
              />
            </div>
          </template>

          <!-- 收件人区 -->
          <div class="rounded-lg border border-gray-200 p-3.5 space-y-3">
            <label class="flex items-start space-x-2.5 cursor-pointer" :class="!canIncludeSelf ? 'opacity-60 cursor-not-allowed' : ''">
              <input
                type="checkbox"
                v-model="configs.email.include_self"
                :disabled="!canIncludeSelf"
                class="mt-0.5 h-4 w-4 rounded text-orange-500 focus:ring-orange-500/30 cursor-pointer disabled:cursor-not-allowed"
              />
              <span class="flex-1 min-w-0">
                <span class="block text-sm font-medium text-gray-800">同时发送到我的邮箱</span>
                <span class="block text-[11px] text-gray-400 mt-0.5">
                  当前邮箱：{{ myEmail || '未设置' }}
                </span>
              </span>
            </label>
            <p v-if="!canIncludeSelf" class="text-[11px] text-amber-600">请先在「基本信息」中填写邮箱，之后开启此开关即可抄送自己。</p>

            <div>
              <label class="block text-xs font-semibold text-gray-500 uppercase mb-1.5">其他收件人邮箱 (可选)</label>
              <input 
                type="text" 
                v-model="configs.email.recipients"
                placeholder="a@example.com, b@example.com"
                class="w-full text-sm px-3.5 py-2 border border-gray-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-orange-500/20 focus:border-orange-500 placeholder-gray-300"
              />
              <p class="text-[11px] text-gray-400 mt-1">除「我的邮箱」外额外投递的收件人，多个地址用逗号或分号分隔。</p>
            </div>
          </div>

          <!-- 测试结果留在卡片里，不随 toast 消失；失败原因往往就是下一步该做什么 -->
          <div v-if="emailTestResult" class="pt-2">
            <div
              class="rounded-lg border px-3.5 py-2.5 text-xs leading-relaxed flex items-start space-x-2"
              :class="emailTestResult.ok
                ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                : 'border-rose-200 bg-rose-50 text-rose-800'"
            >
              <span class="shrink-0 font-semibold">{{ emailTestResult.ok ? '测试通过' : '测试失败' }}</span>
              <span class="min-w-0 break-words">{{ emailTestResult.message }}</span>
            </div>
          </div>

          <!-- 提示在左、按钮成组靠右：与钉钉/企微/飞书三张卡片保持同一版式，
               按钮组必须整体作为一个 flex 项，否则 justify-between 会把
               「测试连通性」单独均分到行的正中间。 -->
          <div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-3 pt-2">
            <p
              class="text-[11px]"
              :class="(emailTestBlockedReason || emailSaveBlockedReason) ? 'text-amber-600' : 'text-gray-400'"
            >
              {{ emailTestBlockedReason || emailSaveBlockedReason || '连通性测试只发到「我的邮箱」，不会发给上面的其他收件人。' }}
            </p>
            <div class="flex items-center space-x-3 ml-auto shrink-0">
              <button 
                @click="testConfig('email')"
                :disabled="emailTestDisabled"
                :title="emailTestBlockedReason"
                class="px-4 py-2 text-xs font-medium text-gray-700 bg-gray-50 hover:bg-gray-100 rounded-lg active:scale-95 transition-all disabled:opacity-50"
              >
                <span v-if="testingChannel['email']" class="inline-flex items-center">
                  <circle class="animate-spin -ml-0.5 mr-1.5 h-3 w-3 text-gray-500" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z" fill="currentColor"/></circle>
                  正在测试...
                </span>
                <span v-else>测试连通性</span>
              </button>
              <button 
                @click="saveConfig('email')"
                :disabled="channelSaveDisabled('email')"
                class="px-4 py-2 text-xs font-medium text-white bg-orange-500 hover:bg-orange-600 rounded-lg active:scale-95 transition-all disabled:opacity-50 shadow-sm"
              >
                <span v-if="savingChannel['email']" class="inline-flex items-center">
                  <circle class="animate-spin -ml-0.5 mr-1.5 h-3 w-3 text-white" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z" fill="currentColor"/></circle>
                  保存中...
                </span>
                <span v-else>保存配置</span>
              </button>
            </div>
          </div>
        </div>
        </div>
      </div>
    </div>

    <!-- 渠道配置与资源获取引导弹窗 -->
    <Modal
      :show="showGuideModal"
      :title="activeGuide.title"
      size="max-w-2xl"
      @close="showGuideModal = false"
    >
      <div class="space-y-3.5 sm:space-y-5 py-1">
        <!-- 渠道副标题与类型徽标 -->
        <div class="flex items-center justify-between p-3 sm:p-3.5 bg-gray-50 rounded-xl border border-gray-100">
          <div class="text-xs text-gray-600 leading-relaxed pr-2">{{ activeGuide.subtitle }}</div>
          <span
            class="px-2.5 py-0.5 text-[11px] font-medium rounded-md border shrink-0"
            :class="activeGuide.badgeColor"
          >
            {{ getChannelName(activeGuide.channel) }}通道
          </span>
        </div>

        <!-- 步骤指引卡片 -->
        <div>
          <div class="flex items-center space-x-1.5 mb-2.5 sm:mb-3 text-xs font-semibold text-gray-700 uppercase tracking-wider">
            <span class="w-1.5 h-3.5 bg-primary rounded-sm inline-block"></span>
            <span>配置步骤指引</span>
          </div>
          <div class="space-y-2 sm:space-y-2.5">
            <div
              v-for="(step, index) in activeGuide.steps"
              :key="index"
              class="flex items-start p-2.5 sm:p-3 bg-white rounded-lg border border-gray-100 hover:border-gray-200 transition-colors"
            >
              <span class="flex items-center justify-center w-5 h-5 rounded-full bg-primary/5 text-primary text-xs font-bold shrink-0 mt-0.5 mr-2.5 sm:mr-3">
                {{ index + 1 }}
              </span>
              <div class="flex-1 min-w-0">
                <div class="text-xs font-semibold text-gray-800">{{ step.title }}</div>
                <div class="text-xs text-gray-500 mt-1 leading-relaxed">{{ step.content }}</div>
              </div>
            </div>
          </div>
        </div>

        <!-- 官方文档与资源链接 -->
        <div v-if="activeGuide.links && activeGuide.links.length > 0">
          <div class="flex items-center space-x-1.5 mb-2 sm:mb-2.5 text-xs font-semibold text-gray-700 uppercase tracking-wider">
            <span class="w-1.5 h-3.5 bg-green-600 rounded-sm inline-block"></span>
            <span>官方资源与文档入口</span>
          </div>
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-2 sm:gap-2.5">
            <a
              v-for="link in activeGuide.links"
              :key="link.url"
              :href="link.url"
              target="_blank"
              rel="noopener noreferrer"
              class="flex items-center justify-between p-2.5 sm:p-3 rounded-lg border border-gray-100 bg-gray-50/70 hover:bg-primary/5 hover:border-primary/20 text-xs text-gray-700 hover:text-primary transition-all group"
            >
              <div class="flex items-center space-x-2 truncate">
                <svg class="w-4 h-4 text-gray-400 group-hover:text-primary shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10 6H6a2 2 0 00-2 2v10a2 2 0 002 2h10a2 2 0 002-2v-4M14 4h6m0 0v6m0-6L10 14" />
                </svg>
                <span class="truncate font-medium">{{ link.label }}</span>
              </div>
              <span class="text-[11px] text-gray-400 group-hover:text-primary shrink-0 ml-2">访问 &rarr;</span>
            </a>
          </div>
        </div>

        <!-- 避坑与注意事项提示 -->
        <div v-if="activeGuide.tips" class="p-3 bg-amber-50/80 border border-amber-200/60 rounded-xl">
          <div class="flex items-start space-x-2">
            <svg class="w-4 h-4 text-amber-600 shrink-0 mt-0.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
            </svg>
            <div class="text-[11px] text-amber-800 leading-relaxed font-normal">
              <strong class="font-medium">配置贴士：</strong>
              {{ activeGuide.tips }}
            </div>
          </div>
        </div>
      </div>

      <template #footer>
        <div class="flex justify-end">
          <button
            type="button"
            class="w-full sm:w-auto px-5 py-2.5 sm:py-1.5 text-xs sm:text-sm font-medium text-white bg-primary hover:bg-primary-dark active:bg-primary-dark sm:text-gray-700 sm:bg-gray-100 sm:hover:bg-gray-200 rounded-xl sm:rounded-lg shadow-sm sm:shadow-none transition-all cursor-pointer text-center"
            @click="showGuideModal = false"
          >
            我知道了
          </button>
        </div>
      </template>
    </Modal>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue'
import axios from '../../utils/axios'
import Modal from '../Modal.vue'
// 钉钉 / 飞书 / 企微的多群管理抽成独立组件：三个渠道除了「怎么发出去」之外，
// 「发到哪个群」的逻辑完全一致，没必要在这份 1000 多行的文件里重复三遍。
import NotificationChannelGroups from './NotificationChannelGroups.vue'

const emit = defineEmits(['show-toast'])

// 子组件自己维护群列表，这里只存计数 —— 用于卡片头部的「N 个群」与状态徽标显隐
// 「启用了几个 / 一共几个」—— 只显示总数会掩盖「配了但全部停用」，
// 而这正是发不出消息的典型状态。
type ChannelCounts = { total: number; enabled: number }
const groupCounts = ref<Record<'dingtalk' | 'wechat_work' | 'feishu', ChannelCounts>>({
  dingtalk: { total: 0, enabled: 0 },
  wechat_work: { total: 0, enabled: 0 },
  feishu: { total: 0, enabled: 0 },
})

function showToast(message: string, type: 'success' | 'error' = 'success') {
  emit('show-toast', message, type)
}

// 四张渠道卡片可折叠：默认全部收起，进入页面先看「每个渠道几个群、可用不可用」，
// 需要改再展开。折叠状态记到 localStorage —— 用户常看的那个渠道不必每次重新点开。
const CARD_STATE_KEY = 'notification-channel-cards-expanded'
const expandedCards = ref<Record<string, boolean>>((() => {
  try {
    const raw = localStorage.getItem(CARD_STATE_KEY)
    const parsed = raw ? JSON.parse(raw) : null
    return parsed && typeof parsed === 'object' ? parsed : {}
  } catch {
    // 存坏了就当没存过，默认全收起，不要因为一段脏 JSON 让整页打不开
    return {}
  }
})())
const isCardExpanded = (channel: string) => expandedCards.value[channel] === true
const toggleChannelCard = (channel: string) => {
  expandedCards.value = { ...expandedCards.value, [channel]: !isCardExpanded(channel) }
  try {
    localStorage.setItem(CARD_STATE_KEY, JSON.stringify(expandedCards.value))
  } catch {
    // 隐私模式下 localStorage 可能不可写，折叠依然要能点
  }
}
// 各渠道是否有未保存的改动：折叠后只剩这一处能提醒用户「里面改过还没存」
const channelDirty = ref<Record<string, boolean>>({})
const setChannelDirty = (channel: string, value: boolean) => {
  channelDirty.value = { ...channelDirty.value, [channel]: value }
}

const loading = ref(false)
const configs = ref<Record<string, any>>({
  dingtalk: { is_enabled: false, webhook_url: '', secret: '' },
  wechat_work: { is_enabled: false, webhook_url: '' },
  feishu: { is_enabled: false, webhook_url: '', secret: '' },
  email: { is_enabled: false, smtp_source: 'global', include_self: true, smtp_host: '', smtp_port: 465, smtp_security: '', smtp_user: '', smtp_password: '', sender_name: 'AI Agent', recipients: '' }
})

// 当前登录用户（用于展示/勾选「抄送自己」的邮箱）
const me = ref<{ email?: string } | null>(null)
// 全局邮件服务概览（只含服务器与发件人，绝不含密码）
const globalEmailConfig = ref<Record<string, string>>({})

// 平台邮件服务是否已启用 —— 唯一判据，取自 /auth/me 的 mail_service_available。
//
// **刻意不用 /system/configs 判断**：那是系统配置接口，要求 menu:system:config 权限，
// 普通用户会拿到 403；若拿它判断启用状态，403 就会被误解成「平台未启用」，界面于是
// 理直气壮地对普通用户说了假话（发信其实一直是好的）。这个 bug 不报错、不影响功能，
// 只是让 UI 说了假话，所以必须靠 tests/frontend/test_notification_global_mail_contract.py 钉住。
const mailServiceAvailable = ref<boolean | null>(null)

const myEmail = computed(() => String(me.value?.email || '').trim())
const canIncludeSelf = computed(() => !!myEmail.value)

// 明细（主机/端口/发件人）只对能读到系统配置的角色展示：内网 SMTP 中继地址没有必要
// 暴露给每个登录用户。读不到明细时概览区只说「已由平台统一配置」，而不会声称未启用。
const globalEmailDetail = computed(() => {
  const cfg = globalEmailConfig.value
  const host = String(cfg['email_smtp_host'] || '').trim()
  if (!host) return null
  const from = String(cfg['email_from_address'] || cfg['email_smtp_user'] || '').trim()
  return {
    host,
    port: String(cfg['email_smtp_port'] || '465'),
    security: String(cfg['email_smtp_security'] || 'ssl'),
    senderName: String(cfg['email_sender_name'] || 'AI Agent').trim(),
    from: from || '未设置',
  }
})

const testingChannel = ref<Record<string, boolean>>({})
const savingChannel = ref<Record<string, boolean>>({})

// 最近一次「测试连通性」的结果，持久留在卡片里。
// 只靠全局 toast 不够：它 3.5 秒就消失，失败原因（尤其「平台服务未启用」这类需要
// 管理员动作、或需要用户先去填邮箱的）必须留在原地，用户才看得到该做什么。
const emailTestResult = ref<{ ok: boolean; message: string } | null>(null)

// 加密方式：'' 表示「未显式选择」，此时按端口推断——必须与后端
// EmailDeliveryService.infer_security 同源（465 → ssl，其余 → starttls），
// 否则界面显示的值会与真正用于连接的值不一致（那是最容易被当成玄学的那种 bug）。
//
// 用 computed 的 setter 落显式值：存量记录（config_json 里没有 smtp_security）
// 打开页面时看到的就是「实际会用的那一种」，而不会因为界面默认值覆盖成 ssl。
const smtpSecurity = computed<string>({
  get: () => {
    const cfg = configs.value.email || {}
    const explicit = String(cfg.smtp_security || '').trim().toLowerCase()
    if (explicit) return explicit
    // 镜像后端的 `int(raw_port or 465)`：端口留空时后端按 465 处理，这里也必须按 465 显示
    const rawPort = String(cfg.smtp_port ?? '').trim()
    const port = rawPort === '' ? 465 : Number(rawPort)
    return port === 465 ? 'ssl' : 'starttls'
  },
  set: (value: string) => {
    if (!configs.value.email) return
    configs.value.email.smtp_security = value
  },
})

// 「不加密 + 有凭据」= 凭证明文上网，界面必须给出可见警示（不做硬性禁止：
// 内网中继也可能要求认证，真实部署里这种组合是存在的）。
const customSmtpHasCredentials = computed(() => {
  const cfg = configs.value.email || {}
  return !!String(cfg.smtp_user || '').trim() || !!String(cfg.smtp_password || '').trim()
})

// 配置是否填够、足以发起连通测试 —— 决定「测试连通性」是否置灰。
//
// 自定义来源**镜像后端** SmtpSettings.is_complete()：host 是唯一必需项，账号与密码必须
// 同时填或同时空（免认证的内网中继合法地没有账号密码；只填一个属半套凭据，后端本就会
// 判为不完整）。判定用**表单当前值**，因为 POST /notifications/test 收到的正是
// config_data（脱敏密码在后端反解回真值）——这点与管理员页「测试已保存配置」不同。
const customSmtpConfigured = computed(() => {
  const cfg = configs.value.email || {}
  if (!String(cfg.smtp_host || '').trim()) return false
  const hasUser = !!String(cfg.smtp_user || '').trim()
  const hasPassword = !!String(cfg.smtp_password || '').trim()
  return hasUser === hasPassword
})

// 置灰原因（空串 = 可测）。必须**可见地**展示在按钮旁，否则用户面对一个灰按钮
// 不知道要做什么——title 在触屏上根本看不到。
const emailTestBlockedReason = computed(() => {
  const cfg = configs.value.email || {}
  if (cfg.smtp_source === 'custom') {
    return customSmtpConfigured.value
      ? ''
      : '请先填写 SMTP 服务地址；发件人账号与授权码需同时填写（免认证内网中继可都留空）。'
  }
  // 只有**明确**读到未启用才置灰：状态未知时不锁死按钮，让用户点下去以测试结果为准
  return mailServiceAvailable.value === false
    ? '平台尚未启用邮件服务，请联系管理员配置，或改用自定义 SMTP。'
    : ''
})

const emailTestDisabled = computed(
  () =>
    testingChannel.value['email'] ||
    savingChannel.value['email'] ||
    !!emailTestBlockedReason.value
)

const showGuideModal = ref(false)
const currentGuideChannel = ref<'dingtalk' | 'wechat_work' | 'feishu' | 'email'>('dingtalk')

interface GuideStep {
  title: string
  content: string
}

interface GuideLink {
  label: string
  url: string
}

interface ChannelGuide {
  channel: string
  title: string
  subtitle: string
  badgeColor: string
  steps: GuideStep[]
  links: GuideLink[]
  tips?: string
}

const GUIDE_DATA: Record<string, ChannelGuide> = {
  dingtalk: {
    channel: 'dingtalk',
    title: '钉钉群自定义机器人配置指引',
    subtitle: '通过 Webhook 将任务结果与系统警报推送到钉钉群聊',
    badgeColor: 'bg-primary/5 text-primary border-primary/20',
    steps: [
      { title: '打开群设置', content: '在电脑端钉钉打开需要接收通知的群聊，点击右上角「群设置」图标。' },
      { title: '添加智能群助手', content: '在群设置面板中选择「智能群助手」 ➔ 点击「添加机器人」。' },
      { title: '选择自定义机器人', content: '在机器人库列表中找到并点击「自定义（通过 Webhook 接入自定义服务）」 ➔ 点击「添加」。' },
      { title: '配置安全设置与名称', content: '输入机器人名称（如“AI智能体通知”）。安全设置推荐勾选「加签」，复制出以 SEC 开头的加签密钥；也可添加自定义关键词（如“测试”、“通知”）。' },
      { title: '复制 Webhook 地址', content: '点击完成，系统将生成专属 Webhook 地址（形如 https://oapi.dingtalk.com/robot/send?access_token=...），点击复制。' },
      { title: '填入平台并保存', content: '将 Webhook 地址与加签密钥（若有）粘贴到本平台输入框，点击「测试连通性」，确认群内收到消息后点击「保存配置」。' },
    ],
    links: [
      { label: '钉钉开放平台：自定义机器人接入指南', url: 'https://open.dingtalk.com/document/robots/custom-robot-access' }
    ],
    tips: '若开启了加签安全设置，必须将 SEC 开头的加签秘钥同步填入，否则钉钉服务端会因签名不匹配直接拒收消息。'
  },
  wechat_work: {
    channel: 'wechat_work',
    title: '企业微信群机器人配置指引',
    subtitle: '通过群机器人 Webhook 将分析结论和巡检消息推送至企业微信群',
    badgeColor: 'bg-green-50 text-green-600 border-green-200',
    steps: [
      { title: '进入企业微信群聊', content: '在电脑端打开企业微信，进入需要接收通知的内部群（需拥有群机器人添加权限）。' },
      { title: '添加群机器人', content: '右键点击群聊或点击右上角「…」群信息设置 ➔ 选择「添加群机器人」。' },
      { title: '新建机器人', content: '点击「新创建一个机器人」，设置机器人名称（如“AI平台小助手”）与头像，点击「添加」。' },
      { title: '复制 Webhook 地址', content: '添加成功后，系统会展示对应的 Webhook 地址（形如 https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...），点击「复制」。' },
      { title: '填入平台并保存', content: '将复制的 Webhook 地址粘贴到本平台输入框，点击「测试连通性」，确认企微群收到消息后点击「保存配置」。' },
    ],
    links: [
      { label: '企业微信开发者中心：群机器人配置说明', url: 'https://developer.work.weixin.qq.com/document/path/91770' }
    ],
    tips: '企业微信机器人单条消息限制 4096 字节，平台已内置 UTF-8 字节数安全截断与网络退避重试，保障消息完整有效。'
  },
  feishu: {
    channel: 'feishu',
    title: '飞书群自定义机器人配置指引',
    subtitle: '利用飞书交互卡片将富文本结论和指标表格优雅投递至飞书群',
    badgeColor: 'bg-cyan-50 text-cyan-700 dark:text-cyan-300 border-cyan-200',
    steps: [
      { title: '进入飞书群设置', content: '在电脑端飞书打开接收通知的群聊，点击右上角「设置」图标 ➔ 进入「群机器人」菜单。' },
      { title: '添加自定义机器人', content: '点击「添加机器人」按钮 ➔ 在机器人列表中选择「自定义机器人」 ➔ 点击「添加」。' },
      { title: '配置机器人与签名校验', content: '填写机器人名称与描述。安全设置中推荐勾选「签名校验」，复制出提供的密钥（Secret）；若不勾选签名校验，则秘钥留空即可。' },
      { title: '复制 Webhook 地址', content: '点击保存，系统将生成 Webhook 地址（形如 https://open.feishu.cn/open-apis/bot/v2/hook/...），点击复制。' },
      { title: '填入平台并保存', content: '将 Webhook 地址与签名密钥填入本平台输入框，点击「测试连通性」，确认飞书群收到卡片后点击「保存配置」。' },
    ],
    links: [
      { label: '飞书开放平台：自定义机器人使用指南', url: 'https://open.feishu.cn/document/client-docs/bot-v3/add-custom-bot' }
    ],
    tips: '飞书通知已升级为 interactive 交互卡片协议，支持完整 Markdown 排版；若机器人开启了签名校验，请务必同时填写签名密钥。'
  },
  email: {
    channel: 'email',
    title: 'SMTP 邮件服务配置指引',
    subtitle: '绑定第三方常用邮箱（QQ/163/企业邮）SMTP 服务发送结果邮件',
    badgeColor: 'bg-orange-50 text-orange-600 border-orange-200',
    steps: [
      { title: '登录邮箱网页端', content: '使用发信账号登录网页端邮箱（如 QQ 邮箱、163 网易邮箱或腾讯/阿里企业邮箱）。' },
      { title: '进入设置开启 SMTP', content: '进入「设置」 ➔ 「账户」，找到「POP3/IMAP/SMTP/Exchange/CardDAV/CalDAV服务」设置板块。' },
      { title: '生成客户端授权码', content: '开启「POP3/SMTP服务」或「IMAP/SMTP服务」，按照短信验证指引生成 16 位「客户端专属授权码」（或应用密码）。' },
      { title: '查看服务器地址与端口', content: 'QQ 邮箱服务器为 smtp.qq.com（SSL 端口 465）；163 邮箱为 smtp.163.com（SSL 端口 465/994）；企业邮箱参考服务商提供地址（端口 465）。' },
      { title: '填写本平台表单', content: '在服务地址填入 SMTP 服务器，端口填 465，账号填写完整发件邮箱，密码填入刚刚生成的「授权码」，收件人填写接收邮箱（多个用分号分隔）。' },
      { title: '测试与保存', content: '点击「测试连通性」，确认收件箱收到测试邮件后点击「保存配置」。' },
    ],
    links: [
      { label: 'QQ 邮箱帮助：开启 POP3/SMTP 服务与获取授权码', url: 'https://service.mail.qq.com/detail/0/75' },
      { label: '163 邮箱帮助：客户端授权密码设置指南', url: 'https://help.mail.163.com/faqDetail.do?code=d7a5dc8471cd0c0e8b4b8f4f8e49998b374173cfe9171305fa1ce630d7f67ac2' }
    ],
    tips: '重要注意：SMTP 密码必须填写邮箱服务商生成的「专属客户端授权码/应用密码」，绝非平时登录网页邮箱的登录密码！'
  }
}

/**
 * 兜底指南。
 *
 * `GUIDE_DATA` 声明成 `Record<string, ChannelGuide>`，索引访问在
 * `noUncheckedIndexedAccess` 下永远是 `ChannelGuide | undefined`——`|| GUIDE_DATA.dingtalk`
 * 也带着 undefined，于是模板里 10 处 `activeGuide.xxx` 全部报「可能为 undefined」。
 * 在这里断言一次，模板就不用处处补可选链。
 */
const GUIDE_FALLBACK = GUIDE_DATA.dingtalk as ChannelGuide
const activeGuide = computed<ChannelGuide>(() => GUIDE_DATA[currentGuideChannel.value] ?? GUIDE_FALLBACK)

const openGuide = (channel: 'dingtalk' | 'wechat_work' | 'feishu' | 'email') => {
  currentGuideChannel.value = channel
  showGuideModal.value = true
}

const getChannelName = (channel: string) => {
  switch (channel) {
    case 'dingtalk': return '钉钉'
    case 'wechat_work': return '企微'
    case 'feishu': return '飞书'
    case 'email': return '邮件'
    default: return channel
  }
}

const fetchMe = async () => {
  try {
    const res = await axios.get('/api/portal/auth/me')
    me.value = res.data || null
    // 三态：true/false 为后端权威判定；请求失败保持 null（未知），
    // 未知与「未启用」必须区分——否则一次瞬时失败会被当成未启用，把可用的服务锁死。
    mailServiceAvailable.value =
      typeof res.data?.data?.mail_service_available === 'boolean'
        ? res.data.data.mail_service_available
        : null
  } catch {
    me.value = null
    mailServiceAvailable.value = null
  }
}

const fetchGlobalEmailConfig = async () => {
  try {
    const res = await axios.get('/api/portal/system/configs')
    const items: Array<{ key: string; value: any }> = res.data?.email || []
    const map: Record<string, string> = {}
    for (const item of items) map[item.key] = item.value
    globalEmailConfig.value = map
  } catch {
    // 无权限（普通用户）或未配置：明细为空 → 概览区退化为「已由平台统一配置」，
    // **不再据此断言「尚未启用」** —— 是否启用看 /auth/me 的标志位。
    globalEmailConfig.value = {}
  }
}

const fetchConfigs = async () => {
  loading.value = true
  try {
    const res = await axios.get('/api/portal/notifications/config')
    if (res.data) {
      const raw = res.data
      const email = raw.email || {}
      // 存量兼容：老记录缺 smtp_source/include_self。
      // smtp_source 的兜底必须**镜像后端** EmailDeliveryService.resolve_smtp_source：
      // 填过 smtp_host 的存量记录实际按「自定义」发信，若这里硬兜底成 'global'，
      // 界面会显示「使用全局服务」并藏掉他自己的 SMTP 字段，与实际发信不符；
      // 而用户下一次保存就会把 'global' 落库，静默改用（默认未启用的）全局服务。
      // 后端已回填真实来源，这里是防御性兜底，保证旧后端下也不会误导。
      configs.value = {
        ...raw,
        email: {
          ...email,
          smtp_source: raw.email?.smtp_source || (email.smtp_host ? 'custom' : 'global'),
          include_self: raw.email?.include_self !== false,
          // 存量记录没有这个键：兜底成空串 = 交给按端口推断，行为与升级前完全一致
          smtp_security: String(email.smtp_security || '').trim().toLowerCase(),
        },
      }
    }
  } catch (error: any) {
    console.error("Failed to load configs", error)
    emit('show-toast', error.response?.data?.detail || '获取通知配置失败', 'error')
  } finally {
    loading.value = false
  }
}

const saveConfig = async (
  channel: string,
  successMessage?: string,
  failurePrefix = ''
): Promise<boolean> => {
  savingChannel.value[channel] = true
  try {
    const res = await axios.put('/api/portal/notifications/config', {
      channel_type: channel,
      config_data: configs.value[channel]
    })
    if (res.data && res.data.status === 'success') {
      emit('show-toast', successMessage || `${getChannelName(channel)}配置保存成功`, 'success')
      await fetchConfigs() // 重新拉取以更新打星号
      await fetchChannelReadiness() // 可用性随配置变化，徽标必须跟着更新
      return true
    }
    emit('show-toast', `${getChannelName(channel)}配置保存失败`, 'error')
    return false
  } catch (error: any) {
    const detail = error.response?.data?.detail || '保存配置失败'
    emit('show-toast', failurePrefix ? `${failurePrefix}：${detail}` : detail, 'error')
    return false
  } finally {
    savingChannel.value[channel] = false
  }
}

// ---------------- 渠道可用性：与发信同源的后端判定 ---------------- //
// 开关表达的是「启用意图」，能不能发是另一回事——平台全局邮件服务是否启用、
// webhook 是否填对，都不是一个开关能表达的。两者分开显示，用户才不会看到
// 一个打开的开关就以为「已经好了」（那正是「任务里勾不上邮件」的困惑来源）。
const channelReadiness = ref<Record<string, { ready: boolean; reason: string }>>({})

const fetchChannelReadiness = async () => {
  try {
    const res = await axios.get('/api/portal/notifications/readiness')
    channelReadiness.value = res.data?.channels || {}
  } catch (error) {
    // 读不到就**不断言**可用性：徽标退化为中性的「已启用」。
    // 把「未知」渲染成「不可用」会让一次瞬时失败看起来像配置出错。
    console.warn('Failed to load notification channel readiness', error)
    channelReadiness.value = {}
  }
}

const channelBadge = (channel: string) => {
  const verdict = channelReadiness.value[channel]
  if (verdict && !verdict.ready) {
    return {
      label: '已启用 · 当前不可用',
      tone: 'warn' as const,
      reason: verdict.reason || '该渠道当前不可用',
    }
  }
  if (verdict && verdict.ready) {
    return {
      label: '已启用 · 可用',
      tone: 'ok' as const,
      // 「可用」= 配置完整且来源可用，不等于实测发得通（例如机器人侧开了加签却没填密钥）。
      // 措辞要留出这条边界，并指向唯一能给出确定答案的动作。
      reason: '配置完整且已启用；建议再用「测试连通性」实测一次。',
    }
  }
  return { label: '已启用', tone: 'ok' as const, reason: '正在确认该渠道是否可用' }
}

// 保存前置校验：必填缺失时置灰「保存配置」并**可见地**给出原因。
// 只置灰不说话是另一种「界面说谎」——用户只会以为按钮坏了。
//
// 刻意不拦开关本身：先开开关、再逐步填配置是正常流程；开关一打开，上面的徽标
// 就会立刻标出「已启用 · 当前不可用」，不会让人误以为配置已经完成。
const emailSaveBlockedReason = computed(() => {
  const cfg = configs.value.email || {}
  if (String(cfg.smtp_source || '') === 'custom' && !customSmtpConfigured.value) {
    return '请先填写 SMTP 服务地址；账号与授权码须同时填写或同时留空。'
  }
  // 全局来源即使用不了也允许保存：那是管理员侧的事，用户先把「我想用邮件」存下来是合理的
  return ''
})
const channelSaveBlockedReason = (channel: string): string => {
  if (channel === 'email') return emailSaveBlockedReason.value
  const cfg = configs.value[channel] || {}
  if (!String(cfg.webhook_url || '').trim()) return '请先填写 Webhook 地址后再保存。'
  return ''
}
const channelSaveDisabled = (channel: string) =>
  !!testingChannel.value[channel] ||
  !!savingChannel.value[channel] ||
  !!channelSaveBlockedReason(channel)


// 「刷新配置」必须把可用性一起刷新：只刷配置会让徽标停留在旧结论上
// 子组件各自持有群列表，父组件的「刷新配置」必须把它们一起刷 ——
// 否则用户在这里点刷新，看到的群仍然是子组件挂载时那一份。
type GroupEditor = { reload: () => Promise<void> }
const dingtalkEditor = ref<GroupEditor | null>(null)
const wechatWorkEditor = ref<GroupEditor | null>(null)
const feishuEditor = ref<GroupEditor | null>(null)
const refreshAll = async () => {
  await Promise.all([
    fetchConfigs(),
    fetchChannelReadiness(),
    ...[dingtalkEditor, wechatWorkEditor, feishuEditor].map((editor) =>
      editor.value?.reload?.()
    ),
  ])
}

// 开关本身也要持久化：关闭后表单（含保存按钮）会收起，若不在此保存，刷新后状态会回弹
const onToggleChannel = async (channel: string) => {
  const next = Boolean(configs.value[channel]?.is_enabled)
  const ok = await saveConfig(
    channel,
    `${getChannelName(channel)}通知已${next ? '开启' : '关闭'}`,
    `${getChannelName(channel)}通知未能保存，开关已恢复原状态`
  )
  if (!ok) {
    // 必须把开关拨回去：否则界面显示「已开启」而库里根本没存上，用户下次刷新
    // 看到开关自己变回关闭，会把「没保存成功」误读成「平台弄丢了我的配置」。
    configs.value[channel].is_enabled = !next
  }
}

const testConfig = async (channel: string) => {
  testingChannel.value[channel] = true
  if (channel === 'email') emailTestResult.value = null
  try {
    const res = await axios.post('/api/portal/notifications/test', {
      channel_type: channel,
      config_data: configs.value[channel]
    })
    if (res.data && res.data.status === 'success') {
      if (channel === 'email') {
        // 邮件的成功反馈已经持久落在卡片里（紧邻测试按钮上方的绿色提示条），
        // 再弹一次全局 toast 是对同一信息的重复打扰 —— 用户实测反馈「多余」。
        // 其余渠道没有卡片内结果区，仍靠 toast 反馈。
        emailTestResult.value = { ok: true, message: res.data.message || '测试连通成功' }
      } else {
        emit('show-toast', `${getChannelName(channel)}测试连通成功！`, 'success')
      }
    }
  } catch (error: any) {
    const message = error.response?.data?.detail || '测试连通失败'
    emit('show-toast', message, 'error')
    // 失败仍保留 toast：成功可以是安静的，失败要在第一时间被看见。
    // 邮件渠道额外把原因留在卡片里：这条是给用户看的，不能一闪而过
    if (channel === 'email') emailTestResult.value = { ok: false, message }
  } finally {
    testingChannel.value[channel] = false
  }
}

onMounted(() => {
  fetchConfigs()
  fetchChannelReadiness()
  fetchMe()
  fetchGlobalEmailConfig()
})

// 换了来源（全局 ↔ 自定义）之后，上一次的结论已不适用；留着会误导，
// 比如从「自定义」切到「全局」后仍然显示针对自定义 SMTP 的失败原因。
watch(
  () => configs.value.email?.smtp_source,
  () => { emailTestResult.value = null }
)
</script>
