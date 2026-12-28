<template>
  <div class="space-y-4 sm:space-y-5 px-3 py-3 sm:p-0 relative" @click="closeMenus">
    <!-- Full-page Sync Overlay -->
    <Teleport to="body">
      <div
        v-if="syncingSso"
        class="fixed inset-0 z-[10000] bg-gray-900/60 backdrop-blur-sm flex flex-col items-center justify-center text-white"
      >
        <div class="w-16 h-16 border-4 border-white border-t-transparent rounded-full animate-spin mb-4"></div>
        <h3 class="text-xl font-bold">正在同步 SSO 用户数据...</h3>
        <p class="text-gray-300 mt-2 text-sm">正在为您生成 API Key 并同步权限，请勿刷新页面</p>
      </div>
    </Teleport>

    <!-- Header：方案 A 页面级顶栏——固定只承载跨视图动作（资源审批 / 更多 / 创建用户），
         不再混入列表级搜索与筛选，切任何 Tab 顶栏都不再跳动，并彻底消除微信绑定/登录日志双搜索框。 -->
    <div class="flex flex-col gap-3 sm:gap-4 lg:flex-row lg:items-center lg:justify-between">
      <div class="hidden sm:block min-w-0">
        <h1 class="text-xl font-bold text-gray-900 sm:text-2xl">用户管理</h1>
        <p class="mt-1 text-sm text-gray-500">管理账号、身份角色与 API 访问凭证</p>
      </div>

      <div class="flex flex-wrap items-center gap-2 sm:gap-2.5">
        <!-- 审核入口：语义胶囊按钮，明确表达「资源审批」及待办数，与下方「注册待审核」页签区分。
             整枚按钮只给管理员：后端 pending / reviews / approve 全是 require_admin，
             没权限的人点进来只会吃一个 Admin access required，入口本身就是误导。 -->
        <button
          v-if="isAdmin"
          type="button"
          class="inline-flex h-9 shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-lg border px-2.5 sm:px-3 text-xs sm:text-sm font-medium shadow-sm transition-colors"
          :class="
            pendingReviewCount
              ? 'border-red-200 bg-red-50/70 text-red-700 hover:bg-red-50 hover:border-red-300'
              : 'border-gray-300 bg-white text-gray-700 hover:bg-gray-50 hover:text-primary'
          "
          :title="pendingReviewCount ? `资源审批：${pendingReviewCount} 条待处理的资源访问申请` : '资源审批：知识库与数据集访问申请'"
          aria-label="资源审批"
          @click="openAccessReviews"
        >
          <svg
            class="h-4 w-4 shrink-0"
            :class="pendingReviewCount ? 'text-red-500' : 'text-gray-400'"
            fill="none"
            stroke="currentColor"
            stroke-width="1.8"
            viewBox="0 0 24 24"
            aria-hidden="true"
          >
            <path stroke-linecap="round" stroke-linejoin="round" d="M12 3l7 3v6c0 4.2-2.9 8.1-7 9-4.1-.9-7-4.8-7-9V6l7-3z" />
            <path stroke-linecap="round" stroke-linejoin="round" d="M9 12.5l2 2 4-4" />
          </svg>
          <span>资源审批</span>
          <span
            v-if="pendingReviewCount"
            class="inline-flex h-[1.125rem] min-w-[1.125rem] items-center justify-center rounded-full bg-red-500 px-1.5 text-[10px] font-bold leading-none text-white"
          >{{ pendingReviewCount }}</span>
        </button>

        <div v-if="showMoreMenuPanel" class="relative shrink-0" @click.stop>
          <button
            type="button"
            class="inline-flex h-9 items-center gap-1 sm:gap-1.5 whitespace-nowrap rounded-lg border border-gray-300 bg-white px-2.5 sm:px-3 text-xs sm:text-sm font-medium text-gray-700 shadow-sm transition-colors hover:bg-gray-50"
            :aria-expanded="showMoreMenu"
            aria-haspopup="true"
            @click="showMoreMenu = !showMoreMenu; showFilterPanel = false; openRowMenuId = null; openRowMenuUser = null"
          >
            更多
            <ChevronDownIcon class="h-4 w-4 text-gray-400 transition-transform" :class="{ 'rotate-180': showMoreMenu }" />
          </button>
          <div
            v-if="showMoreMenu"
            class="hidden md:block absolute right-0 z-30 mt-1.5 w-64 rounded-xl border border-gray-200 bg-white py-1.5 shadow-lg"
          >
            <p class="px-3 pb-1 pt-1 text-[11px] font-semibold tracking-wide text-gray-400">同步与导入</p>
            <button
              v-if="showSsoSync && canEditUser"
              type="button"
              class="flex w-full items-center gap-2.5 px-3 py-2 text-left text-sm text-gray-700 transition-colors hover:bg-gray-50"
              @click="showMoreMenu = false; openSsoModal()"
            >
              <UserGroupIcon class="h-4 w-4 shrink-0 text-primary" />
              同步 SSO 用户
            </button>
            <button
              v-if="canEditUser"
              type="button"
              class="flex w-full items-center gap-2.5 px-3 py-2 text-left text-sm text-gray-700 transition-colors hover:bg-gray-50"
              @click="showMoreMenu = false; showThirdPartyDrawer = true"
            >
              <ArrowPathIcon class="h-4 w-4 shrink-0 text-primary" />
              <span class="whitespace-nowrap">同步第三方用户</span>
              <span
                v-if="syncStatuses?.third_party?.state === 'scheduled'"
                class="ml-auto shrink-0 rounded-full border border-emerald-200 bg-emerald-50 px-1.5 py-0.5 text-[10px] font-semibold leading-none text-emerald-700"
                :title="`定时同步 ${syncStatuses.third_party.schedule_label}${syncStatuses.third_party.next_run_at ? `，下次 ${syncStatuses.third_party.next_run_at}` : ''}`"
              >{{ syncStatuses.third_party.schedule_label }}</span>
            </button>
            <button
              v-if="canEditUser && ldapSyncAvailable"
              type="button"
              class="flex w-full items-center gap-2.5 px-3 py-2 text-left text-sm text-gray-700 transition-colors hover:bg-gray-50"
              @click="showMoreMenu = false; showLdapDrawer = true"
            >
              <ArrowPathIcon class="h-4 w-4 shrink-0 text-violet-600" />
              <span class="whitespace-nowrap">同步 LDAP 用户</span>
              <span
                v-if="syncStatuses?.ldap?.state === 'scheduled'"
                class="ml-auto shrink-0 rounded-full border border-emerald-200 bg-emerald-50 px-1.5 py-0.5 text-[10px] font-semibold leading-none text-emerald-700"
                :title="`定时同步 ${syncStatuses.ldap.schedule_label}${syncStatuses.ldap.next_run_at ? `，下次 ${syncStatuses.ldap.next_run_at}` : ''}`"
              >{{ syncStatuses.ldap.schedule_label }}</span>
            </button>
            <button
              v-if="canEditUser"
              type="button"
              class="flex w-full items-center gap-2.5 px-3 py-2 text-left text-sm text-gray-700 transition-colors hover:bg-gray-50"
              @click="showMoreMenu = false; showImportDialog = true"
            >
              <ArrowUpTrayIcon class="h-4 w-4 shrink-0 text-emerald-500" />
              批量导入用户
            </button>
            <div class="my-1.5 border-t border-gray-100"></div>
            <p class="px-3 pb-1 pt-0.5 text-[11px] font-semibold tracking-wide text-gray-400">全局策略</p>
            <button
              v-if="canEditUser"
              type="button"
              class="flex w-full items-center gap-2.5 px-3 py-2 text-left text-sm text-gray-700 transition-colors hover:bg-gray-50"
              @click="showMoreMenu = false; showSystemQuotaModal = true"
            >
              <ChartBarIcon class="h-4 w-4 shrink-0 text-amber-500" />
              系统默认额度
            </button>
          </div>
        </div>

        <!-- 创建用户：主操作稳居最右侧视觉终点，所有视图下皆可一键创建 -->
        <button
          v-if="canEditUser"
          type="button"
          class="ml-auto sm:ml-0 inline-flex h-9 shrink-0 items-center justify-center gap-1.5 sm:gap-2 rounded-lg bg-primary px-3.5 sm:px-4 text-xs sm:text-sm font-medium text-white shadow-sm transition-all hover:bg-primary-dark"
          @click="openCreateDialog"
        >
          <PlusIcon class="h-4 w-4" />
          <span>创建用户</span>
        </button>
      </div>
    </div>

    <!-- 视图切换：用户列表 / 注册待审核 / 微信绑定 / 登录日志 -->
    <div class="flex items-center gap-1 border-b border-gray-200 overflow-x-auto">
      <button
        v-for="tab in userViewTabs"
        :key="tab.id"
        type="button"
        class="-mb-px flex shrink-0 items-center gap-1.5 border-b-2 px-3 py-2.5 text-sm font-semibold transition-colors"
        :class="
          activeView === tab.id
            ? 'border-primary text-primary'
            : 'border-transparent text-gray-500 hover:border-gray-300 hover:text-gray-700'
        "
        @click="switchView(tab.id as 'list' | 'review' | 'wechat' | 'logs')"
      >
        {{ tab.label }}
        <span
          v-if="tab.id === 'review' && pendingCount > 0"
          class="inline-flex min-w-[1.25rem] items-center justify-center rounded-full bg-amber-100 px-1.5 py-0.5 text-[10px] font-bold text-amber-700"
          aria-label="待审核数量"
        >{{ pendingCount }}</span>
      </button>
    </div>

    <!-- ===================== 登录日志视图 =====================
         与「同步第三方用户」同一批数据源无关：这里读的是 ai_agent_login_logs，
         记录所有登录方式的成败，失败原因已翻译成中文。 -->
    <div v-if="activeView === 'logs'" class="rounded-xl border border-gray-200 bg-white p-4">
      <LoginLogPanel />
    </div>

    <!-- ===================== 待审核视图 =====================
         独立轻量卡片列表：待审核账号唯一可做的动作是「通过 / 禁用」，
         主表格的批量勾选、API Key、角色编辑、2FA 徽标对它全是噪音。 -->
    <div v-if="activeView === 'review'" class="space-y-3">
      <!-- 待审核专属轻量工具栏：搜索 + 刷新 -->
      <div class="flex flex-wrap items-center justify-between gap-2.5 sm:gap-3">
        <div class="relative min-w-[7rem] flex-1 sm:w-64 sm:flex-none lg:w-72">
          <span class="pointer-events-none absolute inset-y-0 left-0 flex items-center pl-3">
            <svg class="h-4 w-4 text-gray-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
            </svg>
          </span>
          <input
            v-model="searchQuery"
            type="search"
            placeholder="搜索待审核用户名、姓名或邮箱..."
            class="h-9 w-full rounded-lg border border-gray-300 bg-white pl-9 pr-8 text-sm shadow-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
            @input="debouncedSearch"
          />
          <button
            v-if="searchQuery"
            type="button"
            class="absolute inset-y-0 right-0 flex items-center pr-2.5 text-gray-400 hover:text-gray-600"
            title="清空搜索"
            aria-label="清空搜索"
            @click="clearSearchQuery"
          >
            <svg class="h-3.5 w-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>

        <div class="flex items-center gap-2 shrink-0">
          <span class="hidden sm:inline text-xs text-gray-500">共 <strong class="font-semibold text-gray-700">{{ total }}</strong> 条申请</span>
          <button
            type="button"
            class="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-gray-400 transition-colors hover:bg-gray-100 hover:text-primary"
            title="刷新待审核列表"
            aria-label="刷新待审核列表"
            @click="fetchUsers"
          >
            <ArrowPathIcon class="h-4 w-4" :class="{ 'animate-spin': loading }" />
          </button>
        </div>
      </div>
      <div v-if="loading" class="flex flex-col items-center justify-center py-16">
        <div class="w-10 h-10 border-4 border-primary border-t-transparent rounded-full animate-spin"></div>
        <p class="text-sm text-gray-500 mt-4 font-medium">加载待审核申请...</p>
      </div>

      <div
        v-else-if="users.length === 0"
        class="flex flex-col items-center justify-center min-h-[280px] bg-white border border-gray-200 rounded-lg shadow-sm px-6"
      >
        <svg class="w-14 h-14 text-gray-300" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M9 12.75L11.25 15 15 9.75M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
        </svg>
        <p class="text-sm text-gray-500 mt-4 font-semibold">暂无待审核申请</p>
        <p class="text-xs text-gray-400 mt-1">开启「系统配置 › 常规设置 › 账号自主注册申请」后，用户可在登录页自助申请账号</p>
      </div>

      <template v-else>
        <div
          v-for="user in users"
          :key="user.id"
          class="bg-white border border-gray-200 rounded-lg shadow-sm p-4"
        >
          <div class="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
            <div class="min-w-0">
              <div class="flex items-center gap-2 min-w-0">
                <span class="text-base font-semibold text-gray-900 truncate" :title="user.user_name">
                  {{ user.user_name }}
                </span>
                <span class="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-amber-50 text-amber-700 border border-amber-200/80 shrink-0">
                  待审核
                </span>
              </div>
              <p class="mt-1 text-xs text-gray-500">
                {{ user.real_name || "未设置姓名" }}
                <span class="text-gray-300">·</span>
                <span class="font-mono">#{{ user.id }}</span>
                <span class="text-gray-300">·</span>
                申请时间 {{ formatDate(user.created_at) }}
              </p>
              <p class="mt-2 text-xs text-gray-500 break-words">
                <span class="text-gray-400">备注：</span>{{ user.remark || "—" }}
              </p>
              <p class="mt-1 text-xs break-words">
                <span class="text-gray-400">邮箱：</span>
                <span v-if="user.email" class="font-mono text-gray-600">{{ canEditUser ? user.email : maskEmail(user.email) }}</span>
                <span v-else class="text-gray-300">未设置</span>
              </p>
            </div>

            <div v-if="canEditUser" class="flex flex-wrap shrink-0 items-center gap-2">
              <button
                type="button"
                class="flex-1 sm:flex-none rounded-lg bg-emerald-600 px-3 py-1.5 text-sm font-medium text-white shadow-sm transition-colors hover:bg-emerald-700 disabled:opacity-50"
                :disabled="reviewSubmittingId === user.id"
                @click="openApproveDialog(user)"
              >
                通过并启用
              </button>
              <button
                type="button"
                class="flex-1 sm:flex-none rounded-lg border border-red-300 bg-white px-3 py-1.5 text-sm font-medium text-red-600 shadow-sm transition-colors hover:bg-red-50 disabled:opacity-50"
                :disabled="reviewSubmittingId === user.id"
                @click="openRejectDialog(user)"
              >
                禁用
              </button>
              <button
                v-if="canResendReviewMail(user)"
                type="button"
                class="rounded-lg border border-amber-300 bg-white px-3 py-1.5 text-sm font-medium text-amber-700 shadow-sm transition-colors hover:bg-amber-50 disabled:opacity-50"
                :disabled="resendingMailId === user.id"
                @click="resendReviewMail(user.id, reviewApprovedFor(user))"
              >
                {{ resendingMailId === user.id ? "重发中..." : "重发通知邮件" }}
              </button>
            </div>
            <span v-else class="shrink-0 text-xs text-gray-300">无审核权限</span>
          </div>
        </div>

        <div class="bg-white border border-gray-200 rounded-lg px-4 py-3 flex flex-col sm:flex-row items-center justify-between gap-3">
          <div class="text-sm text-gray-700">
            共 {{ total }} 条，第 {{ page }}/{{ totalPages }} 页
          </div>
          <div class="flex gap-2 w-full sm:w-auto">
            <button
              type="button"
              class="flex-1 sm:flex-none px-4 py-2 border border-gray-300 rounded-lg bg-white hover:bg-gray-50 disabled:opacity-50 text-sm font-medium"
              :disabled="page <= 1"
              @click="page > 1 && (page--, fetchUsers())"
            >
              上一页
            </button>
            <button
              type="button"
              class="flex-1 sm:flex-none px-4 py-2 border border-gray-300 rounded-lg bg-white hover:bg-gray-50 disabled:opacity-50 text-sm font-medium"
              :disabled="page >= totalPages"
              @click="page < totalPages && (page++, fetchUsers())"
            >
              下一页
            </button>
          </div>
        </div>
      </template>
    </div>

    <!-- 微信绑定视图：一行 = 一条绑定记录（同一账号将来可能挂多个微信身份） -->
    <template v-if="activeView === 'wechat'">
      <div v-if="!isMobile" class="bg-white border border-gray-200 shadow-sm rounded-xl">
        <!-- 微信绑定桌面内嵌工具栏 -->
        <div class="flex flex-wrap items-center justify-between gap-2.5 border-b border-gray-100 px-4 py-3">
          <div class="flex flex-wrap items-center gap-2">
            <div class="relative w-64">
              <span class="pointer-events-none absolute inset-y-0 left-0 flex items-center pl-3">
                <svg class="h-4 w-4 text-gray-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
                </svg>
              </span>
              <input
                v-model="bindingSearch"
                type="search"
                placeholder="搜索用户名 / 姓名"
                class="h-8 w-full rounded-lg border border-gray-300 bg-white pl-9 pr-3 text-sm shadow-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                @keyup.enter="bindingPage = 1; fetchBindings()"
              />
            </div>
            <button
              type="button"
              class="inline-flex h-8 shrink-0 items-center rounded-lg border border-gray-300 bg-white px-3 text-xs font-medium text-gray-700 shadow-sm transition-colors hover:bg-gray-50"
              @click="bindingPage = 1; fetchBindings()"
            >查询</button>
          </div>
          <div class="flex items-center gap-2">
            <span class="text-xs text-gray-500">共 <strong class="font-semibold text-gray-700">{{ bindingTotal }}</strong> 条绑定</span>
            <span class="h-4 w-px bg-gray-200"></span>
            <button
              type="button"
              class="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-gray-400 transition-colors hover:bg-gray-100 hover:text-primary"
              title="刷新微信绑定列表"
              aria-label="刷新微信绑定列表"
              @click="fetchBindings"
            >
              <ArrowPathIcon class="h-4 w-4" :class="{ 'animate-spin': bindingLoading }" />
            </button>
          </div>
        </div>
        <div class="overflow-x-auto">
          <table class="min-w-full divide-y divide-gray-200">
            <thead class="bg-gray-50">
              <tr>
                <th class="px-5 py-3 text-left text-xs font-semibold text-gray-500 uppercase tracking-wider">用户</th>
                <th class="px-5 py-3 text-left text-xs font-semibold text-gray-500 uppercase tracking-wider">来源 AppID</th>
                <th class="px-5 py-3 text-left text-xs font-semibold text-gray-500 uppercase tracking-wider">openid</th>
                <th class="px-5 py-3 text-left text-xs font-semibold text-gray-500 uppercase tracking-wider">unionid</th>
                <th class="px-5 py-3 text-left text-xs font-semibold text-gray-500 uppercase tracking-wider">绑定时间</th>
                <th class="px-5 py-3 text-left text-xs font-semibold text-gray-500 uppercase tracking-wider">最后登录</th>
              </tr>
            </thead>
            <tbody class="bg-white divide-y divide-gray-200">
              <tr v-for="row in bindings" :key="row.id" class="hover:bg-gray-50/80">
                <td class="px-5 py-4 whitespace-nowrap">
                  <div class="text-sm font-medium text-gray-900">{{ row.user_name }}</div>
                  <div class="text-xs text-gray-500">#{{ row.user_id }}</div>
                </td>
                <td class="px-5 py-4 whitespace-nowrap text-sm text-gray-700">{{ row.appid }}</td>
                <td class="px-5 py-4 whitespace-nowrap text-sm text-gray-700">
                  <span class="font-mono">{{ row.openid_masked }}</span>
                  <button
                    type="button"
                    class="ml-2 text-xs text-primary hover:underline"
                    title="复制完整 openid（会记入日志）"
                    @click="copyBindingIdentity(row)"
                  >复制完整值</button>
                </td>
                <td class="px-5 py-4 whitespace-nowrap text-sm text-gray-700">
                  <span class="font-mono">{{ row.unionid_masked || '—' }}</span>
                </td>
                <td class="px-5 py-4 whitespace-nowrap text-sm text-gray-500">{{ row.created_at || '—' }}</td>
                <td class="px-5 py-4 whitespace-nowrap text-sm text-gray-500">{{ row.last_login_at || '—' }}</td>
              </tr>
              <tr v-if="!bindingLoading && bindings.length === 0">
                <td colspan="6" class="px-5 py-10 text-center text-sm text-gray-500">
                  暂无微信绑定记录
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="flex items-center justify-between border-t border-gray-200 px-5 py-3">
          <div class="text-sm text-gray-600">
            共 {{ bindingTotal }} 条，第 {{ bindingPage }}/{{ bindingTotalPages || 1 }} 页
          </div>
          <div class="flex gap-2">
            <button
              type="button"
              class="rounded-lg border border-gray-300 px-3 py-1.5 text-sm text-gray-700 hover:bg-gray-50 disabled:opacity-50"
              :disabled="bindingPage <= 1"
              @click="bindingPage > 1 && (bindingPage--, fetchBindings())"
            >上一页</button>
            <button
              type="button"
              class="rounded-lg border border-gray-300 px-3 py-1.5 text-sm text-gray-700 hover:bg-gray-50 disabled:opacity-50"
              :disabled="bindingPage >= bindingTotalPages"
              @click="bindingPage < bindingTotalPages && (bindingPage++, fetchBindings())"
            >下一页</button>
          </div>
        </div>
      </div>

      <!-- 微信绑定移动端卡片视图 -->
      <div v-else class="space-y-3">
        <div class="flex items-center gap-2">
          <input
            v-model="bindingSearch"
            type="search"
            placeholder="搜索用户名 / 姓名"
            class="flex-1 min-w-0 rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm focus:border-primary focus:ring-2 focus:ring-primary/30"
            @keyup.enter="bindingPage = 1; fetchBindings()"
          />
          <button
            type="button"
            class="shrink-0 rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm text-gray-700 hover:bg-gray-50"
            @click="bindingPage = 1; fetchBindings()"
          >查询</button>
        </div>
        <div
          v-if="!bindingLoading && bindings.length === 0"
          class="bg-white border border-gray-200 rounded-xl px-5 py-10 text-center text-sm text-gray-500"
        >
          暂无微信绑定记录
        </div>
        <div
          v-for="row in bindings"
          :key="row.id"
          class="bg-white border border-gray-200 rounded-xl shadow-sm overflow-hidden"
        >
          <div class="p-3.5 space-y-2.5">
            <div class="flex items-center justify-between gap-2">
              <div class="min-w-0">
                <span class="text-sm font-bold text-gray-900">{{ row.user_name }}</span>
                <span class="ml-1.5 font-mono text-xs text-gray-400">#{{ row.user_id }}</span>
              </div>
              <span class="font-mono text-[11px] text-gray-400 shrink-0">{{ row.last_login_at || '—' }}</span>
            </div>
            <div class="grid grid-cols-[64px_1fr] gap-x-2 gap-y-1.5 rounded-lg border border-gray-100 bg-gray-50/80 p-2.5 text-xs">
              <span class="text-gray-400">AppID</span>
              <span class="font-mono text-gray-700 break-all">{{ row.appid }}</span>
              <span class="text-gray-400">OpenID</span>
              <span class="font-mono text-gray-700 break-all">{{ row.openid_masked }}</span>
              <span class="text-gray-400">UnionID</span>
              <span class="font-mono text-gray-700 break-all">{{ row.unionid_masked || '—' }}</span>
              <span class="text-gray-400">绑定时间</span>
              <span class="font-mono text-gray-500">{{ row.created_at || '—' }}</span>
            </div>
          </div>
          <button
            type="button"
            class="w-full h-9 border-t border-gray-100 bg-gray-50/50 text-xs font-semibold text-primary hover:bg-primary/5 transition-colors"
            title="复制完整 openid（会记入日志）"
            @click="copyBindingIdentity(row)"
          >复制完整 OpenID</button>
        </div>
        <div class="bg-white border border-gray-200 rounded-xl px-4 py-3 flex flex-col gap-2.5 items-center">
          <div class="text-xs text-gray-600">
            共 {{ bindingTotal }} 条，第 {{ bindingPage }}/{{ bindingTotalPages || 1 }} 页
          </div>
          <div class="flex gap-2 w-full">
            <button
              type="button"
              class="flex-1 rounded-lg border border-gray-300 py-2 text-xs font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50"
              :disabled="bindingPage <= 1"
              @click="bindingPage > 1 && (bindingPage--, fetchBindings())"
            >上一页</button>
            <button
              type="button"
              class="flex-1 rounded-lg border border-gray-300 py-2 text-xs font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50"
              :disabled="bindingPage >= bindingTotalPages"
              @click="bindingPage < bindingTotalPages && (bindingPage++, fetchBindings())"
            >下一页</button>
          </div>
        </div>
      </div>
    </template>

    <!-- ===================== 用户列表视图 ===================== -->
    <template v-if="activeView === 'list'">
    <!-- 列表外框（桌面端一体式卡片：工具栏 + 表格/Loading/空态 + 分页；移动端保持独立工具栏 + 卡片列表） -->
    <div :class="!isMobile ? 'bg-white border border-gray-200 shadow-sm rounded-xl' : 'space-y-3'">
      <!-- 列表内嵌工具栏：未勾选时展示「搜索 + 筛选 + 已选条件 Chip + 统计/刷新」，勾选行时原地变身批量操作条 -->
      <div
        v-if="canEditUser && selectedUserIds.length > 0"
        class="flex flex-wrap items-center gap-x-3 gap-y-2 border-primary/20 bg-primary/5 px-3.5 py-2.5 sm:px-4"
        :class="!isMobile ? 'rounded-t-xl border-b min-h-[3.5rem]' : 'rounded-xl border'"
      >
        <span class="text-sm font-medium text-primary-dark">
          已选 <span class="font-bold">{{ selectedUserIds.length }}</span> 个用户
        </span>
        <div class="flex flex-wrap items-center gap-1.5 sm:ml-auto sm:gap-2 w-full sm:w-auto">
          <button
            type="button"
            class="rounded-lg border border-emerald-300 bg-white px-2.5 sm:px-3 py-1.5 text-xs sm:text-sm font-medium text-emerald-700 shadow-sm transition-colors hover:bg-emerald-50 disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="batchSubmitting"
            @click="openBatchStatusDialog(1)"
          >
            批量启用
          </button>
          <button
            type="button"
            class="rounded-lg border border-red-300 bg-white px-2.5 sm:px-3 py-1.5 text-xs sm:text-sm font-medium text-red-600 shadow-sm transition-colors hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="batchSubmitting"
            @click="openBatchStatusDialog(0)"
          >
            批量禁用
          </button>
          <button
            type="button"
            class="rounded-lg border border-primary/25 bg-white px-2.5 sm:px-3 py-1.5 text-xs sm:text-sm font-medium text-primary-dark shadow-sm transition-colors hover:bg-primary/5 disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="batchSubmitting || batchSettingPassword"
            @click="openBatchPasswordDialog"
          >
            批量修改密码
          </button>
          <button
            type="button"
            class="rounded-lg border border-amber-300 bg-white px-2.5 sm:px-3 py-1.5 text-xs sm:text-sm font-medium text-amber-700 shadow-sm transition-colors hover:bg-amber-50 disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="!mailServiceAvailable || batchSubmitting || batchSettingPassword || batchResetting"
            :title="
              mailServiceAvailable
                ? '为选中用户生成随机密码并发送到其邮箱'
                : mailServiceReason || '平台邮件服务未启用'
            "
            @click="openBatchResetDialog"
          >
            批量重置密码
          </button>
          <button
            type="button"
            class="rounded-lg px-2.5 sm:px-3 py-1.5 text-xs sm:text-sm text-gray-500 transition-colors hover:bg-white hover:text-gray-700 disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="batchSubmitting"
            @click="clearSelection"
          >
            取消选择
          </button>
        </div>
      </div>

      <div
        v-else
        class="flex flex-wrap items-center justify-between gap-2.5 sm:gap-3"
        :class="!isMobile ? 'border-b border-gray-100 px-4 py-3 min-h-[3.5rem]' : ''"
      >
        <div class="flex flex-wrap items-center gap-2 sm:gap-2.5 flex-1 min-w-0">
          <!-- 搜索：窄屏 flex-1 可收缩保底 7rem，与筛选/刷新同排不折行；sm 起固定宽度 -->
          <div class="relative min-w-[7rem] flex-1 sm:w-56 sm:flex-none lg:w-64">
            <span class="pointer-events-none absolute inset-y-0 left-0 flex items-center pl-3">
              <svg class="h-4 w-4 text-gray-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
              </svg>
            </span>
            <input
              v-model="searchQuery"
              type="search"
              placeholder="搜索用户名、姓名或邮箱..."
              class="h-9 sm:h-8 w-full rounded-lg border border-gray-300 bg-white pl-9 pr-8 text-sm shadow-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
              @input="debouncedSearch"
            />
            <button
              v-if="searchQuery"
              type="button"
              class="absolute inset-y-0 right-0 flex items-center pr-2.5 text-gray-400 hover:text-gray-600"
              title="清空搜索"
              aria-label="清空搜索"
              @click="clearSearchQuery"
            >
              <svg class="h-3.5 w-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>

          <!-- 筛选：身份 / 状态 / 部门合并进一个面板，组间用分隔线区分；桌面位于列表左侧向右展开（left-0），移动端走底部抽屉 -->
          <div
            class="relative shrink-0"
            @click.stop
            @keydown.esc="showFilterPanel = false"
          >
            <button
              type="button"
              class="inline-flex h-9 sm:h-8 items-center justify-center gap-1.5 whitespace-nowrap rounded-lg border bg-white px-2.5 sm:px-3 text-xs sm:text-[13px] font-medium shadow-sm transition-colors"
              :class="activeFilterCount ? 'border-primary/40 bg-primary/5 text-primary' : 'border-gray-300 text-gray-700 hover:bg-gray-50'"
              :aria-expanded="showFilterPanel"
              aria-haspopup="true"
              title="筛选"
              aria-label="筛选"
              @click="toggleFilterPanel"
            >
              <FunnelIcon class="h-4 w-4 shrink-0" :class="activeFilterCount ? 'text-primary' : 'text-gray-400'" />
              <span class="hidden sm:inline">筛选</span>
              <span
                v-if="activeFilterCount"
                class="inline-flex min-w-[1.125rem] items-center justify-center rounded-full bg-primary px-1 text-[10px] font-bold text-white"
              >{{ activeFilterCount }}</span>
              <ChevronDownIcon
                class="hidden sm:block h-3.5 w-3.5 text-gray-400 transition-transform"
                :class="{ 'rotate-180': showFilterPanel }"
              />
            </button>

            <div
              v-if="showFilterPanel"
              class="hidden md:block absolute left-0 z-30 mt-1.5 w-[min(20rem,calc(100vw-2rem))] rounded-xl border border-gray-200 bg-white p-3 shadow-lg"
              role="group"
              aria-label="筛选条件"
            >
              <div>
                <p class="mb-1.5 text-xs font-semibold text-gray-500">身份</p>
                <div class="flex flex-wrap gap-1.5">
                  <button
                    v-for="opt in roleFilterOptions"
                    :key="`role-${opt.value}`"
                    type="button"
                    class="rounded-md border px-2.5 py-1 text-xs font-medium transition-colors"
                    :class="roleFilter === opt.value
                      ? 'border-primary bg-primary/10 text-primary'
                      : 'border-gray-200 bg-white text-gray-600 hover:border-gray-300 hover:bg-gray-50'"
                    :aria-pressed="roleFilter === opt.value"
                    @click="setRoleFilter(opt.value)"
                  >{{ opt.label }}</button>
                </div>
              </div>

              <div class="my-3 border-t border-gray-100"></div>

              <div>
                <p class="mb-1.5 text-xs font-semibold text-gray-500">状态</p>
                <div class="flex flex-wrap gap-1.5">
                  <button
                    v-for="opt in statusFilterOptions"
                    :key="`status-${opt.value}`"
                    type="button"
                    class="rounded-md border px-2.5 py-1 text-xs font-medium transition-colors"
                    :class="statusFilter === opt.value
                      ? 'border-primary bg-primary/10 text-primary'
                      : 'border-gray-200 bg-white text-gray-600 hover:border-gray-300 hover:bg-gray-50'"
                    :aria-pressed="statusFilter === opt.value"
                    @click="setStatusFilter(opt.value)"
                  >{{ opt.label }}</button>
                </div>
              </div>

              <template v-if="deptOptions.length">
                <div class="my-3 border-t border-gray-100"></div>
                <div>
                  <p class="mb-1.5 text-xs font-semibold text-gray-500">部门</p>
                  <select
                    v-model="deptFilter"
                    class="w-full rounded-lg border border-gray-300 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                    @change="applyFilters"
                  >
                    <option value="">全部部门</option>
                    <option v-for="dept in deptOptions" :key="dept.id" :value="String(dept.id)">
                      {{ "\u3000".repeat(dept.depth) }}{{ dept.name }}
                    </option>
                  </select>
                  <label
                    v-if="deptFilter"
                    class="mt-2 inline-flex items-center gap-1.5 text-xs text-gray-600"
                    title="勾选后把子部门的成员也列出来"
                  >
                    <input
                      v-model="includeSub"
                      type="checkbox"
                      class="h-3.5 w-3.5 rounded border-gray-300"
                      @change="applyFilters"
                    />
                    含子部门
                  </label>
                </div>
              </template>

              <div class="mt-3 flex items-center justify-between border-t border-gray-100 pt-2.5">
                <span class="text-[11px] text-gray-400">
                  {{ activeFilterCount ? `已选 ${activeFilterCount} 项` : '未设置筛选' }}
                </span>
                <button
                  type="button"
                  class="text-xs font-medium text-primary transition-colors hover:text-primary-dark disabled:cursor-not-allowed disabled:text-gray-300"
                  :disabled="!hasActiveFilters"
                  @click="resetFilters"
                >清除全部</button>
              </div>
            </div>
          </div>

          <!-- 已选筛选条件独立条在工具栏紧下方渲染，避免多条件折行把右侧统计/刷新顶偏 -->
        </div>

        <div class="flex items-center gap-2 shrink-0">
          <span v-if="!isMobile" class="text-xs text-gray-500 tabular-nums">
            共 <strong class="font-semibold text-gray-700">{{ total }}</strong> 位用户
          </span>
          <span v-if="!isMobile" class="h-4 w-px bg-gray-200"></span>
          <button
            type="button"
            class="inline-flex h-9 w-9 sm:h-8 sm:w-8 shrink-0 items-center justify-center rounded-lg text-gray-400 transition-colors hover:bg-gray-100 hover:text-primary"
            :class="isMobile ? 'border border-gray-300 bg-white shadow-sm' : ''"
            title="刷新列表"
            aria-label="刷新列表"
            @click="fetchUsers"
          >
            <ArrowPathIcon class="h-4 w-4" :class="{ 'animate-spin': loading }" />
          </button>
        </div>
      </div>

      <!-- 已选筛选条件 Chips 条（仅存在生效筛选时出现，平时零高度占位） -->
      <div
        v-if="activeFilterChips.length && !(canEditUser && selectedUserIds.length > 0)"
        class="flex flex-wrap items-center gap-1.5 text-xs"
        :class="!isMobile ? 'border-b border-gray-100 bg-gray-50/70 px-4 py-2' : 'px-0.5'"
      >
        <span class="text-gray-400">已选筛选：</span>
        <span
          v-for="chip in activeFilterChips"
          :key="chip.key"
          class="inline-flex items-center gap-1 rounded-md border border-primary/25 bg-primary/5 px-2 py-0.5 font-medium text-primary"
        >
          <span>{{ chip.label }}</span>
          <button
            type="button"
            class="ml-0.5 rounded text-primary/70 transition-colors hover:text-primary"
            :title="`移除${chip.label}`"
            :aria-label="`移除${chip.label}`"
            @click="clearFilterChip(chip.key)"
          >×</button>
        </span>
        <button
          type="button"
          class="rounded px-1.5 py-0.5 text-gray-500 transition-colors hover:bg-gray-200/70 hover:text-primary"
          @click="resetFilters"
        >清空</button>
      </div>

      <!-- Loading -->
      <div v-if="loading" class="flex flex-col items-center justify-center py-16">
        <div class="w-10 h-10 border-4 border-primary border-t-transparent rounded-full animate-spin"></div>
        <p class="text-sm text-gray-500 mt-4 font-medium">加载用户列表...</p>
      </div>

      <!-- Empty -->
      <div
        v-else-if="users.length === 0"
        class="flex flex-col items-center justify-center min-h-[300px] px-6"
        :class="isMobile ? 'bg-white border border-gray-200 rounded-lg shadow-sm' : ''"
      >
        <svg class="w-14 h-14 text-gray-300" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M12 4.354a4 4 0 110 5.292M15 21H3v-1a6 6 0 0112 0v1zm0 0h6v-1a6 6 0 00-9-5.197M13 7a4 4 0 11-8 0 4 4 0 018 0z" />
        </svg>
        <template v-if="isSearchEmpty">
          <p class="text-sm text-gray-500 mt-4 font-semibold">没有符合当前筛选条件的用户</p>
          <p class="text-xs text-gray-400 mt-1">可调整关键词或筛选条件后重试</p>
          <button
            type="button"
            @click="resetFilters"
            class="mt-5 px-4 py-2 text-sm font-medium text-primary border border-primary/20 rounded-lg hover:bg-primary/5 transition-colors"
          >
            清除筛选
          </button>
        </template>
        <template v-else>
          <p class="text-sm text-gray-500 mt-4 font-semibold">暂无用户</p>
          <p class="text-xs text-gray-400 mt-1">创建账号，或从「更多」同步 SSO / 第三方用户</p>
          <button
            v-if="canEditUser"
            type="button"
            @click="openCreateDialog"
            class="mt-5 px-4 py-2 text-sm font-medium text-white bg-primary hover:bg-primary-dark rounded-lg transition-colors"
          >
            创建用户
          </button>
        </template>
      </div>

      <!-- User List -->
      <div v-else>
        <!-- Desktop Table：分页放在 overflow 容器外，避免行内更多菜单被裁切 -->
        <div v-if="!isMobile">
          <div class="overflow-x-auto">
          <table class="min-w-full divide-y divide-gray-200">
            <thead class="bg-gray-50">
              <tr>
                <th v-if="canEditUser" class="w-10 px-3 py-3">
                  <input
                    type="checkbox"
                    class="h-4 w-4 cursor-pointer rounded border-gray-300 text-primary focus:ring-2 focus:ring-primary/30"
                    :checked="isAllPageSelected"
                    :indeterminate.prop="isPagePartiallySelected"
                    :disabled="users.length === 0"
                    title="全选当前页"
                    aria-label="全选当前页用户"
                    @change="toggleSelectAllPage"
                  />
                </th>
                <th class="px-5 py-3 text-left text-xs font-semibold text-gray-500 uppercase tracking-wider">用户</th>
                <th class="px-5 py-3 text-left text-xs font-semibold text-gray-500 uppercase tracking-wider">来源</th>
                <th class="px-5 py-3 text-left text-xs font-semibold text-gray-500 uppercase tracking-wider">身份 / 角色</th>
                <th class="px-5 py-3 text-left text-xs font-semibold text-gray-500 uppercase tracking-wider">备注</th>
                <th class="px-5 py-3 text-left text-xs font-semibold text-gray-500 uppercase tracking-wider">状态</th>
                <th class="px-5 py-3 text-left text-xs font-semibold text-gray-500 uppercase tracking-wider">创建时间</th>
                <th class="px-5 py-3 text-right text-xs font-semibold text-gray-500 uppercase tracking-wider">操作</th>
              </tr>
            </thead>
            <tbody class="bg-white divide-y divide-gray-200">
              <tr
                v-for="user in users"
                :key="user.id"
                class="group hover:bg-gray-50/80 transition-colors"
                :class="{ 'bg-primary/5': selectedUserIds.includes(user.id) }"
              >
                <td v-if="canEditUser" class="w-10 px-3 py-4">
                  <input
                    type="checkbox"
                    class="h-4 w-4 cursor-pointer rounded border-gray-300 text-primary focus:ring-2 focus:ring-primary/30"
                    :checked="selectedUserIds.includes(user.id)"
                    :aria-label="`选择用户 ${user.user_name}`"
                    @change="toggleSelectUser(user.id)"
                  />
                </td>
                <td class="px-5 py-4 whitespace-nowrap">
                  <div class="min-w-0">
                    <div class="flex items-center gap-1.5 min-w-0">
                      <span
                        v-if="user.wechat_bound"
                        class="inline-flex shrink-0 items-center rounded px-1.5 py-0.5 text-[10px] font-semibold text-emerald-700 bg-emerald-50"
                        title="该账号已绑定微信（小程序微端）"
                      >微信</span>
                      <span class="text-sm font-semibold text-gray-900 truncate max-w-[14rem]" :title="user.user_name">
                        {{ user.user_name }}
                      </span>
                      <!-- 2FA 开启安全徽标 -->
                      <span
                        v-if="user.two_factor_enabled"
                        class="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-[10px] font-medium bg-emerald-50 text-emerald-700 border border-emerald-200/80 shrink-0 cursor-default"
                        title="已开启 Google 两步验证 (2FA)"
                      >
                        <svg class="w-3 h-3 text-emerald-600 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z" />
                        </svg>
                        <span>2FA</span>
                      </span>
                    </div>
                    <div class="mt-0.5 flex items-center gap-1.5 text-xs text-gray-400">
                      <span>{{ user.real_name || "未设置姓名" }}</span>
                      <span class="text-gray-300">·</span>
                      <span class="font-mono">#{{ user.id }}</span>
                      <template v-if="user.primary_dept_name">
                        <span class="text-gray-300">·</span>
                        <span
                          class="truncate text-primary"
                          :title="(user.dept_names || []).join('、')"
                        >{{ user.primary_dept_name }}<template v-if="(user.dept_names || []).length > 1">+{{ user.dept_names.length - 1 }}</template></span>
                      </template>
                    </div>
                    <div
                      v-if="user.email"
                      class="mt-0.5 min-w-0 text-xs text-gray-500"
                      :title="canEditUser ? user.email : maskEmail(user.email)"
                    >
                      <span class="block max-w-[16rem] truncate font-mono">{{ canEditUser ? user.email : maskEmail(user.email) }}</span>
                    </div>
                  </div>
                </td>
                <td class="px-5 py-4 whitespace-nowrap text-sm">
                  <span
                    class="px-2 py-0.5 text-[11px] font-semibold rounded-md border"
                    :class="{
                      'bg-violet-50 text-violet-600 border-violet-200': (user.auth_source || 'local') === 'ldap',
                      'bg-teal-50 text-teal-700 border-teal-200': user.auth_source === 'oauth2',
                      'bg-primary/10 text-primary border-primary/20': user.auth_source === 'sso',
                      'bg-gray-100 text-gray-500 border-gray-200': !user.auth_source || user.auth_source === 'local',
                    }"
                    :title="(user.auth_source || 'local') === 'ldap' ? '账号由目录同步而来；本地密码与目录密码是两条独立通道' : user.auth_source === 'oauth2' ? '账号由 OAuth2 首次登录自动创建' : ''"
                  >
                    {{ (user.auth_source || 'local') === 'ldap' ? 'LDAP' : user.auth_source === 'oauth2' ? 'OAuth2' : user.auth_source === 'sso' ? 'SSO' : '本地' }}
                  </span>
                </td>
                <td class="px-5 py-4 whitespace-nowrap text-sm">
                  <div class="flex flex-col gap-1.5 items-start">
                    <span
                      :class="
                        user.role === 'admin'
                          ? 'bg-primary/5 text-primary-dark border-primary/10'
                          : 'bg-gray-100 text-gray-600 border-gray-200 dark:bg-gray-800 dark:text-gray-300 dark:border-gray-700'
                      "
                      class="px-2 py-0.5 text-[11px] font-semibold rounded-md border"
                    >
                      {{ user.role === "admin" ? "系统管理员" : "普通用户" }}
                    </span>
                    <RoleList
                      v-if="user.role_names && user.role_names.length > 0"
                      :roles="user.role_names"
                      :limit="2"
                    />
                  </div>
                </td>
                <td class="px-5 py-4 text-sm text-gray-500 max-w-[10rem] truncate" :title="user.remark">
                  {{ user.remark || "—" }}
                </td>
                <td class="px-5 py-4 whitespace-nowrap">
                  <div class="flex items-center">
                    <Switch
                      v-if="canEditUser"
                      :model-value="user.status === 1"
                      @update:model-value="toggleStatus(user)"
                    />
                    <span
                      class="text-xs"
                      :class="[
                        canEditUser ? 'ml-2' : '',
                        user.status === 1 ? 'text-emerald-600' : 'text-gray-400',
                      ]"
                    >
                      <!-- 三态写全：待审核账号已不在此列表（见 exclude_status），
                           但若只剩「非 1 即已禁用」的写法，一旦过滤失效或将来被去掉，
                           管理员会把待审核账号误读成「已禁用」 -->
                      {{ user.status === 1 ? "已启用" : user.status === 2 ? "待审核" : "已禁用" }}
                    </span>
                  </div>
                </td>
                <td class="px-5 py-4 whitespace-nowrap text-sm text-gray-500 font-mono">
                  {{ formatDate(user.created_at) }}
                </td>
                <td class="px-5 py-4 whitespace-nowrap text-right text-sm font-medium">
                  <div v-if="hasAnyRowAction" class="flex justify-end items-center gap-0.5">
                    <button
                      v-if="canEditUser"
                      @click="editUser(user)"
                      class="p-1.5 rounded-lg text-primary hover:bg-primary/5 transition-colors"
                      title="编辑用户"
                    >
                      <PencilSquareIcon class="w-4 h-4" />
                    </button>
                    <button
                      v-if="canViewUserKey"
                      @click="viewApiKey(user)"
                      class="p-1.5 rounded-lg text-gray-500 hover:text-primary hover:bg-primary/5 transition-colors"
                      title="查看 API Key"
                    >
                      <KeyIcon class="w-4 h-4" />
                    </button>
                    <div v-if="hasRowMoreActions" class="relative" @click.stop>
                      <button
                        type="button"
                        @click="toggleRowMenu(user, $event)"
                        class="p-1.5 rounded-lg text-gray-400 hover:text-gray-700 hover:bg-gray-100 transition-colors"
                        title="更多操作"
                      >
                        <EllipsisHorizontalIcon class="w-4 h-4" />
                      </button>
                    </div>
                  </div>
                  <span v-else class="text-xs text-gray-300">—</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="bg-gray-50 px-4 py-3 border-t border-gray-200 flex flex-col sm:flex-row items-center justify-between gap-3 rounded-b-xl">
          <div class="text-sm text-gray-700">
            共 {{ total }} 条，第 {{ page }}/{{ totalPages }} 页
          </div>
          <div class="flex gap-2 w-full sm:w-auto">
            <button
              @click="page > 1 && (page--, fetchUsers())"
              :disabled="page <= 1"
              class="flex-1 sm:flex-none px-4 py-2 border border-gray-300 rounded-lg bg-white hover:bg-gray-50 disabled:opacity-50 text-sm font-medium"
            >
              上一页
            </button>
            <button
              @click="page < totalPages && (page++, fetchUsers())"
              :disabled="page >= totalPages"
              class="flex-1 sm:flex-none px-4 py-2 border border-gray-300 rounded-lg bg-white hover:bg-gray-50 disabled:opacity-50 text-sm font-medium"
            >
              下一页
            </button>
          </div>
        </div>
      </div>

      <!-- Mobile Card List（方案 A：顶部全选条 + 卡片底部等宽带字操作栏 + 更多底部动作表） -->
      <div v-else class="space-y-3">
        <div class="flex items-center justify-between px-0.5 text-xs text-gray-500">
          <label v-if="canEditUser" class="inline-flex cursor-pointer select-none items-center gap-2">
            <input
              type="checkbox"
              class="h-4 w-4 cursor-pointer rounded border-gray-300 text-primary focus:ring-2 focus:ring-primary/30"
              :checked="isAllPageSelected"
              :indeterminate.prop="isPagePartiallySelected"
              :disabled="users.length === 0"
              aria-label="全选当前页用户"
              @change="toggleSelectAllPage"
            />
            <span>全选本页 ({{ users.length }})</span>
          </label>
          <span v-else class="text-gray-400">用户列表</span>
          <span class="font-mono text-[11px] text-gray-400 tabular-nums">共 {{ total }} 位用户</span>
        </div>

        <div
          v-for="user in users"
          :key="user.id"
          class="bg-white border rounded-xl shadow-sm overflow-hidden"
          :class="
            selectedUserIds.includes(user.id)
              ? 'border-primary/40 ring-1 ring-primary/20'
              : 'border-gray-200'
          "
        >
          <div class="p-3.5">
          <div class="flex justify-between items-start gap-2.5">
            <div v-if="canEditUser" class="pt-0.5 shrink-0">
              <input
                type="checkbox"
                class="h-4 w-4 cursor-pointer rounded border-gray-300 text-primary focus:ring-2 focus:ring-primary/30"
                :checked="selectedUserIds.includes(user.id)"
                :aria-label="`选择用户 ${user.user_name}`"
                @change="toggleSelectUser(user.id)"
              />
            </div>
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-1.5 min-w-0">
                <span
                  v-if="user.wechat_bound"
                  class="inline-flex shrink-0 items-center rounded px-1.5 py-0.5 text-[10px] font-semibold text-emerald-700 bg-emerald-50"
                  title="该账号已绑定微信（小程序微端）"
                >微信</span>
                <h3 class="text-base font-semibold text-gray-900 truncate">
                  {{ user.user_name }}
                </h3>
                <span
                  v-if="user.two_factor_enabled"
                  class="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-[10px] font-medium bg-emerald-50 text-emerald-700 border border-emerald-200/80 shrink-0"
                  title="已开启 Google 两步验证 (2FA)"
                >
                  <svg class="w-3 h-3 text-emerald-600 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z" />
                  </svg>
                  <span>2FA</span>
                </span>
              </div>
              <p class="text-xs text-gray-500 mt-0.5">
                {{ user.real_name || "未设置姓名" }} · #{{ user.id }}
                <template v-if="user.primary_dept_name">
                  · <span class="text-primary" :title="(user.dept_names || []).join('、')">{{ user.primary_dept_name }}<template v-if="(user.dept_names || []).length > 1">+{{ user.dept_names.length - 1 }}</template></span>
                </template>
              </p>
              <p class="text-xs mt-0.5 truncate" :class="user.email ? 'text-gray-500' : 'text-gray-300'">
                {{ user.email ? (canEditUser ? user.email : maskEmail(user.email)) : "未设置邮箱" }}
              </p>
            </div>
            <div class="flex items-center gap-2 shrink-0">
              <span
                :class="
                  user.role === 'admin'
                    ? 'bg-primary/5 text-primary-dark'
                    : 'bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-300'
                "
                class="px-2 py-0.5 text-[10px] font-semibold rounded"
              >
                {{ user.role === "admin" ? "管理员" : "普通用户" }}
              </span>
              <Switch
                v-if="canEditUser"
                :model-value="user.status === 1"
                @update:model-value="toggleStatus(user)"
              />
              <span
                v-else
                class="text-[10px] font-medium"
                :class="user.status === 1 ? 'text-emerald-600' : 'text-gray-400'"
              >
                {{ user.status === 1 ? "启用" : "禁用" }}
              </span>
            </div>
          </div>

          <p v-if="user.remark" class="mt-2 text-xs text-gray-500 truncate">{{ user.remark }}</p>

            <div class="mt-2.5 flex flex-wrap items-center justify-between gap-1.5">
              <div
                v-if="user.role_names && user.role_names.length > 0"
                class="flex flex-wrap gap-1"
              >
                <span
                  v-for="(rname, idx) in user.role_names"
                  :key="idx"
                  class="bg-gray-50 text-gray-500 px-1.5 py-0.5 text-[10px] rounded border border-gray-100"
                >
                  {{ rname }}
                </span>
              </div>
              <span class="ml-auto text-[10.5px] text-gray-400 font-mono tabular-nums">{{ formatDate(user.created_at).split(" ")[0] }}</span>
            </div>
          </div>

          <div
            v-if="canEditUser || canViewUserKey || hasRowMoreActionsFor(user)"
            class="flex divide-x divide-gray-100 border-t border-gray-100 bg-gray-50/50"
          >
            <button
              v-if="canEditUser"
              type="button"
              class="flex-1 h-9 inline-flex items-center justify-center gap-1.5 text-xs font-medium text-primary hover:bg-primary/5 transition-colors"
              @click="editUser(user)"
            >
              <PencilSquareIcon class="w-3.5 h-3.5" />
              <span>编辑</span>
            </button>
            <button
              v-if="canViewUserKey"
              type="button"
              class="flex-1 h-9 inline-flex items-center justify-center gap-1.5 text-xs font-medium text-gray-700 hover:bg-gray-100/70 transition-colors"
              @click="viewApiKey(user)"
            >
              <KeyIcon class="w-3.5 h-3.5 text-gray-500" />
              <span>密钥</span>
            </button>
            <button
              v-if="hasRowMoreActionsFor(user)"
              type="button"
              class="flex-1 h-9 inline-flex items-center justify-center gap-1.5 text-xs font-medium text-gray-700 hover:bg-gray-100/70 transition-colors"
              @click.stop="toggleRowMenu(user, $event)"
            >
              <EllipsisHorizontalIcon class="w-4 h-4 text-gray-500" />
              <span>更多</span>
            </button>
          </div>
        </div>

        <div class="bg-white border border-gray-200 rounded-lg px-4 py-3 flex flex-col sm:flex-row items-center justify-between gap-3">
          <div class="text-sm text-gray-700">
            共 {{ total }} 条，第 {{ page }}/{{ totalPages }} 页
          </div>
          <div class="flex gap-2 w-full sm:w-auto">
            <button
              @click="page > 1 && (page--, fetchUsers())"
              :disabled="page <= 1"
              class="flex-1 sm:flex-none px-4 py-2 border border-gray-300 rounded-lg hover:bg-gray-50 disabled:opacity-50 text-sm font-medium"
            >
              上一页
            </button>
            <button
              @click="page < totalPages && (page++, fetchUsers())"
              :disabled="page >= totalPages"
              class="flex-1 sm:flex-none px-4 py-2 border border-gray-300 rounded-lg hover:bg-gray-50 disabled:opacity-50 text-sm font-medium"
            >
              下一页
            </button>
          </div>
        </div>
      </div>
    </div>
    </div>
    </template>

    <!-- 移动端底部筛选抽屉（Bottom Sheet）：彻底避免移动端 Popover 向左溢出屏幕 -->
    <Teleport to="body">
      <div
        v-if="showFilterPanel && isMobile"
        class="fixed inset-0 z-[200] flex flex-col justify-end bg-slate-900/45"
        role="dialog"
        aria-modal="true"
        aria-label="移动端筛选用户"
        @click.self="showFilterPanel = false"
      >
        <div class="flex max-h-[82dvh] flex-col overflow-hidden rounded-t-2xl bg-white shadow-2xl" @click.stop>
          <div class="flex justify-center py-2.5" @click="showFilterPanel = false">
            <span class="h-1 w-9 rounded-full bg-gray-300"></span>
          </div>
          <div class="flex items-center justify-between border-b border-gray-100 px-4 pb-2.5">
            <div class="flex items-center gap-2">
              <span class="text-sm font-bold text-gray-900">筛选用户</span>
              <span class="text-xs text-gray-400">{{ activeFilterCount ? `已选 ${activeFilterCount} 项` : '全部用户' }}</span>
            </div>
            <button
              type="button"
              class="rounded-md px-2 py-0.5 text-xs text-gray-500 hover:bg-gray-100"
              @click="showFilterPanel = false"
            >关闭</button>
          </div>
          <div class="space-y-4 overflow-y-auto px-4 py-3.5">
            <div>
              <p class="mb-2 text-xs font-semibold text-gray-500">身份</p>
              <div class="flex flex-wrap gap-2">
                <button
                  v-for="opt in roleFilterOptions"
                  :key="`mob-role-${opt.value}`"
                  type="button"
                  class="rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors"
                  :class="roleFilter === opt.value
                    ? 'border-primary bg-primary/10 text-primary font-semibold'
                    : 'border-gray-200 bg-white text-gray-600'"
                  @click="setRoleFilter(opt.value)"
                >{{ opt.label }}</button>
              </div>
            </div>

            <div class="border-t border-gray-100 pt-3.5">
              <p class="mb-2 text-xs font-semibold text-gray-500">状态</p>
              <div class="flex flex-wrap gap-2">
                <button
                  v-for="opt in statusFilterOptions"
                  :key="`mob-status-${opt.value}`"
                  type="button"
                  class="rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors"
                  :class="statusFilter === opt.value
                    ? 'border-primary bg-primary/10 text-primary font-semibold'
                    : 'border-gray-200 bg-white text-gray-600'"
                  @click="setStatusFilter(opt.value)"
                >{{ opt.label }}</button>
              </div>
            </div>

            <div v-if="deptOptions.length" class="border-t border-gray-100 pt-3.5">
              <p class="mb-2 text-xs font-semibold text-gray-500">部门</p>
              <select
                v-model="deptFilter"
                class="w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-xs outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                @change="applyFilters"
              >
                <option value="">全部部门</option>
                <option v-for="dept in deptOptions" :key="dept.id" :value="String(dept.id)">
                  {{ "\u3000".repeat(dept.depth) }}{{ dept.name }}
                </option>
              </select>
              <label
                v-if="deptFilter"
                class="mt-2.5 inline-flex items-center gap-2 text-xs text-gray-600"
              >
                <input
                  v-model="includeSub"
                  type="checkbox"
                  class="h-4 w-4 rounded border-gray-300"
                  @change="applyFilters"
                />
                含子部门
              </label>
            </div>
          </div>
          <div class="grid grid-cols-[1fr_1.6fr] gap-2.5 border-t border-gray-100 bg-gray-50/70 px-4 pt-3 pb-[max(0.875rem,env(safe-area-inset-bottom))]">
            <button
              type="button"
              class="h-9 rounded-lg border border-gray-300 bg-white text-xs font-medium text-gray-700 disabled:opacity-45"
              :disabled="!hasActiveFilters"
              @click="resetFilters"
            >清除全部</button>
            <button
              type="button"
              class="h-9 rounded-lg bg-primary text-xs font-semibold text-white hover:bg-primary-dark"
              @click="showFilterPanel = false"
            >查看结果 ({{ total }})</button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- 移动端顶部「更多」底部动作表 -->
    <Teleport to="body">
      <div
        v-if="showMoreMenu && isMobile"
        class="fixed inset-0 z-[200] flex flex-col justify-end bg-slate-900/45"
        role="dialog"
        aria-modal="true"
        @click.self="showMoreMenu = false"
      >
        <div class="overflow-hidden rounded-t-2xl bg-white pb-[max(0.5rem,env(safe-area-inset-bottom))] shadow-2xl" @click.stop>
          <div class="flex justify-center py-2.5" @click="showMoreMenu = false">
            <span class="h-1 w-9 rounded-full bg-gray-300"></span>
          </div>
          <div class="flex items-center justify-between border-b border-gray-100 px-4 pb-2.5">
            <span class="text-sm font-bold text-gray-900">更多管理操作</span>
            <button
              type="button"
              class="rounded-md px-2 py-0.5 text-xs text-gray-500 hover:bg-gray-100"
              @click="showMoreMenu = false"
            >关闭</button>
          </div>
          <div class="py-1">
            <p class="px-4 pb-1 pt-2 text-[11px] font-semibold tracking-wide text-gray-400">同步与导入</p>
            <div class="divide-y divide-gray-100">
              <button
                v-if="showSsoSync && canEditUser"
                type="button"
                class="flex w-full items-center gap-3 px-4 py-3 text-left text-sm text-gray-700 hover:bg-gray-50"
                @click="showMoreMenu = false; openSsoModal()"
              >
                <UserGroupIcon class="h-4 w-4 text-primary" />
                同步 SSO 用户
              </button>
              <button
                v-if="canEditUser"
                type="button"
                class="flex w-full items-center gap-3 px-4 py-3 text-left text-sm text-gray-700 hover:bg-gray-50"
                @click="showMoreMenu = false; showThirdPartyDrawer = true"
              >
                <ArrowPathIcon class="h-4 w-4 shrink-0 text-primary" />
                <span class="whitespace-nowrap">同步第三方用户</span>
                <span
                  v-if="syncStatuses?.third_party?.state === 'scheduled'"
                  class="ml-auto shrink-0 rounded-full border border-emerald-200 bg-emerald-50 px-1.5 py-0.5 text-[10px] font-semibold leading-none text-emerald-700"
                  :title="`定时同步 ${syncStatuses.third_party.schedule_label}${syncStatuses.third_party.next_run_at ? `，下次 ${syncStatuses.third_party.next_run_at}` : ''}`"
                >{{ syncStatuses.third_party.schedule_label }}</span>
              </button>
              <button
                v-if="canEditUser && ldapSyncAvailable"
                type="button"
                class="flex w-full items-center gap-3 px-4 py-3 text-left text-sm text-gray-700 hover:bg-gray-50"
                @click="showMoreMenu = false; showLdapDrawer = true"
              >
                <ArrowPathIcon class="h-4 w-4 shrink-0 text-violet-600" />
                <span class="whitespace-nowrap">同步 LDAP 用户</span>
                <span
                  v-if="syncStatuses?.ldap?.state === 'scheduled'"
                  class="ml-auto shrink-0 rounded-full border border-emerald-200 bg-emerald-50 px-1.5 py-0.5 text-[10px] font-semibold leading-none text-emerald-700"
                  :title="`定时同步 ${syncStatuses.ldap.schedule_label}${syncStatuses.ldap.next_run_at ? `，下次 ${syncStatuses.ldap.next_run_at}` : ''}`"
                >{{ syncStatuses.ldap.schedule_label }}</span>
              </button>
              <button
                v-if="canEditUser"
                type="button"
                class="flex w-full items-center gap-3 px-4 py-3 text-left text-sm text-gray-700 hover:bg-gray-50"
                @click="showMoreMenu = false; showImportDialog = true"
              >
                <ArrowUpTrayIcon class="h-4 w-4 text-emerald-500" />
                批量导入用户
              </button>
            </div>
            <div class="my-1 border-t border-gray-100"></div>
            <p class="px-4 pb-1 pt-1.5 text-[11px] font-semibold tracking-wide text-gray-400">全局策略</p>
            <button
              v-if="canEditUser"
              type="button"
              class="flex w-full items-center gap-3 px-4 py-3 text-left text-sm text-gray-700 hover:bg-gray-50"
              @click="showMoreMenu = false; showSystemQuotaModal = true"
            >
              <ChartBarIcon class="h-4 w-4 text-amber-500" />
              系统默认额度
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- 行内「更多」菜单：桌面端固定浮层，移动端升级为底部动作表（清晰文字防误触） -->
    <Teleport to="body">
      <div
        v-if="openRowMenuUser && !isMobile"
        class="fixed w-40 bg-white border border-gray-200 rounded-xl shadow-lg py-1 z-[200]"
        :style="rowMenuStyle"
        @click.stop
      >
        <button
          v-if="canEditUser"
          type="button"
          class="w-full text-left px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 flex items-center gap-2"
          @click="openSetPasswordDialog(openRowMenuUser); closeMenus()"
        >
          <LockClosedIcon class="w-4 h-4 text-emerald-500" />
          设置密码
        </button>
        <button
          v-if="canEditUser && openRowMenuUser.two_factor_enabled"
          type="button"
          class="w-full text-left px-3 py-2 text-sm text-primary-dark hover:bg-primary/5 flex items-center gap-2"
          @click="openDisable2FADialog(openRowMenuUser); closeMenus()"
        >
          <svg class="w-4 h-4 text-primary" fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 11V7a4 4 0 118 0m-4 8v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2z" />
          </svg>
          关闭 2FA
        </button>
        <button
          v-if="canResetUserKey"
          type="button"
          class="w-full text-left px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 flex items-center gap-2"
          @click="regenerateApiKey(openRowMenuUser); closeMenus()"
        >
          <ArrowPathIcon class="w-4 h-4 text-amber-500" />
          重置 API Key
        </button>
        <button
          v-if="canEditUser && canResendReviewMail(openRowMenuUser)"
          type="button"
          class="w-full text-left px-3 py-2 text-sm text-amber-700 hover:bg-amber-50 flex items-center gap-2 disabled:opacity-50"
          :disabled="resendingMailId === openRowMenuUser.id"
          @click="resendReviewMail(openRowMenuUser.id, reviewApprovedFor(openRowMenuUser)); closeMenus()"
        >
          <ArrowPathIcon class="w-4 h-4 text-amber-500" :class="{ 'animate-spin': resendingMailId === openRowMenuUser.id }" />
          重发通知邮件
        </button>
        <button
          v-if="canDeleteUser && openRowMenuUser.user_name !== 'admin'"
          type="button"
          class="w-full text-left px-3 py-2 text-sm text-red-600 hover:bg-red-50 flex items-center gap-2"
          @click="confirmDelete(openRowMenuUser); closeMenus()"
        >
          <TrashIcon class="w-4 h-4" />
          删除用户
        </button>
      </div>

      <div
        v-if="openRowMenuUser && isMobile"
        class="fixed inset-0 z-[200] flex flex-col justify-end bg-slate-900/45"
        role="dialog"
        aria-modal="true"
        @click.self="closeMenus"
      >
        <div class="overflow-hidden rounded-t-2xl bg-white pb-[max(0.5rem,env(safe-area-inset-bottom))] shadow-2xl" @click.stop>
          <div class="flex justify-center py-2.5" @click="closeMenus">
            <span class="h-1 w-9 rounded-full bg-gray-300"></span>
          </div>
          <div class="flex items-center justify-between border-b border-gray-100 px-4 pb-2.5">
            <div class="flex min-w-0 items-center gap-2">
              <span class="truncate text-sm font-bold text-gray-900">{{ openRowMenuUser.user_name }}</span>
              <span class="shrink-0 font-mono text-xs text-gray-400">#{{ openRowMenuUser.id }}</span>
            </div>
            <button
              type="button"
              class="shrink-0 rounded-md px-2 py-0.5 text-xs text-gray-500 hover:bg-gray-100"
              @click="closeMenus"
            >关闭</button>
          </div>
          <div class="divide-y divide-gray-100">
            <button
              v-if="canEditUser"
              type="button"
              class="flex w-full items-center gap-3 px-4 py-3 text-left text-sm text-gray-700 hover:bg-gray-50"
              @click="openSetPasswordDialog(openRowMenuUser); closeMenus()"
            >
              <LockClosedIcon class="w-4 h-4 text-emerald-500" />
              设置密码
            </button>
            <button
              v-if="canEditUser && openRowMenuUser.two_factor_enabled"
              type="button"
              class="flex w-full items-center gap-3 px-4 py-3 text-left text-sm text-primary-dark hover:bg-primary/5"
              @click="openDisable2FADialog(openRowMenuUser); closeMenus()"
            >
              <svg class="w-4 h-4 text-primary" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 11V7a4 4 0 118 0m-4 8v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2z" />
              </svg>
              关闭 2FA
            </button>
            <button
              v-if="canResetUserKey"
              type="button"
              class="flex w-full items-center gap-3 px-4 py-3 text-left text-sm text-gray-700 hover:bg-gray-50"
              @click="regenerateApiKey(openRowMenuUser); closeMenus()"
            >
              <ArrowPathIcon class="w-4 h-4 text-amber-500" />
              重置 API Key
            </button>
            <button
              v-if="canEditUser && canResendReviewMail(openRowMenuUser)"
              type="button"
              class="flex w-full items-center gap-3 px-4 py-3 text-left text-sm text-amber-700 hover:bg-amber-50 disabled:opacity-50"
              :disabled="resendingMailId === openRowMenuUser.id"
              @click="resendReviewMail(openRowMenuUser.id, reviewApprovedFor(openRowMenuUser)); closeMenus()"
            >
              <ArrowPathIcon class="w-4 h-4 text-amber-500" :class="{ 'animate-spin': resendingMailId === openRowMenuUser.id }" />
              重发通知邮件
            </button>
            <button
              v-if="canDeleteUser && openRowMenuUser.user_name !== 'admin'"
              type="button"
              class="flex w-full items-center gap-3 px-4 py-3 text-left text-sm font-medium text-red-600 hover:bg-red-50"
              @click="confirmDelete(openRowMenuUser); closeMenus()"
            >
              <TrashIcon class="w-4 h-4" />
              删除用户
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- Create/Edit Dialog -->
    <Teleport to="body">
      <div
        v-if="showCreateDialog || showEditDialog"
        class="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-[9990]"
        @click.self="closeDialogs"
      >
        <div
          class="bg-white p-4 sm:p-6 w-full max-w-4xl flex flex-col transition-all duration-300"
          :class="
            isMobile
              ? 'h-full rounded-none'
              : 'max-h-[90vh] rounded-lg shadow-2xl'
          "
        >
          <div class="flex justify-between items-center mb-4">
            <h2 class="text-xl font-bold">
              {{ showEditDialog ? "编辑用户" : "创建用户" }}
            </h2>
            <button
              v-if="isMobile"
              @click="closeDialogs"
              class="p-2 text-gray-400"
            >
              <svg
                class="w-6 h-6"
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
              >
                <path
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  stroke-width="2"
                  d="M6 18L18 6M6 6l12 12"
                />
              </svg>
            </button>
          </div>

          <!-- Tabs for Edit：权限 tab 只对「打开时后端角色就是普通用户」的账号出现，
               与拉取 / 保存共用同一份真实身份（canEditPermissions） -->
          <div
            v-if="canEditPermissions"
            class="border-b border-gray-200 mb-4"
          >
            <nav
              class="-mb-px flex overflow-x-auto whitespace-nowrap scrollbar-hide"
            >
              <button
                @click="activeTab = 'info'"
                :class="
                  activeTab === 'info'
                    ? 'border-primary text-primary'
                    : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'
                "
                class="px-4 py-2.5 border-b-2 font-medium text-sm transition-colors flex-1 sm:flex-none text-center"
              >
                基本信息
              </button>
              <button
                @click="activeTab = 'permissions'"
                :class="
                  activeTab === 'permissions'
                    ? 'border-primary text-primary'
                    : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'
                "
                class="px-4 py-2.5 border-b-2 font-medium text-sm transition-colors flex-1 sm:flex-none text-center"
              >
                权限配置
              </button>
              <button
                @click="activeTab = 'quota'"
                :class="
                  activeTab === 'quota'
                    ? 'border-primary text-primary'
                    : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'
                "
                class="px-4 py-2.5 border-b-2 font-medium text-sm transition-colors flex-1 sm:flex-none text-center"
              >
                额度
              </button>
            </nav>
          </div>

          <div class="flex-1 overflow-y-auto custom-scrollbar pr-1 pt-3">
            <!-- INFO TAB -->
            <div v-show="activeTab === 'info'" class="space-y-4 py-2">
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label
                    class="block text-xs font-bold text-gray-400 uppercase mb-1"
                    >用户名</label
                  >
                  <input
                    v-model="formData.user_name"
                    type="text"
                    :disabled="showEditDialog"
                    class="w-full border border-gray-300 rounded-lg px-4 py-2 focus:outline-none focus:ring-2 focus:ring-primary disabled:bg-gray-100 text-sm"
                  />
                </div>
                <div>
                  <label
                    class="block text-xs font-bold text-gray-400 uppercase mb-1"
                    >真实姓名</label
                  >
                  <input
                    v-model="formData.real_name"
                    type="text"
                    class="w-full border border-gray-300 rounded-lg px-4 py-2 focus:outline-none focus:ring-2 focus:ring-primary text-sm"
                    placeholder="请输入真实姓名"
                  />
                </div>
                <div>
                  <label
                    class="block text-xs font-bold text-gray-400 uppercase mb-1"
                    >邮箱</label
                  >
                  <input
                    v-model="formData.email"
                    type="email"
                    autocapitalize="none"
                    autocorrect="off"
                    spellcheck="false"
                    class="w-full border border-gray-300 rounded-lg px-4 py-2 focus:outline-none focus:ring-2 focus:ring-primary text-sm"
                    placeholder="name@example.com（留空表示不设置）"
                  />
                  <p class="mt-1 text-[10px] text-gray-400 leading-relaxed">
                    邮箱全局唯一，用于接收账号审核结果等通知。编辑时清空该框即可删除已设置的邮箱。
                  </p>
                </div>
                <div>
                  <label
                    class="block text-xs font-bold text-gray-400 uppercase mb-1"
                    >所属部门</label
                  >
                  <DepartmentPicker
                    v-model="formData.dept_ids"
                    v-model:primary-id="formData.primary_dept_id"
                  />
                </div>
                <div class="sm:col-span-2">
                  <div class="flex items-center justify-between mb-1">
                    <label class="block text-xs font-bold text-gray-400 uppercase">
                      预留扩展数据 (JSON)
                    </label>
                    <div class="flex bg-gray-100 p-0.5 rounded-lg border border-gray-200">
                      <button
                        type="button"
                        @click="handleExtraDataTabChange('visual')"
                        :class="[
                          extraDataTab === 'visual'
                            ? 'bg-white text-primary shadow-sm'
                            : 'text-gray-500 hover:text-gray-700',
                        ]"
                        class="px-2 py-1 text-[10px] font-bold rounded-md transition-all"
                      >
                        可视化
                      </button>
                      <button
                        type="button"
                        @click="handleExtraDataTabChange('json')"
                        :class="[
                          extraDataTab === 'json'
                            ? 'bg-white text-primary shadow-sm'
                            : 'text-gray-500 hover:text-gray-700',
                        ]"
                        class="px-2 py-1 text-[10px] font-bold rounded-md transition-all"
                      >
                        JSON
                      </button>
                    </div>
                  </div>

                  <!-- Visual Mode -->
                  <div
                    v-if="extraDataTab === 'visual'"
                    class="border border-gray-300 rounded-lg p-3 bg-gray-50 space-y-2"
                  >
                    <div
                      v-for="(pair, index) in extraDataPairs"
                      :key="index"
                      class="flex items-center gap-2 animate-fade-in"
                    >
                      <input
                        v-model="pair.key"
                        type="text"
                        placeholder="Key"
                        class="flex-1 border border-gray-200 rounded px-3 py-1.5 text-xs focus:ring-1 focus:ring-primary focus:outline-none"
                      />
                      <span class="text-gray-300 text-xs">:</span>
                      <input
                        v-model="pair.value"
                        type="text"
                        placeholder="Value"
                        class="flex-1 border border-gray-200 rounded px-3 py-1.5 text-xs focus:ring-1 focus:ring-primary focus:outline-none"
                      />
                      <button
                        type="button"
                        @click="removeExtraDataPair(index)"
                        class="p-1 text-red-400 hover:text-red-600 hover:bg-red-50 rounded"
                      >
                        <TrashIcon class="w-4 h-4" />
                      </button>
                    </div>
                    <div v-if="extraDataPairs.length === 0" class="text-center py-2">
                      <p class="text-[10px] text-gray-400 italic mb-2">暂无扩展数据</p>
                    </div>
                    <button
                      type="button"
                      @click="addExtraDataPair"
                      class="w-full py-1.5 border-2 border-dashed border-gray-200 rounded-lg text-gray-400 hover:text-primary hover:border-primary/20 hover:bg-primary/5 text-xs font-bold flex items-center justify-center gap-1 transition-all"
                    >
                      <PlusIcon class="w-3 h-3" /> 添加键值对
                    </button>
                    <p class="text-[10px] text-gray-400 leading-relaxed pt-1">
                      值统一按字符串保存（如
                      <code class="font-mono">"teamId": "116573125898872954882"</code>），
                      避免长数字被当作 number 丢掉精度。
                    </p>
                  </div>

                  <!-- JSON Mode -->
                  <div v-else>
                    <textarea
                      v-model="formData.extra_data"
                      rows="4"
                      class="w-full border border-gray-300 rounded-lg px-4 py-2 focus:outline-none focus:ring-2 focus:ring-primary text-sm font-mono"
                      placeholder='{"key": "value"}'
                    ></textarea>
                  </div>
                </div>
              </div>
              <div>
                <label
                  class="block text-xs font-bold text-gray-400 uppercase mb-1"
                  >系统身份</label
                >
                <select
                  v-model="formData.role"
                  class="w-full border border-gray-300 rounded-lg px-4 py-2 focus:outline-none focus:ring-2 focus:ring-primary text-sm"
                >
                  <option value="user">普通用户</option>
                  <option value="admin">管理员</option>
                </select>
              </div>

              <div v-if="formData.role === 'user'">
                <div class="mb-1 flex items-center justify-between gap-2">
                  <div class="flex min-w-0 items-center gap-2">
                    <label class="block text-xs font-bold text-gray-400 uppercase"
                      >业务角色</label
                    >
                    <span
                      v-if="selectedRoleSummary.selectedCount > 0"
                      class="shrink-0 rounded-full bg-primary/5 px-2 py-0.5 text-[10px] font-bold text-primary"
                    >已选 {{ selectedRoleSummary.selectedCount }} 个</span>
                    <span
                      v-if="selectedRoleSummary.missingCount > 0"
                      class="truncate text-[10px] text-gray-400"
                      title="不在当前搜索/分页结果中，保存时仍会保留"
                    >其中 {{ selectedRoleSummary.missingCount }} 个不在当前列表，保存时保留</span>
                  </div>
                  <input
                    v-model="roleSearchQuery"
                    type="search"
                    placeholder="搜索角色（支持编码）..."
                    class="text-xs border border-gray-200 rounded px-2 py-0.5 w-40 focus:outline-none focus:border-primary"
                  />
                </div>
                <div
                  v-if="roleListError && businessRoles.length === 0"
                  class="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2.5 text-xs text-amber-800"
                >
                  获取角色列表失败<template v-if="roleListErrorStatus">（HTTP {{ roleListErrorStatus }}）</template>，暂时无法分配业务角色。请确认当前账号拥有「角色管理」查看权限或「编辑用户信息」权限，或关闭后重新打开本弹窗重试。
                </div>
                <div
                  v-else-if="businessRoles.length === 0"
                  class="rounded-lg border border-gray-200 bg-gray-50 px-3 py-2.5 text-xs text-gray-500"
                >
                  暂无可分配的业务角色。请先在「角色管理」里创建角色。
                </div>
                <div
                  v-else
                  class="border border-gray-300 rounded-lg p-3 max-h-40 overflow-y-auto bg-gray-50 grid grid-cols-1 sm:grid-cols-2 gap-2"
                >
                  <!-- 有角色但搜不到时给明确反馈，否则空框看起来像「角色不存在」 -->
                  <p
                    v-if="filteredBusinessRoles.length === 0"
                    class="col-span-full px-1 py-2 text-xs text-gray-500"
                  >
                    没有匹配「{{ roleSearchQuery }}」的角色。
                    <template v-if="businessRolesTotal > businessRoles.length"
                      >共 {{ businessRolesTotal }} 个角色，搜索会在全部角色中查找。</template
                    >
                  </p>
                  <label
                    v-for="role in filteredBusinessRoles"
                    :key="role.id"
                    class="flex items-center space-x-2 text-sm cursor-pointer hover:bg-gray-100 p-1.5 rounded bg-white sm:bg-transparent shadow-sm sm:shadow-none border sm:border-0 border-gray-100"
                  >
                    <input
                      type="checkbox"
                      :value="role.id"
                      v-model="formData.role_ids"
                      class="h-4 w-4 rounded text-primary focus:ring-primary"
                    />
                    <span class="text-xs sm:text-sm truncate">{{
                      role.name
                    }}</span>
                  </label>
                  <p
                    v-if="businessRolesTotal > businessRoles.length"
                    class="col-span-full px-1 text-[10px] text-gray-400"
                  >
                    共 {{ businessRolesTotal }} 个角色，仅显示前 {{ businessRoles.length }} 个，输入关键词可搜索全部。
                  </p>
                </div>
              </div>

              <div>
                <label
                  class="block text-xs font-bold text-gray-400 uppercase mb-1"
                  >备注</label
                >
                <textarea
                  v-model="formData.remark"
                  rows="3"
                  class="w-full border border-gray-300 rounded-lg px-4 py-2 focus:outline-none focus:ring-2 focus:ring-primary text-sm"
                  placeholder="备注信息..."
                ></textarea>
              </div>

              <!-- API Key Presentation -->
              <div
                v-if="createdApiKey"
                class="bg-yellow-50 border border-yellow-200 rounded-lg p-4 animate-fade-in"
              >
                <p
                  class="text-xs font-bold text-yellow-800 mb-2 uppercase tracking-tight"
                >
                  用户创建成功！请立即保存 API Key：
                </p>
                <div
                  class="flex flex-col sm:flex-row items-stretch sm:items-center gap-2"
                >
                  <code
                    class="flex-1 bg-white px-3 py-2 rounded border text-[10px] sm:text-xs break-all font-mono select-all"
                    >{{ createdApiKey }}</code
                  >
                  <button
                    @click="copyApiKey"
                    class="px-4 py-2 bg-yellow-600 text-white rounded-lg hover:bg-yellow-700 whitespace-nowrap text-sm font-bold shadow-sm"
                  >
                    复制密钥
                  </button>
                </div>
              </div>
            </div>

            <!-- PERMISSIONS TAB：内容区同样以真实身份为条件，避免 tab 隐藏后仍可能被渲染/提交 -->
            <div
              v-show="activeTab === 'permissions' && canEditPermissions"
              class="space-y-4 py-2 flex flex-col h-full min-h-[400px]"
            >
              <div
                v-if="loadingResources"
                class="flex flex-col items-center justify-center flex-1 min-h-[320px] gap-4"
              >
                <div class="relative">
                  <div class="w-10 h-10 rounded-full border-[3px] border-primary/10"></div>
                  <div class="absolute inset-0 w-10 h-10 rounded-full border-[3px] border-primary border-t-transparent animate-spin"></div>
                </div>
                <div class="text-center space-y-1">
                  <p class="text-sm font-medium text-gray-600">正在加载权限资源</p>
                  <p class="text-xs text-gray-400">数据资产与界面访问配置即将就绪</p>
                </div>
                <div class="w-full max-w-md mt-2 space-y-3 px-6 opacity-60">
                  <div class="flex gap-2">
                    <div class="h-7 w-20 rounded-md bg-gray-100 animate-pulse"></div>
                    <div class="h-7 w-20 rounded-md bg-gray-100 animate-pulse"></div>
                  </div>
                  <div class="space-y-2 rounded-xl border border-gray-100 bg-gray-50/80 p-3">
                    <div class="h-3 w-2/3 rounded bg-gray-200/80 animate-pulse"></div>
                    <div class="h-3 w-full rounded bg-gray-200/70 animate-pulse"></div>
                    <div class="h-3 w-5/6 rounded bg-gray-200/60 animate-pulse"></div>
                    <div class="h-3 w-1/2 rounded bg-gray-200/50 animate-pulse"></div>
                  </div>
                </div>
              </div>
              <div v-else class="flex flex-col flex-1 overflow-hidden">
                <!-- 权限没加载成功时必须说清楚，并让用户知道"现在保存不会动权限"：
                     否则他看到的是空配置，一保存就把真实配置清了（见 saveUser 的守卫） -->
                <div
                  v-if="permissionsLoadError"
                  class="mb-3 bg-red-50 border border-red-200 rounded-lg p-2.5 text-[11px] sm:text-xs text-red-700 leading-relaxed"
                >
                  <p class="font-bold mb-0.5">权限配置加载失败</p>
                  <p class="opacity-80">
                    {{ permissionsLoadError }}。为避免覆盖现有配置，加载成功前不会提交权限修改。
                  </p>
                </div>
                <!-- Sub Tabs -->
                <div
                  class="flex space-x-2 mb-4 border-b border-gray-200 overflow-x-auto whitespace-nowrap"
                >
                  <button
                    @click="activePermissionSubTab = 'assets'"
                    :class="
                      activePermissionSubTab === 'assets'
                        ? 'border-primary text-primary'
                        : 'border-transparent text-gray-500'
                    "
                    class="px-4 py-2 border-b-2 text-sm font-medium"
                  >
                    数据资产
                  </button>
                  <button
                    @click="activePermissionSubTab = 'ui'"
                    :class="
                      activePermissionSubTab === 'ui'
                        ? 'border-primary text-primary'
                        : 'border-transparent text-gray-500'
                    "
                    class="px-4 py-2 border-b-2 text-sm font-medium"
                  >
                    界面访问
                  </button>
                </div>

                <!-- Assets Content -->
                <div
                  v-if="activePermissionSubTab === 'assets'"
                  class="flex-1 flex flex-col overflow-hidden"
                >
                  <div
                    class="flex items-center justify-between mb-2 overflow-x-auto pb-1"
                  >
                    <div class="flex space-x-1 sm:space-x-2">
                      <button
                        v-for="type in resourceTypes"
                        :key="type"
                        @click="activeResTab = type"
                        :class="[
                          activeResTab === type
                            ? resourceConfig[type].tabActive
                            : 'text-gray-500 border-transparent hover:text-gray-700',
                        ]"
                        class="px-2 sm:px-3 py-1.5 border-b-2 text-[10px] sm:text-xs font-bold flex items-center gap-1 whitespace-nowrap"
                      >
                        <span
                          v-html="resourceConfig[type].icon"
                          class="w-3 h-3"
                        ></span>
                        {{ resourceConfig[type].label }}

                        <span
                          class="text-[10px] leading-none min-w-[1.25rem] text-center px-1.5 py-0.5 rounded-full bg-gray-100 text-gray-600 flex items-center gap-1"
                          :class="activeResTab === type ? 'bg-gray-50' : ''"
                          :title="
                            type === 'forbidden_configs'
                              ? '禁用资源条数'
                              : `直配 ${resourceTabCount(type) - resourceTabInheritedCount(type)} · 角色/全员已有 ${resourceTabInheritedCount(type)}`
                          "
                        >
                          {{ resourceTabCount(type) }}
                          <!-- 徽标里的小数字 = 其中角色/全员已有的条数；两个数字相加即「实际可用」 -->
                          <span
                            v-if="resourceTabInheritedCount(type) > 0"
                            class="rounded-full bg-primary/5 px-1 py-0.5 text-[9px] font-bold leading-none text-primary"
                          >
                            {{ resourceTabInheritedCount(type) }}
                          </span>
                        </span>
                      </button>
                    </div>
                  </div>
                  <!-- 可用模型页固定说明：这里的语义与 element:/menu: 相反 -->
                  <div
                    v-if="activeResTab === 'models'"
                    class="mb-2 text-[10px] sm:text-xs text-gray-500 leading-tight"
                  >
                    未配置 = 不限制；配置后只能在勾选的模型（与其角色白名单取并集）中手动切换。
                    <template v-if="currentAssetCounts.inherited > 0">
                      本页合并白名单共
                      <b class="text-gray-700">{{ currentAssetCounts.total }}</b>
                      个，其中
                      <b class="text-primary">{{ currentAssetCounts.inherited }}</b>
                      个由角色授予 —— 在用户页取消勾选不会生效（后端按并集计算），要收窄或放宽请到「角色管理」调整。
                    </template>
                  </div>
                  <!-- 可用模型搜索：只在模型较多时出现；命中之外，已勾选项也会置顶保留 -->
                  <div
                    v-if="activeResTab === 'models' && showModelSearch"
                    class="mb-2"
                  >
                    <input
                      v-model="modelSearchQuery"
                      type="search"
                      placeholder="搜索模型…"
                      class="w-full sm:w-56 rounded-lg border border-gray-200 bg-white px-2 py-1 text-[11px] text-gray-700 outline-none focus:border-primary/40 dark:border-gray-600 dark:bg-gray-900 dark:text-gray-200"
                    />
                  </div>
                  <div
                    class="bg-gray-50 p-3 sm:p-4 rounded-lg flex-1 overflow-y-auto border border-gray-200"
                  >
                    <!-- Hint Alert -->
                    <div
                      v-if="activeResTab === 'agents'"
                      class="mb-3 bg-primary/5 border border-primary/10 rounded-md p-2.5 flex items-start gap-2"
                    >
                      <svg
                        class="w-4 h-4 text-primary mt-0.5 flex-shrink-0"
                        fill="none"
                        viewBox="0 0 24 24"
                        stroke="currentColor"
                      >
                        <path
                          stroke-linecap="round"
                          stroke-linejoin="round"
                          stroke-width="2"
                          d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"
                        />
                      </svg>
                      <div
                        class="text-[10px] sm:text-xs text-primary-dark leading-relaxed"
                      >
                        <p class="font-bold mb-0.5">自动授权说明</p>
                        <p class="opacity-80">
                          个人创建的智能体自动拥有权限，此处仅配置“系统级”公共智能体。
                        </p>
                      </div>
                    </div>

                    <!--
                      来源汇总条（「角色已有」的可发现入口）。
                      以前这里只回显用户直配，角色已授予的资产在页面上完全不出现，管理员会以为
                      「没配过」再手动勾一遍——而这五类资产后端不剔除角色派生项，勾完就固化成
                      用户直配，角色侧之后取消授权时该用户仍然保留。所以先把「总共几项、其中几项
                      不是自己配的」摆在最显眼的位置，再给一个「仅角色已有」的筛选去逐条核对。
                    -->
                    <div
                      v-if="
                        activeResTab !== 'forbidden_configs' &&
                        currentAssetCounts.inherited > 0
                      "
                      class="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-[10px] sm:text-[11px] text-gray-500"
                    >
                      <span>
                        本页对
                        <b class="text-gray-800">{{ formData.user_name || "该用户" }}</b>
                        生效
                        <b class="text-gray-800">{{ currentAssetCounts.total }}</b>
                        项：直配
                        <b class="text-primary">{{ currentAssetCounts.direct }}</b>
                        ·
                        <span class="text-primary">
                          角色/全员已有
                          <b>{{ currentAssetCounts.inherited }}</b>
                        </span>
                      </span>
                      <!-- 角色授予的项里可能有资源已下线/被删除：不计入列表却计入总数，
                           必须说明，否则「生效 4 项」与看得见的 3 张卡片对不上 -->
                      <span
                        v-if="missingInheritedAssetCount > 0"
                        class="rounded bg-amber-50 px-1.5 py-0.5 font-semibold text-amber-700"
                        title="这些资源已下线、被删除，或不在本页展示范围内；只能到「角色管理」清理授权"
                      >
                        另有 {{ missingInheritedAssetCount }} 项未在列表展示
                      </span>
                      <span class="ml-auto flex items-center gap-1">
                        <button
                          v-for="opt in assetScopeOptions"
                          :key="opt.value"
                          type="button"
                          class="rounded-full border px-2 py-0.5 font-bold transition-colors"
                          :class="
                            assetScopeFilter === opt.value
                              ? 'border-gray-800 bg-gray-800 text-white'
                              : 'border-gray-200 bg-white text-gray-500 hover:text-gray-800'
                          "
                          @click="assetScopeFilter = opt.value"
                        >
                          {{ opt.label }}
                          <span class="opacity-70">{{ opt.count }}</span>
                        </button>
                      </span>
                    </div>

                    <div
                      v-if="activeResTab === 'forbidden_configs'"
                      class="space-y-3 text-left"
                    >
                      <div class="bg-red-50 border border-red-100 rounded-md p-2.5 flex items-start gap-2 mb-2 select-none">
                        <svg class="w-4 h-4 text-red-500 mt-0.5 flex-shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"/>
                        </svg>
                        <div class="text-[10px] sm:text-xs text-red-700 leading-relaxed">
                          <p class="font-bold mb-0.5">安全策略与黑名单说明</p>
                          <p class="opacity-80">配置禁用工具后该用户完全无法调用该工具。配置禁用命令后，当智能体尝试替该用户运行含有敏感词的系统命令时，将被运行时强行拦截。</p>
                        </div>
                      </div>

                      <ForbiddenResourceTabs
                        v-model:forbidden-tools="permissionData.forbidden_tools"
                        v-model:forbidden-skills="permissionData.forbidden_skills"
                        v-model:commands-text="forbiddenCommandsText"
                        :inherited-tools="inheritedForbidden.forbidden_tools"
                        :inherited-skills="inheritedForbidden.forbidden_skills"
                        :disabled="!permissionsLoaded"
                        command-subject="该用户"
                      >
                        <!-- 角色来源的禁用项固定在页签上方：它是跨类别的全景，
                             按类别拆进各页签后要逐个翻才能看全 -->
                        <template #inherited>
                        <!-- 角色来源的禁用项（只读）：并集里有、直配里没有的部分，只展示不提交 -->
                        <div
                          v-if="inheritedForbiddenRows.length"
                          class="border border-gray-200 rounded-xl p-3 bg-gray-50"
                        >
                          <h4
                            class="text-xs font-bold text-gray-700 mb-1.5 flex items-center gap-1.5 select-none"
                          >
                            <span class="w-1.5 h-1.5 bg-gray-400 rounded-full"></span>
                            来自角色（只读）
                          </h4>
                          <p class="text-[10px] text-gray-500 mb-2 leading-relaxed">
                            该禁用来自角色，需到角色页调整；这里只能查看，保存本页不会改动它们（本页只提交该用户的直配项）。
                          </p>
                          <div class="space-y-1.5">
                            <div
                              v-for="row in inheritedForbiddenRows"
                              :key="row.key"
                              class="flex items-start gap-2 text-[11px] leading-snug"
                            >
                              <span class="shrink-0 font-bold text-gray-500">{{ row.label }}</span>
                              <span class="min-w-0 font-mono text-gray-600 break-all">{{ row.items.join('、') }}</span>
                            </div>
                          </div>
                        </div>
                        </template>
                      </ForbiddenResourceTabs>
                    </div>

                    <!-- 失联知识库开关：默认隐藏，但已授权的失联库始终保留 -->
                    <div
                      v-if="activeResTab === 'datasets' && missingDatasetCount"
                      class="flex items-center justify-end mb-1"
                    >
                      <label
                        class="flex items-center gap-1.5 text-[11px] text-gray-500 select-none cursor-pointer"
                      >
                        <input
                          type="checkbox"
                          v-model="showMissingDatasets"
                          class="h-3.5 w-3.5 rounded text-primary focus:ring-primary"
                        />
                        显示失联知识库（{{ missingDatasetCount }}）
                      </label>
                    </div>
                    <!--
                      注意：上面的失联开关是独立工具条，**不能**和这里串成
                      v-if / v-else-if / v-else 链。曾经写成 v-else-if 时，
                      只要存在失联库（开关显示），列表分支就永远不渲染 ——
                      表现为"勾了『显示失联知识库』依然一片空白"。
                    -->
                    <div
                      v-if="modelResourceEntries.length === 0"
                      class="text-center py-4 text-gray-500 text-xs"
                    >
                      {{ emptyResourceText }}
                    </div>
                    <div v-else class="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      <template v-for="res in modelResourceEntries" :key="res.entryKey">
                      <div
                        v-if="res.entryType === 'header'"
                        class="col-span-full flex items-center gap-2 pt-1 pb-0.5 text-[11px] font-semibold text-gray-500"
                      >
                        <span>{{ res.label }}</span>
                        <span class="h-px flex-1 bg-gray-200"></span>
                      </div>
                      <label
                        v-else
                        class="flex items-start p-2 rounded border bg-white transition-colors"
                        :class="
                          isPrivateKnowledgeBase(res)
                            ? 'opacity-70 cursor-not-allowed border-gray-200 bg-gray-50/60'
                            : isInheritedAsset(res)
                              // 角色/全员已有：只读。不灰化卡片本体（还能看清名称去角色页核对），
                              // 靠「灰勾 + 角色/全员已有」徽标区分，也不给 hover 反馈，避免误以为能点
                              ? 'cursor-not-allowed border-gray-200 bg-white'
                              : isMissingKnowledgeBase(res)
                                ? isSelectedDatasetResource(res)
                                  // 已授权 + 失联：保持可读、可取消，不做灰化
                                  ? 'border-amber-300 bg-amber-50/60 cursor-pointer'
                                  : 'opacity-70 cursor-not-allowed border-amber-200 bg-amber-50/40'
                                : 'hover:bg-gray-50 cursor-pointer'
                        "
                        :title="
                          isInheritedAsset(res)
                            ? '该资源由所属角色或全员基线授予：只读，需到「角色管理」调整；本页保存不会改动它'
                            : isPrivateKnowledgeBase(res)
                              ? '个人私有知识库不参与授权：只有创建人自己可见，勾选后对方也不会获得访问权'
                              : isMissingKnowledgeBase(res)
                                ? isSelectedDatasetResource(res)
                                  ? '该知识库已在 RAGFlow 失联：此前分配的授权仍保留，库恢复后自动生效；取消勾选并保存即可移除'
                                  : '该知识库已在 RAGFlow 失联，不可分配权限'
                                : undefined
                        "
                        @click="onAssetCardClick(res, $event)"
                      >
                        <input
                          type="checkbox"
                          :value="res.id"
                          :checked="isAssetChecked(res)"
                          :disabled="isAssetDisabled(res)"
                          class="mt-1 h-4 w-4 rounded focus:ring-primary disabled:cursor-not-allowed"
                          :class="
                            isInheritedAsset(res)
                              ? 'text-primary disabled:opacity-70'
                              : 'text-primary disabled:opacity-50'
                          "
                          @change="toggleAssetResource(res)"
                        />
                        <div class="ml-2 min-w-0 flex-1">
                          <div class="flex items-center gap-1.5 min-w-0">
                            <p
                              class="text-xs sm:text-sm font-bold text-gray-900 truncate"
                            >
                              {{ res.platform_name || res.display_name || res.name }}
                            </p>
                            <span
                              v-if="isInheritedAsset(res)"
                              class="flex-shrink-0 text-[9px] px-1.5 py-0.5 rounded-full bg-primary/5 text-primary font-semibold leading-none ring-1 ring-primary/10"
                              >角色/全员已有</span
                            >
                            <span
                              v-if="res.method"
                              class="flex-shrink-0 text-[9px] px-1 py-0.5 rounded font-mono font-bold leading-none"
                              :class="methodBadgeClass(res.method)"
                              >{{ res.method }}</span
                            >
                            <span
                              v-if="isMissingKnowledgeBase(res)"
                              class="flex-shrink-0 text-[9px] px-1.5 py-0.5 rounded-full bg-amber-100 text-amber-700 font-semibold leading-none"
                              >失联</span
                            >
                            <span
                              v-if="activeResTab === 'datasets'"
                              class="flex-shrink-0 text-[9px] px-1.5 py-0.5 rounded-full font-semibold leading-none"
                              :class="knowledgeScopeBadge(res).cls"
                              >{{ knowledgeScopeBadge(res).label }}</span
                            >
                            <span
                              v-if="isDisabledModel(res)"
                              class="flex-shrink-0 text-[9px] px-1.5 py-0.5 rounded-full bg-gray-100 text-gray-500 font-semibold leading-none"
                              >{{ DISABLED_MODEL_LABEL }}</span
                            >
                          </div>
                          <p
                            v-if="res.path"
                            class="text-[9px] text-gray-500 truncate font-mono leading-tight"
                          >
                            {{ res.path }}
                          </p>
                          <p class="text-[9px] text-gray-400 truncate font-mono">
                            {{ res.description || res.id }}
                          </p>
                        </div>
                        <!-- 智能体卡片：只有已勾选（已授权）的智能体才值得配「功能限定」，
                             没分配就不必配；角标 = 该智能体上已禁用的工具/技能条目数 -->
                        <button
                          v-if="activeResTab === 'agents' && (permissionData as any).agents.includes(res.id)"
                          type="button"
                          class="shrink-0 self-center ml-1 px-2 py-1 rounded-lg border text-[10px] font-bold whitespace-nowrap"
                          :class="
                            agentRestrictionCount(res.id) > 0
                              ? 'border-red-200 bg-red-50 text-red-600 hover:bg-red-100'
                              : 'border-gray-200 bg-white text-gray-600 hover:bg-gray-50'
                          "
                          title="只在该智能体里禁用选定的工具 / MCP 工具 / 技能"
                          @click.stop.prevent="openAgentRestriction(res)"
                        >
                          功能限定
                          <span
                            v-if="agentRestrictionCount(res.id) > 0"
                            class="ml-1 inline-block min-w-[1.1rem] text-center px-1 rounded-full bg-red-600 text-white text-[9px] leading-4"
                            >{{ agentRestrictionCount(res.id) }}</span
                          >
                        </button>
                      </label>
                      </template>
                    </div>
                  </div>
                  <div
                    v-if="activeResTab !== 'forbidden_configs'"
                    class="flex justify-between items-center mt-2 text-[10px] text-gray-500"
                  >
                    <!-- 口径与页签徽标一致：直配 + 角色/全员已有 = 这个用户实际能用的条数 -->
                    <span v-if="currentAssetCounts.inherited > 0">
                      已勾选
                      <b class="text-primary">{{ currentAssetCounts.total }}</b>
                      <span class="ml-1 text-gray-400">
                        （直配
                        <b class="text-primary">{{ currentAssetCounts.direct }}</b>
                        ·
                        <span class="text-primary"
                          >角色/全员已有 {{ currentAssetCounts.inherited }}，只读</span
                        >）
                      </span>
                    </span>
                    <span v-else
                      >已勾选:
                      <b class="text-primary">{{
                        (permissionData as any)[activeResTab].length
                      }}</b></span
                    >
                    <button
                      @click="toggleSelectAll"
                      class="font-bold text-primary hover:underline px-2 py-1 disabled:cursor-not-allowed disabled:text-gray-300 disabled:no-underline"
                      :disabled="selectableResources.length === 0"
                      :title="
                        selectableResources.length === 0
                          ? '当前筛选下没有可直配的项：切回「全部」再操作'
                          : currentAssetCounts.inherited > 0
                            ? '角色/全员已有的项只读，全选不会把它们写成用户直配'
                            : undefined
                      "
                    >
                      {{
                        isAllSelected
                          ? currentAssetCounts.inherited > 0
                            ? "清空本页直配"
                            : "全部取消"
                          : currentAssetCounts.inherited > 0
                            ? "本页全选（不含角色/全员已有）"
                            : "本页全选"
                      }}
                    </button>
                  </div>
                </div>

                <!-- UI Content -->
                <div
                  v-else
                  class="flex-1 overflow-y-auto bg-gray-50 p-2 sm:p-4 rounded-lg border border-gray-200"
                >
                  <div class="space-y-3">
                    <!-- 汇总条：一眼看出「直配 + 角色授予」的总量与来源构成 -->
                    <div
                      class="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-gray-200 bg-white px-3 py-2 text-[11px] text-gray-500"
                    >
                      <span>
                        已授予
                        <b class="text-gray-800">{{ grantedMenuCount }}</b> 个菜单 ·
                        <b class="text-gray-800">{{ grantedElementCount }}</b> 个功能点
                      </span>
                      <span
                        v-if="inheritedMenus.length || inheritedElements.length"
                        class="inline-flex items-center gap-1"
                      >
                        <span class="rounded-full bg-slate-200 px-1.5 py-0.5 text-[9px] font-bold text-slate-600">角色</span>
                        其中角色授予
                        <b class="text-slate-600">{{ inheritedMenus.length }}</b> 个菜单 /
                        <b class="text-slate-600">{{ inheritedElements.length }}</b> 个功能点
                      </span>
                      <span v-else class="text-gray-400">当前角色未额外授予页面权限</span>
                    </div>

                    <MenuAccessTree
                      :tree="permissionTree"
                      :menus="permissionData.menus"
                      :elements="permissionData.elements"
                      :inherited-menus="inheritedMenus"
                      :inherited-elements="inheritedElements"
                      :disabled="!permissionsLoaded"
                      @toggle-menu="toggleTreeItem"
                      @toggle-element="toggleTreeItem"
                      @toggle-menu-descendants="toggleMenuDescendants"
                      @inherited-blocked="onInheritedBlocked"
                    />
                  </div>
                </div>
              </div>
            </div>

            <!-- QUOTA TAB -->
            <div v-show="activeTab === 'quota'" class="space-y-4 py-2">
              <QuotaPolicyPanel
                v-if="editingUserId"
                scope-type="user"
                :scope-id="editingUserId"
                show-effective
              />
            </div>
          </div>

          <div
            class="mt-4 sm:mt-6 flex flex-col sm:flex-row sm:items-center justify-end gap-2 pt-4 border-t border-gray-200"
          >
            <p
              v-if="activeTab === 'quota'"
              class="order-3 sm:order-1 sm:mr-auto text-xs text-gray-400"
            >
              额度请在上方点击「保存额度」，与用户信息分开保存
            </p>
            <button
              @click="closeDialogs"
              class="order-2 sm:order-2 px-4 py-2.5 border border-gray-300 rounded-lg hover:bg-gray-50 text-sm font-medium"
            >
              {{ activeTab === 'quota' ? '关闭' : '取消' }}
            </button>
            <button
              v-if="!createdApiKey && activeTab !== 'quota'"
              @click="saveUser"
              :disabled="submitting"
              class="order-1 sm:order-3 px-4 py-2.5 bg-primary text-white rounded-lg hover:bg-primary-dark disabled:opacity-50 text-sm font-bold shadow-md shadow-primary/10"
            >
              {{ showEditDialog ? "保存更新" : "立即创建用户" }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- 智能体级功能限定：用户 × 单个智能体 × 工具/MCP工具/技能（与全局禁用取并集） -->
    <AgentRestrictionDialog
      v-model="showAgentRestrictionDialog"
      kind="user"
      :scope-id="editingUserId"
      :agent-id="agentRestrictionTargetId"
      :agent-label="agentRestrictionTargetLabel"
      @saved="onAgentRestrictionSaved"
    />

    <!-- 知识库访问审批：申请人是同事，审批人是库归属人 -->
    <Teleport to="body">
      <div
        v-if="showAccessReviews"
        class="fixed inset-0 z-[9990] flex items-center justify-center bg-black bg-opacity-50"
        @click.self="showAccessReviews = false"
      >
        <div class="flex w-full max-w-2xl flex-col rounded-lg bg-white p-4 shadow-xl sm:p-6">
          <div class="mb-3 flex items-center justify-between">
            <h2 class="text-lg font-bold text-gray-900">资源访问审核</h2>
            <button type="button" class="text-sm text-gray-400 hover:text-gray-600" @click="showAccessReviews = false">关闭</button>
          </div>
          <p class="mb-2 text-xs leading-relaxed text-gray-500">
            知识库与数据集的申请都在这里处理。通过后会直接给对方加上只读访问授权；驳回建议写清原因，对方在「个人中心 → 我的申请」里能看到。
          </p>

          <div class="mb-2 flex items-center gap-1.5 text-[11px]">
            <button
              v-for="option in resourceTypeOptions"
              :key="option.key"
              type="button"
              class="rounded-full border px-2.5 py-1 font-semibold transition-colors"
              :class="resourceTypeFilter === option.key ? 'border-primary bg-primary/5 text-primary' : 'border-gray-200 text-gray-500 hover:border-gray-300'"
              @click="resourceTypeFilter = option.key"
            >{{ option.label }}</button>
          </div>

          <div class="mb-3 flex items-center gap-1 rounded-lg bg-gray-100 p-1 text-xs font-semibold">
            <button
              type="button"
              class="flex-1 rounded-md px-3 py-1.5 transition-all"
              :class="accessReviewTab === 'pending' ? 'bg-white text-gray-800 shadow-sm' : 'text-gray-500 hover:text-gray-700'"
              @click="switchAccessReviewTab('pending')"
            >待审批<span v-if="pendingReviewCount" class="ml-1 text-red-500">{{ pendingReviewCount }}</span></button>
            <button
              type="button"
              class="flex-1 rounded-md px-3 py-1.5 transition-all"
              :class="accessReviewTab === 'reviews' ? 'bg-white text-gray-800 shadow-sm' : 'text-gray-500 hover:text-gray-700'"
              @click="switchAccessReviewTab('reviews')"
            >已处理</button>
          </div>

          <template v-if="accessReviewTab === 'pending'">
          <div v-if="accessReviewsLoading" class="py-10 text-center text-sm text-gray-400">加载中…</div>
          <div v-else-if="!accessReviews.length" class="rounded-xl border border-dashed border-gray-200 py-10 text-center text-sm text-gray-400">
            没有待审批的申请
          </div>
          <ul v-else class="max-h-[55vh] space-y-2 overflow-y-auto pr-1">
            <li
              v-for="item in accessReviews"
              :key="item.id"
              class="rounded-xl border p-3"
              :class="highlightRequestId === item.id ? 'border-primary bg-primary/5 ring-1 ring-primary/30' : 'border-gray-200'"
            >
              <div class="flex items-start justify-between gap-2">
                <div class="min-w-0">
                  <div class="flex flex-wrap items-center gap-2">
                    <p class="truncate text-sm font-semibold text-gray-900">
                      {{ item.resource_name || item.resource_id }}
                    </p>
                    <span
                      class="shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold"
                      :class="item.resource_type === 'dataset' ? 'bg-primary/5 text-primary' : 'bg-violet-50 text-violet-600 dark:bg-violet-900/30 dark:text-violet-300'"
                    >{{ item.resource_type === 'dataset' ? '知识库' : '数据集' }}</span>
                    <span
                      v-if="item.visibility"
                      class="shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold"
                      :class="item.visibility === 'public' ? 'bg-primary/5 text-primary' : 'bg-violet-50 text-violet-600 dark:bg-violet-900/30 dark:text-violet-300'"
                    >{{ item.visibility === 'public' ? '授权可见' : item.visibility === 'team' ? 'TEAM 级' : '私有' }}</span>
                    <span
                      v-if="item.resource_exists === false"
                      class="shrink-0 rounded bg-red-50 px-1.5 py-0.5 text-[10px] font-semibold text-red-600"
                    >资源已删除</span>
                    <span
                      v-else-if="item.resource_enabled === false"
                      class="shrink-0 rounded bg-amber-50 px-1.5 py-0.5 text-[10px] font-semibold text-amber-600"
                    >已停用</span>
                  </div>
                  <p class="mt-0.5 text-xs text-gray-500">
                    申请人：<span class="font-medium text-gray-700">{{ item.applicant_user_name || item.applicant_user_id }}</span>
                    · {{ String(item.created_at || '').replace('T', ' ').slice(0, 16) }}
                  </p>
                  <!-- 审批要有依据：这几个数决定「批了对方能用到什么」 -->
                  <div class="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-gray-400">
                    <template v-if="item.resource_type === 'dataset'">
                      <span
                        :title="item.doc_stats_at
                          ? `文档数来自 ${item.doc_stats_at} 的健康巡检快照；点「刷新」可按需查引擎实时值`
                          : '点「刷新」可按需从知识库引擎获取实时文档数'"
                      >{{ item.doc_count === null || item.doc_count === undefined ? '文档数未知' : `${item.doc_count} 个文档` }}</span>
                      <span v-if="item.owner" class="truncate">归属 {{ item.owner }}</span>
                    </template>
                    <template v-else>
                      <span>{{ item.table_count ?? 0 }} 张表</span>
                      <span>{{ item.metric_count ?? 0 }} 个指标</span>
                      <span v-if="item.quality_score !== null && item.quality_score !== undefined">质量分 {{ item.quality_score }}</span>
                      <span v-if="item.data_source" class="truncate">数据源 {{ item.data_source }}</span>
                    </template>
                  </div>
                  <p v-if="item.reason" class="mt-1.5 rounded-lg bg-gray-50 px-2 py-1.5 text-xs leading-relaxed text-gray-600">理由：{{ item.reason }}</p>
                </div>
              </div>
              <div class="mt-2 flex flex-col gap-2 sm:flex-row sm:items-center">
                <input
                  v-model="reviewComments[item.id]"
                  type="text"
                  maxlength="2000"
                  placeholder="审批意见（驳回时建议填写）"
                  class="min-w-0 flex-1 rounded-lg border border-gray-300 px-2.5 py-1.5 text-xs"
                />
                <div class="flex gap-2">
                  <button
                    type="button"
                    class="rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                    :disabled="reviewingRequestId === item.id"
                    @click="decideAccessReview(item, true)"
                  >通过</button>
                  <button
                    type="button"
                    class="rounded-lg border border-red-200 px-3 py-1.5 text-xs font-semibold text-red-600 hover:bg-red-50 disabled:opacity-50"
                    :disabled="reviewingRequestId === item.id"
                    @click="decideAccessReview(item, false)"
                  >驳回</button>
                </div>
              </div>
            </li>
          </ul>
          </template>

          <template v-else>
            <div v-if="reviewedLoading" class="py-10 text-center text-sm text-gray-400">加载中…</div>
            <div v-else-if="!reviewedRequests.length" class="rounded-xl border border-dashed border-gray-200 py-10 text-center text-sm text-gray-400">
              还没有审批记录
            </div>
            <ul v-else class="max-h-[55vh] space-y-2 overflow-y-auto pr-1">
              <li v-for="item in reviewedRequests" :key="`reviewed-${item.id}`" class="rounded-xl border border-gray-200 p-3">
                <div class="flex items-start justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <div class="flex flex-wrap items-center gap-2">
                      <p class="truncate text-sm font-semibold text-gray-900">{{ item.resource_name || item.resource_id }}</p>
                      <span
                        class="shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold"
                        :class="item.resource_type === 'dataset' ? 'bg-primary/5 text-primary' : 'bg-violet-50 text-violet-600 dark:bg-violet-900/30 dark:text-violet-300'"
                      >{{ item.resource_type === 'dataset' ? '知识库' : '数据集' }}</span>
                    </div>
                    <p class="mt-0.5 text-xs text-gray-500">
                      申请人：<span class="font-medium text-gray-700">{{ item.applicant_user_name || item.applicant_user_id }}</span>
                      <span v-if="item.reviewer_user_name"> · 审批人 {{ item.reviewer_user_name }}</span>
                    </p>
                    <p v-if="item.reason" class="mt-1.5 rounded-lg bg-gray-50 px-2 py-1.5 text-xs leading-relaxed text-gray-600">申请理由：{{ item.reason }}</p>
                    <p v-if="item.review_comment" class="mt-1 text-xs leading-relaxed" :class="item.status === 'rejected' ? 'text-red-500' : 'text-gray-500'">
                      审批意见：{{ item.review_comment }}
                    </p>
                    <p class="mt-1.5 text-[11px] text-gray-400">
                      {{ String(item.reviewed_at || item.created_at || '').replace('T', ' ').slice(0, 16) }}
                    </p>
                  </div>
                  <span
                    class="shrink-0 text-[11px] font-semibold"
                    :class="item.status === 'approved' ? 'text-emerald-600' : 'text-red-500'"
                  >{{ item.status === 'approved' ? '已通过' : '已驳回' }}</span>
                </div>
              </li>
            </ul>
          </template>

          <div class="mt-3 flex items-center gap-3 border-t pt-2">
            <button
              type="button"
              class="text-xs text-primary hover:underline disabled:opacity-50"
              :disabled="accessReviewTab === 'pending' ? accessReviewsLoading : reviewedLoading"
              title="重新读取，并按当前页的库定向查询引擎侧文档数"
              @click="accessReviewTab === 'pending' ? fetchAccessReviews(false, true) : fetchReviewedRequests(false, true)"
            >刷新</button>
            <button
              v-if="accessReviewTab === 'pending'
                ? accessReviews.length < accessReviewTotal
                : reviewedRequests.length < reviewedTotal"
              type="button"
              class="text-xs text-primary hover:underline disabled:opacity-50"
              :disabled="accessReviewTab === 'pending' ? accessReviewsLoading : reviewedLoading"
              @click="accessReviewTab === 'pending' ? fetchAccessReviews(true) : fetchReviewedRequests(true)"
            >加载更多</button>
            <span class="text-xs text-gray-500">
              <!-- 加载中不要显示 0：tab 上写着有 6 条待审批，底部却说「共 0 条」会让人以为数据丢了 -->
              <template v-if="accessReviewTab === 'pending'">
                共 {{ accessReviewsLoading && !accessReviews.length ? '—' : accessReviewTotal }} 条待审批，已显示
                {{ accessReviews.length }} 条
              </template>
              <template v-else>
                共 {{ reviewedLoading && !reviewedRequests.length ? '—' : reviewedTotal }} 条审批记录，已显示
                {{ reviewedRequests.length }} 条
              </template>
            </span>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- View API Key Dialog -->
    <Teleport to="body">
      <div
        v-if="showViewKeyDialog"
        class="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-[9990]"
        @click.self="closeViewKeyDialog"
      >
        <div class="bg-white rounded-lg p-6 w-full max-w-lg shadow-xl">
          <h2
            class="text-xl font-bold mb-4 flex items-center gap-2 text-primary"
          >
            <KeyIcon class="w-6 h-6" /> 查看 API Key
          </h2>
          <div class="bg-primary/5 border border-primary/10 rounded-lg p-4 mb-6">
            <div v-if="loadingViewKey" class="text-center py-4 text-gray-500">
              加载中...
            </div>
            <div v-else-if="viewedApiKey" class="flex items-center gap-2">
              <input
                type="text"
                :value="viewedApiKey"
                readonly
                class="flex-1 px-3 py-2 border border-gray-300 rounded bg-white text-xs font-mono read-only:bg-gray-100"
              />
              <button
                @click="copyViewedApiKey"
                class="px-3 py-2 bg-primary text-white rounded hover:bg-primary-dark"
              >
                复制
              </button>
            </div>
          </div>
          <div class="flex justify-end">
            <button
              @click="closeViewKeyDialog"
              class="px-4 py-2 border border-gray-300 rounded-lg hover:bg-gray-50"
            >
              关闭
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- Batch Status Confirmation -->
    <Teleport to="body">
      <div
        v-if="showBatchStatusDialog"
        class="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-[9990]"
        @click.self="closeBatchStatusDialog"
      >
        <div class="bg-white rounded-lg p-6 w-full max-w-lg shadow-xl text-center">
          <div
            class="p-3 rounded-full inline-block mb-4"
            :class="
              batchStatusTarget === 0
                ? 'bg-red-100 text-red-600'
                : 'bg-emerald-100 text-emerald-600'
            "
          >
            <svg
              v-if="batchStatusTarget === 0"
              class="w-8 h-8"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
            >
              <path
                stroke-linecap="round"
                stroke-linejoin="round"
                stroke-width="2"
                d="M18.364 18.364A9 9 0 005.636 5.636m12.728 12.728A9 9 0 015.636 5.636m12.728 12.728L5.636 5.636"
              />
            </svg>
            <svg v-else class="w-8 h-8" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path
                stroke-linecap="round"
                stroke-linejoin="round"
                stroke-width="2"
                d="M9 12.75L11.25 15 15 9.75M21 12a9 9 0 11-18 0 9 9 0 0118 0z"
              />
            </svg>
          </div>
          <h2 class="text-xl font-bold mb-2 text-gray-900">
            {{ batchStatusTarget === 0 ? "确认批量禁用" : "确认批量启用" }}
          </h2>
          <p class="text-gray-500 mb-2">
            将对
            <strong class="text-gray-900">{{ selectedUserIds.length }}</strong>
            个用户执行「{{ batchStatusTarget === 0 ? "禁用" : "启用" }}」。
          </p>
          <p
            v-if="batchStatusTarget === 0"
            class="text-xs text-red-500 bg-red-50 border border-red-100 rounded-lg px-3 py-2 mb-6 text-left"
          >
            禁用后这些用户将<strong>无法登录系统</strong>，已登录的会话会被立即踢出。请确认无误后再继续。
          </p>
          <p v-else class="text-xs text-gray-400 mb-6">
            启用后这些用户可正常登录系统，权限按原有配置恢复。
          </p>
          <div class="flex justify-center gap-3">
            <button
              :disabled="batchSubmitting"
              class="px-6 py-2 border border-gray-300 rounded-lg hover:bg-gray-50 font-medium disabled:opacity-50"
              @click="closeBatchStatusDialog"
            >
              取消
            </button>
            <button
              :disabled="batchSubmitting"
              class="px-6 py-2 text-white rounded-lg font-medium disabled:opacity-50"
              :class="
                batchStatusTarget === 0
                  ? 'bg-red-600 hover:bg-red-700'
                  : 'bg-emerald-600 hover:bg-emerald-700'
              "
              @click="submitBatchStatus"
            >
              {{ batchSubmitting ? "处理中..." : batchStatusTarget === 0 ? "确认禁用" : "确认启用" }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- 审核通过确认：可选分配业务角色 -->
    <Teleport to="body">
      <div
        v-if="reviewApproveTarget"
        class="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-[9990] px-4"
        @click.self="closeApproveDialog"
      >
        <div class="bg-white rounded-lg p-6 w-full max-w-lg shadow-xl">
          <h2 class="text-xl font-bold mb-1 text-gray-900">审核通过并启用</h2>
          <p class="text-sm text-gray-500 mb-4">
            将为
            <strong class="text-gray-900">{{ reviewApproveTarget.user_name }}</strong>
            （{{ reviewApproveTarget.real_name || "未设置姓名" }}）启用账号，该用户即可使用账号密码登录。
          </p>

          <div class="mb-5">
            <div class="flex items-center justify-between mb-2">
              <label class="text-xs font-semibold text-gray-600">业务角色（可选）</label>
              <span class="text-[11px] text-gray-400">不选则先不分配，稍后可在角色管理中补充</span>
            </div>

            <div v-if="businessRoles.length === 0" class="rounded-lg border border-gray-200 bg-gray-50 px-3 py-2.5 text-xs text-gray-500">
              无可分配的业务角色（需具备角色管理权限），可直接通过审核。
            </div>

            <div v-else class="max-h-56 overflow-y-auto rounded-lg border border-gray-200 divide-y divide-gray-100">
              <label
                v-for="role in businessRoles"
                :key="role.id"
                class="flex items-center gap-3 px-3 py-2 cursor-pointer hover:bg-gray-50"
              >
                <input
                  type="checkbox"
                  class="h-4 w-4 rounded border-gray-300 text-primary focus:ring-2 focus:ring-primary/30"
                  :value="role.id"
                  v-model="reviewRoleIds"
                />
                <span class="min-w-0">
                  <span class="block text-sm text-gray-800 truncate">{{ role.name }}</span>
                  <span v-if="role.code" class="block text-[10px] text-gray-400 font-mono truncate">{{ role.code }}</span>
                </span>
              </label>
            </div>
          </div>

          <div class="flex justify-end gap-3">
            <button
              type="button"
              :disabled="reviewSubmitting"
              class="px-5 py-2 border border-gray-300 rounded-lg hover:bg-gray-50 font-medium disabled:opacity-50"
              @click="closeApproveDialog"
            >
              取消
            </button>
            <button
              type="button"
              :disabled="reviewSubmitting"
              class="px-5 py-2 text-white rounded-lg font-medium bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50"
              @click="approveUser"
            >
              {{ reviewSubmitting ? "处理中..." : "确认通过并启用" }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- 审核禁用（拒绝）确认 -->
    <Teleport to="body">
      <div
        v-if="reviewRejectTarget"
        class="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-[9990] px-4"
        @click.self="closeRejectDialog"
      >
        <div class="bg-white rounded-lg p-6 w-full max-w-lg shadow-xl text-center">
          <div class="p-3 rounded-full inline-block mb-4 bg-red-100 text-red-600">
            <svg class="w-8 h-8" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M18.364 18.364A9 9 0 005.636 5.636m12.728 12.728A9 9 0 015.636 5.636m12.728 12.728L5.636 5.636" />
            </svg>
          </div>
          <h2 class="text-xl font-bold mb-2 text-gray-900">确认禁用该申请</h2>
          <p class="text-gray-500 mb-2">
            将对
            <strong class="text-gray-900">{{ reviewRejectTarget.user_name }}</strong>
            执行「禁用」。
          </p>
          <p class="text-xs text-red-500 bg-red-50 border border-red-100 rounded-lg px-3 py-2 mb-6 text-left">
            该用户将<strong>无法登录系统</strong>，且账号名<strong>永久占用</strong>——被禁用的账号不会释放账号名，该用户无法用同名账号重新申请。请确认无误后再继续。
          </p>
          <div class="flex justify-center gap-3">
            <button
              type="button"
              :disabled="reviewSubmitting"
              class="px-6 py-2 border border-gray-300 rounded-lg hover:bg-gray-50 font-medium disabled:opacity-50"
              @click="closeRejectDialog"
            >
              取消
            </button>
            <button
              type="button"
              :disabled="reviewSubmitting"
              class="px-6 py-2 text-white rounded-lg font-medium bg-red-600 hover:bg-red-700 disabled:opacity-50"
              @click="rejectUser"
            >
              {{ reviewSubmitting ? "处理中..." : "确认禁用" }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- Delete Confirmation -->
    <Teleport to="body">
      <div
        v-if="showDeleteDialog"
        class="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-[9990]"
        @click.self="showDeleteDialog = false"
      >
        <div
          class="bg-white rounded-lg p-6 w-full max-w-lg shadow-xl text-center"
        >
          <div class="p-3 bg-red-100 rounded-full inline-block mb-4 text-red-600">
            <TrashIcon class="w-8 h-8" />
          </div>
          <h2 class="text-xl font-bold mb-2 text-gray-900">确认删除用户</h2>
          <p class="text-gray-500 mb-6">
            您确定要注销账号 <strong>{{ userToDelete?.user_name }}</strong> 吗？
          </p>
          <div class="flex justify-center gap-3">
            <button
              @click="showDeleteDialog = false"
              class="px-6 py-2 border border-gray-300 rounded-lg hover:bg-gray-50 font-medium"
            >
              取消
            </button>
            <button
              @click="deleteUser"
              class="px-6 py-2 bg-red-600 text-white rounded-lg hover:bg-red-700 font-medium"
            >
              确认删除
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- Set Password Dialog：与部门成员页共用同一组件，等保规则只有一份实现 -->
    <PasswordResetDialog
      v-if="showSetPasswordDialog && userToSetPassword"
      title="设置密码"
      :display-name="userToSetPassword.user_name"
      :submitting="settingPassword"
      @cancel="closeSetPasswordDialog"
      @submit="executeSetPassword"
    />

    <!-- 批量修改密码：同一组件、同一套等保校验，多用户名一起判「不能包含用户名」 -->
    <PasswordResetDialog
      v-if="showBatchPasswordDialog"
      title="批量修改密码"
      :display-name="`${selectedUserIds.length} 个用户`"
      :login-names="selectedLoginNames"
      hint="保存后这些用户的全部登录会话会立即失效；当前登录账号会被自动跳过"
      :submitting="batchSettingPassword"
      @cancel="closeBatchPasswordDialog"
      @submit="executeBatchSetPassword"
    />

    <!-- 批量改密结果：成功数 + 被跳过的自己 + 逐个失败原因 -->
    <Teleport to="body">
      <div
        v-if="showBatchPasswordResultDialog && batchPasswordResult"
        class="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-[9990]"
        @click.self="showBatchPasswordResultDialog = false"
      >
        <div class="bg-white rounded-lg p-6 w-full max-w-lg shadow-xl">
          <h2 class="text-xl font-bold mb-2 text-gray-900">批量修改密码结果</h2>
          <p class="text-sm text-gray-600 mb-3">
            已为
            <strong class="text-emerald-600">{{ batchPasswordResult.updated }}</strong>
            个用户设置新密码<span v-if="batchPasswordResult.skippedSelf">；已跳过当前登录账号</span
            ><span v-if="batchPasswordResult.notFound"
              >；{{ batchPasswordResult.notFound }} 个用户不存在</span
            >。
          </p>
          <div
            v-if="batchPasswordResult.failed.length"
            class="mb-4 rounded-lg border border-amber-200 bg-amber-50 p-3"
          >
            <p class="text-xs font-semibold text-amber-800 mb-1.5">
              以下 {{ batchPasswordResult.failed.length }} 个用户未修改，密码不符合其个人等保校验：
            </p>
            <ul class="space-y-1 text-xs text-amber-700">
              <li v-for="item in batchPasswordResult.failed" :key="item.user_name">
                <strong>{{ item.user_name }}</strong>：{{ item.reason }}
              </li>
            </ul>
            <p class="mt-2 text-[11px] text-amber-600">
              最常见原因是密码里包含了该用户的用户名；换一个密码后勾选这些人重试即可。
            </p>
          </div>
          <div class="flex justify-end">
            <button
              type="button"
              class="rounded-lg bg-primary px-5 py-2 text-sm font-medium text-white hover:bg-primary-dark"
              @click="showBatchPasswordResultDialog = false"
            >
              知道了
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- 批量重置密码确认：随机密码直发邮箱，明文不在这里出现 -->
    <Teleport to="body">
      <div
        v-if="showBatchResetDialog"
        class="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-[9990]"
        @click.self="closeBatchResetDialog"
      >
        <div class="bg-white rounded-lg p-6 w-full max-w-lg shadow-xl text-center">
          <div class="p-3 rounded-full inline-block mb-4 bg-amber-100 text-amber-600">
            <svg class="w-8 h-8" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path
                stroke-linecap="round"
                stroke-linejoin="round"
                stroke-width="2"
                d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z"
              />
            </svg>
          </div>
          <h2 class="text-xl font-bold mb-2 text-gray-900">确认批量重置密码</h2>
          <p class="text-gray-500 mb-2">
            将为
            <strong class="text-gray-900">{{ selectedUserIds.length }}</strong>
            个用户生成<strong>随机密码</strong>并发送到各自邮箱。
          </p>
          <p class="text-xs text-gray-500 bg-gray-50 border border-gray-100 rounded-lg px-3 py-2 mb-3 text-left">
            密码不会显示在这个页面上——只有用户本人在邮箱里能看到。未填写邮箱的用户会被直接跳过。
          </p>
          <p class="text-xs text-red-500 bg-red-50 border border-red-100 rounded-lg px-3 py-2 mb-6 text-left">
            重置后这些用户的<strong>原密码立即失效</strong>，已登录会话会被踢出，需用邮件里的新密码重新登录。
          </p>
          <div class="flex justify-center gap-3">
            <button
              :disabled="batchResetting"
              class="px-6 py-2 border border-gray-300 rounded-lg hover:bg-gray-50 font-medium disabled:opacity-50"
              @click="closeBatchResetDialog"
            >
              取消
            </button>
            <button
              :disabled="batchResetting"
              class="px-6 py-2 text-white rounded-lg font-medium bg-amber-600 hover:bg-amber-700 disabled:opacity-50"
              @click="executeBatchReset"
            >
              {{ batchResetting ? "发送中..." : "确认重置" }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- 批量重置结果：成功数 + 无邮箱被跳过的人 + 逐个失败原因 -->
    <Teleport to="body">
      <div
        v-if="showBatchResetResultDialog && batchResetResult"
        class="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-[9990]"
        @click.self="showBatchResetResultDialog = false"
      >
        <div class="bg-white rounded-lg p-6 w-full max-w-lg shadow-xl">
          <h2 class="text-xl font-bold mb-2 text-gray-900">批量重置密码结果</h2>
          <p class="text-sm text-gray-600 mb-3">
            已重置
            <strong class="text-emerald-600">{{ batchResetResult.reset }}</strong>
            个用户，新密码已发送到各自邮箱<span v-if="batchResetResult.skippedSelf"
              >；已跳过当前登录账号</span
            ><span v-if="batchResetResult.notFound"
              >；{{ batchResetResult.notFound }} 个用户不存在</span
            >。
          </p>
          <div
            v-if="batchResetResult.skippedNoEmail.length"
            class="mb-3 rounded-lg border border-gray-200 bg-gray-50 p-3"
          >
            <p class="text-xs font-semibold text-gray-700 mb-1.5">
              以下 {{ batchResetResult.skippedNoEmail.length }} 个用户未填邮箱，已跳过：
            </p>
            <p class="text-xs text-gray-600 break-all">
              {{ batchResetResult.skippedNoEmail.map((item) => item.user_name).join("、") }}
            </p>
            <p class="mt-1.5 text-[11px] text-gray-500">
              补上邮箱后可再次勾选他们重置，或改用「批量修改密码」统一设置。
            </p>
          </div>
          <div
            v-if="batchResetResult.failed.length"
            class="mb-4 rounded-lg border border-amber-200 bg-amber-50 p-3"
          >
            <p class="text-xs font-semibold text-amber-800 mb-1.5">
              以下 {{ batchResetResult.failed.length }} 个用户未完成重置：
            </p>
            <ul class="space-y-1 text-xs text-amber-700">
              <li v-for="item in batchResetResult.failed" :key="item.user_name">
                <strong>{{ item.user_name }}</strong>：{{ item.reason }}
              </li>
            </ul>
            <p class="mt-2 text-[11px] text-amber-600">
              发信失败的用户密码保持原样，修正邮件服务后可重试；其余失败请按原因处理。
            </p>
          </div>
          <div class="flex justify-end">
            <button
              type="button"
              class="rounded-lg bg-primary px-5 py-2 text-sm font-medium text-white hover:bg-primary-dark"
              @click="showBatchResetResultDialog = false"
            >
              知道了
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- Regenerate Key Dialog -->
    <Teleport to="body">
      <div
        v-if="showRegenerateDialog"
        class="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-[9990]"
        @click.self="closeRegenerateDialog"
      >
        <div
          class="bg-white rounded-lg p-6 w-full max-w-lg shadow-xl text-center"
        >
          <h2 class="text-xl font-bold mb-4 text-amber-600">重置 API Key</h2>
          <div v-if="!regeneratedApiKey" class="space-y-4">
            <p class="text-gray-600">
              确定要重置用户
              <strong>{{ userToRegenerate?.user_name }}</strong>
              的密钥吗？旧密钥将立即失效。
            </p>
            <div class="flex justify-center gap-3">
              <button
                @click="closeRegenerateDialog"
                class="px-6 py-2 border border-gray-300 rounded-lg hover:bg-gray-50"
              >
                取消
              </button>
              <button
                @click="executeRegenerateApiKey"
                class="px-6 py-2 bg-amber-600 text-white rounded-lg hover:bg-amber-700 font-medium"
              >
                确认重置
              </button>
            </div>
          </div>
          <div v-else class="space-y-4">
            <p class="text-sm font-bold text-green-600">新密钥生成成功！</p>
            <div class="flex items-center gap-2">
              <code
                class="flex-1 bg-gray-50 p-2 rounded border text-xs break-all font-mono select-all"
                >{{ regeneratedApiKey }}</code
              >
              <button
                @click="copyRegeneratedApiKey"
                class="px-3 py-1.5 bg-green-600 text-white rounded text-xs"
              >
                复制
              </button>
            </div>
            <button
              @click="closeRegenerateDialog"
              class="w-full py-2 bg-gray-900 text-white rounded font-bold"
            >
              已保存，关闭
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- Disable 2FA Dialog -->
    <Teleport to="body">
      <div
        v-if="showDisable2FADialog"
        class="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-[9990]"
        @click.self="closeDisable2FADialog"
      >
        <div
          class="bg-white rounded-xl p-6 w-full max-w-lg shadow-2xl text-center"
        >
          <div class="w-12 h-12 bg-rose-50 text-rose-600 rounded-full flex items-center justify-center mx-auto mb-3">
            <svg class="w-6 h-6" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 11V7a4 4 0 118 0m-4 8v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2z" />
            </svg>
          </div>
          <h2 class="text-lg font-bold mb-2 text-gray-900">关闭两步验证 (2FA)</h2>
          <p class="text-sm text-gray-600 leading-relaxed mb-6">
            确定要为用户
            <strong class="text-gray-900 font-semibold">{{ userToDisable2FA?.user_name }}</strong>
            强制关闭两步验证吗？<br />
            <span class="text-xs text-gray-400 mt-1 block">关闭后该用户将不再需要动态验证码，恢复为仅凭账号密码登录。</span>
          </p>
          <div class="flex justify-center gap-3">
            <button
              type="button"
              @click="closeDisable2FADialog"
              :disabled="disabling2FA"
              class="px-5 py-2 border border-gray-300 rounded-lg hover:bg-gray-50 text-sm font-medium text-gray-700 disabled:opacity-50"
            >
              取消
            </button>
            <button
              type="button"
              @click="executeDisable2FA"
              :disabled="disabling2FA"
              class="px-5 py-2 bg-rose-600 text-white rounded-lg hover:bg-rose-700 text-sm font-medium transition-colors inline-flex items-center gap-1.5 disabled:opacity-50"
            >
              <span v-if="disabling2FA" class="animate-spin w-4 h-4 border-2 border-white border-t-transparent rounded-full"></span>
              <span>{{ disabling2FA ? '关闭中...' : '确认关闭' }}</span>
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- SSO Sync Modal -->
    <Teleport to="body">
      <div
        v-if="showSsoModal"
        class="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-[9990]"
        @click.self="showSsoModal = false"
      >
        <div
          class="bg-white rounded-lg shadow-2xl flex flex-col transition-all"
          :class="isMobile ? 'w-full h-full rounded-none' : 'w-[800px] max-h-[85vh]'"
        >
          <!-- Modal Header -->
          <div class="px-6 py-4 border-b border-gray-100 flex justify-between items-center">
            <div>
              <h2 class="text-xl font-bold text-gray-900 flex items-center gap-2">
                <UserGroupIcon class="w-6 h-6 text-primary" />
                同步 SSO 用户
              </h2>
              <p class="text-xs text-gray-400 mt-0.5">从 Laplace SSO 中心同步用户，默认分配“普通用户”身份。</p>
            </div>
            <button @click="showSsoModal = false" class="p-2 hover:bg-gray-100 rounded-full transition-colors">
              <svg class="w-5 h-5 text-gray-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>

          <!-- Modal Toolbar -->
          <div class="px-6 py-3 bg-gray-50 flex flex-col sm:flex-row gap-3 items-center">
            <div class="relative flex-1 w-full">
              <input
                v-model="ssoSearchQuery"
                type="search"
                placeholder="搜索用户名、姓名或部门..."
                class="w-full pl-9 pr-4 py-2 border border-gray-200 rounded-lg text-sm focus:ring-2 focus:ring-primary transition-all"
              />
              <svg class="absolute left-3 top-2.5 w-4 h-4 text-gray-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
              </svg>
            </div>
            <div class="flex items-center gap-4">
              <label class="flex items-center gap-2 cursor-pointer group">
                <input
                  type="checkbox"
                  v-model="hideSynced"
                  class="h-4 w-4 text-primary rounded border-gray-300 focus:ring-primary"
                />
                <span class="text-xs font-bold text-gray-500 group-hover:text-gray-700 transition-colors">隐藏已同步</span>
              </label>
              <div class="text-[11px] text-gray-400 whitespace-nowrap border-l border-gray-200 pl-4">
                已选 <span class="text-primary font-bold">{{ selectedSsoUsernames.length }}</span> 人
              </div>
            </div>
          </div>

          <!-- Modal Content -->
          <div class="flex-1 overflow-y-auto p-0 min-h-[300px]">
            <div v-if="loadingSso" class="h-64 flex flex-col items-center justify-center text-gray-500">
              <div class="w-8 h-8 border-4 border-primary border-t-transparent rounded-full animate-spin"></div>
              <p class="mt-4 text-sm font-medium">正在获取 SSO 数据...</p>
            </div>

            <div v-else-if="filteredSsoUsers.length === 0" class="h-64 flex flex-col items-center justify-center text-gray-400">
              <svg class="w-12 h-12 opacity-20 mb-2" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0zm6 3a2 2 0 11-4 0 2 2 0 014 0zM7 10a2 2 0 11-4 0 2 2 0 014 0z" />
              </svg>
              <p class="text-sm">未找到匹配的用户</p>
            </div>

            <table v-else class="min-w-full divide-y divide-gray-100">
              <thead class="bg-gray-50 sticky top-0 z-10">
                <tr>
                  <th class="px-6 py-3 text-left w-10">
                    <input
                      type="checkbox"
                      :checked="isAllSsoSelected"
                      @change="toggleSsoSelectAll"
                      class="h-4 w-4 text-primary rounded border-gray-300 focus:ring-primary"
                    />
                  </th>
                  <th class="px-4 py-3 text-left text-[11px] font-bold text-gray-400 uppercase tracking-wider">用户名/姓名</th>
                  <th class="px-4 py-3 text-left text-[11px] font-bold text-gray-400 uppercase tracking-wider">部门/职位</th>
                  <th class="px-4 py-3 text-right text-[11px] font-bold text-gray-400 uppercase tracking-wider">状态</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-gray-100">
                <tr
                  v-for="user in filteredSsoUsers"
                  :key="user.code"
                  class="hover:bg-primary/5 transition-colors"
                  :class="user.is_synced ? 'opacity-50 grayscale-[0.5]' : 'cursor-pointer'"
                  @click="!user.is_synced && (selectedSsoUsernames.includes(user.code) ? selectedSsoUsernames = selectedSsoUsernames.filter(c => c !== user.code) : selectedSsoUsernames.push(user.code))"
                >
                  <td class="px-6 py-3" @click.stop>
                    <input
                      v-if="!user.is_synced"
                      type="checkbox"
                      :value="user.code"
                      v-model="selectedSsoUsernames"
                      class="h-4 w-4 text-primary rounded border-gray-300 focus:ring-primary"
                    />
                  </td>
                  <td class="px-4 py-3">
                    <div class="flex flex-col">
                      <span class="text-sm font-bold text-gray-900">{{ user.name }}</span>
                      <span class="text-[10px] font-mono text-gray-400 uppercase tracking-tight">{{ user.code }}</span>
                    </div>
                  </td>
                  <td class="px-4 py-3">
                    <div class="flex flex-col max-w-[200px] overflow-hidden">
                      <span class="text-[11px] text-gray-600 truncate">{{ user.department || '-' }}</span>
                      <span class="text-[10px] text-gray-400 truncate">{{ user.position || '-' }}</span>
                    </div>
                  </td>
                  <td class="px-4 py-3 text-right">
                    <span
                      v-if="user.is_synced"
                      class="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-bold bg-gray-100 text-gray-400 border border-gray-200"
                    >
                      已同步
                    </span>
                    <span
                      v-else
                      class="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-bold bg-green-100 text-green-700 border border-green-200"
                    >
                      待同步
                    </span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <!-- Modal Footer -->
          <div class="px-6 py-4 border-t border-gray-100 flex justify-end gap-3 bg-gray-50 rounded-b-lg">
            <button
              @click="showSsoModal = false"
              class="px-6 py-2 border border-gray-300 rounded-lg hover:bg-gray-100 text-sm font-medium transition-all"
            >
              关闭
            </button>
            <button
              @click="executeSsoSync"
              :disabled="selectedSsoUsernames.length === 0 || syncingSso"
              class="px-8 py-2 bg-primary text-white rounded-lg hover:bg-primary-dark disabled:opacity-50 disabled:cursor-not-allowed text-sm font-bold shadow-lg shadow-primary/10 flex items-center gap-2"
            >
              <span v-if="syncingSso" class="w-4 h-4 border-2 border-white border-t-transparent rounded-full animate-spin"></span>
              立即同步选中的 {{ selectedSsoUsernames.length }} 个用户
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- SSO Sync Confirmation Modal -->
    <Teleport to="body">
      <div
        v-if="showSsoConfirmModal"
        class="fixed inset-0 bg-black bg-opacity-60 flex items-center justify-center z-[9995]"
        @click.self="showSsoConfirmModal = false"
      >
        <div class="bg-white rounded-xl shadow-2xl w-full max-w-lg overflow-hidden animate-fade-in-up">
          <div class="px-6 py-4 border-b border-gray-100 bg-gray-50/50">
            <h3 class="text-lg font-bold text-gray-900 flex items-center gap-2">
              <UserGroupIcon class="w-5 h-5 text-primary" />
              确认同步配置
            </h3>
          </div>

          <div class="p-6 space-y-5">
            <div class="bg-primary/5 p-4 rounded-lg border border-primary/10">
              <p class="text-sm text-primary-dark font-bold mb-1">已选择 {{ selectedSsoUsernames.length }} 个用户</p>
              <div class="flex flex-wrap gap-1 mt-2">
                <span v-for="uname in selectedSsoUsernames.slice(0, 10)" :key="uname" class="text-[10px] bg-white px-2 py-0.5 rounded border border-primary/20 text-primary font-mono">{{ uname }}</span>
                <span v-if="selectedSsoUsernames.length > 10" class="text-[10px] text-gray-400 self-center">...及其他 {{ selectedSsoUsernames.length - 10 }} 人</span>
              </div>
            </div>

            <!-- Role Assignment -->
            <div class="space-y-4">
              <div>
                <label class="block text-xs font-bold text-gray-400 uppercase mb-2 tracking-widest">分配系统身份</label>
                <select
                  v-model="ssoSyncRole"
                  class="w-full border border-gray-200 rounded-lg px-4 py-2 text-sm focus:ring-2 focus:ring-primary transition-all outline-none"
                >
                  <option value="user">普通用户 (User)</option>
                  <option value="admin">管理员 (Admin)</option>
                </select>
              </div>

              <div>
                <div class="flex justify-between items-center mb-2">
                  <label class="block text-xs font-bold text-gray-400 uppercase tracking-widest">分配业务角色</label>
                  <span class="text-[10px] text-gray-400">可选</span>
                </div>
                <div class="border border-gray-100 rounded-lg p-3 max-h-48 overflow-y-auto bg-gray-50/30 grid grid-cols-1 gap-2">
                  <label
                    v-for="role in businessRoles"
                    :key="role.id"
                    class="flex items-center space-x-2 text-sm cursor-pointer hover:bg-white p-2 rounded transition-colors"
                    :class="ssoSyncRoleIds.includes(role.id) ? 'bg-white shadow-sm ring-1 ring-primary/20' : ''"
                  >
                    <input
                      type="checkbox"
                      :value="role.id"
                      v-model="ssoSyncRoleIds"
                      class="h-4 w-4 rounded text-primary focus:ring-primary"
                    />
                    <span class="text-xs font-bold" :class="ssoSyncRoleIds.includes(role.id) ? 'text-primary' : 'text-gray-600'">{{ role.name }}</span>
                  </label>
                </div>
              </div>
            </div>
          </div>

          <div class="px-6 py-4 bg-gray-50 border-t border-gray-100 flex justify-end gap-3">
            <button
              @click="showSsoConfirmModal = false"
              class="px-6 py-2 text-gray-500 hover:text-gray-700 font-medium text-sm"
            >
              返回调整
            </button>
            <button
              @click="confirmExecuteSsoSync"
              :disabled="syncingSso"
              class="px-8 py-2 bg-primary text-white rounded-lg hover:bg-primary-dark disabled:opacity-50 text-sm font-bold shadow-lg shadow-primary/30 flex items-center gap-2 transition-all transform hover:-translate-y-0.5"
            >
              <span v-if="syncingSso" class="w-4 h-4 border-2 border-white border-t-transparent rounded-full animate-spin"></span>
              确认同步入库
            </button>
          </div>
        </div>
      </div>
    </Teleport>
  </div>

  <!-- System Default Quota Modal -->
  <Teleport to="body">
    <div
      v-if="showSystemQuotaModal"
      class="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-[9990] p-4"
      @click.self="showSystemQuotaModal = false"
    >
      <div class="bg-white rounded-2xl shadow-2xl w-full max-w-lg max-h-[90vh] overflow-y-auto p-6">
        <div class="flex items-center justify-between mb-4">
          <div>
            <h2 class="text-xl font-bold text-gray-900">系统默认额度</h2>
            <p class="text-xs text-gray-500 mt-1">未配置用户/角色策略时的全局月 Token 上限</p>
          </div>
          <button
            @click="showSystemQuotaModal = false"
            class="p-2 text-gray-400 hover:text-gray-600 rounded-lg hover:bg-gray-100"
          >
            <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>
        <QuotaPolicyPanel scope-type="system" />
        <div class="mt-6 flex justify-end pt-4 border-t border-gray-100">
          <button
            type="button"
            @click="showSystemQuotaModal = false"
            class="px-4 py-2.5 border border-gray-300 rounded-lg hover:bg-gray-50 text-sm font-medium"
          >
            关闭
          </button>
        </div>
      </div>
    </div>
  </Teleport>

  <ThirdPartyUserSyncDrawer
    :visible="showThirdPartyDrawer"
    @close="showThirdPartyDrawer = false"
    @synced="onThirdPartySynced"
  />

  <LdapUserSyncDrawer
    :visible="showLdapDrawer"
    @close="showLdapDrawer = false"
    @synced="fetchUsers"
  />

  <UserImportDialog
    :visible="showImportDialog"
    @close="showImportDialog = false"
    @imported="fetchUsers"
  />
</template>

<script setup lang="ts">
import { ref, onMounted, computed, onUnmounted, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import axios from "../utils/axios";
import LoginLogPanel from "../components/LoginLogPanel.vue";
import LdapUserSyncDrawer from "../components/LdapUserSyncDrawer.vue";
import { maskEmail } from "../utils/maskEmail";
import { modelApi } from "../api/model";
import {
  shouldShowModelSearch,
  groupPermissionModels,
} from "../utils/modelSelect";
import { persistUserInfo } from "../utils/userSession";
import { useToast } from "../composables/useToast";
import { useBranding } from "../composables/useBranding";
import { useUser } from "../composables/useUser";
import { getMenuDescendantIds, type PermissionNode } from "../constants/permissions";
import { filterBusinessRoles, summarizeSelectedRoles } from "../utils/roleFilter";
import { copyToClipboard } from "../utils/clipboard";
import {
  extraDataJsonToPairs,
  isExtraDataJsonObject,
  pairsToExtraDataJson,
  type ExtraDataPair,
} from "../utils/userExtraData";
import Switch from "../components/Switch.vue";
import ForbiddenResourceTabs from "../components/system/ForbiddenResourceTabs.vue";
import AgentRestrictionDialog from "../components/system/AgentRestrictionDialog.vue";
import { parseForbiddenCommands } from "../utils/forbiddenCommands";
import { countForbiddenResourceBadge } from "../utils/forbiddenResourceBadge";
import {
  agentRestrictionCacheKey,
  agentRestrictionCountsPath,
  countAgentRestrictionBadge,
  type AgentRestrictionLists,
} from "../utils/agentRestrictions";
import { writeAgentRestriction } from "../utils/agentRestrictionCache";
import {
  peekForbiddenCatalog,
  subscribeForbiddenCatalog,
  type ForbiddenCatalogSnapshot,
} from "../utils/forbiddenCatalogCache";
import {
  applyAssetSelectAll,
  applyMenuCascadeToggle,
  applyElementToggle,
  applyMenuEntryToggle,
  buildUserPermissionPayload,
  countAssetGrants,
  emptyInheritedAssets,
  emptyPermissionLists,
  isInheritedAssetId,
  resolveUserPermissionEditState,
  type AssetListKey,
  type InheritedAssets,
  type InheritedForbiddenLists,
  type MenuCascadeMode,
} from "../utils/permissionLists";
import { extractApiErrorDetail } from "../utils/apiErrorDetail";
import MenuAccessTree from "../components/user/MenuAccessTree.vue";
import RoleList from "../components/RoleList.vue";
import ThirdPartyUserSyncDrawer from "../components/ThirdPartyUserSyncDrawer.vue";
import UserImportDialog from "../components/user/UserImportDialog.vue";
import DepartmentPicker from "../components/department/DepartmentPicker.vue";
// 与部门成员页共用同一个密码弹窗：等保规则说明与实时合规指标只有一份实现
import PasswordResetDialog from "../components/PasswordResetDialog.vue";
import QuotaPolicyPanel from "../components/admin/QuotaPolicyPanel.vue";
import {
  KeyIcon,
  ArrowPathIcon,
  ArrowUpTrayIcon,
  PencilSquareIcon,
  TrashIcon,
  PlusIcon,
  UserGroupIcon,
  LockClosedIcon,
  ChevronDownIcon,
  EllipsisHorizontalIcon,
  ChartBarIcon,
  FunnelIcon,
} from "@heroicons/vue/24/outline";

const { showToast } = useToast();
const { branding } = useBranding();
const { hasPermission, isAdmin } = useUser();

const canEditUser = computed(() => hasPermission("element:user:edit"));

/**
 * 视图切换器的 tabs。
 *
 * 「登录日志」要求 element:user:edit（后端 /login-logs 与 /login-logs/stats
 * 都按这个权限校验）。只有查看权限的账号点进去只会看到「没有登录记录」，
 * 与真正的「没有记录」无法区分 —— 干脆不展示。
 */
const userViewTabs = computed(() => {
  const tabs = [
    { id: "list", label: "用户列表" },
    { id: "review", label: "注册待审核" },
    { id: "wechat", label: "微信绑定" },
  ];
  if (canEditUser.value) tabs.push({ id: "logs", label: "登录日志" });
  return tabs;
});
const canViewUserKey = computed(() => hasPermission("element:user:view_key"));
const canResetUserKey = computed(() => hasPermission("element:user:reset_key"));
const canDeleteUser = computed(() => hasPermission("element:user:delete"));
// 「更多」里的每一项（同步 SSO / 同步第三方 / 批量导入 / 系统默认额度）都要编辑权限，
// 所以面板本身也只看 canEditUser：否则没有编辑权限的人会看到一个点开全空的「更多」。
const showMoreMenuPanel = computed(() => canEditUser.value);
const hasRowMoreActions = computed(
  () => canEditUser.value || canResetUserKey.value || canDeleteUser.value,
);
const hasRowMoreActionsFor = (user: any) =>
  canEditUser.value ||
  canResetUserKey.value ||
  (canDeleteUser.value && user?.user_name !== "admin");
const hasAnyRowAction = computed(
  () => canEditUser.value || canViewUserKey.value || hasRowMoreActions.value,
);

const windowWidth = ref(window.innerWidth);
const isMobile = computed(() => windowWidth.value < 768);
const handleResize = () => {
  windowWidth.value = window.innerWidth;
};

onMounted(() => {
  window.addEventListener("resize", handleResize);
  document.addEventListener("click", closeMenus);
});
onUnmounted(() => {
  window.removeEventListener("resize", handleResize);
  document.removeEventListener("click", closeMenus);
});

// State
const ssoEnabled = ref(false);
const showSsoSync = computed(
  () => ssoEnabled.value && !branding.value.hide_login_sso
);
const users = ref<any[]>([]);
const businessRoles = ref<any[]>([]);
/**
 * 业务角色是否加载失败。
 *
 * 角色列表走独立的 `/api/portal/roles`（需要「角色管理」查看权限）。失败时如果只
 * `console.error`，界面就是一个空网格——看起来像「系统里没有这个角色」，而实际上
 * 可能只是这一次请求没成功（用户反馈过：角色管理里明明有 default，编辑用户却搜不到）。
 */
const roleListError = ref(false);
const roleListErrorStatus = ref<number | null>(null);
const loading = ref(false);
const total = ref(0);
const page = ref(1);
const size = ref(15);
const totalPages = ref(0);

// --- 待审核视图 ---
// 数据源与主列表同一个接口（GET /users?status=2），只是换成卡片渲染并收起无关操作。
// 不复用主表格：批量勾选、API Key、角色编辑、2FA 徽标对「待审核」全是噪音。
const activeView = ref<"list" | "review" | "wechat" | "logs">("list");
const showLdapDrawer = ref(false);
const ldapSyncAvailable = ref(false);

/**
 * 两侧同步状态：菜单里标出「哪个同步真的会自己跑」。
 *
 * 原先要知道有没有开定时，得点开抽屉翻到「定时同步」那一段；
 * 菜单上直接显示周期，扫一眼就知道。
 */
interface SyncStateBrief {
  state: 'disabled' | 'manual' | 'scheduled'
  schedule: string
  schedule_label: string
  next_run_at: string | null
}
const syncStatuses = ref<Record<'ldap' | 'third_party', SyncStateBrief> | null>(null)

async function loadSyncStatuses() {
  if (!canEditUser.value) return
  try {
    const res = await axios.get('/api/portal/management/sync-statuses')
    syncStatuses.value = res.data?.data || null
  } catch {
    // 拿不到就不显示标志，不影响菜单本身
    syncStatuses.value = null
  }
}
const pendingCount = ref(0);
const reviewApproveTarget = ref<any>(null);
const reviewRejectTarget = ref<any>(null);
const reviewRoleIds = ref<number[]>([]);
const reviewSubmitting = ref(false);
// 行内按钮的 loading 态；后端没有「单条审核」接口，用 id 标记正在处理的那一条
const reviewSubmittingId = ref<number | null>(null);
// 审核结果发信反馈：记录「最近一次发信失败」的用户（userId -> 审核结果 approved），
// 只有这些用户才显示「重发通知邮件」入口；审核成功且邮件已发出不入表。
const mailFailedUsers = ref<Record<number, boolean>>({});
const resendingMailId = ref<number | null>(null);

// 重发时 approved 必须取该用户的实际审核结果：启用=true，禁用=false
const reviewApprovedFor = (user: any): boolean => {
  if (!user) return false;
  const recorded = mailFailedUsers.value[user.id];
  if (recorded === true || recorded === false) return recorded;
  return user.status === 1;
};
const canResendReviewMail = (user: any): boolean =>
  Boolean(user) && (user.id in mailFailedUsers.value);

// 审核响应带 email_sent / email_error：不能把「审核成功但邮件没发出去」当成一切正常
const reportReviewMailResult = (
  data: any,
  fallbackMessage: string,
  failedMessage: string,
  userId: number,
  approved: boolean
) => {
  const next = { ...mailFailedUsers.value };
  if (data?.email_sent === true) {
    delete next[userId];
    mailFailedUsers.value = next;
    showToast(`${fallbackMessage}，通知邮件已发送`, "success");
  } else if (data?.email_sent === false) {
    next[userId] = approved;
    mailFailedUsers.value = next;
    showToast(`${failedMessage}：${data?.email_error || "未知原因"}`, "warning");
  } else {
    // 后端未返回发信字段（旧版本）时保持原有提示
    showToast(fallbackMessage, "success");
  }
};

const resendReviewMail = async (userId: number, approved: boolean) => {
  if (!userId) return;
  resendingMailId.value = userId;
  try {
    const { data } = await axios.post(
      `/api/portal/management/users/${userId}/notify-review-mail`,
      { approved }
    );
    if (data?.ok) {
      const next = { ...mailFailedUsers.value };
      delete next[userId];
      mailFailedUsers.value = next;
    }
    showToast(data?.message || (data?.ok ? "通知邮件已重发" : "重发失败"), data?.ok ? "success" : "error");
  } catch (e: any) {
    showToast(`重发失败: ${e.response?.data?.detail || e.message}`, "error");
  } finally {
    resendingMailId.value = null;
  }
};

const fetchPendingCount = async () => {
  try {
    const res = await axios.get("/api/portal/management/users/pending-count");
    pendingCount.value = Number(res.data?.count || 0);
  } catch (e) {
    console.error(e);
    pendingCount.value = 0;
  }
};

const switchView = async (view: "list" | "review" | "wechat" | "logs") => {
  if (activeView.value === view) return;
  activeView.value = view;
  closeMenus();
  clearSelection();
  page.value = 1;
  if (view === "review") {
    // 待审核视图固定按 status=2 拉取；离开时还原，避免污染主列表筛选
    statusFilter.value = "2";
    await Promise.all([fetchUsers(), fetchPendingCount()]);
  } else if (view === "logs") {
    // 登录日志面板自己管理数据加载，这里只清掉主列表的筛选态
    statusFilter.value = "";
  } else if (view === "wechat") {
    // 同样要还原 statusFilter，否则会把 status=2 带到绑定视图
    statusFilter.value = "";
    bindingPage.value = 1;
    await fetchBindings();
  } else {
    statusFilter.value = "";
    await fetchUsers();
  }
};

const openApproveDialog = async (user: any) => {
  reviewRejectTarget.value = null;
  reviewRoleIds.value = [];
  reviewApproveTarget.value = user;
  // 角色列表可能在进入页面时因缺少 menu:system:roles 而没加载到；
  // 拿不到就降级为「纯通过」，不阻塞审核动作。
  if (businessRoles.value.length === 0) {
    await fetchBusinessRoles();
  }
};

const closeApproveDialog = () => {
  reviewApproveTarget.value = null;
  reviewRoleIds.value = [];
};

const openRejectDialog = (user: any) => {
  reviewApproveTarget.value = null;
  reviewRejectTarget.value = user;
};

const closeRejectDialog = () => {
  reviewRejectTarget.value = null;
};

const approveUser = async () => {
  const target = reviewApproveTarget.value;
  if (!target) return;
  reviewSubmitting.value = true;
  reviewSubmittingId.value = target.id;
  try {
    const { data } = await axios.patch(
      `/api/portal/management/users/${target.id}/status`,
      {
        status: 1,
        role_ids: reviewRoleIds.value,
      }
    );
    reportReviewMailResult(
      data,
      `已启用账号 ${target.user_name}`,
      `已启用账号 ${target.user_name}，但通知邮件未发送`,
      target.id,
      true
    );
    closeApproveDialog();
    await Promise.all([fetchUsers(), fetchPendingCount()]);
  } catch (e: any) {
    showToast(e.response?.data?.detail || "审核失败，请重试", "error");
  } finally {
    reviewSubmitting.value = false;
    reviewSubmittingId.value = null;
  }
};

const rejectUser = async () => {
  const target = reviewRejectTarget.value;
  if (!target) return;
  reviewSubmitting.value = true;
  reviewSubmittingId.value = target.id;
  try {
    const { data } = await axios.patch(
      `/api/portal/management/users/${target.id}/status`,
      {
        status: 0,
      }
    );
    reportReviewMailResult(
      data,
      `已禁用账号 ${target.user_name}`,
      `已禁用账号 ${target.user_name}，但通知邮件未发送`,
      target.id,
      false
    );
    closeRejectDialog();
    await Promise.all([fetchUsers(), fetchPendingCount()]);
  } catch (e: any) {
    showToast(e.response?.data?.detail || "操作失败，请重试", "error");
  } finally {
    reviewSubmitting.value = false;
    reviewSubmittingId.value = null;
  }
};

// Filters
const searchQuery = ref("");

// ---------- 资源访问审核（知识库 + 数据集）----------
// 审批人统一为管理员：知识库原本允许「库归属人」审批，但归属人未必有用户管理
// 菜单权限，入口放在这里反而进不来；两类资源分开审批也会让「统一审核」名不副实。
// 后端对该接口做了管理员校验，前端这里只是入口。
const showAccessReviews = ref(false);
/** 站内消息带 ?request=<id> 进来时高亮那一条，否则一屏 20 条要自己找 */
const highlightRequestId = ref<number | null>(null);
const accessReviews = ref<any[]>([]);
const accessReviewsLoading = ref(false);
const accessReviewTotal = ref(0);
const reviewComments = ref<Record<number, string>>({});
const reviewingRequestId = ref<number | null>(null);
const pendingReviewCount = ref(0);
/** 待审批 / 已处理：审批完的记录不该凭空消失，否则只看得见待办、看不见做过什么 */
const accessReviewTab = ref<"pending" | "reviews">("pending");
const reviewedRequests = ref<any[]>([]);
const reviewedLoading = ref(false);
/** 已处理记录可能有成百上千条，一次只取一页，底部按需加载 */
const reviewedTotal = ref(0);
const reviewedPage = ref(1);
const reviewedSize = 20;
const accessReviewPage = ref(1);
const accessReviewSize = 20;
/** 上一次成功拉待审批的时间戳：角标与弹窗共用同一份数据，30s 内不重复请求 */
const accessReviewsFetchedAt = ref(0);
/** 类型筛选：两类申请的审批人相同，但一次只想看其中一类 */
const resourceTypeFilter = ref<"all" | "dataset" | "metadata">("all");
const resourceTypeOptions = [
  { key: "all", label: "全部" },
  { key: "dataset", label: "知识库" },
  { key: "metadata", label: "数据集" },
] as const;

const fetchReviewedRequests = async (append = false, withEngine = false) => {
  if (append && reviewedLoading.value) return;
  reviewedLoading.value = true;
  try {
    const page = append ? reviewedPage.value + 1 : 1;
    const response = await axios.get("/api/portal/access-requests/reviews", {
      params: {
        page,
        size: reviewedSize,
        ...(resourceTypeFilter.value === "all" ? {} : { resource_type: resourceTypeFilter.value }),
        ...(withEngine ? { with_engine: true } : {}),
      },
    });
    const data = response.data?.data || {};
    const items = data.items || [];
    reviewedRequests.value = append ? [...reviewedRequests.value, ...items] : items;
    reviewedTotal.value = data.total || 0;
    reviewedPage.value = page;
  } catch (err: any) {
    showToast(err?.response?.data?.detail || "读取审批记录失败", "error");
  } finally {
    reviewedLoading.value = false;
  }
};

const switchAccessReviewTab = (tab: "pending" | "reviews") => {
  accessReviewTab.value = tab;
  if (tab === "pending") {
    void fetchAccessReviews();
  } else {
    void fetchReviewedRequests();
  }
};

// 切类型时按当前 tab 重拉：在「已处理」页切类型却只刷新待审批，会看到旧数据
watch(resourceTypeFilter, () => {
  if (!showAccessReviews.value) return;
  if (accessReviewTab.value === "pending") {
    void fetchAccessReviews();
  } else {
    void fetchReviewedRequests();
  }
});

const fetchPendingReviewCount = async () => {
  // 角标与审批弹窗读的是同一份待审批数据，没必要为了一个数字再打一次接口：
  // 进页面时就拉一次列表，角标随之更新，点开弹窗直接秒开。
  await fetchAccessReviews(false, false, true);
};

const openAccessReviews = () => {
  // 兜底守卫：入口已按 isAdmin 隐藏，这里再拦一道——将来若有别的调用方
  // （消息、深链、快捷键）打开它，也不至于让非管理员看到一堆 403。
  if (!isAdmin.value) return;
  showAccessReviews.value = true;
  accessReviewTab.value = "pending";
  // 进页面时已经为角标拉过一次（同一个接口同一份数据），刚拉过就直接复用：
  // 否则每次点开弹窗都要再排一次队，接口慢的时候用户会连着看两个转圈。
  // 正在加载中也别插一脚——那次请求回来会自己把列表填上。
  if (!accessReviewsLoading.value && Date.now() - accessReviewsFetchedAt.value > 30_000) {
    void fetchAccessReviews();
  }
};

const fetchAccessReviews = async (
  append = false,
  withEngine = false,
  silent = false,
) => {
  if (append && accessReviewsLoading.value) return;
  accessReviewsLoading.value = true;
  try {
    const page = append ? accessReviewPage.value + 1 : 1;
    const response = await axios.get("/api/portal/access-requests/pending", {
      params: {
        page,
        size: accessReviewSize,
        ...(resourceTypeFilter.value === "all" ? {} : { resource_type: resourceTypeFilter.value }),
        // 只有用户主动「刷新」时才去问引擎（定向查当前页这几个库）；
        // 默认走本地，打开弹窗不能因为引擎抖动而一直转圈。
        ...(withEngine ? { with_engine: true } : {}),
      },
    });
    const data = response.data?.data || {};
    const items = data.items || [];
    accessReviews.value = append ? [...accessReviews.value, ...items] : items;
    accessReviewTotal.value = data.total || 0;
    accessReviewPage.value = page;
    accessReviewsFetchedAt.value = Date.now();
    // 角标只反映「全部」待办：切到「知识库」筛选时 total 变小，不能拿它去改角标
    if (resourceTypeFilter.value === "all") {
      pendingReviewCount.value = accessReviewTotal.value;
    }
  } catch (err: any) {
    if (!silent) {
      showToast(err?.response?.data?.detail || "读取待审批申请失败", "error");
    } else {
      console.error(err);
    }
  } finally {
    accessReviewsLoading.value = false;
  }
};

const decideAccessReview = async (item: any, approve: boolean) => {
  if (reviewingRequestId.value) return;
  // 资源在等待期间被删掉时，批准只会写一条指向不存在资源的授权——后端会拒，
  // 这里提前拦住，免得用户点两下才明白
  if (approve && item.resource_exists === false) {
    showToast("该资源已被删除，无法通过；请驳回并告知申请人", "error");
    return;
  }
  reviewingRequestId.value = item.id;
  try {
    await axios.post(
      `/api/portal/access-requests/${item.id}/${approve ? "approve" : "reject"}`,
      { comment: (reviewComments.value[item.id] || "").trim() || null },
    );
    showToast(
      approve
        ? `已通过，对方现在可以${item.resource_type === "dataset" ? "检索这个知识库" : "查看这个数据集"}`
        : "已驳回",
      "success",
    );
    delete reviewComments.value[item.id];
    await fetchAccessReviews();
  } catch (err: any) {
    showToast(err?.response?.data?.detail || "审批失败", "error");
  } finally {
    reviewingRequestId.value = null;
  }
};
// 角色成员抽屉里的「↗」会带 ?q=<user_name> 跳过来，这里只做搜索预填
const route = useRoute();
const router = useRouter();
const roleFilter = ref("");
const statusFilter = ref("");
// 部门维度筛选：deptFilter 为空表示不限；includeSub 决定是否含子部门
const deptFilter = ref("");
const includeSub = ref(false);
const deptOptions = ref<{ id: number; name: string; depth: number }[]>([]);
const roleSearchQuery = ref("");
const showMoreMenu = ref(false);

// 身份 / 状态 / 部门合并进「筛选」面板：取值与接口参数保持不变
const showFilterPanel = ref(false);
const roleFilterOptions = [
  { value: "", label: "全部" },
  { value: "admin", label: "管理员" },
  { value: "user", label: "普通用户" },
] as const;
// 刻意不提供「待审核」：待审核账号只出现在「待审核」页签，
// 在用户列表里它们的操作按钮都用不了，列出来只会误导
const statusFilterOptions = [
  { value: "", label: "全部" },
  { value: "1", label: "启用" },
  { value: "0", label: "禁用" },
] as const;
const openRowMenuId = ref<number | null>(null);
const openRowMenuUser = ref<any>(null);
const rowMenuStyle = ref<Record<string, string>>({});

const activeFilterCount = computed(
  () =>
    Number(Boolean(roleFilter.value)) +
    Number(Boolean(statusFilter.value)) +
    Number(Boolean(deptFilter.value))
);
const activeFilterChips = computed(() => {
  const chips: { key: "role" | "status" | "dept"; label: string }[] = [];
  if (roleFilter.value) {
    const matched = roleFilterOptions.find((opt) => opt.value === roleFilter.value);
    chips.push({ key: "role", label: `身份：${matched?.label || roleFilter.value}` });
  }
  if (statusFilter.value) {
    const matched = statusFilterOptions.find((opt) => opt.value === statusFilter.value);
    chips.push({ key: "status", label: `状态：${matched?.label || statusFilter.value}` });
  }
  if (deptFilter.value) {
    const dept = deptOptions.value.find((d) => String(d.id) === deptFilter.value);
    const deptLabel = dept?.name || `#${deptFilter.value}`;
    chips.push({
      key: "dept",
      label: includeSub.value ? `部门：${deptLabel}（含子部门）` : `部门：${deptLabel}`,
    });
  }
  return chips;
});
const clearFilterChip = (key: "role" | "status" | "dept") => {
  if (key === "role") roleFilter.value = "";
  else if (key === "status") statusFilter.value = "";
  else if (key === "dept") {
    deptFilter.value = "";
    includeSub.value = false;
  }
  applyFilters();
};
const hasActiveFilters = computed(
  () =>
    Boolean(searchQuery.value.trim()) ||
    Boolean(roleFilter.value) ||
    Boolean(statusFilter.value) ||
    Boolean(deptFilter.value)
);
const isSearchEmpty = computed(
  () => hasActiveFilters.value && users.value.length === 0
);

const closeMenus = () => {
  showMoreMenu.value = false;
  showFilterPanel.value = false;
  openRowMenuId.value = null;
  openRowMenuUser.value = null;
};

// 筛选面板与「更多」菜单互斥，避免两个浮层叠在一起
const toggleFilterPanel = () => {
  showFilterPanel.value = !showFilterPanel.value;
  if (showFilterPanel.value) {
    showMoreMenu.value = false;
    openRowMenuId.value = null;
    openRowMenuUser.value = null;
  }
};
const applyFilters = () => {
  page.value = 1;
  fetchUsers();
};
// 点当前已选项不重复请求；面板保持打开，方便连续调身份 + 状态
const setRoleFilter = (value: string) => {
  if (roleFilter.value === value) return;
  roleFilter.value = value;
  applyFilters();
};
const setStatusFilter = (value: string) => {
  if (statusFilter.value === value) return;
  statusFilter.value = value;
  applyFilters();
};
const toggleRowMenu = (user: any, event?: MouseEvent) => {
  showMoreMenu.value = false;
  showFilterPanel.value = false;
  if (openRowMenuId.value === user.id) {
    openRowMenuId.value = null;
    openRowMenuUser.value = null;
    return;
  }
  const trigger = event?.currentTarget as HTMLElement | undefined;
  if (trigger) {
    const rect = trigger.getBoundingClientRect();
    const menuWidth = 160;
    const extraItems = canEditUser.value && user.two_factor_enabled ? 36 : 0;
    const estimatedHeight = (user.user_name === "admin" ? 88 : 128) + extraItems;
    const gap = 4;
    // 默认贴在按钮下方；仅当下方空间不足时再向上翻
    const spaceBelow = window.innerHeight - rect.bottom - gap;
    const openDown = spaceBelow >= estimatedHeight;
    const top = openDown
      ? rect.bottom + gap
      : Math.max(8, rect.top - estimatedHeight - gap);
    const left = Math.min(
      Math.max(8, rect.right - menuWidth),
      window.innerWidth - menuWidth - 8
    );
    rowMenuStyle.value = {
      top: `${top}px`,
      left: `${left}px`,
    };
  }
  openRowMenuId.value = user.id;
  openRowMenuUser.value = user;
};

// 批量启用 / 禁用：选择态仅对当前页有效，翻页或刷新后清空
const selectedUserIds = ref<number[]>([]);
const showBatchStatusDialog = ref(false);
const batchStatusTarget = ref<0 | 1>(0);
const batchSubmitting = ref(false);
const BATCH_STATUS_MAX_USERS = 200;

// 批量修改密码：复用等保弹窗（PasswordResetDialog），密码由管理员统一输入。
// 「不能包含用户名」要对着**每个**被选中用户判定，所以把用户名一起传下去。
const showBatchPasswordDialog = ref(false);
const batchSettingPassword = ref(false);
const showBatchPasswordResultDialog = ref(false);
const batchPasswordResult = ref<{
  updated: number;
  skippedSelf: number;
  notFound: number;
  failed: { user_id?: number; user_name: string; reason: string }[];
} | null>(null);
const selectedLoginNames = computed(() =>
  users.value
    .filter((u) => selectedUserIds.value.includes(u.id))
    .map((u) => String(u.user_name || ""))
    .filter(Boolean),
);

// 批量重置密码（系统随机生成 + 邮件下发）：按钮可用性只看平台邮件服务是否配置完整。
// 状态由后端 /users/mail-service-status 提供——前端不猜配置项，也不在本地拼 SMTP 判断。
const mailServiceAvailable = ref(false);
const mailServiceReason = ref("");
const showBatchResetDialog = ref(false);
const batchResetting = ref(false);
const showBatchResetResultDialog = ref(false);
const batchResetResult = ref<{
  reset: number;
  skippedSelf: number;
  notFound: number;
  skippedNoEmail: { user_name: string }[];
  failed: { user_name: string; reason: string }[];
} | null>(null);

const isAllPageSelected = computed(
  () =>
    users.value.length > 0 &&
    users.value.every((u) => selectedUserIds.value.includes(u.id)),
);
const isPagePartiallySelected = computed(
  () =>
    users.value.some((u) => selectedUserIds.value.includes(u.id)) &&
    !isAllPageSelected.value,
);

// Dialogs
const showCreateDialog = ref(false);
const showEditDialog = ref(false);
const showDeleteDialog = ref(false);
const showRegenerateDialog = ref(false);
const showSetPasswordDialog = ref(false);
const showDisable2FADialog = ref(false);
const showViewKeyDialog = ref(false);
const showSsoModal = ref(false);
const showThirdPartyDrawer = ref(false);
const showImportDialog = ref(false);
const showSystemQuotaModal = ref(false);
const userToDelete = ref<any>(null);
const userToRegenerate = ref<any>(null);
const userToSetPassword = ref<any>(null);
const userToDisable2FA = ref<any>(null);
const userToViewKey = ref<any>(null);
const loadingViewKey = ref(false);
const settingPassword = ref(false);
const disabling2FA = ref(false);
const viewedApiKey = ref("");

// SSO Sync State
const ssoUsers = ref<any[]>([]);
const loadingSso = ref(false);
const syncingSso = ref(false);
const ssoSearchQuery = ref("");
const selectedSsoUsernames = ref<string[]>([]);
const showSsoConfirmModal = ref(false);
const ssoSyncRole = ref("user");
const ssoSyncRoleIds = ref<number[]>([]);
const hideSynced = ref(true);

const filteredSsoUsers = computed(() => {
  let list = ssoUsers.value;
  if (hideSynced.value) {
    list = list.filter((u) => !u.is_synced);
  }
  if (!ssoSearchQuery.value) return list;
  const q = ssoSearchQuery.value.toLowerCase();
  return list.filter(
    (u) =>
      u.code.toLowerCase().includes(q) ||
      u.name.toLowerCase().includes(q) ||
      (u.department && u.department.toLowerCase().includes(q))
  );
});

const isAllSsoSelected = computed(() => {
  const syncable = filteredSsoUsers.value.filter((u) => !u.is_synced);
  return (
    syncable.length > 0 &&
    syncable.every((u) => selectedSsoUsernames.value.includes(u.code))
  );
});

const openSsoModal = () => {
  showSsoModal.value = true;
  selectedSsoUsernames.value = [];
  ssoSearchQuery.value = "";
  fetchSsoUsers();
};

const fetchSsoUsers = async () => {
  loadingSso.value = true;
  try {
    const res = await axios.get("/api/portal/management/sso-users");
    ssoUsers.value = res.data.items;
  } catch (e) {
    showToast("获取 SSO 用户列表失败", "error");
  } finally {
    loadingSso.value = false;
  }
};

const toggleSsoSelectAll = () => {
  if (isAllSsoSelected.value) {
    selectedSsoUsernames.value = [];
  } else {
    selectedSsoUsernames.value = filteredSsoUsers.value
      .filter((u) => !u.is_synced)
      .map((u) => u.code);
  }
};

const executeSsoSync = () => {
  if (selectedSsoUsernames.value.length === 0) return;
  ssoSyncRole.value = "user";
  ssoSyncRoleIds.value = [];
  showSsoConfirmModal.value = true;
};

const confirmExecuteSsoSync = async () => {
  syncingSso.value = true;
  try {
    const res = await axios.post("/api/portal/management/sso-sync", {
      usernames: selectedSsoUsernames.value,
      role: ssoSyncRole.value,
      role_ids: ssoSyncRoleIds.value,
    });
    showToast(res.data.message || "同步成功", "success");
    showSsoConfirmModal.value = false;
    showSsoModal.value = false;
    fetchUsers();
  } catch (e) {
    showToast("同步失败", "error");
  } finally {
    syncingSso.value = false;
  }
};

// Form
const formData = ref({
  user_name: "",
  real_name: "",
  email: "",
  role: "user",
  // 部门归属走独立的 PUT /users/{id}/departments（整集保存）；
  // 部门代码 / 组织路径由后端按主部门派生，前端不再直接编辑
  dept_ids: [] as number[],
  primary_dept_id: null as number | null,
  extra_data: "",
  role_ids: [] as number[],
  remark: "",
});

// Extra Data Tabs and Pairs
const extraDataTab = ref<"visual" | "json">("visual");
const extraDataPairs = ref<ExtraDataPair[]>([]);

const addExtraDataPair = () => {
  extraDataPairs.value.push({ key: "", value: "" });
};

const removeExtraDataPair = (index: number) => {
  extraDataPairs.value.splice(index, 1);
};

// Syncing functions
// 值一律按字符串写回：第三方同步写入的雪花 ID 走 Number() 会被改写精度
// （"116573125898872954882" → 116573125898872960000），详见 utils/userExtraData.ts
const syncPairsToExtraData = () => {
  formData.value.extra_data = pairsToExtraDataJson(extraDataPairs.value);
};

const syncExtraDataToPairs = () => {
  const raw = formData.value.extra_data;
  // JSON 手写模式下写坏了：保留可视化面板里已有的键值对，等用户改好再同步，
  // 否则一按标签就会把面板清空，看着像数据丢了。
  if (raw && String(raw).trim() && !isExtraDataJsonObject(raw)) {
    console.warn("extra_data 不是合法的 JSON 对象，暂不同步到可视化面板");
    return;
  }
  extraDataPairs.value = extraDataJsonToPairs(raw);
};

const handleExtraDataTabChange = (tab: "visual" | "json") => {
  if (tab === "json" && extraDataTab.value === "visual") {
    syncPairsToExtraData();
  } else if (tab === "visual" && extraDataTab.value === "json") {
    syncExtraDataToPairs();
  }
  extraDataTab.value = tab;
};
const editingUserId = ref<number | null>(null);
const submitting = ref(false);
const error = ref("");
const createdApiKey = ref("");
const regeneratedApiKey = ref("");

// Permission State
const activeTab = ref<"info" | "permissions" | "quota">("info");
const activePermissionSubTab = ref<"assets" | "ui">("assets");
const resourceTypes = ["agents", "datasets", "metadata", "apis", "models", "forbidden_configs"] as const;
type ResourceTab = (typeof resourceTypes)[number];
type AssignableResourceType = Exclude<ResourceTab, "forbidden_configs">;
const activeResTab = ref<ResourceTab>("agents");

const resourceConfig: Record<
  (typeof resourceTypes)[number],
  { label: string; color: string; tabActive: string; tabTextActive: string; icon: string }
> = {
  agents: { label: "智能体", color: "blue", tabActive: "text-primary border-primary bg-primary/5", tabTextActive: "text-primary", icon: `<svg fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9.75 17L9 20l-1 1h8l-1-1-.75-3M3 13h18M5 17h14a2 2 0 002-2V5a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z" /></svg>` },
  datasets: { label: "知识库", color: "green", tabActive: "text-emerald-600 border-emerald-600 bg-emerald-50", tabTextActive: "text-emerald-600", icon: `<svg fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.253m0-13C13.168 5.477 14.754 5 16.5 5c1.747 0 3.332.477 4.5 1.253v13C19.832 18.477 18.247 18 16.5 18c-1.746 0-3.332.477-4.5 1.253" /></svg>` },
  metadata: { label: "数据集", color: "orange", tabActive: "text-amber-600 border-amber-600 bg-amber-50", tabTextActive: "text-amber-600", icon: `<svg fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 7v10c0 2.21 3.582 4 8 4s8-1.79 8-4V7M4 7c0 2.21 3.582 4 8 4s8-1.79 8-4M4 7c0-2.21 3.582-4 8-4s8 1.79 8 4m0 5c0 2.21-3.582 4-8 4s-8-1.79-8-4" /></svg>` },
  apis: { label: "外部API", color: "sky", tabActive: "text-sky-600 border-sky-600 bg-sky-50", tabTextActive: "text-sky-600", icon: `<svg fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10 20l4-16m4 4l4 4-4 4M6 16l-4-4 4-4" /></svg>` },
  models: { label: "可用模型", color: "teal", tabActive: "text-teal-600 border-teal-600 bg-teal-50", tabTextActive: "text-teal-600", icon: `<svg fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8.25 3v1.5M4.5 8.25H3m18 0h-1.5M4.5 12H3m18 0h-1.5m-15 3.75H3m18 0h-1.5M8.25 19.5V21M12 3v1.5m0 15V21m3.75-18v1.5m0 15V21m-9-1.5h10.5a2.25 2.25 0 002.25-2.25V6.75a2.25 2.25 0 00-2.25-2.25H6.75A2.25 2.25 0 004.5 6.75v10.5a2.25 2.25 0 002.25 2.25zm.75-12h9v9h-9v-9z" /></svg>` },
  forbidden_configs: { label: "禁用资源", color: "red", tabActive: "text-rose-600 border-rose-600 bg-rose-50", tabTextActive: "text-rose-600", icon: `<svg fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M18.364 18.364A9 9 0 005.636 5.636m12.728 12.728A9 9 0 015.636 5.636m12.728 12.728L5.636 5.636" /></svg>` },
}

const loadingResources = ref(false);
const allResources = ref<{
  agents: any[];
  datasets: any[];
  metadata: any[];
  apis: any[];
  models: any[];
}>({ agents: [], datasets: [], metadata: [], apis: [], models: [] });
const permissionData = ref<{
  agents: string[];
  datasets: string[];
  metadata: string[];
  apis: string[];
  menus: string[];
  elements: string[];
  forbidden_tools: string[];
  forbidden_commands: string[];
  forbidden_skills: string[];
  models: string[];
}>({
  agents: [],
  datasets: [],
  metadata: [],
  apis: [],
  menus: [],
  elements: [],
  forbidden_tools: [],
  forbidden_commands: [],
  forbidden_skills: [],
  models: [],
});

const forbiddenCommandsText = ref("");

/**
 * 角色来源的禁用项（只读）：`permissions`（用户 ∪ 角色）里有、`direct_permissions` 里没有的
 * 部分。它们只用于展示——payload 只由 permissionData（直配缓冲）构建，所以这里没有回写通道。
 * 旧后端不返回 `direct_permissions` 时这里恒为空，全部按直配处理（见 permissionLists.ts）。
 */
const inheritedForbidden = ref<InheritedForbiddenLists>({
  forbidden_tools: [],
  forbidden_commands: [],
  forbidden_skills: [],
});

/**
 * 角色授予的菜单 / 功能点（只读）：并集里有、直配里没有的部分。
 *
 * 这是「编辑用户时看不出角色已给了哪些页面」的修法：后端已同时返回并集与直配，
 * 差集在这里算，树里以灰勾 + 「角色」徽标呈现，永不进入 PUT payload。
 */
const inheritedMenus = ref<string[]>([]);
const inheritedElements = ref<string[]>([]);

/**
 * 角色 / 全员基线授予的**数据资产**（智能体 / 知识库 / 数据集 / 外部 API / 可用模型）。
 *
 * 这五类资源是「卡片勾选」形态，没有权限树可以挂灰勾：此前只回显直配，角色已给的资源
 * 在页面上完全不出现，管理员会以为「没配过」再手动勾一遍——而后端对这五类**不**剔除
 * 角色派生项，勾完就变成用户直配，角色侧之后取消授权时该用户仍保留。
 * 这里存「并集 − 直配」，界面以「勾上 + 禁用 + 角色/全员已有」呈现，永不进 payload。
 */
const inheritedAssets = ref<InheritedAssets>(emptyInheritedAssets());

/**
 * 顶部筛选（「全部 / 仅直配 / 仅角色已有」）。
 *
 * 声明刻意放在 `resetPermissionBuffers` **之前**：关闭弹窗 / 切换用户时要在那里复位，
 * 否则上一个用户的「仅角色已有」会留到下一个用户身上——若新用户没有角色授予项，
 * 汇总条与筛选按钮整块不渲染，列表却被过滤成空，管理员既看不到资源也无从切回「全部」。
 */
type AssetScopeFilter = "all" | "direct" | "inherited";
const assetScopeFilter = ref<AssetScopeFilter>("all");

/** 汇总条：直配与角色来源不重叠（后者是差集），直接相加即去重后的授予总数。 */
const grantedMenuCount = computed(
  () => permissionData.value.menus.length + inheritedMenus.value.length,
);
const grantedElementCount = computed(
  () => permissionData.value.elements.length + inheritedElements.value.length,
);

/** 只读区展示用：按「工具 / 命令 / 技能」三行渲染，没有内容不占位。 */
const inheritedForbiddenRows = computed(() =>
  [
    {
      key: "forbidden_tools",
      label: "禁用工具",
      items: inheritedForbidden.value.forbidden_tools,
    },
    {
      key: "forbidden_commands",
      label: "禁用命令关键字",
      items: inheritedForbidden.value.forbidden_commands,
    },
    {
      key: "forbidden_skills",
      label: "禁用技能",
      items: inheritedForbidden.value.forbidden_skills,
    },
  ].filter((row) => (row.items || []).length > 0),
);

/**
 * 禁用目录快照（工具 / 技能候选），只用于徽标计数：要判断"哪些选中项属于同一个别名组"
 * 就必须有目录。这里只订阅共享缓存，不额外发请求——目录由 ForbiddenToolCatalog 统一加载，
 * 一页里的两个实例共享同一次请求（见 utils/forbiddenCatalogCache.ts）。
 */
const forbiddenCatalogSnapshot = ref<ForbiddenCatalogSnapshot>({
  candidates: [],
  skillCandidates: [],
});
const syncForbiddenCatalogSnapshot = () => {
  const snapshot = peekForbiddenCatalog();
  if (snapshot) forbiddenCatalogSnapshot.value = snapshot;
};
let unsubscribeForbiddenCatalog: (() => void) | null = null;

// F8：徽标计数需要候选目录（判断哪些选中项属于同一个别名组），目录由 ForbiddenToolCatalog
// 加载，这里只订阅共享缓存；卸载必须退订，否则回调会一直持有本页状态。
onMounted(() => {
  syncForbiddenCatalogSnapshot();
  unsubscribeForbiddenCatalog = subscribeForbiddenCatalog(syncForbiddenCatalogSnapshot);
});
onUnmounted(() => {
  unsubscribeForbiddenCatalog?.();
  unsubscribeForbiddenCatalog = null;
});

/** 某一类资产的直配 / 继承 / 合计：页签徽标与底部统计共用同一口径。 */
const inheritedAssetCounts = (type: AssetListKey) =>
  countAssetGrants(
    (permissionData.value as any)[type],
    (inheritedAssets.value as any)[type],
  );

/**
 * tab 徽标口径：
 *   - 禁用资源 = 工具条目数 + 命令条目数 + 技能条目数（用户视角，一个别名组算 1），
 *     这一格是**黑名单**计数，与下面的白名单口径无关，不要混进来；
 *   - 其余 tab = **直配 + 角色/全员已有**，即「这个用户实际能用到几项」。
 *
 * 只算直配时，一个全靠角色授权的用户在页签上显示 0，管理员会以为他没有任何资源，
 * 于是手动再勾一遍 —— 而这五类资产后端不剔除角色派生项，勾完就固化成用户直配。
 */
const resourceTabCount = (type: string) =>
  type === "forbidden_configs"
    ? countForbiddenResourceBadge({
        forbiddenTools: permissionData.value.forbidden_tools,
        toolCandidates: forbiddenCatalogSnapshot.value.candidates,
        forbiddenCommandsText: forbiddenCommandsText.value,
        forbiddenSkills: permissionData.value.forbidden_skills,
        skillCandidates: forbiddenCatalogSnapshot.value.skillCandidates,
      })
    : inheritedAssetCounts(type as AssetListKey).total;

/** 页签徽标里的「其中角色/全员已有」小数字；禁用资源页签恒为 0。 */
const resourceTabInheritedCount = (type: string) =>
  type === "forbidden_configs" ? 0 : inheritedAssetCounts(type as AssetListKey).inherited;

/**
 * 打开对话框时冻结的「真实身份」：权限只对"后端返回的就是普通用户"的账号有意义。
 * 不能用可编辑的 formData.role —— 把管理员改成普通用户时它已经是 user，但权限从未拉过，
 * 于是空的 / 上一个用户残留的 permissionData 会被整表 PUT 出去（越权复制 + 清空黑名单）。
 */
const permissionSubjectRole = ref("");
/** 权限是否已成功加载：没加载成功就禁止提交，否则一次网络抖动会把真实配置整体清掉。 */
const permissionsLoaded = ref(false);
/**
 * 这次回显对应的权限版本（后端按「行数 + 最大 id + 最大 updated_at」算的指纹）。
 * 保存时原样带回：期间若有人在知识库页面给该用户授过权、或有申请被审批通过，
 * 版本会变，后端拒绝这次全量重建返回 409 —— 否则那些新增授权会被静默删掉。
 */
const permissionsVersion = ref("");
/** 权限树来自接口（菜单已入库）；加载失败时禁止提交，避免空树把用户权限清空 */
const permissionTree = ref<PermissionNode[]>([]);

/** 接口节点 → 权限树节点：`permission_code` 是唯一可提交 id，无码节点用 `code`（分组容器） */
const toPermissionNode = (node: any): PermissionNode => ({
  id: node.permission_code || node.code,
  label: node.label,
  children: (node.children || []).map(toPermissionNode),
});

const loadPermissionTree = async () => {
  const response = await axios.get("/api/portal/menus/tree");
  const nodes = response.data?.nodes;
  if (!Array.isArray(nodes) || nodes.length === 0) {
    throw new Error("权限树为空");
  }
  permissionTree.value = nodes.map(toPermissionNode);
};
const permissionsLoadError = ref("");
const canEditPermissions = computed(
  () => showEditDialog.value && permissionSubjectRole.value === "user",
);

/** 清空权限编辑缓冲：打开 / 关闭对话框、以及身份切换时都要调用，杜绝跨用户残留。 */
const resetPermissionBuffers = () => {
  permissionData.value = emptyPermissionLists();
  inheritedForbidden.value = {
    forbidden_tools: [],
    forbidden_commands: [],
    forbidden_skills: [],
  };
  inheritedMenus.value = [];
  inheritedElements.value = [];
  inheritedAssets.value = emptyInheritedAssets();
  // 筛选也要复位：上一个用户选的「仅角色已有」会让下一个用户的列表直接空掉，
  // 而新用户没有继承项时筛选按钮整块不渲染，管理员连切回「全部」的入口都没有。
  assetScopeFilter.value = "all";
  forbiddenCommandsText.value = "";
  permissionsLoaded.value = false;
  permissionsLoadError.value = "";
  // 版本也属于「这个用户」：留着上一个用户的指纹，下一次保存会以错误的基准做校验
  permissionsVersion.value = "";
  // 智能体级「功能限定」的计数与弹框目标也属于**这个用户**：不复位会让上一个用户的
  // 角标残留（获取逻辑对已有键会跳过请求，于是直接显示别人的数字）。
  agentRestrictionCounts.value = {};
  agentRestrictionTarget.value = null;
};

// F3：身份一变就清空缓冲。切到非 user 时尤其重要——保存判定虽然已经基于真实身份，
// 但残留数据留在内存里迟早会被某条新路径写出去。
watch(
  () => formData.value.role,
  (nextRole) => {
    if (nextRole === permissionSubjectRole.value) return;
    resetPermissionBuffers();
    // 权限 tab 会随身份消失：停在权限页的用户要被送回基本信息，
    // 否则两个 tab 内容区的 v-show 同时为 false，弹窗看起来是一片空白。
    if (activeTab.value === "permissions") activeTab.value = "info";
  },
);

/**
 * 智能体级「功能限定」：目标是「该用户 × 单个智能体 × 资源」，与全局禁用取并集。
 *
 * 角标要显示每个**已勾选**智能体上的已禁条目数，而接口按智能体提供，所以只在
 * 「智能体」tab 可见时按需加载，并走 agentRestrictionCache 去重（同一次打开里
 * 同一个智能体只请求一次；保存后由弹框回填，不必再 GET）。
 */
const agentRestrictionTarget = ref<{ id: string; label: string } | null>(null);
const showAgentRestrictionDialog = ref(false);
const agentRestrictionCounts = ref<Record<string, number>>({});
const agentRestrictionTargetId = computed(() => agentRestrictionTarget.value?.id || "");
const agentRestrictionTargetLabel = computed(
  () => agentRestrictionTarget.value?.label || "",
);

const agentRestrictionCacheKeyFor = (agentId: string) =>
  agentRestrictionCacheKey("user", editingUserId.value ?? "", agentId);

const applyAgentRestrictionCount = (agentId: string, lists: AgentRestrictionLists) => {
  agentRestrictionCounts.value = {
    ...agentRestrictionCounts.value,
    [String(agentId)]: countAgentRestrictionBadge(lists),
  };
};

/** 卡片角标：只反映已知的限制数（目录未加载时按去重计数，口径与弹框一致）。 */
const agentRestrictionCount = (agentId: string) =>
  agentRestrictionCounts.value[String(agentId)] || 0;

const openAgentRestriction = (res: any) => {
  agentRestrictionTarget.value = {
    id: String(res?.id ?? ""),
    label: String(res?.platform_name || res?.display_name || res?.name || res?.id || ""),
  };
  showAgentRestrictionDialog.value = true;
};

const onAgentRestrictionSaved = (lists: AgentRestrictionLists) => {
  const agentId = agentRestrictionTarget.value?.id;
  if (agentId) applyAgentRestrictionCount(agentId, lists);
};

/**
 * 已勾选智能体的已禁数量：**一次批量接口**取齐，而不是逐个智能体 GET。
 *
 * 走批量不只是省请求：回填时顺带写进限制缓存，管理员随后打开弹框即命中，不再多打一次。
 * 整批失败时所有卡片角标显示 0，入口仍可用（打开弹框会给出明确报错）。
 */
const loadAgentRestrictionCounts = async () => {
  const userId = editingUserId.value;
  if (!canEditPermissions.value || !userId) return;
  const pending = (permissionData.value.agents || [])
    .map((id: any) => String(id))
    .filter((id: string) => !(id in agentRestrictionCounts.value));
  if (!pending.length) return;
  try {
    const response = await axios.get(
      agentRestrictionCountsPath("user", userId, pending),
    );
    const restrictions = response?.data?.restrictions || {};
    for (const agentId of pending) {
      const lists = writeAgentRestriction(
        agentRestrictionCacheKeyFor(agentId),
        restrictions[agentId] || { forbidden_tools: [], forbidden_skills: [] },
      );
      applyAgentRestrictionCount(agentId, lists);
    }
  } catch (error) {
    console.warn("加载智能体功能限定计数失败", error);
  }
};

// Tree Logic
/**
 * 树的勾选写入：勾菜单只授予入口（解耦，不再级联功能点），功能点直接翻转。
 * 菜单行的「全选 / 清空」走共享级联函数，并跳过角色已授予的子项。
 * 只写直配缓冲；角色来源项没有任何写入通道。
 */
const toggleTreeItem = (itemId: string) => {
  if (itemId.startsWith("menu:")) {
    const result = applyMenuEntryToggle(
      permissionData.value.menus,
      permissionData.value.elements,
      itemId,
      getMenuDescendantIds(permissionTree.value, itemId),
      inheritedMenus.value,
      inheritedElements.value,
    );
    permissionData.value.menus = result.menus;
    permissionData.value.elements = result.elements;
    return;
  }

  // 双重保险：树里已拦截，这里再兜一层，避免别的入口把继承项写成直配。
  if (
    !permissionData.value.elements.includes(itemId) &&
    inheritedElements.value.includes(itemId)
  ) {
    showToast("该权限来自所属角色，需到角色管理调整", "warning");
    return;
  }

  // 勾功能点时补齐它的祖先菜单链：只授功能点不授父菜单是「死权限」——侧栏没入口，
  // 那个功能点永远点不到；取消时不动父菜单（同页可能还有别的功能点要留）。
  const result = applyElementToggle(
    permissionData.value.menus,
    permissionData.value.elements,
    itemId,
    permissionTree.value,
    inheritedMenus.value,
  );
  permissionData.value.menus = result.menus;
  permissionData.value.elements = result.elements;
};

/** 菜单行的「全选 / 清空」：显式级联它的全部后代，不改变入口以外的其他菜单。 */
const toggleMenuDescendants = (menuId: string, mode: MenuCascadeMode) => {
  const result = applyMenuCascadeToggle(
    permissionData.value.menus,
    permissionData.value.elements,
    menuId,
    getMenuDescendantIds(permissionTree.value, menuId),
    mode,
    inheritedMenus.value,
    inheritedElements.value,
  );
  permissionData.value.menus = result.menus;
  permissionData.value.elements = result.elements;
};

/** 树里点到「仅角色来源」的节点：只提示，不修改——直配区不该出现继承项。 */
const onInheritedBlocked = (itemId: string) => {
  void itemId;
  showToast("该权限来自所属角色，需到角色管理调整", "warning");
};

// Computed
const activeAssignableResourceType = computed<AssignableResourceType | null>(() =>
  activeResTab.value === "forbidden_configs" ? null : activeResTab.value,
);

/**
 * 当前页签下「由角色 / 全员基线授予」的资产 id。
 *
 * 徽标文案统一写「角色/全员已有」而非细分来源：`permissions` 是并集、`direct_permissions`
 * 只有直配，两者相减只剩「不是用户自己配的」这层信息。标错来源比不标更难排查，
 * 要精确到角色名需要后端新增按来源拆分的字段。
 */
const inheritedAssetIds = computed<string[]>(() =>
  activeAssignableResourceType.value
    ? (inheritedAssets.value[activeAssignableResourceType.value] as string[]) || []
    : [],
);

/** 该资产是否由角色 / 全员基线授予：卡片要勾上并禁用，且永不写入直配缓冲。 */
const isInheritedAsset = (res: any) =>
  isInheritedAssetId(res?.id, inheritedAssetIds.value);

/** 当前页签的直配 / 继承 / 合计，供顶部汇总条与底部统计使用。 */
const currentAssetCounts = computed(() =>
  activeAssignableResourceType.value
    ? inheritedAssetCounts(activeAssignableResourceType.value)
    : { direct: 0, inherited: 0, total: 0 },
);


/**
 * 该资产是否通过当前筛选（只影响可见性与「全选」的作用范围，不改变任何提交口径）。
 */
const matchesAssetScope = (res: any) => {
  if (assetScopeFilter.value === "all") return true;
  const inherited = isInheritedAsset(res);
  return assetScopeFilter.value === "inherited" ? inherited : !inherited;
};

/**
 * 筛选按钮的标签与计数。
 *
 * 「全部」用的是**列表条数**（含尚未勾选的普通项），不是「实际生效条数」：
 * 两者混用会让「全部 6 / 仅直配 1 / 仅角色已有 2」看起来像统计错误。
 */
const assetScopeOptions = computed(() => {
  const counts = currentAssetCounts.value;
  return [
    { value: "all" as AssetScopeFilter, label: "全部", count: currentResources.value.length },
    { value: "direct" as AssetScopeFilter, label: "仅直配", count: counts.direct },
    { value: "inherited" as AssetScopeFilter, label: "仅角色已有", count: counts.inherited },
  ];
});

/**
 * 「可用模型」候选：只列 llm / multimodal。
 *
 * 已勾选但已停用的模型保留在列表里（标注「已停用」），否则保存时会静默丢掉白名单配置。
 * 数据源取全量模型（含停用），因此请求时带 include_inactive。
 */
const availableModels = computed(() => {
  const selected = permissionData.value.models || [];
  return (allResources.value.models || [])
    .filter((m: any) => m?.type === "llm" || m?.type === "multimodal")
    .filter(
      (m: any) =>
        m?.is_active !== false ||
        selected.includes(m?.model_id) ||
        // 角色授予的已停用模型同样要留在列表里：它仍在该用户的白名单内，
        // 藏起来会让「合并白名单」少掉一项，管理员也无从知道要去角色页清理。
        inheritedAssetIds.value.includes(m?.model_id),
    )
    .map((m: any) => ({
      id: m.model_id,
      name: m.name || m.model_id,
      description: m.model_id,
      is_active: m.is_active !== false,
    }));
});

// 「可用模型」页搜索：模型太少时不显示搜索框（阈值与输入框的模型切换器一致）
const modelSearchQuery = ref("");
const showModelSearch = computed(() =>
  shouldShowModelSearch(availableModels.value.length),
);

// 切换资源 Tab 时清空搜索词与来源筛选，避免把上一页的过滤条件带到新列表
// （「仅角色已有」在下一页可能是 0 条，留着会让列表看起来空了）
watch(activeResTab, () => {
  modelSearchQuery.value = "";
  assetScopeFilter.value = "all";
});

// 智能体 tab 可见时按需补齐各已勾选智能体的已禁数量角标（勾选变化后也要对齐）
watch(
  [activeResTab, () => permissionData.value.agents, canEditPermissions],
  () => {
    if (activeResTab.value === "agents" && canEditPermissions.value) {
      void loadAgentRestrictionCounts();
    }
  },
  { deep: true },
);

/**
 * models 页的分组：已生效一段、其余一段（其它资源页不使用）。
 *
 * 「已选」段要算上角色/全员已有：它们同样在这个用户的白名单内。只传直配的话，
 * 继承项会落进「其余」段（一排勾着的"未选"），而且搜索不命中时会被直接过滤掉。
 */
const modelResourceGroups = computed(() =>
  groupPermissionModels(
    availableModels.value,
    modelSearchQuery.value,
    // 用 concat 而不是展开语法：仓库有一条契约禁止整份展开 permissionData（payload 只能
    // 走构建器），这里只是拼一份 id 列表给分组用。
    (permissionData.value.models || []).concat(
      inheritedAssets.value.models || [],
    ),
  ),
);

const currentResources = computed(() => {
  const type = activeAssignableResourceType.value;
  if (!type) return [];
  if (type === "models") {
    // 两段拍平后交给下游（全选 / 计数 / 底部「已勾选 N」），行为与平铺列表完全一致
    const { selected, others } = modelResourceGroups.value;
    return [...selected, ...others];
  }
  return allResources.value[type];
});

/**
 * 角色/全员基线授予、但当前页签列表里找不到的资源条数（已下线、被删除，或类型不符）。
 *
 * 必须显式说出来：否则「直配 1 · 角色/全员已有 2」与列表里只看得见 1 张卡片对不上，
 * 管理员会反复刷新、以为页面丢数据。这类项只能去角色页清理，用户页无法操作。
 */
const missingInheritedAssetCount = computed(() => {
  const type = activeAssignableResourceType.value;
  if (!type) return 0;
  const known = new Set(
    (currentResources.value || []).map((res: any) => String(res?.id ?? "")),
  );
  return ((inheritedAssets.value[type] as string[]) || []).filter(
    (id) => !known.has(String(id)),
  ).length;
});

/**
 * 列表渲染条目：models 页插入两段小标题，其它资源页保持平铺。
 *
 * item 就是模型/资源对象本身（外加 entryType / entryKey 两个渲染用字段），
 * 这样卡片模板里的 res.* 绑定与既有契约完全不变。
 */
const modelResourceEntries = computed<any[]>(() => {
  // 顶部「仅直配 / 仅角色已有」筛选只影响可见性：不进 permissionData，也不改变提交口径。
  if (activeResTab.value !== "models") {
    // 走 visibleResources：失联知识库按开关隐藏，已授权的（含角色授予的）除外
    return visibleResources.value.map((res: any) => ({
      ...res,
      entryType: "item",
      entryKey: res.id,
    })).filter((res: any) => matchesAssetScope(res));
  }
  const { selected, others } = modelResourceGroups.value;
  // 筛选态下两段小标题会与「只剩 N 个」矛盾，直接平铺
  if (assetScopeFilter.value !== "all") {
    return [...selected, ...others]
      .map((res: any) => ({
        ...res,
        entryType: "item",
        entryKey: res.id,
      }))
      .filter((res: any) => matchesAssetScope(res));
  }
  const entries: any[] = [];
  if (selected.length) {
    entries.push({
      entryType: "header",
      entryKey: "header-selected",
      label: inheritedAssetIds.value.length
        ? `已选 ${selected.length} 个（含角色/全员已有）`
        : `已选 ${selected.length} 个`,
    });
    selected.forEach((res: any) =>
      entries.push({ ...res, entryType: "item", entryKey: res.id }),
    );
  }
  if (others.length) {
    entries.push({
      entryType: "header",
      entryKey: "header-others",
      label: `其余 ${others.length} 个`,
    });
    others.forEach((res: any) =>
      entries.push({ ...res, entryType: "item", entryKey: res.id }),
    );
  }
  return entries;
});

/** 空列表文案：区分「搜索没命中」与「本来就没有可用资源」。 */
const emptyResourceText = computed(() => {
  // 筛选把列表清空时最优先说明原因，否则会被读成「这个用户没有资源可分配」
  if (assetScopeFilter.value !== "all") {
    return assetScopeFilter.value === "inherited"
      ? "当前筛选下没有角色/全员已有的资源，点「全部」查看"
      : "当前筛选下没有用户直配的资源，点「全部」查看";
  }
  if (activeResTab.value === "models" && modelSearchQuery.value.trim()) {
    return "没有匹配的模型";
  }
  // 全部失联且未勾选「显示失联」时，要说清楚是这个原因，否则看起来像"没有资源可分配"
  if (activeResTab.value === "datasets" && missingDatasetCount.value) {
    return `已隐藏 ${missingDatasetCount.value} 个失联知识库`;
  }
  return "暂无可用资源";
});

const isMissingKnowledgeBase = (res: any) => {
  if (activeResTab.value !== "datasets") return false;
  return Boolean(res?.is_missing_in_ragflow || res?.status === "missing");
};

/** 失联知识库开关：默认隐藏，但「已授权」的失联库始终保留（见 visibleResources） */
const showMissingDatasets = ref(false)

/** 当前 tab 下失联知识库的数量：0 时不显示开关，避免无谓的干扰 */
const missingDatasetCount = computed(() =>
  activeResTab.value === "datasets"
    ? currentResources.value.filter((res: any) => isMissingKnowledgeBase(res)).length
    : 0,
)

/**
 * 该资源对当前用户「已生效」：直配或由角色/全员基线授予。
 *
 * 已生效的失联库必须保留，否则用户看不到自己配过什么；继承项同理——角色给了它，
 * 藏起来只会让管理员以为角色没配。
 */
const isSelectedDatasetResource = (res: any) =>
  Boolean(
    ((permissionData.value as any)[activeResTab.value] as string[] | undefined)?.includes(res.id) ||
      isInheritedAsset(res),
  )

/**
 * 实际渲染的资源：隐藏失联知识库。
 *
 * 已授权的失联库不会被隐藏 —— 用户想看的正是「我之前配过的那个库现在失联了」，
 * 藏起来会导致保存时把它静默剔除。
 */
const visibleResources = computed(() => {
  if (activeResTab.value !== "datasets" || showMissingDatasets.value) {
    return currentResources.value
  }
  return currentResources.value.filter(
    (res: any) => !isMissingKnowledgeBase(res) || isSelectedDatasetResource(res),
  )
})

/** 可见范围徽标：与知识库页三档口径保持一致 */
const KNOWLEDGE_SCOPE_BADGE: Record<string, { label: string; cls: string }> = {
  public: { label: "授权可见", cls: "bg-primary/5 text-primary" },
  team: { label: "TEAM 级", cls: "bg-primary/5 text-primary" },
  private: { label: "个人私有", cls: "bg-amber-50 text-amber-700" },
};

const knowledgeScopeOf = (res: any): "public" | "team" | "private" => {
  const token = String(res?.visibility || "").trim().toLowerCase();
  return token === "team" || token === "private" ? token : "public";
};

/** 兜底项：字段异常时也不让徽标消失 */
const FALLBACK_SCOPE_BADGE = { label: "授权可见", cls: "bg-primary/5 text-primary" };

const knowledgeScopeBadge = (res: any) =>
  KNOWLEDGE_SCOPE_BADGE[knowledgeScopeOf(res)] ?? FALLBACK_SCOPE_BADGE;

/**
 * 个人私有知识库不参与授权：判定时会被直接跳过，勾选它也拿不到访问权。
 * 这里禁用勾选并标注原因，避免管理员做一次「配了但没生效」的空操作。
 */
const isPrivateKnowledgeBase = (res: any) =>
  activeResTab.value === "datasets" && knowledgeScopeOf(res) === "private";

/** 「可用模型」页里的停用项：保留勾选态并打标，不做自动清除。 */
const isDisabledModel = (res: any) =>
  activeResTab.value === "models" && res?.is_active === false;

/** 卡片勾选态：用户直配、或由角色/全员基线授予，都算「对这一项已生效」。 */
const isAssetChecked = (res: any) => {
  const type = activeAssignableResourceType.value;
  if (!type) return false;
  return (
    isInheritedAsset(res) ||
    Boolean((permissionData.value[type] as string[] | undefined)?.includes(res.id))
  );
};

/**
 * 卡片是否禁用勾选。
 *
 * 继承项必须禁用：后端对这五类资产不做角色派生剔除，一旦放行就会写出冗余直配行
 * ——角色侧之后取消授权，这个用户仍然保留，且页面上再也解释不清是谁给的。
 */
const isAssetDisabled = (res: any) =>
  isInheritedAsset(res) ||
  isPrivateKnowledgeBase(res) ||
  (isMissingKnowledgeBase(res) && !isSelectedDatasetResource(res));

/** 切换卡片勾选：只写直配缓冲，继承项/私有库/失联库一律不动。 */
const toggleAssetResource = (res: any) => {
  if (isAssetDisabled(res)) {
    if (isInheritedAsset(res)) {
      showToast(
        "该资源由角色或全员基线授予，需到「角色管理」调整；本页保存不会改动它",
        "warning",
      );
    }
    return;
  }
  const type = activeAssignableResourceType.value;
  if (!type) return;
  const list = permissionData.value[type] as string[];
  const index = list.indexOf(res.id);
  if (index >= 0) list.splice(index, 1);
  else list.push(res.id);
};

/**
 * 点到「角色/全员已有」的卡片：只提示，不改任何状态。
 * 卡片禁用后 input 不会再派发 change，提示必须挂在 label 上，否则点了毫无反馈。
 */
const onAssetCardClick = (res: any, event?: MouseEvent) => {
  if (!isInheritedAsset(res)) return;
  event?.preventDefault();
  showToast(
    "该资源由角色或全员基线授予，需到「角色管理」调整；本页保存不会改动它",
    "warning",
  );
};

// 停用标注文案：成员列表里也有同名徽章，这里集中定义，避免两处字面量互相干扰
const DISABLED_MODEL_LABEL = "已停用";

/**
 * 请求方法徽章配色。
 *
 * 仅「外部API」资源带 method 字段，其余 tab 不会渲染该徽章。
 */
const methodBadgeClass = (method: string) => {
  switch (String(method || "").toUpperCase()) {
    case "GET":
      return "bg-emerald-50 text-emerald-600";
    case "POST":
      return "bg-primary/5 text-primary";
    case "PUT":
    case "PATCH":
      return "bg-amber-50 text-amber-600";
    case "DELETE":
      return "bg-rose-50 text-rose-600";
    default:
      return "bg-gray-100 text-gray-500";
  }
};

const selectableResources = computed(() =>
  // 私有库不能参与「全选」：它在卡片上是 disabled 的，一旦被全选写进
  // permissionData 就会出现「置灰却被勾上」的矛盾状态，且保存时被后端静默剔除。
  //
  // 角色/全员已有的项同样排除：后端对这五类资产不做角色派生剔除，全选会把它们
  // 写成用户直配 —— 角色侧之后取消授权，这个用户仍然保留，且页面上再也解释不清。
  //
  // 还要尊重当前来源筛选：正在看「仅角色已有」时点「本页全选」，若作用于筛选外的
  // 隐藏项，等于在用户看不见的地方改数据（旧实现甚至会清空整份直配）。
  currentResources.value.filter(
    (r: any) =>
      !isMissingKnowledgeBase(r) &&
      !isPrivateKnowledgeBase(r) &&
      !isInheritedAsset(r) &&
      matchesAssetScope(r),
  ),
);

const isAllSelected = computed(
  () => {
    const type = activeAssignableResourceType.value;
    return Boolean(
      type &&
      selectableResources.value.length > 0 &&
      selectableResources.value.every((r: any) =>
        permissionData.value[type].includes(r.id),
      ),
    );
  },
);

// 角色按 name 或 code 过滤：老库的 default 角色 name 是「默认用户」之类，
// 只匹配 name 会让搜 "de" 的结果为空（角色管理页能搜到是因为后端两列都查）。
const filteredBusinessRoles = computed(() =>
  filterBusinessRoles(businessRoles.value, roleSearchQuery.value),
);

// Actions
/**
 * 部门筛选选项：扁平成「缩进 + 名称」交给原生 select。
 * 没有部门读权限时静默降级为不显示筛选器——用户管理本身不该因此报错。
 */
const loadDeptOptions = async () => {
  try {
    const response = await axios.get("/api/portal/departments/tree", {
      params: { include_disabled: false },
    });
    const flat: { id: number; name: string; depth: number }[] = [];
    const walk = (nodes: any[], depth: number) => {
      for (const node of nodes || []) {
        flat.push({ id: Number(node.id), name: node.name, depth });
        if (node.children?.length) walk(node.children, depth + 1);
      }
    };
    walk(response.data?.items || [], 0);
    deptOptions.value = flat;
  } catch {
    deptOptions.value = [];
  }
};

const fetchUsers = async () => {
  loading.value = true;
  try {
    const params: any = { page: page.value, size: size.value };
    if (searchQuery.value) params.search = searchQuery.value;
    if (roleFilter.value) params.role = roleFilter.value;
    if (statusFilter.value) params.status = statusFilter.value;
    if (deptFilter.value) {
      params.dept_id = Number(deptFilter.value);
      if (includeSub.value) params.include_sub = true;
    }
    // 「用户列表」不显示待审核账号：它们的审核/编辑等操作在列表里本来就用不了，
    // 只应出现在「待审核」页签。待审核视图自身按 status=2 拉取，不能再排除，
    // 所以这里连带判断 statusFilter，避免两个条件互斥导致列表空掉。
    if (activeView.value === "list" && statusFilter.value !== "2") {
      params.exclude_status = 2;
    }
    const response = await axios.get("/api/portal/management/users", {
      params,
    });
    users.value = response.data.items;
    total.value = response.data.total;
    totalPages.value = Math.ceil(total.value / size.value);
    // 列表数据变化后清空选择，避免"看到 3 个却操作了 50 个"
    clearSelection();
  } catch (e: any) {
    showToast("获取列表失败", "error");
  } finally {
    loading.value = false;
  }
};

// --- 微信绑定视图（spec §7.6）---
// 一行 = 一条绑定记录：同一账号将来可能挂多个微信身份，不能按用户聚合。
const bindings = ref<any[]>([]);
const bindingPage = ref(1);
const bindingSize = ref(15);
const bindingTotal = ref(0);
const bindingTotalPages = ref(0);
const bindingSearch = ref("");
const bindingLoading = ref(false);

const fetchBindings = async () => {
  bindingLoading.value = true;
  try {
    const params: any = { page: bindingPage.value, size: bindingSize.value };
    if (bindingSearch.value) params.search = bindingSearch.value;
    const response = await axios.get("/api/portal/management/wechat-bindings", { params });
    bindings.value = response.data.items || [];
    bindingTotal.value = response.data.total || 0;
    bindingTotalPages.value = Math.ceil(bindingTotal.value / bindingSize.value);
  } catch (e: any) {
    showToast("获取微信绑定列表失败", "error");
  } finally {
    bindingLoading.value = false;
  }
};

/** 取完整 openid 并复制：明文单独走接口，避免整页明文下发 */
const copyBindingIdentity = async (row: any) => {
  try {
    const response = await axios.get(
      `/api/portal/management/wechat-bindings/${row.id}/identity`
    );
    const ok = await copyToClipboard(response.data?.openid || "");
    showToast(ok ? "已复制完整 openid" : "复制失败", ok ? "success" : "error");
  } catch (e: any) {
    showToast("读取完整 openid 失败", "error");
  }
};

const businessRolesTotal = ref(0);
/** 只认最后一次请求的响应：快速输入时旧响应可能后到，会把结果覆盖回上一个关键词 */
let roleFetchSeq = 0;

/**
 * 拉业务角色，关键词交给后端 `search`。
 *
 * 为什么必须走后端：列表按 created_at 倒序只回一页，而 `default` 这类默认角色创建得
 * 最早、必然排在最后一页——本地再怎么过滤也搜不到它（角色管理页能搜到，是因为它把
 * 关键词传给了后端，在后端做全表匹配）。这里与角色管理页对齐。
 */
const fetchBusinessRoles = async (keyword = "") => {
  const seq = ++roleFetchSeq;
  try {
    const response = await axios.get("/api/portal/roles", {
      params: { page: 1, size: 100, search: keyword.trim() || undefined },
    });
    if (seq !== roleFetchSeq) return; // 过期响应直接丢弃
    businessRoles.value = response.data.items || [];
    businessRolesTotal.value = response.data.total ?? businessRoles.value.length;
    roleListError.value = false;
    roleListErrorStatus.value = null;
  } catch (e: any) {
    if (seq !== roleFetchSeq) return;
    console.error(e);
    roleListError.value = true;
    // 带上状态码：403 是权限问题、其他是服务端问题，用户能据此自助判断
    roleListErrorStatus.value = e?.response?.status ?? null;
    showToast(
      `获取角色列表失败${roleListErrorStatus.value ? `（HTTP ${roleListErrorStatus.value}）` : ""}，请确认当前账号有角色管理查看权限或编辑用户权限`,
      "error",
    );
  }
};

/** 输入即搜（300ms 防抖）；只在弹窗真的打开时请求，关闭后不空打接口。 */
let roleSearchTimer: ReturnType<typeof setTimeout> | null = null;
watch(roleSearchQuery, (value) => {
  if (!showCreateDialog.value && !showEditDialog.value) return;
  if (roleSearchTimer) clearTimeout(roleSearchTimer);
  roleSearchTimer = setTimeout(() => {
    void fetchBusinessRoles(value);
  }, 300);
});

// 已选角色数按表单里的 id 算：老角色常不在当前一页里，界面要说明它没丢
const selectedRoleSummary = computed(() =>
  summarizeSelectedRoles(formData.value.role_ids, businessRoles.value),
);

/**
 * 「确保角色列表已加载」的唯一入口。
 *
 * onMounted 那次请求可能因为权限/网络失败，之后弹窗必须能重试；新建与编辑走同一个
 * 入口，避免两条路径各自判断、各自漂移。
 */
const ensureBusinessRoles = async () => {
  if (businessRoles.value.length > 0) return;
  await fetchBusinessRoles();
};

const fetchResources = async () => {
  if (loadingResources.value) return;
  loadingResources.value = true;
  try {
    // 1. Fetch Local Core Resources (High Priority)
    try {
      const r2 = await axios.get("/api/portal/management/resources/available");
      const available = r2.data;
      if (available) {
        allResources.value.agents = available.agents || [];
        allResources.value.metadata = (available.metadata || []).map(
          (m: any) => ({ ...m, id: String(m.id) }),
        );
        allResources.value.apis = available.apis || [];
      }
    } catch (localErr) {
      console.error("Failed to fetch local resources", localErr);
      showToast("加载核心资源列表失败", "error");
    }

    // 1.5 可用模型白名单候选：需含停用模型，才能展示「已勾选但已停用」的项
    try {
      const r3 = await modelApi.list(undefined, true);
      allResources.value.models = r3.data || [];
    } catch (modelErr) {
      console.warn("Failed to fetch models for chat whitelist", modelErr);
    }

    // 2. Fetch RagFlow Datasets (Optional/External)
    try {
      // page_size 必须远大于 100：RAGFlow 侧还有大量 meta-* 元数据数据集，
      // 传 100 只会拿到第一页（往往被 meta-* 占满），过滤后为空 —— 于是
      // merge 把所有知识库都判成「已失联」，分配权限时一个都选不到。
      // >100 时后端会自动翻页聚合，这里直接要全量。
      const r1 = await axios.get("/api/portal/ragflow/datasets", {
        params: { page_size: 1000 },
      });
      const datasets = r1.data.data || r1.data || [];
      allResources.value.datasets = datasets;
      // 失联知识库**不**从勾选里剔除：它很可能正是用户之前授权过的库，
      // 剔掉会让卡片「看得见但没勾选」，一保存就把授权静默删掉。
      const privateIds = collectPrivateDatasetIds();
      if (privateIds.size > 0) {
        permissionData.value.datasets = (
          permissionData.value.datasets || []
        ).filter((id: string) => !privateIds.has(id));
        // 继承集合同样要过一遍：`fetchResources` 与 `fetchUserPermissions` 是并行的，
        // 拉权限那一刻知识库列表可能还没回来，`collectPrivateDatasetIds()` 是空集，
        // 于是角色授予的私有库会以「角色/全员已有」留在列表里，看着像对方真有权限。
        inheritedAssets.value.datasets = (
          inheritedAssets.value.datasets || []
        ).filter((id: string) => !privateIds.has(id));
      }
    } catch (ragErr) {
      console.warn(
        "RagFlow service unreachable, skipping dataset permissions",
        ragErr,
      );
      // We don't show an error toast here to avoid annoying the user if they don't care about RagFlow right now
    }
  } catch (e) {
    console.error("General Fetch Resources Error", e);
  } finally {
    loadingResources.value = false;
  }
};

/** 个人私有知识库：授权对它无效，回显与保存时都剔除，避免留下永不生效的记录。 */
const collectPrivateDatasetIds = (): Set<string> =>
  new Set(
    (allResources.value.datasets || [])
      .filter((d: any) => knowledgeScopeOf(d) === "private")
      .map((d: any) => String(d.id)),
  );

const fetchUserPermissions = async (userId: number) => {
  permissionsLoaded.value = false;
  permissionsLoadError.value = "";
  try {
    const [response] = await Promise.all([
      axios.get(`/api/portal/management/users/${userId}/permissions`),
      // 树与授权并行拉取：树是勾选的必需上下文，失败就走统一的错误分支并禁止提交
      loadPermissionTree(),
    ]);
    // 回显取「直配」，并集（permissions）只用来算角色来源项。
    // 直接拿并集回显再整份 PUT，会把角色级禁用固化成用户级记录：角色页之后取消禁用，
    // 该用户仍被禁；反方向在用户页取消角色级禁用也无效，却提示成功。
    permissionsVersion.value = String(
      (response.data as any)?.permissions_version || "",
    );
    const state = resolveUserPermissionEditState(response.data);
    // 只剔除私有库（授权对它无效）；失联库保留勾选状态，
    // 让用户一眼看到「这个库我之前授权过，现在失联了」
    const privateIds = collectPrivateDatasetIds();
    permissionData.value = {
      ...state.direct,
      datasets: state.direct.datasets.filter((id: string) => !privateIds.has(id)),
    };
    inheritedForbidden.value = state.inherited;
    inheritedMenus.value = state.inheritedMenus;
    inheritedElements.value = state.inheritedElements;
    // 私有知识库的授权在判定时会被直接跳过，展示成「角色已有」会让管理员误以为
    // 对方能访问；历史脏数据里若出现，一并剔除。
    inheritedAssets.value = {
      ...state.inheritedAssets,
      datasets: state.inheritedAssets.datasets.filter((id: string) => !privateIds.has(id)),
    };
    forbiddenCommandsText.value = (state.direct.forbidden_commands || []).join(", ");
    // 重新拉取等于换了份数据（409 冲突重拉也走这里）：来源筛选残留会让列表直接空掉
    assetScopeFilter.value = "all";
    permissionsLoaded.value = true;
  } catch (e: any) {
    // 这里原先连 toast 都没有，只把 permissionData 清空——用户看到空配置，
    // 一保存就把真实配置清了。现在明确提示，并由 permissionsLoaded 挡住提交。
    resetPermissionBuffers();
    permissionsLoadError.value = extractApiErrorDetail(
      e?.response?.data,
      "权限配置加载失败，请关闭后重新打开重试",
    );
    showToast(permissionsLoadError.value, "error");
  }
};

const saveUser = async () => {
  if (!formData.value.user_name) {
    showToast("请输入用户名", "warning");
    return;
  }
  // Ensure extra_data is synced from pairs before saving
  if (extraDataTab.value === "visual") {
    syncPairsToExtraData();
  }
  submitting.value = true;
  try {
    if (showEditDialog.value && editingUserId.value) {
      const updatePayload = {
        real_name: formData.value.real_name,
        // 后端以「字段是否出现在请求里」判定是否修改邮箱：null / 缺省 = 不修改，
        // 空串 = 清空。所以这里必须始终带上 email，且清空时传空串，
        // 否则管理员永远删不掉一个填错的邮箱。
        email: formData.value.email || "",
        role: formData.value.role,
        extra_data: formData.value.extra_data,
        role_ids: formData.value.role_ids,
        remark: formData.value.remark,
      };
      // F4：先权限后资料。原先资料先提交、权限后提交，权限失败时用户看到「失败」，
      // 但资料其实已经改了——提示与最终状态互相矛盾。
      //
      // 提交权限要同时满足两件事：打开时后端角色就是 user（canEditPermissions，
      // 否则权限从没拉过，提交出去的是空表），并且这次保存之后仍然是 user——
      // 改成管理员时权限没有意义，而且身份切换已经按 F3 清空了缓冲。
      const submitsPermissions =
        canEditPermissions.value && formData.value.role === "user";
      if (submitsPermissions) {
        // F7：权限没成功加载就不能提交。空缓冲写回去等于把用户真实配置整体清掉，
        // 而这次操作的本意可能只是改个备注。
        if (!permissionsLoaded.value) {
          showToast(
            permissionsLoadError.value ||
              "权限配置尚未成功加载，已取消保存以免覆盖现有配置，请关闭后重新打开重试",
            "warning",
          );
          return;
        }
        permissionData.value.forbidden_commands = parseForbiddenCommands(
          forbiddenCommandsText.value,
        );
        // payload 只由直配缓冲构建：角色来源的禁用项没有任何进 payload 的通道。
        const permissionPayload = {
          ...buildUserPermissionPayload(permissionData.value, {
            // 私有库授权不生效：别再把它写回数据库。
            // 失联库的授权必须原样提交，否则一次保存就把它丢了。
            excludedDatasetIds: Array.from(collectPrivateDatasetIds()),
          }),
          permissions_version: permissionsVersion.value || undefined,
        };
        try {
          const permRes = await axios.put(
            `/api/portal/management/users/${editingUserId.value}/permissions`,
            permissionPayload,
          );
          // 采纳服务端回的新版本：弹窗此时可能不关（后面的资料保存可能失败），
          // 继续用旧版本会让下一次保存被自己的这次提交判成冲突。
          permissionsVersion.value = String(
            (permRes.data as any)?.permissions_version || "",
          );
        } catch (permError: any) {
          // 权限没保存成功就不动资料，避免「提示失败但资料已改」。
          const reason = extractApiErrorDetail(
            permError?.response?.data,
            "操作失败",
          );
          if (permError?.response?.status === 409) {
            // 版本过期：这次提交基于旧快照，后端拒绝写入以免删掉并发新增的授权。
            // 直接把最新配置拉回来，管理员看到的就是"当前真实状态"，改完再存即可。
            error.value = reason;
            showToast(reason, "warning");
            await fetchUserPermissions(editingUserId.value);
            return;
          }
          error.value = reason;
          showToast(`权限保存失败：${reason}`, "error");
          return;
        }
      }

      await axios.put(
        `/api/portal/management/users/${editingUserId.value}`,
        updatePayload,
      );

      // Sync LocalStorage if updating CURRENT USER
      try {
        const userInfoStr = localStorage.getItem('user_info');
        if (userInfoStr) {
          const userInfo = JSON.parse(userInfoStr);
          // Compare ID (support both id and user_id fields)
          const currentId = userInfo.user_id || userInfo.id;
          if (String(currentId) === String(editingUserId.value)) {
            // Update the local session data
            const updatedUserInfo = {
              ...userInfo,
              ...updatePayload
            };
            persistUserInfo(updatedUserInfo);
            console.log('User Session Sync Success:', updatedUserInfo);
          } else {
            console.log('Not current user, skipping sync. Current:', currentId, 'Edited:', editingUserId.value);
          }
        }
      } catch (syncErr) {
        console.warn('LocalStorage Sync Error:', syncErr);
      }
      // 部门归属单独提交（整集语义）。失败不回滚资料：先把"已更新"如实告诉管理员，
      // 再提示部门没存上，避免出现"提示失败但资料其实改了"的矛盾。
      try {
        await axios.put(
          `/api/portal/management/users/${editingUserId.value}/departments`,
          {
            dept_ids: formData.value.dept_ids,
            primary_dept_id: formData.value.primary_dept_id,
          },
        );
      } catch (deptErr: any) {
        showToast(
          extractApiErrorDetail(
            deptErr?.response?.data,
            "资料已更新，但部门归属保存失败，请重新打开编辑再试",
          ),
          "warning",
        );
        closeDialogs();
        fetchUsers();
        return;
      }
      showToast("更新成功", "success");
      closeDialogs();
      fetchUsers();
    } else {
      const res = await axios.post(
        "/api/portal/management/users",
        formData.value,
      );
      // 新建后补写部门归属：后端创建接口不接收部门集合，避免一个请求里混两种语义
      const createdId = res.data?.id;
      if (createdId && formData.value.dept_ids.length) {
        try {
          await axios.put(
            `/api/portal/management/users/${createdId}/departments`,
            {
              dept_ids: formData.value.dept_ids,
              primary_dept_id: formData.value.primary_dept_id,
            },
          );
        } catch (deptErr: any) {
          showToast(
            extractApiErrorDetail(
              deptErr?.response?.data,
              "用户已创建，但部门归属保存失败，请编辑该用户重新设置",
            ),
            "warning",
          );
        }
      }
      createdApiKey.value = res.data.api_key;
      fetchUsers();

      // 自动关闭“创建用户”主弹窗
      closeDialogs();

      // 自动拉起独立的查看 API Key 弹窗以供复制
      userToViewKey.value = {
        id: res.data.id,
        user_name: res.data.user_name,
        real_name: res.data.real_name
      };
      viewedApiKey.value = res.data.api_key;
      loadingViewKey.value = false;
      showViewKeyDialog.value = true;

      showToast("创建用户成功", "success");
    }
  } catch (e: any) {
    // `error` 没有对应的模板出口，只赋值等于静默失败——管理员看不到
    // 「该邮箱已被其他账号使用」这类 400 detail，只会以为没反应。
    // 422 的 detail 是数组，必须经提取函数变成人话，否则 toast 上显示 `[object Object]`。
    error.value = extractApiErrorDetail(e?.response?.data, "操作失败");
    showToast(error.value, "error");
  } finally {
    submitting.value = false;
  }
};

const toggleStatus = async (user: any) => {
  try {
    const newStatus = user.status === 1 ? 0 : 1;
    await axios.patch(`/api/portal/management/users/${user.id}/status`, {
      status: newStatus,
    });
    showToast("状态更新成功", "success");
    fetchUsers();
  } catch (e) {
    showToast("更新失败", "error");
  }
};

const clearSelection = () => {
  selectedUserIds.value = [];
};

const toggleSelectUser = (userId: number) => {
  if (selectedUserIds.value.includes(userId)) {
    selectedUserIds.value = selectedUserIds.value.filter((id) => id !== userId);
    return;
  }
  if (selectedUserIds.value.length >= BATCH_STATUS_MAX_USERS) {
    showToast(`单次最多操作 ${BATCH_STATUS_MAX_USERS} 个用户，请分批处理`, "warning");
    return;
  }
  selectedUserIds.value = [...selectedUserIds.value, userId];
};

const toggleSelectAllPage = () => {
  if (isAllPageSelected.value) {
    clearSelection();
    return;
  }
  if (users.value.length > BATCH_STATUS_MAX_USERS) {
    showToast(`单次最多操作 ${BATCH_STATUS_MAX_USERS} 个用户，请分批处理`, "warning");
    return;
  }
  selectedUserIds.value = users.value.map((u) => u.id);
};

const openBatchStatusDialog = (targetStatus: 0 | 1) => {
  if (selectedUserIds.value.length === 0) return;
  batchStatusTarget.value = targetStatus;
  showBatchStatusDialog.value = true;
};

const closeBatchStatusDialog = () => {
  if (batchSubmitting.value) return;
  showBatchStatusDialog.value = false;
};

const submitBatchStatus = async () => {
  if (selectedUserIds.value.length === 0) {
    showBatchStatusDialog.value = false;
    return;
  }
  const targetStatus = batchStatusTarget.value;
  const ids = [...selectedUserIds.value];
  batchSubmitting.value = true;
  try {
    const res = await axios.patch("/api/portal/management/users/batch-status", {
      user_ids: ids,
      status: targetStatus,
    });
    const data = res.data || {};
    const updated = Number(data.updated ?? 0);
    const messages = [
      `已${targetStatus === 0 ? "禁用" : "启用"} ${updated} 个用户`,
    ];
    if (data.skipped_self) messages.push("已跳过当前登录账号");
    if (data.not_found) messages.push(`${data.not_found} 个用户不存在`);
    showToast(messages.join("，"), updated > 0 ? "success" : "warning");
    showBatchStatusDialog.value = false;
    clearSelection();
    await fetchUsers();
  } catch (e: any) {
    showToast(e.response?.data?.detail || "批量操作失败", "error");
  } finally {
    batchSubmitting.value = false;
  }
};

// 批量修改密码：密码由管理员统一输入，逐用户做等保校验，失败的单独点名
const openBatchPasswordDialog = () => {
  if (selectedUserIds.value.length === 0) return;
  showBatchPasswordDialog.value = true;
};

const closeBatchPasswordDialog = () => {
  if (batchSettingPassword.value) return;
  showBatchPasswordDialog.value = false;
};

const executeBatchSetPassword = async (password: string) => {
  const ids = [...selectedUserIds.value];
  if (ids.length === 0) {
    showBatchPasswordDialog.value = false;
    return;
  }
  batchSettingPassword.value = true;
  try {
    const res = await axios.post(
      "/api/portal/management/users/batch-set-password",
      { user_ids: ids, password },
    );
    const data = res.data || {};
    batchPasswordResult.value = {
      updated: Number(data.updated ?? 0),
      skippedSelf: Number(data.skipped_self ?? 0),
      notFound: Number(data.not_found ?? 0),
      failed: Array.isArray(data.failed) ? data.failed : [],
    };
    showBatchPasswordDialog.value = false;
    showBatchPasswordResultDialog.value = true;
    clearSelection();
    await fetchUsers();
  } catch (e: any) {
    // 密码本身不合规（400）走这里：弹窗不关，管理员可直接改密码重试
    showToast(e.response?.data?.detail || "批量修改密码失败", "error");
  } finally {
    batchSettingPassword.value = false;
  }
};

// 批量重置密码：随机密码由后端生成、直发邮箱，前端不回显明文
const loadMailServiceStatus = async () => {
  try {
    const res = await axios.get("/api/portal/management/users/mail-service-status");
    mailServiceAvailable.value = Boolean(res.data?.available);
    mailServiceReason.value = String(res.data?.reason || "");
  } catch (e) {
    // 查不到就当不可用：宁可不给点，也不能让人点完才发现发不出去
    mailServiceAvailable.value = false;
    mailServiceReason.value = "无法确认平台邮件服务状态";
  }
};

const openBatchResetDialog = () => {
  if (!mailServiceAvailable.value) {
    showToast(mailServiceReason.value || "平台邮件服务未启用", "warning");
    return;
  }
  if (selectedUserIds.value.length === 0) return;
  showBatchResetDialog.value = true;
};

const closeBatchResetDialog = () => {
  if (batchResetting.value) return;
  showBatchResetDialog.value = false;
};

const executeBatchReset = async () => {
  const ids = [...selectedUserIds.value];
  if (ids.length === 0) {
    showBatchResetDialog.value = false;
    return;
  }
  batchResetting.value = true;
  try {
    const res = await axios.post(
      "/api/portal/management/users/batch-reset-password",
      { user_ids: ids },
    );
    const data = res.data || {};
    batchResetResult.value = {
      reset: Number(data.reset ?? 0),
      skippedSelf: Number(data.skipped_self ?? 0),
      notFound: Number(data.not_found ?? 0),
      skippedNoEmail: Array.isArray(data.skipped_no_email) ? data.skipped_no_email : [],
      failed: Array.isArray(data.failed) ? data.failed : [],
    };
    showBatchResetDialog.value = false;
    showBatchResetResultDialog.value = true;
    clearSelection();
    await fetchUsers();
  } catch (e: any) {
    showToast(e.response?.data?.detail || "批量重置密码失败", "error");
  } finally {
    batchResetting.value = false;
  }
};

const deleteUser = async () => {
  if (!userToDelete.value) return;
  try {
    await axios.delete(`/api/portal/management/users/${userToDelete.value.id}`);
    showToast("删除成功", "success");
    showDeleteDialog.value = false;
    fetchUsers();
  } catch (e) {
    showToast("删除失败", "error");
  }
};

const viewApiKey = async (user: any) => {
  userToViewKey.value = user;
  viewedApiKey.value = "";
  showViewKeyDialog.value = true;
  loadingViewKey.value = true;
  try {
    const res = await axios.get(`/api/portal/management/api-key/${user.id}`);
    viewedApiKey.value = res.data.api_key;
  } catch (e) {
    showToast("获取失败", "error");
  } finally {
    loadingViewKey.value = false;
  }
};

const regenerateApiKey = (user: any) => {
  userToRegenerate.value = user;
  regeneratedApiKey.value = "";
  showRegenerateDialog.value = true;
};
const executeRegenerateApiKey = async () => {
  try {
    const res = await axios.post(
      `/api/portal/management/users/${userToRegenerate.value.id}/reset-key`,
    );
    regeneratedApiKey.value = res.data.api_key;
    fetchUsers();
  } catch (e) {
    showToast("重置失败", "error");
  }
};

const openSetPasswordDialog = (user: any) => {
  userToSetPassword.value = user;
  showSetPasswordDialog.value = true;
};
const closeSetPasswordDialog = () => {
  showSetPasswordDialog.value = false;
  userToSetPassword.value = null;
  settingPassword.value = false;
};
const executeSetPassword = async (password: string) => {
  if (!userToSetPassword.value?.id) {
    showToast("未选择用户，请重新打开设置密码", "warning");
    return;
  }
  settingPassword.value = true;
  try {
    await axios.post(
      `/api/portal/management/users/${userToSetPassword.value.id}/set-password`,
      { password },
    );
    showToast("密码设置成功", "success");
    closeSetPasswordDialog();
  } catch (e: any) {
    showToast(e.response?.data?.detail || "密码设置失败", "error");
  } finally {
    settingPassword.value = false;
  }
};

const openDisable2FADialog = (user: any) => {
  userToDisable2FA.value = user;
  showDisable2FADialog.value = true;
};
const closeDisable2FADialog = () => {
  showDisable2FADialog.value = false;
  userToDisable2FA.value = null;
  disabling2FA.value = false;
};
const executeDisable2FA = async () => {
  if (!userToDisable2FA.value?.id) return;
  disabling2FA.value = true;
  try {
    const res = await axios.post(`/api/portal/management/users/${userToDisable2FA.value.id}/disable-2fa`);
    if (res.data?.status === "success") {
      showToast(res.data?.message || "两步验证已成功关闭", "success");
      closeDisable2FADialog();
      fetchUsers();
    } else {
      showToast(res.data?.message || "关闭失败", "error");
    }
  } catch (e: any) {
    showToast(e.response?.data?.detail || "关闭两步验证失败", "error");
  } finally {
    disabling2FA.value = false;
  }
};

const confirmDelete = (user: any) => {
  userToDelete.value = user;
  showDeleteDialog.value = true;
};

// Helpers
// 新增用户时自动勾选的默认业务角色（按名称或编码匹配，忽略大小写）
const AUTO_CHECKED_ROLE_KEYS = ["default"];

const findAutoCheckedRoleIds = (): number[] => {
  return businessRoles.value
    .filter((role: any) => {
      const code = String(role?.code ?? "").trim().toLowerCase();
      const name = String(role?.name ?? "").trim().toLowerCase();
      return (
        AUTO_CHECKED_ROLE_KEYS.includes(code) ||
        AUTO_CHECKED_ROLE_KEYS.includes(name)
      );
    })
    .map((role: any) => role.id);
};

const openCreateDialog = async () => {
  // 首次进入页面时角色列表可能尚未返回，补齐后再做默认勾选
  await ensureBusinessRoles();
  showCreateDialog.value = true;
  formData.value = {
    user_name: "",
    real_name: "",
    email: "",
    role: "user",
    dept_ids: [],
    primary_dept_id: null,
    extra_data: "",
    role_ids: findAutoCheckedRoleIds(),
    remark: "",
  };
  extraDataPairs.value = [];
  extraDataTab.value = "visual";
  activeTab.value = "info";
  createdApiKey.value = "";
  roleSearchQuery.value = "";
};
const editUser = async (user: any) => {
  editingUserId.value = user.id;
  // 用户 A → 用户 B 可能都是普通用户，`resetPermissionBuffers` 的身份 watch 不会触发，
  // 所以打开时也要显式复位，否则 B 的角标沿用 A 的数字。
  agentRestrictionCounts.value = {};
  agentRestrictionTarget.value = null;
  formData.value = {
    user_name: user.user_name,
    real_name: user.real_name || "",
    email: user.email || "",
    role: user.role,
    dept_ids: Array.isArray(user.dept_ids) ? [...user.dept_ids] : [],
    primary_dept_id: user.primary_dept_id ?? null,
    extra_data: user.extra_data || "",
    role_ids: user.role_ids || [],
    remark: user.remark || "",
  };
  syncExtraDataToPairs();
  extraDataTab.value = "visual";
  showEditDialog.value = true;
  activeTab.value = "info";
  roleSearchQuery.value = "";
  // 真实身份来自后端行数据，并在打开时冻结：之后表单里改角色不再影响权限归属，
  // 否则「管理员改成普通用户再保存」会拿空的/残缺的缓冲整表覆盖权限。
  permissionSubjectRole.value = String(user.role || "");
  resetPermissionBuffers();
  // 角色列表与权限数据一起补齐：只靠 onMounted 那一次，失败后弹窗里会一直是空列表
  const pending: Promise<unknown>[] = [ensureBusinessRoles()];
  if (canEditPermissions.value) {
    pending.push(fetchResources(), fetchUserPermissions(user.id));
  }
  await Promise.all(pending);
};
const closeDialogs = () => {
  showCreateDialog.value = false;
  showEditDialog.value = false;
  error.value = "";
  createdApiKey.value = "";
  editingUserId.value = null;
  // 关闭时连同真实身份一起复位：上一个用户的残留不能跨用户存活
  permissionSubjectRole.value = "";
  resetPermissionBuffers();
};
const closeViewKeyDialog = () => {
  showViewKeyDialog.value = false;
  userToViewKey.value = null;
};
const closeRegenerateDialog = () => {
  showRegenerateDialog.value = false;
  userToRegenerate.value = null;
};
/**
 * 「本页全选 / 清空本页直配」。
 *
 * 只作用于**当前可见且可直配**的项：`selectableResources` 已排除角色/全员已有、私有库、
 * 未授权的失联库，以及被「仅直配 / 仅角色已有」筛选隐藏的项。两条边界都是为了不在用户
 * 看不见的地方改数据：
 *   - 候选为空时直接返回。筛选停在「仅角色已有」时，点它，旧实现会走 else 分支把整份直配
 *     赋成空数组 —— 一次点击静默删掉全部直配授权；
 *   - 清空只去掉这批项的直配，其余（比如已失联但仍保留授权的库）原样留下，旧实现是整份
 *     覆盖，会把这类授权一起抹掉。
 */
const toggleSelectAll = () => {
  const type = activeAssignableResourceType.value;
  if (!type) return;
  const ids = selectableResources.value.map((r: any) => String(r.id));
  // 边界（空候选不清空、筛选外的既有直配保留）由纯函数统一守住，便于单测
  permissionData.value[type] = applyAssetSelectAll(
    permissionData.value[type] as string[],
    ids,
    isAllSelected.value,
  );
};
const formatDate = (dateStr: string) =>
  dateStr ? new Date(dateStr).toLocaleString() : "-";
const copyApiKey = async () => {
  const success = await copyToClipboard(createdApiKey.value);
  if (success) {
    showToast("复制成功", "success");
  } else {
    showToast("复制失败，请手动复制", "error");
  }
};
const copyViewedApiKey = async () => {
  const success = await copyToClipboard(viewedApiKey.value);
  if (success) {
    showToast("复制成功", "success");
  } else {
    showToast("复制失败，请手动复制", "error");
  }
};
const copyRegeneratedApiKey = async () => {
  const success = await copyToClipboard(regeneratedApiKey.value);
  if (success) {
    showToast("复制成功", "success");
  } else {
    showToast("复制失败，请手动复制", "error");
  }
};

let searchTimeout: any = null;
const debouncedSearch = () => {
  clearTimeout(searchTimeout);
  searchTimeout = setTimeout(() => {
    page.value = 1;
    fetchUsers();
  }, 500);
};
const clearSearchQuery = () => {
  clearTimeout(searchTimeout);
  searchQuery.value = "";
  page.value = 1;
  fetchUsers();
};
const resetFilters = () => {
  searchQuery.value = "";
  roleFilter.value = "";
  statusFilter.value = "";
  deptFilter.value = "";
  includeSub.value = false;
  page.value = 1;
  fetchUsers();
};

const fetchPublicConfig = async () => {
  try {
    const res = await axios.get("/api/portal/auth/config/public");
    ssoEnabled.value = res.data?.data?.yovole_sso_enabled === true;
    // LDAP 未启用时「同步 LDAP 用户」整项隐藏 —— 否则点了只会拿到 403
    // 用 ldap_login_available（开关开 **且** 四项必填齐全）而不是 ldap_enabled：
    // 「开了但没配完」是最常见的中间态，此时点同步只会拿到 503。
    ldapSyncAvailable.value = res.data?.data?.ldap_login_available === true;
  } catch (e) {
    console.error("Failed to fetch public config:", e);
  }
};

const onThirdPartySynced = () => {
  fetchUsers();
};

onMounted(async () => {
  // 深链 ?q= 来自角色成员抽屉 / 部门成员列表的「↗」：先落搜索词再拉列表，
  // 避免先请求一次全量再搜
  const deepLinkQuery = typeof route.query.q === "string" ? route.query.q.trim() : "";
  if (deepLinkQuery) {
    searchQuery.value = deepLinkQuery;
  }
  // 深链 ?edit= 来自部门成员列表的「编辑」：等列表回来再从里面取那一行打开，
  // 这样拿到的就是列表同款完整字段（dept_ids / role_ids 等），不必另开一个详情接口。
  const deepLinkEditId = typeof route.query.edit === "string" ? route.query.edit.trim() : "";
  loadDeptOptions();
  await fetchUsers();
  fetchBusinessRoles();
  fetchPublicConfig();
  fetchPendingCount();
  // 「批量重置密码」是否可点取决于平台邮件服务配置：取一次，失败就按不可用处理
  void loadMailServiceStatus();
  // 菜单上标出「哪个同步真的会自己跑」：定时周期一眼可见，不用点开抽屉翻
  void loadSyncStatuses();
  // 资源访问审核整条链路都是管理员专属（pending / reviews / approve 后端全是 require_admin），
  // 非管理员不必白打一个 403；入口本身也只在管理员时渲染。
  if (isAdmin.value) {
    void fetchPendingReviewCount();
  }
  // 深链 ?review=1 来自站内消息里那条「有人申请访问」：直接开审批弹窗，
  // 别让人看完消息还得自己找入口。query 立刻抹掉，避免刷新又弹一次。
  // 同样只对管理员生效：非管理员点这条消息进来只会吃一个 Admin access required。
  if (isAdmin.value && String(route.query.review || "") === "1") {
    const targetRequestId = Number(route.query.request || 0);
    highlightRequestId.value = targetRequestId > 0 ? targetRequestId : null;
    openAccessReviews();
    const { review: _review, request: _request, ...restQuery } = route.query;
    router.replace({ query: restQuery });
  }
  if (deepLinkEditId) {
    const target = users.value.find((item: any) => String(item.id) === deepLinkEditId);
    if (target) {
      await editUser(target);
    }
    // 打开后立刻抹掉 query：否则刷新页面会再弹一次，返回上一页也会被它拽回来
    const { edit: _edit, ...restQuery } = route.query;
    router.replace({ query: restQuery });
  }
});
</script>

<style scoped>
.custom-tooltip {
  position: relative;
}
.custom-tooltip::after {
  content: attr(data-tooltip);
  position: absolute;
  bottom: 120%;
  left: 50%;
  transform: translateX(-50%);
  background: rgba(0, 0, 0, 0.8);
  color: #fff;
  padding: 4px 8px;
  border-radius: 4px;
  font-size: 12px;
  white-space: nowrap;
  visibility: hidden;
  opacity: 0;
  transition: 0.2s;
}
.custom-tooltip:hover::after {
  visibility: visible;
  opacity: 1;
}
</style>
