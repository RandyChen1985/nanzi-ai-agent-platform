<template>
  <div class="space-y-4 sm:space-y-5 px-3 py-3 sm:p-0">
    <!-- Header：与技能工作台一致，搜索进顶栏。
         窄屏也保持「搜索 + 按钮」同一行——搜索 `flex-1` 可收缩、按钮 `shrink-0` 不换行，
         只有控件总宽连 7rem 的搜索底线都放不下时才折行（不再让刷新按钮单独占一行） -->
    <div class="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
      <div class="hidden sm:block min-w-0">
        <h1 class="text-xl sm:text-2xl font-semibold tracking-tight text-[#1d1d1f]">角色管理</h1>
        <p class="text-sm text-[#86868b] mt-1">配置角色权限、菜单能力与用户归属</p>
      </div>

      <div class="flex flex-wrap items-center gap-2.5 sm:gap-3">
        <div class="relative min-w-[7rem] flex-1 sm:w-64 sm:flex-none lg:w-72">
          <span class="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none">
            <svg class="h-4 w-4 text-gray-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
            </svg>
          </span>
          <input
            v-model="searchQuery"
            @input="debouncedSearch"
            type="search"
            placeholder="搜索角色名称或代码..."
            class="w-full pl-9 pr-3 py-2 bg-white border border-black/10 rounded-xl focus:ring-2 focus:ring-primary/20 focus:border-primary outline-none text-sm transition-colors shadow-none"
          />
        </div>

        <button
          v-if="searchQuery.trim()"
          type="button"
          @click="resetFilters"
          class="px-3 py-2 text-sm text-[#86868b] hover:text-[#1d1d1f] bg-white border border-black/10 rounded-xl shadow-none hover:bg-black/[0.03] transition-colors shrink-0"
        >
          清除
        </button>

        <button
          @click="fetchRoles"
          class="p-2 text-[#86868b] hover:text-primary bg-white border border-black/10 rounded-xl shadow-none hover:bg-black/[0.03] transition-colors shrink-0"
          title="刷新列表"
        >
          <svg class="w-4 h-4" :class="{ 'animate-spin': loading }" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
          </svg>
        </button>

        <button
          v-if="canEditRole"
          @click="openCreateDialog"
          class="flex items-center justify-center gap-2 px-4 py-2 bg-primary text-white rounded-xl shadow-none hover:bg-primary-dark transition-colors font-medium text-sm shrink-0"
        >
          <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4" />
          </svg>
          <span class="hidden sm:inline">创建角色</span>
          <span class="sm:hidden">创建</span>
        </button>
      </div>
    </div>

    <!-- Default Role Hint：缺失 default 角色时提示一键初始化 -->
    <div
      v-if="defaultRoleMissing"
      class="flex flex-col sm:flex-row sm:items-center gap-3 sm:gap-4 bg-amber-50/80 border border-amber-200/60 rounded-2xl px-4 py-3.5 shadow-none"
    >
      <div class="flex items-start gap-3 min-w-0 flex-1">
        <svg class="w-5 h-5 text-amber-500 shrink-0 mt-0.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v3.75m-9.303 3.376c-.866 1.5.217 3.374 1.948 3.374h14.71c1.73 0 2.813-1.874 1.948-3.374L13.949 3.378c-.866-1.5-3.032-1.5-3.898 0L2.697 16.126zM12 15.75h.007v.008H12v-.008z" />
        </svg>
        <div class="min-w-0">
          <p class="text-sm font-semibold text-amber-900">尚未初始化 default 角色</p>
          <p class="text-xs text-amber-700 mt-0.5 leading-relaxed">
            新增用户时会自动勾选 default 业务角色，当前角色列表中不存在该角色。建议一键初始化一个空的 default 角色，再按需为其分配权限。
          </p>
        </div>
      </div>
      <button
        type="button"
        @click="initializeDefaultRole"
        :disabled="initializingDefaultRole"
        class="shrink-0 inline-flex items-center justify-center gap-2 px-4 py-2 bg-amber-500 text-white rounded-xl shadow-none hover:bg-amber-600 disabled:opacity-60 disabled:cursor-not-allowed transition-colors font-medium text-sm self-start sm:self-auto"
      >
        <svg v-if="initializingDefaultRole" class="w-4 h-4 animate-spin" fill="none" viewBox="0 0 24 24">
          <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
          <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"></path>
        </svg>
        <svg v-else class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4" />
        </svg>
        <span>{{ initializingDefaultRole ? '初始化中...' : '一键初始化 default 角色' }}</span>
      </button>
    </div>

    <!-- Loading -->
    <div v-if="loading" class="flex flex-col items-center justify-center py-16">
      <div class="w-10 h-10 border-4 border-primary border-t-transparent rounded-full animate-spin"></div>
      <p class="text-sm text-[#86868b] mt-4 font-medium">加载角色列表...</p>
    </div>

    <!-- Empty -->
    <div
      v-else-if="roles.length === 0"
      class="flex flex-col items-center justify-center min-h-[320px] bg-white border border-black/5 rounded-2xl shadow-none px-6"
    >
      <svg class="w-14 h-14 text-gray-300" fill="none" stroke="currentColor" viewBox="0 0 24 24">
        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0zm6 3a2 2 0 11-4 0 2 2 0 014 0zM7 10a2 2 0 11-4 0 2 2 0 014 0z" />
      </svg>
      <template v-if="isSearchEmpty">
        <p class="text-sm text-gray-500 mt-4 font-semibold">无匹配「{{ searchQuery.trim() }}」的角色</p>
        <p class="text-xs text-gray-400 mt-1">试试其他关键词，或清除搜索后浏览全部</p>
        <button
          type="button"
          @click="resetFilters"
          class="mt-5 px-4 py-2 text-sm font-medium text-primary border border-primary/20 rounded-xl hover:bg-primary/5 transition-colors shadow-none"
        >
          清除搜索
        </button>
      </template>
      <template v-else>
        <p class="text-sm text-gray-500 mt-4 font-semibold">暂无角色</p>
        <p class="text-xs text-gray-400 mt-1">创建角色后可为用户分配权限与菜单能力</p>
        <button
          v-if="canEditRole"
          type="button"
          @click="openCreateDialog"
          class="mt-5 px-4 py-2 text-sm font-medium text-white bg-primary hover:bg-primary-dark rounded-xl transition-colors shadow-none"
        >
          创建角色
        </button>
      </template>
    </div>

    <!-- Role List -->
    <div v-else>
      <!-- Desktop Table -->
      <div v-if="!isMobile" class="bg-white border border-black/5 shadow-none rounded-2xl overflow-hidden">
        <div class="overflow-x-auto">
          <table class="min-w-full divide-y divide-black/5">
            <thead class="bg-gray-50">
              <tr>
                <th class="px-5 py-3 text-left text-xs font-semibold text-[#86868b] uppercase tracking-wider">角色</th>
                <th class="px-5 py-3 text-left text-xs font-semibold text-[#86868b] uppercase tracking-wider">描述</th>
                <th
                  class="px-5 py-3 text-left text-xs font-semibold text-[#86868b] uppercase tracking-wider"
                  :aria-sort="userCountAriaSort"
                >
                  <!-- 用户数可点排序：首次点击倒序（人多→人少），再点切升序 -->
                  <button
                    type="button"
                    @click="toggleUserCountSort"
                    class="inline-flex items-center gap-1 uppercase tracking-wider transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/30 rounded"
                    :class="sortBy === 'user_count' ? 'text-primary' : 'text-gray-500 hover:text-gray-800'"
                    :title="userCountSortTitle"
                  >
                    用户数
                    <span class="inline-flex flex-col items-center leading-none -space-y-0.5" aria-hidden="true">
                      <svg
                        class="w-3 h-3"
                        :class="sortBy === 'user_count' && sortOrder === 'asc' ? 'text-primary' : 'text-gray-300'"
                        fill="none" stroke="currentColor" viewBox="0 0 24 24"
                      >
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="3" d="M5 15l7-7 7 7" />
                      </svg>
                      <svg
                        class="w-3 h-3"
                        :class="sortBy === 'user_count' && sortOrder === 'desc' ? 'text-primary' : 'text-gray-300'"
                        fill="none" stroke="currentColor" viewBox="0 0 24 24"
                      >
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="3" d="M19 9l-7 7-7-7" />
                      </svg>
                    </span>
                  </button>
                </th>
                <th class="px-5 py-3 text-left text-xs font-semibold text-[#86868b] uppercase tracking-wider">创建时间</th>
                <th class="px-5 py-3 text-right text-xs font-semibold text-[#86868b] uppercase tracking-wider">操作</th>
              </tr>
            </thead>
            <tbody class="bg-white divide-y divide-black/5">
              <tr v-for="role in roles" :key="role.id" class="group hover:bg-black/[0.02] transition-colors">
                <td class="px-5 py-4 whitespace-nowrap">
                  <div class="flex items-center gap-2.5 min-w-0">
                    <div class="flex items-center justify-center w-9 h-9 rounded-xl bg-primary/5 text-primary shrink-0">
                      <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z" />
                      </svg>
                    </div>
                    <div class="min-w-0">
                      <div class="flex items-center gap-1.5 flex-wrap">
                        <span class="text-sm font-semibold text-gray-900">{{ role.name }}</span>
                        <span
                          v-if="isSystemRole(role)"
                          class="shrink-0 px-1.5 py-0.5 text-[9px] font-semibold rounded-full bg-slate-100 text-slate-600"
                        >系统</span>
                        <span
                          v-if="uiModeBadge(role)"
                          class="shrink-0 px-1.5 py-0.5 text-[9px] font-semibold rounded-full"
                          :class="uiModeBadge(role)?.cls"
                        >{{ uiModeBadge(role)?.label }}</span>
                      </div>
                      <div class="mt-0.5 flex items-center gap-1.5 text-xs text-gray-400">
                        <span class="font-mono bg-gray-100 text-gray-600 px-1.5 py-0.5 rounded text-[10px]">{{ role.code }}</span>
                        <span class="text-gray-300">·</span>
                        <span class="font-mono">#{{ role.id }}</span>
                      </div>
                    </div>
                  </div>
                </td>
                <td class="px-5 py-4 text-sm text-gray-500 max-w-xs truncate" :title="role.description">
                  {{ role.description || '—' }}
                </td>
                <td class="px-5 py-4 whitespace-nowrap">
                  <!-- 用户数是入口：点开右侧抽屉就地看成员、移出、启停 -->
                  <button
                    type="button"
                    @click="openMembersDrawer(role)"
                    class="inline-flex items-center gap-1 bg-black/[0.04] hover:bg-primary/5 hover:text-primary-dark text-[#1d1d1f] px-2 py-0.5 rounded-lg text-xs font-medium transition-colors"
                    :title="`查看并管理「${role.name}」的成员`"
                  >
                    {{ role.user_count }}
                    <svg class="w-3 h-3 opacity-50" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M9 5l7 7-7 7" />
                    </svg>
                  </button>
                </td>
                <td class="px-5 py-4 whitespace-nowrap text-sm text-gray-500 font-mono">
                  {{ formatDate(role.created_at) }}
                </td>
                <td class="px-5 py-4 whitespace-nowrap text-right text-sm font-medium">
                  <div class="flex justify-end items-center gap-1">
                    <button
                      v-if="canEditRole"
                      @click="editRole(role)"
                      class="p-1.5 rounded-lg text-primary hover:bg-primary/5 transition-colors"
                      title="编辑角色"
                    >
                      <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z" /></svg>
                    </button>
                    <button
                      v-if="canEditRole"
                      @click="openPermissionDialog(role)"
                      class="p-1.5 rounded-lg text-primary hover:bg-primary/5 transition-colors"
                      title="分配权限"
                    >
                      <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z" /></svg>
                    </button>
                    <button
                      v-if="canEditRole"
                      @click="openUserAssignmentDialog(role)"
                      class="p-1.5 rounded-lg text-emerald-600 hover:bg-emerald-50 transition-colors"
                      title="分配用户"
                    >
                      <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4.354a4 4 0 110 5.292M15 21H3v-1a6 6 0 0112 0v1zm0 0h6v-1a6 6 0 00-9-5.197M13 7a4 4 0 11-8 0 4 4 0 018 0z" /></svg>
                    </button>
                    <button
                      v-if="canDeleteRole && !isSystemRole(role)"
                      @click="confirmDelete(role)"
                      class="p-1.5 rounded-lg text-gray-400 hover:text-red-600 hover:bg-red-50 transition-all opacity-0 group-hover:opacity-100 focus:opacity-100"
                      title="删除角色"
                    >
                      <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" /></svg>
                    </button>
                    <span
                      v-if="!canEditRole && !canDeleteRole"
                      class="text-xs text-gray-300 px-1"
                      title="当前账号没有角色编辑或删除权限"
                    >—</span>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="bg-[#f5f5f7]/60 px-4 py-3 border-t border-black/5 flex flex-col sm:flex-row items-center justify-between gap-3">
          <div class="text-sm text-gray-700">
            共 {{ total }} 条，第 {{ page }}/{{ totalPages }} 页
          </div>
          <div class="flex gap-2 w-full sm:w-auto">
            <button @click="page > 1 && (page--, fetchRoles())" :disabled="page <= 1" class="flex-1 sm:flex-none px-4 py-2 border border-black/10 rounded-xl bg-white hover:bg-black/[0.03] disabled:opacity-50 text-sm font-medium shadow-none">上一页</button>
            <button @click="page < totalPages && (page++, fetchRoles())" :disabled="page >= totalPages" class="flex-1 sm:flex-none px-4 py-2 border border-black/10 rounded-xl bg-white hover:bg-black/[0.03] disabled:opacity-50 text-sm font-medium shadow-none">下一页</button>
          </div>
        </div>
      </div>

      <!-- Mobile Card List（方案 B：轻统计分段排序条 + 左时间右带字轻胶囊操作） -->
      <div v-else class="space-y-3">
        <!-- 移动端没有表头，用同一份排序状态提供等价入口 -->
        <div class="flex items-center justify-between gap-3 px-0.5 text-xs text-gray-500">
          <span>共 <strong class="font-semibold text-gray-700 tabular-nums">{{ total }}</strong> 个角色</span>
          <div class="inline-flex items-center rounded-xl bg-black/[0.06] p-0.5 text-[11px] font-medium">
            <button
              type="button"
              class="rounded-md px-2.5 py-1 transition-colors"
              :class="sortBy === 'created_at' ? 'bg-white text-gray-900 font-semibold shadow-none' : 'text-gray-500 hover:text-gray-800'"
              @click="resetSortToDefault"
            >
              默认
            </button>
            <button
              type="button"
              @click="toggleUserCountSort"
              class="inline-flex items-center gap-1 rounded-md px-2.5 py-1 transition-colors"
              :class="sortBy === 'user_count' ? 'bg-white text-primary font-semibold shadow-none' : 'text-gray-500 hover:text-gray-800'"
              :title="userCountSortTitle"
            >
              <span>用户数</span>
              <span v-if="sortBy === 'user_count'" class="font-mono text-[10px] leading-none">
                {{ sortOrder === 'desc' ? '↓' : '↑' }}
              </span>
            </button>
          </div>
        </div>

        <div
          v-for="role in roles"
          :key="role.id"
          class="bg-white border border-black/5 rounded-2xl p-3.5 shadow-none"
        >
          <div class="flex justify-between items-start gap-2.5">
            <div class="flex items-start gap-2.5 min-w-0 flex-1">
              <div class="flex items-center justify-center w-9 h-9 rounded-xl bg-primary/5 text-primary shrink-0">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z" />
                </svg>
              </div>
              <div class="min-w-0 flex-1">
                <div class="flex items-center gap-1.5 flex-wrap">
                  <h3 class="text-sm font-bold text-gray-900 truncate">{{ role.name }}</h3>
                  <span
                    v-if="isSystemRole(role)"
                    class="shrink-0 px-1.5 py-0.5 text-[9px] font-semibold rounded-full bg-slate-100 text-slate-600"
                  >系统</span>
                  <span
                    v-if="uiModeBadge(role)"
                    class="shrink-0 px-1.5 py-0.5 text-[9px] font-semibold rounded-full"
                    :class="uiModeBadge(role)?.cls"
                  >{{ uiModeBadge(role)?.label }}</span>
                </div>
                <p class="text-[11px] font-mono text-gray-500 mt-0.5 truncate" :title="role.code">{{ role.code }}</p>
              </div>
            </div>
            <button
              type="button"
              @click="openMembersDrawer(role)"
              class="inline-flex items-center gap-1 bg-gray-100 hover:bg-primary/5 hover:text-primary-dark text-gray-700 border border-gray-200/80 px-2 py-0.5 rounded-full text-[11px] font-semibold shrink-0 transition-colors"
              :title="`查看并管理「${role.name}」的成员`"
            >
              <span>{{ role.user_count }} 用户</span>
              <svg class="w-3 h-3 opacity-50" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M9 5l7 7-7 7" />
              </svg>
            </button>
          </div>

          <p class="mt-2.5 text-xs text-gray-500 line-clamp-2 leading-relaxed">
            {{ role.description || '暂无描述' }}
          </p>

          <div class="flex justify-between items-center gap-2 pt-3 mt-3 border-t border-gray-100">
            <span class="text-[10.5px] text-gray-400 font-mono shrink-0">#{{ role.id }} · {{ formatDate(role.created_at).split(' ')[0] }}</span>
            <div class="flex flex-wrap items-center justify-end gap-1.5">
              <button
                v-if="canEditRole"
                type="button"
                @click="editRole(role)"
                class="rounded-md border border-primary/25 bg-primary/5 px-2 py-1 text-[11px] font-medium text-primary hover:bg-primary/10 transition-colors"
                title="编辑角色"
              >
                编辑
              </button>
              <button
                v-if="canEditRole"
                type="button"
                @click="openPermissionDialog(role)"
                class="rounded-md border border-primary/25 bg-primary/5 px-2 py-1 text-[11px] font-medium text-primary hover:bg-primary/10 transition-colors"
                title="分配权限"
              >
                权限
              </button>
              <button
                v-if="canEditRole"
                type="button"
                @click="openUserAssignmentDialog(role)"
                class="rounded-md border border-emerald-200 bg-emerald-50 px-2 py-1 text-[11px] font-medium text-emerald-700 hover:bg-emerald-100 transition-colors"
                title="分配用户"
              >
                用户
              </button>
              <button
                v-if="canDeleteRole && !isSystemRole(role)"
                type="button"
                @click="confirmDelete(role)"
                class="rounded-md border border-red-200 bg-red-50 px-2 py-1 text-[11px] font-medium text-red-600 hover:bg-red-100 transition-colors"
                title="删除角色"
              >
                删
              </button>
              <span v-if="!canEditRole && !canDeleteRole" class="text-xs text-gray-300 px-1">—</span>
            </div>
          </div>
        </div>

        <div class="bg-white border border-black/5 rounded-2xl px-4 py-3 shadow-none flex flex-col sm:flex-row items-center justify-between gap-2.5">
          <div class="text-xs sm:text-sm text-gray-700">
            共 {{ total }} 条，第 {{ page }}/{{ totalPages }} 页
          </div>
          <div class="flex gap-2 w-full sm:w-auto">
            <button @click="page > 1 && (page--, fetchRoles())" :disabled="page <= 1" class="flex-1 sm:flex-none px-4 py-2 border border-black/10 rounded-xl hover:bg-black/[0.03] disabled:opacity-50 text-xs sm:text-sm font-medium shadow-none">上一页</button>
            <button @click="page < totalPages && (page++, fetchRoles())" :disabled="page >= totalPages" class="flex-1 sm:flex-none px-4 py-2 border border-black/10 rounded-xl hover:bg-black/[0.03] disabled:opacity-50 text-xs sm:text-sm font-medium shadow-none">下一页</button>
          </div>
        </div>
      </div>
    </div>

    <!-- Create/Edit Dialog -->
    <Teleport to="body">
      <div v-if="showCreateDialog || showEditDialog" class="fixed inset-0 z-[9990] flex items-center justify-center bg-black/40 backdrop-blur-[2px]" @click.self="closeDialogs">
        <div
          class="bg-white p-6 w-full max-w-md flex flex-col"
          :class="isMobile ? 'h-full rounded-none' : 'rounded-2xl border border-black/5 shadow-none'"
        >
          <div class="flex justify-between items-center mb-4">
              <h2 class="text-xl font-semibold tracking-tight text-[#1d1d1f]">{{ showEditDialog ? '编辑角色' : '创建角色' }}</h2>
              <button v-if="isMobile" @click="closeDialogs" class="p-2 text-gray-400">
                  <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" /></svg>
              </button>
          </div>

          <div class="space-y-4 flex-1 overflow-y-auto pr-1">
              <div>
                  <label class="block text-xs font-bold text-gray-400 uppercase mb-1">角色代码</label>
                  <input
                    v-model="formData.code"
                    type="text"
                    :disabled="showEditDialog"
                    class="w-full border border-gray-300 rounded-lg px-4 py-2 focus:outline-none focus:ring-2 focus:ring-primary disabled:bg-gray-100 text-sm"
                    placeholder="例如: finance_manager"
                  />
                  <p class="text-[10px] text-gray-400 mt-1">
                    唯一标识符，创建后不可修改；admin 为系统保留（持有即等于管理员），不可使用。default / system / miniprogram_user 属内置角色，可以创建但不可删除。
                  </p>
              </div>

              <div>
                  <label class="block text-xs font-bold text-gray-400 uppercase mb-1">角色名称</label>
                  <input
                    v-model="formData.name"
                    type="text"
                    class="w-full border border-gray-300 rounded-lg px-4 py-2 focus:outline-none focus:ring-2 focus:ring-primary text-sm"
                    placeholder="例如: 财务经理"
                  />
              </div>

              <div>
                  <label class="block text-xs font-bold text-gray-400 uppercase mb-1">描述</label>
                  <textarea
                    v-model="formData.description"
                    rows="3"
                    class="w-full border border-gray-300 rounded-lg px-4 py-2 focus:outline-none focus:ring-2 focus:ring-primary text-sm"
                    placeholder="角色职责描述..."
                  ></textarea>
              </div>

              <div v-if="showEditDialog" class="rounded-xl border border-dashed border-gray-200 bg-gray-50/70 p-3">
                  <div class="flex items-center justify-between">
                      <span class="text-xs font-bold text-gray-700">界面模式</span>
                      <span class="text-[10px] text-gray-400">默认两种都可用</span>
                  </div>
                  <p class="mt-1 mb-2 text-[10px] leading-relaxed text-gray-500">
                      关掉一种后，该角色下所有成员只能用剩下的那种。用户级别没有覆盖入口，改这里就是唯一开关。
                  </p>
                  <div class="space-y-1.5">
                      <button
                        v-for="option in uiModeSwitchOptions"
                        :key="option.value"
                        type="button"
                        role="switch"
                        :aria-checked="uiModeSwitches[option.value]"
                        :disabled="isEditingAdminRole"
                        class="flex w-full items-center gap-3 rounded-lg border px-3 py-2 text-left transition-colors"
                        :class="[
                          uiModeSwitches[option.value]
                            ? 'border-gray-200 bg-white'
                            : 'border-dashed border-gray-300 bg-gray-50',
                          isEditingAdminRole ? 'cursor-not-allowed opacity-60' : 'hover:border-gray-300',
                        ]"
                        @click="toggleUiMode(option.value)"
                      >
                          <span class="min-w-0 flex-1">
                              <span
                                class="block text-xs font-semibold"
                                :class="uiModeSwitches[option.value] ? 'text-gray-800' : 'text-gray-400'"
                              >{{ option.label }}</span>
                              <span class="block text-[10px] leading-snug text-gray-400">{{ option.desc }}</span>
                          </span>
                          <span
                            class="relative h-5 w-9 flex-shrink-0 rounded-full transition-colors"
                            :class="uiModeSwitches[option.value] ? 'bg-primary' : 'bg-gray-300'"
                          >
                              <span
                                class="absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-all"
                                :class="uiModeSwitches[option.value] ? 'left-[18px]' : 'left-0.5'"
                              ></span>
                          </span>
                      </button>
                  </div>
                  <p v-if="isEditingAdminRole" class="mt-2 text-[10px] text-amber-600">
                      管理员角色不允许禁用任何界面模式：禁了专业模式等于把人锁在管理台外面。
                  </p>
              </div>

              <div v-if="error" class="bg-red-50 border border-red-200 rounded-lg p-3 text-xs text-red-800 animate-shake">
                  {{ error }}
              </div>
          </div>

          <div class="mt-6 flex flex-col sm:flex-row justify-end gap-2 pt-4 border-t border-black/5">
            <button @click="closeDialogs" class="order-2 sm:order-1 px-4 py-2.5 border border-black/10 rounded-xl hover:bg-black/[0.03] text-sm font-medium shadow-none">
              取消
            </button>
            <button
              @click="saveRole"
              :disabled="submitting"
              class="order-1 sm:order-2 px-4 py-2.5 bg-primary text-white rounded-xl hover:bg-primary-dark disabled:opacity-50 text-sm font-semibold shadow-none"
            >
              {{ submitting ? '保存中...' : (showEditDialog ? '保存更新' : '立即创建') }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- Permission Dialog -->
    <Teleport to="body">
      <div v-if="showPermissionDialog" class="fixed inset-0 z-[9990] flex items-center justify-center bg-black/40 backdrop-blur-[2px]" @click.self="closePermissionDialog">
          <div
              class="bg-white flex flex-col border border-black/5 shadow-none transition-all duration-300 overflow-hidden"
              :class="isMobile ? 'w-full h-full rounded-none min-h-0' : 'rounded-2xl p-6 w-full max-w-4xl max-h-[90vh] min-h-0'"
          >
              <!-- Header -->
              <div class="flex-shrink-0 px-4 py-4 sm:px-0 sm:pt-0 border-b border-gray-100 sm:border-0 flex justify-between items-center">
                  <div>
                      <h2 class="text-xl font-semibold tracking-tight text-[#1d1d1f] flex items-center gap-2">
                          分配权限
                          <span v-if="!isMobile" class="text-xs font-normal text-gray-400 bg-gray-50 px-2 py-0.5 rounded border">{{ currentRole?.code }}</span>
                      </h2>
                      <p class="text-xs text-gray-500 mt-0.5">当前角色: <span class="font-bold text-gray-700">{{ currentRole?.name }}</span></p>
                  </div>
                  <button v-if="isMobile" @click="closePermissionDialog" class="p-2 text-gray-400">
                      <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" /></svg>
                  </button>
              </div>

              <!-- Main Tabs (Assets vs UI) -->
              <div class="flex-shrink-0 flex items-center space-x-1 p-1 bg-black/[0.05] rounded-2xl my-4 sm:my-6 w-full max-w-md mx-auto">
                  <button
                      @click="activeMainTab = 'assets'"
                      :class="activeMainTab === 'assets' ? 'bg-white text-primary shadow-none' : 'text-[#86868b] hover:text-[#1d1d1f]'"
                      class="flex-1 py-2 rounded-lg text-xs font-semibold transition-all"
                  >
                      资产授权
                  </button>
                  <button
                      @click="activeMainTab = 'ui'"
                      :class="activeMainTab === 'ui' ? 'bg-white text-primary shadow-none' : 'text-[#86868b] hover:text-[#1d1d1f]'"
                      class="flex-1 py-2 rounded-lg text-xs font-semibold transition-all"
                  >
                      菜单功能
                  </button>
                  <button
                      @click="activeMainTab = 'quota'"
                      :class="activeMainTab === 'quota' ? 'bg-white text-primary shadow-none' : 'text-[#86868b] hover:text-[#1d1d1f]'"
                      class="flex-1 py-2 rounded-lg text-xs font-semibold transition-all"
                  >
                      额度
                  </button>
              </div>

              <div class="flex-1 min-h-0 overflow-hidden flex flex-col px-4 sm:px-0">
                  <!-- Tab 1: Data Assets -->
                  <template v-if="activeMainTab === 'assets'">
                      <div class="flex flex-col flex-1 min-h-0 gap-2">
                      <!-- Resource Type Tabs：固定高度，避免被下方列表 flex 挤没 -->
                      <div class="flex-shrink-0 overflow-x-auto scrollbar-hide">
                          <div class="inline-flex min-w-full sm:min-w-0 items-center gap-1 p-1 bg-black/[0.05] rounded-2xl">
                              <button
                                  v-for="type in resourceTypes"
                                  :key="type"
                                  @click="activeResTab = type"
                                  :class="[
                                      activeResTab === type
                                          ? 'bg-white shadow-none ' + resourceConfig[type].tabTextActive
                                          : 'text-gray-600 hover:text-gray-800 hover:bg-white/50'
                                  ]"
                                  class="shrink-0 px-2.5 sm:px-3 py-2 font-bold text-xs leading-snug transition-all whitespace-nowrap inline-flex items-center gap-1.5 rounded-lg"
                              >
                                  <span
                                      class="inline-flex h-4 w-4 shrink-0 items-center justify-center [&>svg]:h-full [&>svg]:w-full"
                                      v-html="resourceConfig[type].icon"
                                  />
                                  <span>{{ resourceConfig[type].label }}</span>
                                  <span
                                      class="text-[10px] leading-none min-w-[1.25rem] text-center px-1.5 py-0.5 rounded-full bg-gray-100 text-gray-600"
                                      :class="activeResTab === type ? 'bg-gray-50' : ''"
                                  >
                                      {{ resourceTabCount(type) }}
                                  </span>
                              </button>
                          </div>
                      </div>

                      <!-- 可用模型页固定说明：这里的语义与 element:/menu: 相反 -->
                      <p
                          v-if="activeResTab === 'models'"
                          class="flex-shrink-0 text-[10px] sm:text-xs text-gray-500 leading-tight px-1"
                      >未配置 = 不限制；配置后只能在勾选的模型（与其角色白名单取并集）中手动切换。</p>

                      <!-- 可用模型搜索：只在模型较多时出现；命中之外，已勾选项也会置顶保留 -->
                      <div v-if="activeResTab === 'models' && showModelSearch" class="flex-shrink-0 px-1">
                          <input
                              v-model="modelSearchQuery"
                              type="search"
                              placeholder="搜索模型…"
                              class="w-full sm:w-56 rounded-lg border border-gray-200 bg-white px-2 py-1 text-[11px] text-gray-700 outline-none focus:border-primary/40 dark:border-gray-600 dark:bg-gray-900 dark:text-gray-200"
                          />
                      </div>

                      <!-- Checkbox List -->
                      <div class="flex-1 min-h-0 overflow-y-auto bg-[#f5f5f7]/50 p-3 sm:p-4 rounded-2xl border border-black/5">
                          <!-- Mobile Hint -->
                          <div v-if="activeResTab === 'agents'" class="mb-3 bg-primary/5 border border-primary/10 rounded-lg p-2.5 flex items-start gap-2">
                              <svg class="w-4 h-4 text-primary mt-0.5 flex-shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                              </svg>
                              <p class="text-[10px] sm:text-xs text-primary-dark leading-tight">此处仅配置<b>系统级</b>公共智能体权限。</p>
                          </div>

                          <div v-if="loadingResources" class="flex flex-col items-center justify-center py-12 gap-3">
                              <div class="relative">
                                  <div class="w-9 h-9 rounded-full border-[3px] border-primary/10"></div>
                                  <div class="absolute inset-0 w-9 h-9 rounded-full border-[3px] border-primary border-t-transparent animate-spin"></div>
                              </div>
                              <div class="text-center space-y-0.5">
                                  <p class="text-sm font-medium text-gray-600">正在加载权限资源</p>
                                  <p class="text-xs text-gray-400">请稍候…</p>
                              </div>
                          </div>
                          <div v-if="activeResTab === 'forbidden_configs'" class="space-y-4 text-left">
                              <div class="bg-red-50 border border-red-100 rounded-lg p-2.5 flex items-start gap-2 mb-2 select-none">
                                  <svg class="w-4 h-4 text-red-500 mt-0.5 flex-shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"/>
                                  </svg>
                                  <div class="text-[10px] sm:text-xs text-red-700 leading-tight">
                                      <p class="font-bold mb-0.5">安全策略与黑名单说明</p>
                                      <p class="opacity-80">配置禁用工具后该角色下的用户完全无法调用该工具。配置禁用命令后，当智能体尝试替该角色下的用户运行含有敏感词的系统命令时，将被运行时强行拦截。</p>
                                  </div>
                              </div>

                              <ForbiddenResourceTabs
                                  v-model:forbidden-tools="permissionData.forbidden_tools"
                                  v-model:forbidden-skills="permissionData.forbidden_skills"
                                  v-model:commands-text="forbiddenCommandsText"
                                  command-subject="该角色下的用户"
                              />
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
                          <!-- 失联开关是独立工具条，不能和下面的列表串成 v-if/v-else 链：
                               否则只要存在失联库，列表分支就永不渲染（勾了开关也是空白） -->
                          <div v-if="modelResourceEntries.length === 0" class="text-center py-10 text-gray-500 text-xs italic">{{ emptyResourceText }}</div>
                          <div v-else class="grid grid-cols-1 xs:grid-cols-2 lg:grid-cols-3 gap-2">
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
                                  class="flex items-start p-2.5 rounded-xl border border-black/5 transition-colors shadow-none group bg-white"
                                  :class="[
                                      isPrivateKnowledgeBase(res)
                                        ? 'opacity-70 cursor-not-allowed border-gray-200 bg-gray-50/60'
                                        : isMissingKnowledgeBase(res)
                                          ? isSelectedDatasetResource(res)
                                            // 已授权 + 失联：保持可读、可取消，不做灰化
                                            ? 'border-amber-300 bg-amber-50/60 cursor-pointer'
                                            : 'opacity-70 cursor-not-allowed border-amber-200 bg-amber-50/40'
                                          : 'cursor-pointer hover:border-blue-200',
                                      resCardActiveClass(res.id)
                                  ]"
                                  :title="
                                      isPrivateKnowledgeBase(res)
                                        ? '个人私有知识库不参与授权：只有创建人自己可见，勾选后成员也不会获得访问权'
                                        : isMissingKnowledgeBase(res)
                                          ? isSelectedDatasetResource(res)
                                            ? '该知识库已在 RAGFlow 失联：此前分配的授权仍保留，库恢复后自动生效；取消勾选并保存即可移除'
                                            : '该知识库已在 RAGFlow 失联，不可分配权限'
                                          : undefined
                                  "
                              >
                                  <input
                                      type="checkbox"
                                      :value="res.id"
                                      v-model="(permissionData as any)[activeResTab]"
                                      :disabled="
                                          isPrivateKnowledgeBase(res) ||
                                          (isMissingKnowledgeBase(res) && !isSelectedDatasetResource(res))
                                      "
                                      class="h-4 w-4 rounded mt-0.5 flex-shrink-0 border-gray-300 focus:ring-2 disabled:cursor-not-allowed disabled:opacity-50"
                                      :class="resCheckboxClass()"
                                  />
                                  <div class="ml-2.5 min-w-0 flex-1">
                                      <div class="flex items-center gap-1.5 mb-0.5 min-w-0">
                                          <span class="font-bold text-gray-900 block truncate text-xs leading-tight">{{ res.platform_name || res.display_name || res.name }}</span>
                                          <span
                                            v-if="res.method"
                                            class="flex-shrink-0 text-[9px] px-1 py-0.5 rounded font-mono font-bold leading-none"
                                            :class="methodBadgeClass(res.method)"
                                          >{{ res.method }}</span>
                                          <span
                                            v-if="isMissingKnowledgeBase(res)"
                                            class="flex-shrink-0 text-[9px] px-1.5 py-0.5 rounded-full bg-amber-100 text-amber-700 font-semibold leading-none"
                                          >失联</span>
                                          <span
                                            v-if="activeResTab === 'datasets'"
                                            class="flex-shrink-0 text-[9px] px-1.5 py-0.5 rounded-full font-semibold leading-none"
                                            :class="knowledgeScopeBadge(res).cls"
                                          >{{ knowledgeScopeBadge(res).label }}</span>
                                          <span
                                            v-if="isDisabledModel(res)"
                                            class="flex-shrink-0 text-[9px] px-1.5 py-0.5 rounded-full bg-gray-100 text-gray-500 font-semibold leading-none"
                                          >{{ DISABLED_MODEL_LABEL }}</span>
                                      </div>
                                      <span
                                        v-if="res.path"
                                        class="text-gray-500 text-[9px] block truncate font-mono leading-tight"
                                      >{{ res.path }}</span>
                                      <span class="text-gray-400 text-[9px] block truncate font-mono">{{ res.description || res.id }}</span>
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
                                      >{{ agentRestrictionCount(res.id) }}</span>
                                  </button>
                              </label>
                              </template>
                          </div>
                      </div>
                      <div v-if="activeResTab !== 'forbidden_configs'" class="flex-shrink-0 flex justify-between items-center py-1 text-[10px] text-gray-500 px-1">
                          <span>已勾选: <b class="text-primary">{{ (permissionData as any)[activeResTab].length }}</b></span>
                          <button
                              @click="toggleSelectAll"
                              class="font-bold hover:underline text-primary"
                          >
                              {{ isAllSelected ? '全部取消' : '全选本页' }}
                          </button>
                      </div>
                      </div>
                  </template>

                  <!-- Tab 2: UI Interface Permissions -->
                  <template v-else-if="activeMainTab === 'ui'">
                      <div class="flex-1 overflow-y-auto bg-gray-50 p-3 sm:p-6 rounded-xl border border-gray-200">
                          <div class="space-y-4">
                              <div
                                  v-if="permissionTreeError"
                                  class="mb-2 flex items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] text-amber-800"
                              >
                                  <span>权限树加载失败，已禁用保存（空树提交会清空该角色的全部菜单权限）。</span>
                                  <button type="button" class="rounded-md bg-amber-600 px-2 py-0.5 font-bold text-white" @click="loadPermissionTree">重试</button>
                              </div>
                              <MenuAccessTree
                                  :tree="permissionTree"
                                  :menus="permissionData.menus"
                                  :elements="permissionData.elements"
                                  :inherited-menus="[]"
                                  :inherited-elements="[]"
                                  :disabled="loadingPermissions"
                                  @toggle-menu="toggleTreeItem"
                                  @toggle-element="toggleTreeItem"
                                  @toggle-menu-descendants="toggleMenuDescendants"
                              />
                          </div>
                      </div>
                      <div class="mt-2 mb-2 text-[10px] text-gray-400 italic px-1 flex justify-between">
                          <span>勾菜单只授予入口；功能点单独勾选，或用行内「全选」批量授予</span>
                          <span class="text-primary font-bold">已选菜单: {{ permissionData.menus.length }}</span>
                      </div>
                  </template>

                  <!-- Tab 3: Quota -->
                  <template v-else-if="activeMainTab === 'quota'">
                      <div class="flex-1 min-h-0 overflow-y-auto px-1">
                          <QuotaPolicyPanel
                              v-if="currentRole"
                              scope-type="role"
                              :scope-id="currentRole.id"
                          />
                      </div>
                  </template>
              </div>

              <div class="flex-shrink-0 p-4 sm:p-0 mt-2 sm:mt-6 flex flex-col sm:flex-row justify-end gap-2 sm:pt-4 border-t border-gray-100 sm:border-t-0">
                  <button @click="closePermissionDialog" class="order-2 sm:order-1 px-4 py-2.5 border border-black/10 rounded-xl hover:bg-black/[0.03] text-sm font-medium shadow-none">{{ activeMainTab === 'quota' ? '关闭' : '取消' }}</button>
                  <button
                      v-if="activeMainTab !== 'quota'"
                      @click="savePermissions"
                      :disabled="submittingPerms || !permissionTreeReady"
                      class="order-1 sm:order-2 px-4 py-2.5 bg-primary text-white rounded-lg hover:bg-primary-dark disabled:opacity-50 text-sm font-bold shadow-none"
                  >
                      {{ submittingPerms ? '...' : '确认并保存配置' }}
                  </button>
              </div>
          </div>
      </div>
    </Teleport>

    <!-- 智能体级功能限定：角色 × 单个智能体 × 工具/MCP工具/技能（与全局禁用取并集） -->
    <AgentRestrictionDialog
        v-model="showAgentRestrictionDialog"
        kind="role"
        :scope-id="currentRole?.id ?? null"
        :agent-id="agentRestrictionTargetId"
        :agent-label="agentRestrictionTargetLabel"
        @saved="onAgentRestrictionSaved"
    />

    <!-- User Assignment Dialog (Refactored to Dual Column) -->
    <Teleport to="body">
      <div v-if="showUserAssignmentDialog" class="fixed inset-0 z-[9990] flex items-center justify-center bg-black/45 backdrop-blur-sm" @click.self="requestCloseUserAssignmentDialog">
          <div
              class="bg-white flex flex-col border border-black/5 shadow-none transition-all duration-500 overflow-hidden"
              :class="isMobile ? 'w-full h-full rounded-none' : 'rounded-2xl p-4 w-full max-w-6xl max-h-[92vh]'"
              role="dialog"
              aria-modal="true"
              aria-labelledby="assign-users-title"
          >
              <!-- Header：标题与角色信息同一行，压缩纵向占用 -->
              <div class="px-3 py-2 sm:px-1 sm:pt-0 border-b border-gray-100 sm:border-0 flex justify-between items-center gap-3 mb-2">
                  <div class="flex items-center gap-3 flex-wrap min-w-0">
                      <h2 id="assign-users-title" class="text-lg font-semibold text-[#1d1d1f] tracking-tight flex items-center gap-2 shrink-0">
                          分配角色用户
                          <span
                              v-if="hasUnsavedChanges"
                              class="px-2 py-0.5 text-[10px] font-bold rounded-full bg-amber-100 text-amber-700 border border-amber-200"
                          >未保存</span>
                      </h2>
                      <p class="text-xs text-gray-500 flex items-center gap-1.5 min-w-0">
                          <span class="inline-block w-2 h-2 rounded-full bg-primary shrink-0"></span>
                          <span class="shrink-0">当前角色:</span>
                          <span class="font-bold text-gray-800 bg-gray-100 px-2 py-0.5 rounded truncate">{{ currentRole?.name }} ({{ currentRole?.code }})</span>
                          <span v-if="loadingAssigned" class="text-gray-400 shrink-0">· 加载成员中...</span>
                      </p>
                  </div>
                  <button
                      @click="requestCloseUserAssignmentDialog"
                      aria-label="关闭分配角色用户弹窗"
                      class="w-8 h-8 flex items-center justify-center rounded-full hover:bg-gray-100 text-gray-400 transition-all shrink-0"
                  >
                      <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M6 18L18 6M6 6l12 12" /></svg>
                  </button>
              </div>

              <!-- Dual Column Content -->
              <div class="flex-1 flex flex-col sm:flex-row gap-2 sm:gap-3 min-h-0 px-1">
                  <!-- Left: Available Users -->
                  <div class="flex-1 flex flex-col min-h-0 bg-[#f5f5f7]/60 rounded-2xl border border-black/5 p-2.5">
                      <div class="flex items-center justify-between gap-2 mb-1.5 px-1">
                          <div class="flex items-center gap-1.5 min-w-0">
                              <span class="text-[11px] font-bold text-gray-400 uppercase tracking-widest whitespace-nowrap">可选用户 ·候选</span>
                              <span class="px-2 py-0.5 bg-gray-200 text-gray-600 text-[9px] font-bold rounded-full shrink-0" aria-live="polite" :title="candidatePoolHint">{{ availableRemaining }}</span>
                          </div>
                          <span class="shrink-0 text-[10px] text-gray-400 whitespace-nowrap">仅显示未加入</span>
                      </div>

                      <!-- 批量勾选：只改变左栏勾选态，必须再点 »（或双击）才会移到右侧 -->
                      <div class="flex items-center gap-3 mb-2 px-1 flex-wrap">
                          <button
                              type="button"
                              @click="checkAllVisible"
                              :disabled="filteredAvailableUsers.length === 0"
                              class="text-[10px] font-bold text-gray-500 hover:underline py-0.5 disabled:opacity-40 disabled:cursor-not-allowed whitespace-nowrap"
                              title="只勾选当前页显示的用户"
                          >全选本页</button>
                          <button
                              v-if="availableRemaining > 0"
                              type="button"
                              @click="requestSelectAllFiltered"
                              :disabled="selectingAllFiltered"
                              class="text-[10px] font-bold text-primary hover:underline py-0.5 disabled:opacity-50 disabled:cursor-not-allowed whitespace-nowrap"
                              :title="`勾选当前筛选出的 ${availableRemaining} 名用户（跨页），不会直接移动`"
                          >{{ selectingAllFiltered ? '处理中...' : `全选筛选结果(${availableRemaining})` }}</button>
                          <button
                              v-if="candidateCheckedCount > 0"
                              type="button"
                              @click="deselectAllFiltered"
                              class="text-[10px] font-bold text-amber-600 hover:underline py-0.5 whitespace-nowrap"
                              title="取消左栏已勾选的用户（不影响右侧成员）"
                          >取消全选({{ candidateCheckedCount }})</button>
                      </div>

                      <div class="relative mb-2">
                          <input
                              v-model="userSearchQuery"
                              @input="debouncedUserSearch"
                              type="search"
                              aria-label="搜索候选用户"
                              placeholder="搜索候选用户..."
                              class="w-full bg-white border border-gray-200 rounded-xl px-3 py-2 pl-9 focus:outline-none focus:ring-2 focus:ring-primary/20 focus:border-primary transition-all text-sm"
                          />
                          <svg class="w-4 h-4 text-gray-400 absolute left-3 top-2.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
                          </svg>
                      </div>

                      <!-- 部门筛选：与「用户管理」页同款原生下拉（按层级缩进），选中后才出现「含子部门」。
                           只筛左栏候选池——右栏是已加入的成员，按部门筛会让人误以为成员丢了。 -->
                      <div v-if="deptOptions.length" class="flex flex-wrap items-center gap-2 mb-2 px-1">
                          <svg class="w-3.5 h-3.5 text-gray-400 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 7h5v5H3V7zm13 0h5v5h-5V7zM8 17h8M10.5 7v10M13.5 7v10" />
                          </svg>
                          <select
                              v-model="deptFilter"
                              aria-label="按部门筛选候选用户"
                              title="只筛选左侧候选池，不影响右侧已选成员"
                              class="flex-1 min-w-0 bg-white border border-gray-200 rounded-lg px-2 py-1.5 text-xs text-gray-700 focus:outline-none focus:ring-2 focus:ring-primary/20 focus:border-primary"
                              @change="onCandidateFilterChange"
                          >
                              <option value="">全部部门</option>
                              <option v-for="dept in deptOptions" :key="'dept-' + dept.id" :value="String(dept.id)">
                                  {{ "\u3000".repeat(dept.depth) }}{{ dept.name }}
                              </option>
                          </select>
                          <label
                              v-if="deptFilter"
                              class="shrink-0 inline-flex items-center gap-1 text-[11px] text-gray-600 whitespace-nowrap"
                              title="勾选后把子部门的成员也列出来"
                          >
                              <input
                                  v-model="deptIncludeSub"
                                  type="checkbox"
                                  class="h-3.5 w-3.5 rounded border-gray-300"
                                  @change="onCandidateFilterChange"
                              />
                              含子部门
                          </label>
                          <button
                              v-if="deptFilter"
                              type="button"
                              @click="clearDeptFilter"
                              class="shrink-0 text-[11px] font-bold text-gray-400 hover:text-gray-600 whitespace-nowrap"
                          >清除</button>
                      </div>
                      <p v-else-if="deptOptionsError" class="mb-2 px-1 text-[10px] text-amber-600">{{ deptOptionsError }}</p>

                      <div class="flex-1 overflow-y-auto custom-scrollbar pr-1 space-y-1" role="list">
                          <div v-if="loadingUsers" class="text-center py-16 text-gray-400 text-xs animate-pulse">正在获取候选库...</div>
                          <div v-else-if="filteredAvailableUsers.length === 0" class="text-center py-16 text-gray-400 text-xs italic">
                              <template v-if="userSearchQuery.trim()">没有匹配「{{ userSearchQuery.trim() }}」的用户</template>
                              <template v-else-if="deptFilterActive">该部门下没有可分配的用户</template>
                              <template v-else-if="assignedUserIds.length > 0">全部用户都已加入该角色</template>
                              <template v-else>暂无可分配用户</template>
                              <div v-if="deptFilterActive" class="mt-2 not-italic">
                                  <button
                                      type="button"
                                      @click="clearDeptFilter"
                                      class="text-[11px] font-bold text-primary hover:underline"
                                  >清除部门筛选</button>
                              </div>
                          </div>
                          <button
                              v-for="user in filteredAvailableUsers"
                              :key="'avail-'+user.id"
                              type="button"
                              role="listitem"
                              @click="toggleCandidateChecked(user.id)"
                              @dblclick="moveOneToAssigned(user.id)"
                              :aria-pressed="isCandidateChecked(user.id)"
                              :aria-label="isCandidateChecked(user.id) ? `取消勾选 ${user.real_name || user.user_name}` : `勾选 ${user.real_name || user.user_name}（双击直接加入）`"
                              :class="isCandidateChecked(user.id)
                                  ? 'border-primary/25 bg-primary/5 ring-1 ring-primary/20'
                                  : 'bg-white border-gray-100 hover:border-primary/25'"
                              class="w-full text-left flex items-center p-2 rounded-lg border transition-all cursor-pointer group active:scale-[0.99]"
                              :title="`单击勾选，双击直接加入`"
                          >
                              <span
                                  :class="isCandidateChecked(user.id) ? 'bg-primary border-primary text-white' : 'border-gray-300 bg-white text-transparent'"
                                  class="w-4 h-4 rounded border-2 flex items-center justify-center shrink-0 transition-colors"
                                  aria-hidden="true"
                              >
                                  <svg class="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="4" d="M5 13l4 4L19 7" /></svg>
                              </span>
                              <div
                                  class="ml-2.5 w-7 h-7 rounded-full bg-primary/5 text-primary border border-primary/10 flex items-center justify-center font-bold text-[11px] shrink-0 group-hover:bg-primary group-hover:text-white transition-colors"
                              >
                                  {{ user.real_name?.[0] || user.user_name?.[0] }}
                              </div>
                              <div class="ml-3 flex-1 min-w-0">
                                  <div class="font-bold text-gray-800 text-sm truncate flex items-center gap-1.5" :title="user.real_name || user.user_name">
                                      <span class="truncate">{{ user.real_name || user.user_name }}</span>
                                      <span
                                          v-if="isPendingRemoved(user.id)"
                                          class="shrink-0 px-1.5 py-0.5 text-[9px] font-bold rounded-full bg-amber-100 text-amber-600"
                                          title="本次移出的原有成员，保存后才会真正回到候选池"
                                      >已移出</span>
                                      <span
                                          v-if="isUserDisabled(user)"
                                          class="shrink-0 px-1.5 py-0.5 text-[9px] font-bold rounded-full bg-gray-200 text-gray-500"
                                          title="该用户已停用，分配后需先启用才能登录"
                                      >已停用</span>
                                  </div>
                                  <div class="text-[10px] text-gray-400 truncate font-mono" :title="`@${user.user_name}`">@{{ user.user_name }}</div>
                              </div>
                              <span class="shrink-0 text-[9px] text-gray-300 group-hover:text-primary opacity-0 group-hover:opacity-100 transition-opacity whitespace-nowrap">双击加入</span>
                          </button>
                      </div>

                      <!-- Candidate Pagination：候选池按服务端分页，避免只加载前 1000 条 -->
                      <div
                          v-if="availableTotalPages > 1"
                          class="flex items-center justify-between gap-2 mt-2 pt-2 border-t border-gray-100 px-1 shrink-0"
                      >
                          <button
                              type="button"
                              @click="goAvailablePage(-1)"
                              :disabled="availablePage <= 1 || loadingUsers"
                              class="px-3 py-1.5 text-xs font-bold text-gray-600 bg-white border border-gray-200 rounded-lg hover:bg-gray-50 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
                          >上一页</button>
                          <span class="text-[11px] text-gray-500 font-medium whitespace-nowrap">第 {{ availablePage }} / {{ availableTotalPages }} 页</span>
                          <div class="flex items-center gap-1.5">
                              <input
                                  v-model="availablePageInput"
                                  @keyup.enter="jumpToAvailablePage"
                                  type="number"
                                  min="1"
                                  :max="availableTotalPages"
                                  aria-label="跳转到指定页"
                                  placeholder="页码"
                                  class="w-16 px-2 py-1.5 text-xs text-center border border-gray-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-primary/20 focus:border-primary"
                              />
                              <button
                                  type="button"
                                  @click="jumpToAvailablePage"
                                  :disabled="!availablePageInput || loadingUsers"
                                  class="px-2.5 py-1.5 text-xs font-bold text-gray-600 bg-white border border-gray-200 rounded-lg hover:bg-gray-50 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
                              >跳转</button>
                          </div>
                          <button
                              type="button"
                              @click="goAvailablePage(1)"
                              :disabled="availablePage >= availableTotalPages || loadingUsers"
                              class="px-3 py-1.5 text-xs font-bold text-gray-600 bg-white border border-gray-200 rounded-lg hover:bg-gray-50 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
                          >下一页</button>
                      </div>
                  </div>

                  <!-- Middle Transfer：只有勾选了才会点亮，点它才真正移动用户 -->
                  <div class="flex flex-row lg:flex-col justify-center items-center gap-3 shrink-0 py-1 lg:py-0">
                      <button
                          type="button"
                          @click="moveCheckedToAssigned"
                          :disabled="candidateCheckedCount === 0"
                          :aria-label="candidateCheckedCount > 0 ? `把勾选的 ${candidateCheckedCount} 名用户加入已选` : '请先在左侧勾选用户'"
                          :title="candidateCheckedCount > 0 ? `把勾选的 ${candidateCheckedCount} 名用户加入已选` : '请先在左侧勾选用户'"
                          :class="candidateCheckedCount > 0
                              ? 'bg-primary text-white shadow-none hover:bg-primary-dark'
                              : 'bg-gray-100 text-gray-300 cursor-not-allowed'"
                          class="w-9 h-9 rounded-xl flex items-center justify-center transition-all active:scale-95"
                      >
                          <svg class="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M13 5l7 7-7 7M5 5l7 7-7 7" /></svg>
                      </button>
                      <button
                          type="button"
                          @click="moveCheckedToCandidate"
                          :disabled="assignedCheckedCount === 0"
                          :aria-label="assignedCheckedCount > 0 ? `把勾选的 ${assignedCheckedCount} 名用户移出已选` : '请先在右侧勾选用户'"
                          :title="assignedCheckedCount > 0 ? `把勾选的 ${assignedCheckedCount} 名用户移出已选` : '请先在右侧勾选用户'"
                          :class="assignedCheckedCount > 0
                              ? 'bg-white text-primary border border-primary/25 shadow-none hover:bg-primary/5'
                              : 'bg-gray-100 text-gray-300 cursor-not-allowed'"
                          class="w-9 h-9 rounded-xl flex items-center justify-center transition-all active:scale-95"
                      >
                          <svg class="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M11 19l-7-7 7-7m8 14l-7-7 7-7" /></svg>
                      </button>
                  </div>

                  <!-- Right: Selected Users -->
                  <div class="flex-1 flex flex-col min-h-0 bg-primary/[0.04] rounded-2xl border border-primary/10 p-2.5 relative overflow-hidden">
                      <div class="absolute inset-0 [mask-image:linear-gradient(0deg,#fff,rgba(255,255,255,0.6))] pointer-events-none"></div>
                      <div class="flex items-center justify-between mb-3 px-1 relative z-10">
                          <div class="flex items-center gap-2">
                              <span class="text-[11px] font-bold text-primary uppercase tracking-widest whitespace-nowrap">已选用户 ·成员</span>
                              <span class="px-2 py-0.5 bg-primary text-white text-[9px] font-bold rounded-lg shadow-none shrink-0" aria-live="polite">{{ assignedUserIds.length }}</span>
                          </div>
                          <div class="flex items-center gap-2 shrink-0">
                              <button
                                  v-if="assignedUsers.length > 0"
                                  type="button"
                                  @click="assignedCheckedCount > 0 ? clearAssignedSelection() : (selectedAssignedIds = assignedUsers.map(u => u.id))"
                                  :class="assignedCheckedCount > 0 ? 'text-amber-600' : 'text-primary'"
                                  class="text-[10px] font-bold hover:underline py-0.5 whitespace-nowrap"
                                  :title="assignedCheckedCount > 0 ? `取消已勾选的 ${assignedCheckedCount} 名用户` : '勾选已选列表中的全部用户'"
                              >{{ assignedCheckedCount > 0 ? `取消勾选(${assignedCheckedCount})` : '全选' }}</button>
                              <button
                                  v-if="assignedUserIds.length > 0"
                                  type="button"
                                  @click="requestRemoveAll"
                                  class="text-[10px] font-bold text-red-500 hover:underline py-0.5 whitespace-nowrap"
                                  :aria-label="`移除已选的 ${assignedUserIds.length} 名用户`"
                              >移除已选 {{ assignedUserIds.length }} 人</button>
                          </div>
                      </div>

                      <!-- 批量加入后的撤销入口：只回退本次批量新增的人 -->
                      <div
                          v-if="bulkAddedIds.length > 0"
                          class="flex items-center justify-between gap-2 mb-2 px-2.5 py-1.5 rounded-lg bg-amber-50 border border-amber-200 relative z-10"
                      >
                          <span class="text-[11px] font-medium text-amber-800 truncate">
                              刚批量加入 {{ bulkAddedIds.length }} 名用户
                          </span>
                          <button
                              type="button"
                              @click="requestUndoBulkAdd"
                              class="shrink-0 text-[11px] font-bold text-amber-700 hover:underline py-0.5"
                          >撤销</button>
                      </div>

                      <div v-if="assignedUserIds.length > 0" class="relative mb-2 shrink-0 z-10">
                          <input
                              v-model="assignedSearchQuery"
                              type="search"
                              aria-label="在已选成员中查找"
                              placeholder="在已选成员中查找..."
                              class="w-full bg-white border border-primary/10 rounded-xl px-3 py-2 pl-9 focus:outline-none focus:ring-2 focus:ring-primary/20 focus:border-primary transition-all text-sm"
                          />
                          <svg class="w-4 h-4 text-primary/40 absolute left-3 top-2.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
                          </svg>
                      </div>

                      <div class="flex-1 overflow-y-auto custom-scrollbar pr-1 space-y-1 relative z-10" role="list">
                          <!-- 加载中 / 加载失败：必须与“该角色没有成员”区分，否则容易误保存清空成员 -->
                          <div v-if="loadingAssigned" class="flex flex-col items-center justify-center h-full text-center py-16">
                              <div class="w-8 h-8 border-4 border-primary border-t-transparent rounded-full animate-spin"></div>
                              <span class="text-xs text-primary/80 font-medium mt-3">正在加载角色成员...</span>
                          </div>
                          <div v-else-if="assignedLoadFailed" class="flex flex-col items-center justify-center h-full text-center py-16 px-4">
                              <div class="w-12 h-12 bg-red-50 text-red-400 rounded-2xl flex items-center justify-center mb-3">
                                  <svg class="w-6 h-6" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v3.75m-9.303 3.376c-.866 1.5.217 3.374 1.948 3.374h14.71c1.73 0 2.813-1.874 1.948-3.374L13.949 3.378c-.866-1.5-3.032-1.5-3.898 0L2.697 16.126zM12 15.75h.007v.008H12v-.008z" /></svg>
                              </div>
                              <span class="text-xs text-red-500 font-medium">角色成员加载失败，为避免误清空成员，保存已禁用</span>
                              <button
                                  type="button"
                                  @click="currentRole && fetchRoleUsers(currentRole.id)"
                                  class="mt-3 px-4 py-1.5 text-xs font-bold text-primary border border-primary/20 rounded-lg hover:bg-primary/5 transition-colors"
                              >重新加载</button>
                          </div>
                          <div v-else-if="assignedUserIds.length === 0" class="flex flex-col items-center justify-center h-full text-center py-16">
                              <div class="w-12 h-12 bg-primary/10 text-primary rounded-2xl flex items-center justify-center mb-3">
                                  <svg class="w-6 h-6" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M12 4v16m8-8H4" /></svg>
                              </div>
                              <span class="text-xs text-primary/80 font-medium">在左侧勾选用户后点 » 加入</span>
                          </div>
                          <div
                              v-else-if="assignedUsers.length === 0"
                              class="text-center py-16 text-primary/80 text-xs italic"
                          >没有匹配「{{ assignedSearchQuery.trim() }}」的成员</div>
                          <button
                              v-for="user in assignedUsers"
                              :key="'sel-'+user.id"
                              type="button"
                              role="listitem"
                              @click="toggleAssignedChecked(user.id)"
                              @dblclick="moveOneToCandidate(user.id)"
                              :aria-pressed="isAssignedChecked(user.id)"
                              :aria-label="isAssignedChecked(user.id) ? `取消勾选 ${user.real_name || user.user_name}` : `勾选 ${user.real_name || user.user_name}（双击直接移出）`"
                              :class="isAssignedChecked(user.id)
                                  ? 'border-primary ring-2 ring-primary/20'
                                  : 'border-primary/20 hover:border-red-300 ring-1 ring-primary/5'"
                              class="w-full text-left flex items-center p-2 rounded-lg bg-white transition-all cursor-pointer group active:scale-[0.99]"
                              title="单击勾选，双击直接移出"
                          >
                              <span
                                  :class="isAssignedChecked(user.id) ? 'bg-primary border-primary text-white' : 'border-gray-300 bg-white text-transparent'"
                                  class="w-4 h-4 rounded border-2 flex items-center justify-center shrink-0 transition-colors"
                                  aria-hidden="true"
                              >
                                  <svg class="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="4" d="M5 13l4 4L19 7" /></svg>
                              </span>
                              <div class="ml-2.5 w-7 h-7 rounded-full bg-primary text-white flex items-center justify-center font-bold text-[11px] group-hover:bg-red-500 group-hover:shadow-red-200 transition-colors">
                                  {{ user.real_name?.[0] || user.user_name?.[0] }}
                              </div>
                              <div class="ml-3 flex-1 min-w-0">
                                  <div class="font-bold text-gray-900 text-sm truncate flex items-center gap-1.5" :title="user.real_name || user.user_name">
                                      <span class="truncate">{{ user.real_name || user.user_name }}</span>
                                      <span
                                          v-if="isUserDisabled(user)"
                                          class="shrink-0 px-1.5 py-0.5 text-[9px] font-bold rounded-full bg-gray-200 text-gray-500"
                                          title="该用户已停用，分配后需先启用才能登录"
                                      >已停用</span>
                                  </div>
                                  <div class="text-[10px] text-primary/60 truncate font-mono group-hover:text-red-400">
                                      <span v-if="user.detail_missing" class="text-amber-500">详情未加载 · ID {{ user.id }}</span>
                                      <span v-else>@{{ user.user_name }}</span>
                                  </div>
                              </div>
                              <svg class="w-4 h-4 text-gray-300 group-hover:text-red-500 transition-all opacity-0 group-hover:opacity-100" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="3" d="M6 18L18 6M6 6l12 12" /></svg>
                          </button>
                      </div>
                  </div>
              </div>

              <!-- Footer -->
              <div class="mt-2 flex flex-col sm:flex-row justify-between items-center gap-2 border-t border-black/5 pt-3 px-1">
                  <div class="flex items-center gap-4">
                      <div class="flex flex-col">
                          <span class="text-[10px] font-bold text-gray-400 uppercase tracking-tighter">当前选择状态</span>
                          <span class="text-sm font-bold text-gray-800">
                              已选 {{ assignedUserIds.length }} 名用户 ·
                              <span class="text-gray-400">
                                  {{ loadingAssigned ? '正在加载成员...' : `可分配 ${availableRemaining} 人` }}
                              </span>
                          </span>
                          <span v-if="candidateCheckedCount > 0" class="text-[11px] font-bold text-primary mt-0.5" aria-live="polite">
                              已勾选 {{ candidateCheckedCount }} 人待加入，点 » 移动
                          </span>
                          <span v-else-if="assignedCheckedCount > 0" class="text-[11px] font-bold text-amber-600 mt-0.5" aria-live="polite">
                              已勾选 {{ assignedCheckedCount }} 人待移出，点 « 移动
                          </span>
                      </div>
                  </div>
                  <div class="flex gap-3 w-full sm:w-auto">
                      <button
                          @click="requestCloseUserAssignmentDialog"
                          :disabled="submittingUserAssignment"
                          class="flex-1 sm:flex-none px-5 py-2 border border-black/10 rounded-xl hover:bg-black/[0.03] disabled:opacity-50 text-sm font-medium text-[#86868b] transition-colors shadow-none"
                      >取消更改</button>
                      <button
                          @click="saveUserAssignments"
                          :disabled="!canSubmitAssignment"
                          :title="loadingAssigned ? '正在加载角色成员，请稍候' : (assignedLoadFailed ? '成员加载失败，请先重新加载' : '')"
                          class="flex-1 sm:flex-none px-8 py-2 bg-primary text-white rounded-xl hover:bg-primary-dark disabled:opacity-50 disabled:cursor-not-allowed text-sm font-bold shadow-none transition-all active:scale-[0.98]"
                      >
                          <template v-if="submittingUserAssignment">正在同步...</template>
                          <template v-else-if="loadingAssigned">加载成员中...</template>
                          <template v-else>确认分配</template>
                      </button>
                  </div>
              </div>
          </div>
      </div>
    </Teleport>

    <!-- Confirm Dialog：丢弃未保存更改 / 移除全部 / 批量加入 -->
    <Teleport to="body">
      <div
          v-if="confirmDialog"
          class="fixed inset-0 z-[9995] flex items-center justify-center bg-black/40 backdrop-blur-[2px]"
          @click.self="closeConfirmDialog"
      >
          <div class="bg-white rounded-2xl border border-black/5 p-6 w-full max-w-lg shadow-none" role="dialog" aria-modal="true">
              <div class="flex items-start gap-3">
                  <div
                      :class="confirmDialog.tone === 'danger' ? 'bg-red-50 text-red-500' : 'bg-primary/5 text-primary'"
                      class="w-10 h-10 rounded-xl flex items-center justify-center shrink-0"
                  >
                      <svg class="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true">
                          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v3.75m-9.303 3.376c-.866 1.5.217 3.374 1.948 3.374h14.71c1.73 0 2.813-1.874 1.948-3.374L13.949 3.378c-.866-1.5-3.032-1.5-3.898 0L2.697 16.126zM12 15.75h.007v.008H12v-.008z" />
                      </svg>
                  </div>
                  <div class="min-w-0">
                      <h3 class="text-base font-bold text-gray-900">{{ confirmDialog.title }}</h3>
                      <p class="text-sm text-gray-500 mt-1.5 leading-relaxed">{{ confirmDialog.message }}</p>
                  </div>
              </div>
              <div class="flex justify-end gap-3 mt-6">
                  <button
                      type="button"
                      @click="closeConfirmDialog"
                      class="px-4 py-2 border border-gray-300 rounded-lg hover:bg-gray-50 text-sm font-medium text-gray-600"
                  >取消</button>
                  <button
                      type="button"
                      @click="runConfirm"
                      :class="confirmDialog.tone === 'danger'
                          ? 'bg-red-600 hover:bg-red-700'
                          : 'bg-primary hover:bg-primary-dark'"
                      class="px-4 py-2 text-white rounded-lg text-sm font-bold transition-colors"
                  >{{ confirmDialog.confirmText }}</button>
              </div>
          </div>
      </div>
    </Teleport>

    <!-- Delete Confirmation Dialog -->
    <Teleport to="body">
      <div v-if="showDeleteDialog" class="fixed inset-0 z-[9990] flex items-center justify-center bg-black/40 backdrop-blur-[2px]" @click.self="showDeleteDialog = false">
        <div class="bg-white rounded-2xl border border-black/5 p-6 w-full max-w-lg shadow-none">
          <h2 class="text-xl font-semibold tracking-tight mb-4 text-red-600">确认删除</h2>
          <p class="text-gray-700 mb-6">确定要删除角色 <strong>{{ roleToDelete?.name }}</strong> 吗？<br><span class="text-sm text-gray-500">删除后，关联该角色的用户将失去相关权限。</span></p>
          <div class="flex justify-end gap-3">
            <button @click="showDeleteDialog = false" class="px-4 py-2 border border-gray-300 rounded-lg hover:bg-gray-50">
              取消
            </button>
            <button @click="deleteRole" class="px-4 py-2 bg-red-600 text-white rounded-lg hover:bg-red-700">
              确认删除
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- Role Members Drawer：点「用户数」就地看成员并做单点操作 -->
    <RoleMembersDrawer
      v-model="showMembersDrawer"
      :role="membersRole"
      @changed="fetchRoles"
      @add-members="handleAddMembersFromDrawer"
    />

  </div>
</template>

<script setup lang="ts">
import { ref, shallowRef, onMounted, computed, onUnmounted, watch } from 'vue'
import axios from '../utils/axios'
import { modelApi } from '../api/model'
import { shouldShowModelSearch, groupPermissionModels } from '../utils/modelSelect'
import { useToast } from '../composables/useToast'
import { useUser } from '../composables/useUser'
import { getMenuDescendantIds, type PermissionNode } from '../constants/permissions'
import {
    applyElementToggle,
    applyMenuCascadeToggle,
    applyMenuEntryToggle,
    type MenuCascadeMode,
} from '../utils/permissionLists'
import QuotaPolicyPanel from '../components/admin/QuotaPolicyPanel.vue'
import MenuAccessTree from '../components/user/MenuAccessTree.vue'
import RoleMembersDrawer from '../components/system/RoleMembersDrawer.vue'
import ForbiddenResourceTabs from '../components/system/ForbiddenResourceTabs.vue'
import AgentRestrictionDialog from '../components/system/AgentRestrictionDialog.vue'
import { parseForbiddenCommands } from "../utils/forbiddenCommands"
import { countForbiddenResourceBadge } from "../utils/forbiddenResourceBadge"
import {
    agentRestrictionCacheKey,
    agentRestrictionCountsPath,
    countAgentRestrictionBadge,
    type AgentRestrictionLists,
} from "../utils/agentRestrictions"
import { writeAgentRestriction } from "../utils/agentRestrictionCache"
import {
    peekForbiddenCatalog,
    subscribeForbiddenCatalog,
    type ForbiddenCatalogSnapshot,
} from "../utils/forbiddenCatalogCache"
import { extractApiErrorDetail } from "../utils/apiErrorDetail"

const { showToast } = useToast()

// menu:* 控菜单、element:* 控功能。本页所有写操作入口都必须按 element 权限收敛，
// 权限码与后端 app/api/portal/endpoints/roles.py 的 require_permission 一一对应。
const { hasPermission } = useUser()
const canEditRole = computed(() => hasPermission('element:role:edit'))
const canDeleteRole = computed(() => hasPermission('element:role:delete'))

// 角色成员抽屉：入口是列表里的「用户数」
const showMembersDrawer = ref(false)
const membersRole = ref<any>(null)

function openMembersDrawer(role: any) {
  membersRole.value = role
  showMembersDrawer.value = true
}

/**
 * 抽屉里的「添加成员」交回本页现有的双栏弹窗。
 *
 * 添加是"多选后整集提交"，与抽屉里"点一下立即移出"是两种语义；在抽屉里再实现一套
 * 添加流程会让两处漂移，所以这里只做转交。两个浮层同层（z-9990），因此先关抽屉。
 */
const handleAddMembersFromDrawer = (role: any) => {
  showMembersDrawer.value = false
  if (role) openUserAssignmentDialog(role)
}

const windowWidth = ref(window.innerWidth)
const isMobile = computed(() => windowWidth.value < 768)
const handleResize = () => { windowWidth.value = window.innerWidth }

onMounted(() => {
  window.addEventListener('resize', handleResize)
})
onUnmounted(() => {
  window.removeEventListener('resize', handleResize)
})

// State
const roles = ref<any[]>([])
const loading = ref(false)
const total = ref(0)
const page = ref(1)
const size = ref(20)
const totalPages = ref(0)

// 用户数排序：列表是服务端分页，排序必须交给后端（本地排序只能排当前页）。
// 默认仍按创建时间倒序展示，首点「用户数」列进入倒序（人多→人少），再点切升序。
const sortBy = ref<'created_at' | 'user_count'>('created_at')
const sortOrder = ref<'asc' | 'desc'>('desc')

const userCountAriaSort = computed(() => {
    if (sortBy.value !== 'user_count') return 'none'
    return sortOrder.value === 'desc' ? 'descending' : 'ascending'
})

const userCountSortTitle = computed(() => {
    if (sortBy.value !== 'user_count') return '点击按用户数倒序排列（人多→人少），系统角色始终置顶'
    return sortOrder.value === 'desc'
        ? '当前按用户数倒序（人多→人少），点击切换为升序；系统角色始终置顶'
        : '当前按用户数升序（人少→人多），点击切换为倒序；系统角色始终置顶'
})

const searchQuery = ref('')
const isSearchEmpty = computed(
  () => searchQuery.value.trim().length > 0 && roles.value.length === 0
)

const isSystemRole = (role: { code?: string }) => {
  const code = (role.code || '').toLowerCase()
  // 与后端 roles.py 的 SYSTEM_ROLE_CODES 同口径：miniprogram_user 是小程序静默登录
  // 自动开户时按 code 分配的角色，删掉会导致新用户开户失败，所以同样禁删。
  return code === 'default' || code === 'admin' || code === 'system' || code === 'miniprogram_user'
}

// 新增用户时会自动勾选 default 业务角色，这里负责探测其是否存在
const DEFAULT_ROLE_KEY = 'default'
const defaultRoleExists = ref(true) // 未确认前按存在处理，避免误报提示
const checkingDefaultRole = ref(false)
const initializingDefaultRole = ref(false)
const defaultRoleMissing = computed(
  () => !checkingDefaultRole.value && !defaultRoleExists.value
)

const matchesDefaultRole = (role: { code?: string; name?: string }) => {
  const code = String(role?.code ?? '').trim().toLowerCase()
  const name = String(role?.name ?? '').trim().toLowerCase()
  return code === DEFAULT_ROLE_KEY || name === DEFAULT_ROLE_KEY
}

// Dialogs
const showCreateDialog = ref(false)
const showEditDialog = ref(false)
const showDeleteDialog = ref(false)
const showPermissionDialog = ref(false)
const showUserAssignmentDialog = ref(false)
const roleToDelete = ref<any>(null)
const currentRole = ref<any>(null)

// Forms
const formData = ref({
    code: '',
    name: '',
    description: '',
    // 角色级界面模式黑名单（'' / 'user' / 'pro'），与后端 blocked_ui_modes 同口径
    blocked_ui_modes: ''
})
const editingRoleId = ref<number | null>(null)
const submitting = ref(false)
const submittingPerms = ref(false)
const submittingUserAssignment = ref(false)
const error = ref('')

// User Assignment State
// 候选用户走服务端分页 + 搜索（不能再一次性拉 1000 条当全集，平台用户数已超过该上限）；
// 已选成员以角色成员接口返回的全量 ID 为准，详情单独缓存，两者范围必须一致。
const availableUsers = ref<any[]>([])
const availableTotal = ref(0)
const availablePage = ref(1)
const availableSize = ref(50)
const availablePageInput = ref('')
const loadingUsers = ref(false)
const selectingAllFiltered = ref(false)
const userSearchQuery = ref('')
// 部门筛选（只作用于左栏候选池）：与「用户管理」页同款交互——原生下拉 + 「含子部门」。
// 目录走 /departments/options（仅要求登录）：能分配角色用户的管理员未必有部门管理菜单权限，
// 复用 /departments/tree 会 403，筛选器根本加载不出来。
const deptFilter = ref('')
const deptIncludeSub = ref(false)
const deptOptions = ref<{ id: number; name: string; depth: number; path: string }[]>([])
const deptOptionsLoaded = ref(false)
const deptOptionsError = ref('')

const assignedUserIds = ref<number[]>([])
const assignedUserMap = ref<Record<number, any>>({})
const assignedSearchQuery = ref('')
// 「全选筛选结果」的撤销记录：只记本次批量新增的 ID，撤销时不会误删此前手动加的人
const bulkAddedIds = ref<number[]>([])
// 打开弹窗时的成员快照，用于判断「未保存变更」；成员加载失败时禁止提交，避免把成员清空
const assignedSnapshot = ref<number[]>([])
const loadingAssigned = ref(false)
const assignedLoadFailed = ref(false)
const USERS_PAGE_SIZE = 1000
// 「全选筛选结果」时最多拉取的页数，避免超大用户表把前端拖垮
const MAX_SELECT_ALL_PAGES = 20

// 统一确认弹窗（丢弃更改 / 移除全部 / 批量加入）
const confirmDialog = shallowRef<{
    title: string
    message: string
    confirmText: string
    tone: 'danger' | 'primary'
    onConfirm: () => void
} | null>(null)

const askConfirm = (options: {
    title: string
    message: string
    confirmText: string
    tone: 'danger' | 'primary'
    onConfirm: () => void
}) => {
    confirmDialog.value = options
}

const closeConfirmDialog = () => {
    confirmDialog.value = null
}

const runConfirm = () => {
    const action = confirmDialog.value?.onConfirm
    confirmDialog.value = null
    action?.()
}

// Permissions
const activeMainTab = ref<'assets' | 'ui' | 'quota'>('assets')
const activeResTab = ref<'agents' | 'datasets' | 'metadata' | 'apis' | 'models' | 'forbidden_configs'>('agents')
const resourceTypes = ['agents', 'datasets', 'metadata', 'apis', 'models', 'forbidden_configs'] as const

const resourceConfig: Record<typeof resourceTypes[number], { label: string, color: string, tabActive: string, tabTextActive: string, cardSelected: string, icon: string }> = {
    agents: {
        label: '智能体',
        color: 'blue',
        tabActive: 'text-primary border-primary bg-primary/5',
        tabTextActive: 'text-primary',
        cardSelected: 'ring-1 ring-primary border-primary/20 bg-primary/5',
        icon: `<svg fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9.75 17L9 20l-1 1h8l-1-1-.75-3M3 13h18M5 17h14a2 2 0 002-2V5a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z" /></svg>`
    },
    datasets: {
        label: '知识库',
        color: 'green',
        tabActive: 'text-green-600 border-green-600 bg-green-50',
        tabTextActive: 'text-green-600',
        cardSelected: 'ring-1 ring-green-400 border-green-200 bg-green-50',
        icon: `<svg fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.253m0-13C13.168 5.477 14.754 5 16.5 5c1.747 0 3.332.477 4.5 1.253v13C19.832 18.477 18.247 18 16.5 18c-1.746 0-3.332.477-4.5 1.253" /></svg>`
    },
    metadata: {
        label: '数据集',
        color: 'orange',
        tabActive: 'text-orange-600 border-orange-600 bg-orange-50',
        tabTextActive: 'text-orange-600',
        cardSelected: 'ring-1 ring-orange-400 border-orange-200 bg-orange-50',
        icon: `<svg fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 7v10c0 2.21 3.582 4 8 4s8-1.79 8-4V7M4 7c0 2.21 3.582 4 8 4s8-1.79 8-4M4 7c0-2.21 3.582-4 8-4s8 1.79 8 4m0 5c0 2.21-3.582 4-8 4s-8-1.79-8-4" /></svg>`
    },
    apis: {
        label: 'API',
        color: 'sky',
        tabActive: 'text-sky-600 border-sky-600 bg-sky-50',
        tabTextActive: 'text-sky-600',
        cardSelected: 'ring-1 ring-sky-400 border-sky-200 bg-sky-50',
        icon: `<svg fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10 20l4-16m4 4l4 4-4 4M6 16l-4-4 4-4" /></svg>`
    },
    models: {
        label: '可用模型',
        color: 'teal',
        tabActive: 'text-teal-600 border-teal-600 bg-teal-50',
        tabTextActive: 'text-teal-600',
        cardSelected: 'ring-1 ring-teal-400 border-teal-200 bg-teal-50',
        icon: `<svg fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8.25 3v1.5M4.5 8.25H3m18 0h-1.5M4.5 12H3m18 0h-1.5m-15 3.75H3m18 0h-1.5M8.25 19.5V21M12 3v1.5m0 15V21m3.75-18v1.5m0 15V21m-9-1.5h10.5a2.25 2.25 0 002.25-2.25V6.75a2.25 2.25 0 00-2.25-2.25H6.75A2.25 2.25 0 004.5 6.75v10.5a2.25 2.25 0 002.25 2.25zm.75-12h9v9h-9v-9z" /></svg>`
    },
    forbidden_configs: {
        label: '禁用资源',
        color: 'red',
        tabActive: 'text-red-600 border-red-600 bg-red-50',
        tabTextActive: 'text-red-600',
        cardSelected: 'ring-1 ring-red-400 border-red-200 bg-red-50',
        icon: `<svg fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M18.364 18.364A9 9 0 005.636 5.636m12.728 12.728A9 9 0 015.636 5.636m12.728 12.728L5.636 5.636" /></svg>`
    }
}
const loadingResources = ref(false)
const allResources = ref<{
    agents: any[],
    datasets: any[],
    metadata: any[],
    apis: any[],
    models: any[]
}>({
    agents: [],
    datasets: [],
    metadata: [],
    apis: [],
    models: []
})
const permissionData = ref<{
    agents: string[],
    datasets: string[],
    metadata: string[],
    apis: string[],
    menus: string[],
    elements: string[],
    forbidden_tools: string[],
    forbidden_commands: string[],
    forbidden_skills: string[],
    models: string[]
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
    models: []
})

const forbiddenCommandsText = ref("")

/**
 * 禁用目录快照（工具 / 技能候选），只用于徽标计数：判断"哪些选中项属于同一个别名组"
 * 必须有目录。这里只订阅共享缓存，不额外发请求——目录由 ForbiddenToolCatalog 统一加载。
 */
const forbiddenCatalogSnapshot = ref<ForbiddenCatalogSnapshot>({
    candidates: [],
    skillCandidates: [],
})
const syncForbiddenCatalogSnapshot = () => {
    const snapshot = peekForbiddenCatalog()
    if (snapshot) forbiddenCatalogSnapshot.value = snapshot
}
let unsubscribeForbiddenCatalog: (() => void) | null = null

/**
 * tab 徽标口径：禁用资源 = 工具条目数 + 命令条目数 + 技能条目数（用户视角，一个别名组算 1），
 * 其余 tab = 已勾选资产数。口径与用户页共用同一个纯函数——各写一份必然漂移成两个数字。
 * 角色页读的是角色行自己的权限，没有「直配 / 继承」两级作用域的并集问题，语义不变。
 */
const resourceTabCount = (type: string) =>
  type === 'forbidden_configs'
    ? countForbiddenResourceBadge({
        forbiddenTools: permissionData.value.forbidden_tools,
        toolCandidates: forbiddenCatalogSnapshot.value.candidates,
        forbiddenCommandsText: forbiddenCommandsText.value,
        forbiddenSkills: permissionData.value.forbidden_skills,
        skillCandidates: forbiddenCatalogSnapshot.value.skillCandidates,
      })
    : ((permissionData.value as any)[type]?.length || 0);

// 目录由 ForbiddenToolCatalog 加载，这里只订阅；卸载必须退订，否则回调一直持有本页状态
onMounted(() => {
    syncForbiddenCatalogSnapshot()
    unsubscribeForbiddenCatalog = subscribeForbiddenCatalog(syncForbiddenCatalogSnapshot)
})
onUnmounted(() => {
    unsubscribeForbiddenCatalog?.()
    unsubscribeForbiddenCatalog = null
})

/**
 * 智能体级「功能限定」：目标是「该角色 × 单个智能体 × 资源」，与全局禁用取并集。
 *
 * 角标只对**已勾选**智能体显示，接口按智能体提供计数，因此在「智能体」tab 可见时
 * 按需加载，并走 agentRestrictionCache 去重（保存后由弹框回填，不必再 GET）。
 */
const agentRestrictionTarget = ref<{ id: string; label: string } | null>(null)
const showAgentRestrictionDialog = ref(false)
const agentRestrictionCounts = ref<Record<string, number>>({})
const agentRestrictionTargetId = computed(() => agentRestrictionTarget.value?.id || '')
const agentRestrictionTargetLabel = computed(() => agentRestrictionTarget.value?.label || '')

const agentRestrictionCacheKeyFor = (agentId: string) =>
    agentRestrictionCacheKey('role', currentRole.value?.id ?? '', agentId)

const applyAgentRestrictionCount = (agentId: string, lists: AgentRestrictionLists) => {
    agentRestrictionCounts.value = {
        ...agentRestrictionCounts.value,
        [String(agentId)]: countAgentRestrictionBadge(lists),
    }
}

/** 卡片角标：只反映已知的限制数（口径与弹框、用户页一致）。 */
const agentRestrictionCount = (agentId: string) =>
    agentRestrictionCounts.value[String(agentId)] || 0

const openAgentRestriction = (res: any) => {
    agentRestrictionTarget.value = {
        id: String(res?.id ?? ''),
        label: String(res?.platform_name || res?.display_name || res?.name || res?.id || ''),
    }
    showAgentRestrictionDialog.value = true
}

const onAgentRestrictionSaved = (lists: AgentRestrictionLists) => {
    const agentId = agentRestrictionTarget.value?.id
    if (agentId) applyAgentRestrictionCount(agentId, lists)
}

/** 已禁数量按需加载：分 4 个一批并发，单个失败不影响其它卡片（入口仍可用）。 */
/**
 * 已勾选智能体的已禁数量：**一次批量接口**取齐，而不是逐个智能体 GET。
 *
 * 走批量不只是省请求：回填时顺带写进限制缓存，管理员随后打开弹框即命中，不再多打一次。
 * 整批失败时所有卡片角标显示 0，入口仍可用（打开弹框会给出明确报错）。
 */
const loadAgentRestrictionCounts = async () => {
    const roleId = currentRole.value?.id
    if (!roleId) return
    const pending = (permissionData.value.agents || [])
        .map((id: any) => String(id))
        .filter((id: string) => !(id in agentRestrictionCounts.value))
    if (!pending.length) return
    try {
        const response = await axios.get(
            agentRestrictionCountsPath('role', roleId, pending),
        )
        const restrictions = response?.data?.restrictions || {}
        for (const agentId of pending) {
            const lists = writeAgentRestriction(
                agentRestrictionCacheKeyFor(agentId),
                restrictions[agentId] || { forbidden_tools: [], forbidden_skills: [] },
            )
            applyAgentRestrictionCount(agentId, lists)
        }
    } catch (error) {
        console.warn('加载智能体功能限定计数失败', error)
    }
}

/** 智能体 tab 可见时补齐角标；勾选变化后同样要重新对齐。 */
watch([activeResTab, () => permissionData.value.agents, showPermissionDialog], () => {
    if (activeResTab.value === 'agents' && showPermissionDialog.value) {
        void loadAgentRestrictionCounts()
    }
}, { deep: true })

const isMissingKnowledgeBase = (res: any) => {
    if (activeResTab.value !== 'datasets') return false
    return Boolean(res?.is_missing_in_ragflow || res?.status === 'missing')
}

/** 失联知识库开关：默认隐藏，但「已授权」的失联库始终保留（见 visibleResources） */
const showMissingDatasets = ref(false)

/** 当前 tab 下失联知识库的数量：0 时不显示开关，避免无谓的干扰 */
const missingDatasetCount = computed(() =>
    activeResTab.value === 'datasets'
        ? currentResources.value.filter((res: any) => isMissingKnowledgeBase(res)).length
        : 0
)

/** 该资源是否已被授权：已授权的失联库必须保留，否则用户看不到自己配过什么 */
const isSelectedDatasetResource = (res: any) =>
    Boolean(
        ((permissionData.value as any)[activeResTab.value] as string[] | undefined)?.includes(
            res.id
        )
    )

/**
 * 实际渲染的资源：隐藏失联知识库。
 *
 * 已授权的失联库不会被隐藏 —— 用户想看的正是「我之前配过的那个库现在失联了」，
 * 藏起来会导致保存时把它静默剔除。
 */
const visibleResources = computed(() => {
    if (activeResTab.value !== 'datasets' || showMissingDatasets.value) {
        return currentResources.value
    }
    return currentResources.value.filter(
        (res: any) => !isMissingKnowledgeBase(res) || isSelectedDatasetResource(res)
    )
})

/** 可见范围徽标：与知识库页三档口径保持一致 */
const KNOWLEDGE_SCOPE_BADGE: Record<string, { label: string; cls: string }> = {
    public: { label: '授权可见', cls: 'bg-primary/5 text-primary' },
    team: { label: 'TEAM 级', cls: 'bg-primary/5 text-primary' },
    private: { label: '个人私有', cls: 'bg-amber-50 text-amber-700' },
}

const knowledgeScopeOf = (res: any): 'public' | 'team' | 'private' => {
    const token = String(res?.visibility || '').trim().toLowerCase()
    return token === 'team' || token === 'private' ? token : 'public'
}

/** 兜底项：字段异常时也不让徽标消失 */
const FALLBACK_SCOPE_BADGE = { label: '授权可见', cls: 'bg-primary/5 text-primary' }

const knowledgeScopeBadge = (res: any) =>
    KNOWLEDGE_SCOPE_BADGE[knowledgeScopeOf(res)] ?? FALLBACK_SCOPE_BADGE

/**
 * 个人私有知识库不参与授权：判定时会被直接跳过，勾选它也拿不到访问权。
 * 禁用勾选并标注原因，避免管理员做一次「配了但没生效」的空操作。
 */
const isPrivateKnowledgeBase = (res: any) =>
    activeResTab.value === 'datasets' && knowledgeScopeOf(res) === 'private'

/** 个人私有知识库 id：回显与保存时都剔除，避免留下永不生效的记录 */
const collectPrivateDatasetIds = (): Set<string> =>
    new Set(
        (allResources.value.datasets || [])
            .filter((d: any) => knowledgeScopeOf(d) === 'private')
            .map((d: any) => String(d.id))
    )

/** 「可用模型」页里的停用项：保留勾选态并打标，不做自动清除。 */
const isDisabledModel = (res: any) =>
    activeResTab.value === 'models' && res?.is_active === false

// 停用标注文案：成员分配弹窗里也有同名徽章，这里集中定义，避免两处字面量互相干扰
const DISABLED_MODEL_LABEL = '已停用'

/**
 * 请求方法徽章配色。
 *
 * 仅「外部API」资源带 method 字段，其余 tab 不会渲染该徽章。
 */
const methodBadgeClass = (method: string) => {
    switch (String(method || '').toUpperCase()) {
        case 'GET': return 'bg-emerald-50 text-emerald-600'
        case 'POST': return 'bg-primary/5 text-primary'
        case 'PUT':
        case 'PATCH': return 'bg-amber-50 text-amber-600'
        case 'DELETE': return 'bg-rose-50 text-rose-600'
        default: return 'bg-gray-100 text-gray-500'
    }
}

const resCardActiveClass = (resId: string) => {
    const type = activeResTab.value
    const selected = (permissionData.value as any)[type]?.includes(resId)
    return selected ? resourceConfig[type].cardSelected : ''
}

const resCheckboxClass = () => {
    const map: Record<typeof resourceTypes[number], string> = {
        agents: 'text-primary focus:ring-primary',
        datasets: 'text-green-600 focus:ring-green-500',
        metadata: 'text-orange-600 focus:ring-orange-500',
        apis: 'text-primary focus:ring-primary',
        models: 'text-primary focus:ring-primary',
        forbidden_configs: 'text-red-600 focus:ring-red-500',
    }
    return map[activeResTab.value]
}

// UI Tree Logic
/**
 * 权限树的勾选：与用户页共用纯函数。勾菜单只授予入口（解耦），菜单行的「全选 / 清空」
 * 才级联后代。角色没有「继承」概念，两个继承集合传空。
 */
const toggleTreeItem = (itemId: string) => {
    // 功能点：勾上时补齐祖先菜单链。只授功能点不授父菜单是「死权限」——
    // 侧栏没有入口，那个功能点永远点不到，权限树里还会显示成「仅分组」。
    if (!itemId.startsWith('menu:')) {
        const elementResult = applyElementToggle(
            permissionData.value.menus,
            permissionData.value.elements,
            itemId,
            permissionTree.value,
        );
        permissionData.value.menus = elementResult.menus;
        permissionData.value.elements = elementResult.elements;
        return;
    }
    const result = applyMenuEntryToggle(
        permissionData.value.menus,
        permissionData.value.elements,
        itemId,
        getMenuDescendantIds(permissionTree.value, itemId),
        [],
        [],
    );
    permissionData.value.menus = result.menus;
    permissionData.value.elements = result.elements;
}

/** 菜单行的「全选 / 清空」：显式级联它的全部后代。 */
const toggleMenuDescendants = (menuId: string, mode: MenuCascadeMode) => {
    const result = applyMenuCascadeToggle(
        permissionData.value.menus,
        permissionData.value.elements,
        menuId,
        getMenuDescendantIds(permissionTree.value, menuId),
        mode,
        [],
        [],
    );
    permissionData.value.menus = result.menus;
    permissionData.value.elements = result.elements;
}

// User Assignment Logic
const availableTotalPages = computed(
    () => Math.max(1, Math.ceil(availableTotal.value / availableSize.value))
)

const isUserDisabled = (user: any) => Number(user?.status) === 0

// 部门筛选命中的部门 id 集合；null 表示不限部门。
// path 是物化路径（/1/7/），子树就是前缀关系——与后端 subtree_like_prefix 同口径，
// 前端据此判断「本次移出的成员是否落在当前部门范围」。
const selectedDeptScopeIds = computed<Set<number> | null>(() => {
    if (!deptFilter.value) return null
    const node = deptOptions.value.find(d => d.id === Number(deptFilter.value))
    if (!node) return null
    if (!deptIncludeSub.value || !node.path) return new Set([node.id])
    return new Set(
        deptOptions.value
            .filter(d => d.path === node.path || (d.path || '').startsWith(node.path))
            .map(d => d.id),
    )
})

const deptFilterActive = computed(() => Boolean(deptFilter.value))

const selectedDeptLabel = computed(() => {
    const node = deptOptions.value.find(d => d.id === Number(deptFilter.value))
    if (!node) return ''
    return deptIncludeSub.value ? `${node.name}（含子部门）` : node.name
})

/** 用户详情里的部门 id（候选池接口会给 dept_ids；角色成员接口不给，返回空数组） */
const userDeptIds = (user: any): number[] =>
    Array.isArray(user?.dept_ids) ? user.dept_ids.map(Number) : []

/**
 * 该用户是否落在当前部门筛选范围内。
 * scope 为 null 表示不限部门。缺部门信息时判 false：宁可少显示，也不让
 * 「筛了 A 部门却混进 B 部门的人」——清空部门筛选即可看到全部。
 */
const inDeptScope = (userId: number, scope: Set<number> | null) => {
    if (!scope) return true
    return userDeptIds(assignedUserMap.value[userId]).some(id => scope.has(id))
}

// 候选列表 = 还没被选中的用户：服务端已排除该角色的既有成员，
// 这里再排掉本次会话中刚勾选（还没保存）的人，保证左右两栏不会出现同一个人
// 本次被移出的“原有成员”：服务端此刻仍认为他是成员，候选池里没有他，
// 必须本地补回左栏，否则用户移出后想加回来会找不到人
const pendingRemovedUsers = computed(() => {
    const keyword = userSearchQuery.value.trim().toLowerCase()
    const scope = selectedDeptScopeIds.value
    return assignedSnapshot.value
        .filter(id => !assignedUserIds.value.includes(id))
        .map(id => assignedUserMap.value[id] || {
            id,
            user_name: `#${id}`,
            real_name: `用户 #${id}`,
            detail_missing: true,
        })
        .filter((u: any) => {
            const scoped = !scope
                || userDeptIds(u).some(id => scope.has(id))
            if (!scoped) return false
            return !keyword
                || (u.user_name || '').toLowerCase().includes(keyword)
                || (u.real_name || '').toLowerCase().includes(keyword)
        })
})

const isPendingRemoved = (userId: number) =>
    assignedSnapshot.value.includes(userId) && !assignedUserIds.value.includes(userId)

const filteredAvailableUsers = computed(() => {
    const base = availableUsers.value.filter(u => !assignedUserIds.value.includes(u.id))
    // 待移出的原成员不参与服务端分页，只在第一页补在顶部，避免每页重复出现
    if (availablePage.value !== 1 || pendingRemovedUsers.value.length === 0) return base
    const baseIds = new Set(base.map(u => u.id))
    return [...pendingRemovedUsers.value.filter(u => !baseIds.has(u.id)), ...base]
})

// 本地刚勾选（还没保存）的人数：他们仍在服务端候选池里，展示计数要扣掉；
// 本次移出的原成员保存后会回到候选池，先加回来。
// 部门筛选下两个数都只算「落在当前部门范围内」的人：范围外的既不占 availableTotal，
// 也不在列表里，算进去会让徽标与列表行数对不上（availableTotal 是服务端按部门过滤后的值）。
const pendingAddedCount = computed(() => {
    const scope = selectedDeptScopeIds.value
    return assignedUserIds.value
        .filter(id => !assignedSnapshot.value.includes(id))
        .filter(id => inDeptScope(id, scope))
        .length
})
const pendingRemovedCount = computed(() => {
    const scope = selectedDeptScopeIds.value
    return assignedSnapshot.value
        .filter(id => !assignedUserIds.value.includes(id))
        .filter(id => inDeptScope(id, scope))
        .length
})
const availableRemaining = computed(
    () => Math.max(0, availableTotal.value - pendingAddedCount.value + pendingRemovedCount.value)
)

// 候选徽标的悬浮说明：带上当前部门口径，否则管理员看到数字对不上时无从判断是筛选还是数据问题
const candidatePoolHint = computed(() => {
    if (deptFilterActive.value) {
        return `部门筛选：${selectedDeptLabel.value}，可分配 ${availableRemaining.value} 人（候选池 ${availableTotal.value} 人）`
    }
    return `候选池共 ${availableTotal.value} 人，其中 ${pendingAddedCount.value} 人已在本弹窗中选中待保存`
})

const cacheAssignedUsers = (items: any[]) => {
    if (!items?.length) return
    const next = { ...assignedUserMap.value }
    items.forEach((u: any) => {
        if (u?.id != null) next[u.id] = u
    })
    assignedUserMap.value = next
}

// 已选列表由全量 ID 驱动：详情缺失时也要渲染占位行，
// 保证「徽标数字 == 列表行数」，不再出现数字与列表对不上的情况
const assignedUsers = computed(() => {
    const keyword = assignedSearchQuery.value.trim().toLowerCase()
    return assignedUserIds.value
        .map(id => assignedUserMap.value[id] || {
            id,
            user_name: `#${id}`,
            real_name: `用户 #${id}`,
            detail_missing: true,
        })
        .filter((u: any) => {
            if (!keyword) return true
            return (u.user_name || '').toLowerCase().includes(keyword)
                || (u.real_name || '').toLowerCase().includes(keyword)
        })
})

const normalizeIds = (ids: number[]) => [...ids].sort((a, b) => a - b).join(',')

const hasUnsavedChanges = computed(
    () => normalizeIds(assignedUserIds.value) !== normalizeIds(assignedSnapshot.value)
)

// 成员还在加载（或加载失败）时不允许提交：保存是整集替换语义，
// 若此时 assignedUserIds 仍是空的占位状态，点确认会把角色成员全部清空
const canSubmitAssignment = computed(
    () => !submittingUserAssignment.value && !loadingAssigned.value && !assignedLoadFailed.value
)

const clearBulkUndo = () => {
    bulkAddedIds.value = []
}

// 双列穿梭框：左右两栏各自维护“勾选态”，勾选不等于已经移动。
// 左栏勾选后必须点中间的 » 或双击条目，才会进入右侧已选列表。
const selectedCandidateIds = ref<number[]>([])
const selectedAssignedIds = ref<number[]>([])

const isCandidateChecked = (userId: number) => selectedCandidateIds.value.includes(userId)
const isAssignedChecked = (userId: number) => selectedAssignedIds.value.includes(userId)
const candidateCheckedCount = computed(() => selectedCandidateIds.value.length)
const assignedCheckedCount = computed(() => selectedAssignedIds.value.length)

// 勾选 / 取消勾选左栏条目（仅改变勾选态，不移动）
const toggleCandidateChecked = (userId: number) => {
    const idx = selectedCandidateIds.value.indexOf(userId)
    if (idx > -1) {
        selectedCandidateIds.value.splice(idx, 1)
    } else {
        selectedCandidateIds.value.push(userId)
    }
}

const toggleAssignedChecked = (userId: number) => {
    const idx = selectedAssignedIds.value.indexOf(userId)
    if (idx > -1) {
        selectedAssignedIds.value.splice(idx, 1)
    } else {
        selectedAssignedIds.value.push(userId)
    }
}

const clearCandidateSelection = () => {
    selectedCandidateIds.value = []
}

const clearAssignedSelection = () => {
    selectedAssignedIds.value = []
}

// 已勾选的候选详情（当前页能拿到的部分），移动时用来填充右侧展示
const collectCheckedCandidateDetails = () =>
    filteredAvailableUsers.value.filter(u => selectedCandidateIds.value.includes(u.id))

// » ：把左栏勾选的用户移入右侧已选列表
const moveCheckedToAssigned = () => {
    const moving = [...selectedCandidateIds.value]
    if (moving.length === 0) return
    cacheAssignedUsers(collectCheckedCandidateDetails())
    const merged = new Set(assignedUserIds.value)
    moving.forEach(id => merged.add(id))
    assignedUserIds.value = Array.from(merged)
    // 记录撤销范围：只记本次真正新增的，撤销时不会误删此前已有的人
    const before = new Set(assignedSnapshot.value)
    bulkAddedIds.value = moving.filter(id => !before.has(id))
    selectedCandidateIds.value = []
    showToast(`已加入 ${moving.length} 名用户`, 'success')
}

// « ：把右侧勾选的用户移回左侧候选
const moveCheckedToCandidate = () => {
    const moving = [...selectedAssignedIds.value]
    if (moving.length === 0) return
    const removing = new Set(moving)
    assignedUserIds.value = assignedUserIds.value.filter(id => !removing.has(id))
    selectedAssignedIds.value = []
    clearBulkUndo()
    showToast(`已移出 ${moving.length} 名用户`, 'success')
}

// 双击直接移动单个条目
const moveOneToAssigned = (userId: number) => {
    if (assignedUserIds.value.includes(userId)) return
    cacheAssignedUsers(filteredAvailableUsers.value.filter(u => u.id === userId))
    assignedUserIds.value = [...assignedUserIds.value, userId]
    const idx = selectedCandidateIds.value.indexOf(userId)
    if (idx > -1) selectedCandidateIds.value.splice(idx, 1)
    if (!assignedSnapshot.value.includes(userId)) {
        bulkAddedIds.value = [userId]
    }
}

const moveOneToCandidate = (userId: number) => {
    assignedUserIds.value = assignedUserIds.value.filter(id => id !== userId)
    const idx = selectedAssignedIds.value.indexOf(userId)
    if (idx > -1) selectedAssignedIds.value.splice(idx, 1)
    clearBulkUndo()
}

// 撤销上一次批量移入：「只回退那次真正新增的人」，保留原本已有的成员
const undoBulkAdd = () => {
    const count = bulkAddedIds.value.length
    if (count === 0) return
    const toRemove = new Set(bulkAddedIds.value)
    assignedUserIds.value = assignedUserIds.value.filter(id => !toRemove.has(id))
    clearBulkUndo()
    showToast(`已撤销批量加入的 ${count} 名用户`, 'success')
}

const requestUndoBulkAdd = () => {
    const count = bulkAddedIds.value.length
    if (count === 0) return
    askConfirm({
        title: '撤销批量加入',
        message: `将从已选列表中移除本次移入的 ${count} 名用户，此前已在该角色中的成员保持不变。确定继续吗？`,
        confirmText: `移除 ${count} 人`,
        tone: 'danger',
        onConfirm: undoBulkAdd,
    })
}

// 勾选当前页全部候选（只是勾选，不移动）
const checkAllVisible = () => {
    const pageIds = filteredAvailableUsers.value.map(u => u.id)
    const merged = new Set([...selectedCandidateIds.value, ...pageIds])
    selectedCandidateIds.value = Array.from(merged)
}

const removeAll = () => {
    clearBulkUndo()
    selectedAssignedIds.value = []
    assignedUserIds.value = []
}

const requestRemoveAll = () => {
    const count = assignedUserIds.value.length
    if (count === 0) return
    const originalCount = assignedSnapshot.value.length
    let message = originalCount > 0
        ? `将把已选的 ${count} 名用户全部移出该角色（其中 ${originalCount} 名是该角色原本的成员），保存后生效。`
        : `将把已选的 ${count} 名用户全部移出该角色，保存后生效。`
    if (bulkAddedIds.value.length > 0) {
        message += ' 只想撤销刚才批量移入的人，请改用上方的「撤销」。'
    }
    askConfirm({
        title: '移除全部已选用户',
        message,
        confirmText: `移除 ${count} 人`,
        tone: 'danger',
        onConfirm: removeAll,
    })
}

// 「全选筛选结果」只是勾选，不移动用户，所以不需要二次确认
const requestSelectAllFiltered = () => {
    if (availableRemaining.value === 0) return
    selectAllFiltered()
}

// 跨页收集当前筛选条件下的用户（含详情）。
// `excludeRoleMembers`：加入类操作传 true（范围与左侧候选一致）；
// 取消类操作传 false —— 已选成员已被左侧排除，必须查全量才找得回它们。
// 页数上限 MAX_SELECT_ALL_PAGES，超出时 complete=false，由调用方提示用户缩小范围。
const collectFilteredUsers = async (excludeRoleMembers: boolean) => {
    const items: any[] = []
    let page = 1
    let total = availableTotal.value
    while (page <= MAX_SELECT_ALL_PAGES) {
        // 部门条件必须与候选池分页同源，否则「全选筛选结果」会跨部门勾人
        const params: any = applyDeptFilterParams({ page, size: USERS_PAGE_SIZE })
        const keyword = userSearchQuery.value.trim()
        if (keyword) params.search = keyword
        if (excludeRoleMembers && currentRole.value?.id) {
            params.exclude_role_id = currentRole.value.id
        }
        const response = await axios.get('/api/portal/management/users', { params })
        const pageItems: any[] = response.data.items || []
        total = response.data.total ?? 0
        items.push(...pageItems)
        if (pageItems.length === 0 || items.length >= total) break
        page += 1
    }
    return { items, total, complete: items.length >= total }
}

// 全选筛选结果：只是把筛选结果全部勾选上，不会移动任何用户
const selectAllFiltered = async () => {
    if (selectingAllFiltered.value) return
    selectingAllFiltered.value = true
    try {
        const { items, total, complete } = await collectFilteredUsers(true)
        cacheAssignedUsers(items)
        const merged = new Set([...selectedCandidateIds.value, ...items.map((u: any) => u.id)])
        selectedCandidateIds.value = Array.from(merged)

        if (!complete) {
            showToast(
                `批量勾选已达上限（${items.length}/${total}），请用搜索缩小范围后再试`,
                'warning',
            )
        } else {
            showToast(`已勾选 ${items.length} 名用户，点 » 或双击即可加入`, 'success')
        }
    } catch (e) {
        console.error('Select All Filtered Failed', e)
        showToast('批量勾选失败', 'error')
    } finally {
        selectingAllFiltered.value = false
    }
}

// 「取消全选」：只清空左栏的勾选态，不移动、也不移除任何成员，因此无需确认
const deselectAllFiltered = () => {
    const count = selectedCandidateIds.value.length
    clearCandidateSelection()
    if (count > 0) {
        showToast(`已取消 ${count} 名用户的勾选`, 'success')
    }
}

// 部门筛选条件：候选池分页与「全选筛选结果」共用同一份，
// 避免以后新增分页请求时漏条件导致跨部门勾人
const applyDeptFilterParams = (params: any) => {
    if (deptFilter.value) {
        params.dept_id = Number(deptFilter.value)
        if (deptIncludeSub.value) params.include_sub = true
    }
    return params
}

// 部门目录：只在首次打开弹窗时拉一次。失败就静默降级为「不显示筛选器」，
// 分配用户本身不该因为拿不到部门树而不可用。
const loadDeptOptions = async () => {
    if (deptOptionsLoaded.value) return
    try {
        const response = await axios.get('/api/portal/departments/options', {
            params: { include_disabled: false },
        })
        const flat: { id: number; name: string; depth: number; path: string }[] = []
        const walk = (nodes: any[], depth: number) => {
            for (const node of nodes || []) {
                flat.push({
                    id: Number(node.id),
                    name: node.name,
                    depth,
                    path: String(node.path || ''),
                })
                if (node.children?.length) walk(node.children, depth + 1)
            }
        }
        walk(response.data?.items || [], 0)
        deptOptions.value = flat
        deptOptionsLoaded.value = true
        deptOptionsError.value = ''
    } catch (e) {
        console.error('Fetch Department Options Failed', e)
        deptOptions.value = []
        deptOptionsError.value = '部门目录加载失败，暂不支持按部门筛选'
    }
}

// 清除部门筛选：回到「全部部门」，并按筛选口径变化统一重置
const clearDeptFilter = () => {
    if (!deptFilter.value) return
    deptFilter.value = ''
    deptIncludeSub.value = false
    onCandidateFilterChange()
}

const openUserAssignmentDialog = async (role: any) => {
    currentRole.value = role
    showUserAssignmentDialog.value = true
    userSearchQuery.value = ''
    assignedSearchQuery.value = ''
    // 部门筛选是「上一次筛选」的残留，换角色必须回到全部部门，
    // 否则新角色一打开就少一批人，看起来像候选池缺数据
    deptFilter.value = ''
    deptIncludeSub.value = false
    assignedUserIds.value = []
    assignedUserMap.value = {}
    assignedSnapshot.value = []
    loadingAssigned.value = true
    assignedLoadFailed.value = false
    clearBulkUndo()
    clearCandidateSelection()
    clearAssignedSelection()
    availableUsers.value = []
    availableTotal.value = 0
    availablePage.value = 1
    availablePageInput.value = ''

    await Promise.all([
        // 部门目录与候选池并行；目录只影响筛选器的可用性，失败也不阻塞分配
        loadDeptOptions(),
        fetchAvailableUsers(),
        fetchRoleUsers(role.id)
    ])
}

const fetchAvailableUsers = async () => {
    loadingUsers.value = true
    try {
        const params: any = {
            page: availablePage.value,
            size: availableSize.value,
        }
        const keyword = userSearchQuery.value.trim()
        if (keyword) params.search = keyword
        // 候选池 = 还没属于该角色的用户，交给后端排除（分页下 total 才准确）
        if (currentRole.value?.id) {
            params.exclude_role_id = currentRole.value.id
        }
        // 部门维度与 exclusion 并列：后端按 dept_id / include_sub 做物化路径前缀过滤
        applyDeptFilterParams(params)

        const response = await axios.get('/api/portal/management/users', { params })
        availableUsers.value = response.data.items || []
        availableTotal.value = response.data.total || 0
    } catch (e) {
        console.error('Fetch Users Failed', e)
        availableUsers.value = []
        availableTotal.value = 0
        showToast('获取用户列表失败', 'error')
    } finally {
        loadingUsers.value = false
    }
}

let userSearchTimeout: any = null

// 候选池筛选口径变化（搜索词 / 部门）统一走这里：页码回 1、清空左栏勾选、作废批量撤销范围。
// 必须清勾选：勾选的人已不在当前视图里，再点 » 会把看不见的人加进角色。
const onCandidateFilterChange = () => {
    availablePage.value = 1
    availablePageInput.value = ''
    clearCandidateSelection()
    // 筛选口径变化后，上一次批量的撤销范围不再对应
    clearBulkUndo()
    fetchAvailableUsers()
}

const debouncedUserSearch = () => {
    clearTimeout(userSearchTimeout)
    userSearchTimeout = setTimeout(onCandidateFilterChange, 300)
}

const goAvailablePage = (delta: number) => {
    const next = availablePage.value + delta
    if (next < 1 || next > availableTotalPages.value) return
    availablePage.value = next
    fetchAvailableUsers()
}

const jumpToAvailablePage = () => {
    const parsed = Number.parseInt(availablePageInput.value, 10)
    if (!Number.isFinite(parsed)) return
    const target = Math.min(Math.max(parsed, 1), availableTotalPages.value)
    availablePageInput.value = ''
    if (target === availablePage.value) return
    availablePage.value = target
    fetchAvailableUsers()
}

const fetchRoleUsers = async (roleId: number) => {
    loadingAssigned.value = true
    assignedLoadFailed.value = false
    try {
        // user_ids 是全量成员 ID（保存按整集替换，必须完整）；
        // items 是成员详情，取一页用于展示，超出部分由占位行兜底
        const response = await axios.get(`/api/portal/roles/${roleId}/users`, {
            params: { page: 1, size: USERS_PAGE_SIZE }
        })
        assignedUserIds.value = response.data.user_ids || []
        assignedSnapshot.value = [...assignedUserIds.value]
        cacheAssignedUsers(response.data.items || [])
    } catch (e) {
        console.error('Fetch Role Users Failed', e)
        // 加载失败必须显式失败：否则界面看起来像“该角色没有成员”，
        // 管理员点确认就会把成员清空
        assignedLoadFailed.value = true
        assignedUserIds.value = []
        assignedSnapshot.value = []
        showToast('获取角色成员失败，请重试', 'error')
    } finally {
        loadingAssigned.value = false
    }
}

const saveUserAssignments = async () => {
    if (!currentRole.value) return
    // 成员未加载完（或加载失败）时提交会把成员清空，这里再兜一层
    if (loadingAssigned.value || assignedLoadFailed.value) return
    submittingUserAssignment.value = true
    try {
        const count = assignedUserIds.value.length
        await axios.post(
            `/api/portal/roles/${currentRole.value.id}/users`,
            { user_ids: assignedUserIds.value }
        )
        showToast(`已保存，当前共 ${count} 名成员`, 'success')
        closeUserAssignmentDialog()
        fetchRoles() // Refresh list to update user_count
    } catch (e: any) {
        showToast(e.response?.data?.detail || '保存失败', 'error')
    } finally {
        submittingUserAssignment.value = false
    }
}

const closeUserAssignmentDialog = () => {
    showUserAssignmentDialog.value = false
    currentRole.value = null
    confirmDialog.value = null
}

// X / 遮罩 / 「取消更改」统一走这里：有未保存改动时先确认，避免误关丢改动
const requestCloseUserAssignmentDialog = () => {
    if (submittingUserAssignment.value) return
    if (!hasUnsavedChanges.value) {
        closeUserAssignmentDialog()
        return
    }
    askConfirm({
        title: '放弃未保存的更改',
        message: `你对「${currentRole.value?.name || '该角色'}」的成员调整尚未保存，关闭后将丢失。确定放弃吗？`,
        confirmText: '放弃更改',
        tone: 'danger',
        onConfirm: closeUserAssignmentDialog,
    })
}

// Computed
/**
 * 「可用模型」候选：只列 llm / multimodal。
 *
 * 已勾选但已停用的模型保留在列表里（标注「已停用」），否则保存时会静默丢掉白名单配置。
 * 数据源取全量模型（含停用），因此请求时带 include_inactive。
 */
const availableModels = computed(() => {
    const selected = permissionData.value.models || []
    return (allResources.value.models || [])
        .filter((m: any) => m?.type === 'llm' || m?.type === 'multimodal')
        .filter((m: any) => m?.is_active !== false || selected.includes(m?.model_id))
        .map((m: any) => ({
            id: m.model_id,
            name: m.name || m.model_id,
            description: m.model_id,
            is_active: m.is_active !== false,
        }))
})

// 「可用模型」页搜索：模型太少时不显示搜索框（阈值与输入框的模型切换器一致）
const modelSearchQuery = ref('')
const showModelSearch = computed(() => shouldShowModelSearch(availableModels.value.length))

// 切换资源 Tab 时清空搜索词，避免把上一页的过滤条件带到新列表
watch(activeResTab, () => {
    modelSearchQuery.value = ''
})

/** models 页的分组：已选一段、其余一段（其它资源页不使用） */
const modelResourceGroups = computed(() =>
    groupPermissionModels(availableModels.value, modelSearchQuery.value, permissionData.value.models)
)

const currentResources = computed(() => {
    if (activeResTab.value === 'forbidden_configs') return []
    if (activeResTab.value === 'models') {
        // 两段拍平后交给下游（全选 / 计数 / 底部「已勾选 N」），行为与平铺列表完全一致
        const { selected, others } = modelResourceGroups.value
        return [...selected, ...others]
    }
    return allResources.value[activeResTab.value] || []
})

/**
 * 列表渲染条目：models 页插入两段小标题，其它资源页保持平铺。
 *
 * item 就是模型/资源对象本身（外加 entryType / entryKey 两个渲染用字段），
 * 这样卡片模板里的 res.* 绑定与既有契约完全不变。
 */
const modelResourceEntries = computed<any[]>(() => {
    if (activeResTab.value !== 'models') {
        // 走 visibleResources：失联知识库按开关隐藏，已授权的除外
        return visibleResources.value.map((res: any) => ({ ...res, entryType: 'item', entryKey: res.id }))
    }
    const { selected, others } = modelResourceGroups.value
    const entries: any[] = []
    if (selected.length) {
        entries.push({ entryType: 'header', entryKey: 'header-selected', label: `已选 ${selected.length} 个` })
        selected.forEach((res: any) => entries.push({ ...res, entryType: 'item', entryKey: res.id }))
    }
    if (others.length) {
        entries.push({ entryType: 'header', entryKey: 'header-others', label: `其余 ${others.length} 个` })
        others.forEach((res: any) => entries.push({ ...res, entryType: 'item', entryKey: res.id }))
    }
    return entries
})

/** 空列表文案：区分「搜索没命中」与「本来就没有可用资源」。 */
const emptyResourceText = computed(() => {
    if (activeResTab.value === 'models' && modelSearchQuery.value.trim()) {
        return '（没有匹配的模型）'
    }
    // 全部失联且未勾选「显示失联」时，要说清楚是这个原因，否则看起来像"没有资源可分配"
    if (activeResTab.value === 'datasets' && missingDatasetCount.value) {
        return `（已隐藏 ${missingDatasetCount.value} 个失联知识库）`
    }
    return '（暂无资源）'
})

const selectableResources = computed(() =>
    currentResources.value.filter(
        (r: any) => !isMissingKnowledgeBase(r) && !isPrivateKnowledgeBase(r)
    )
)

const isAllSelected = computed(() => {
    const current = selectableResources.value
    if (current.length === 0) return false
    if (activeResTab.value === 'forbidden_configs') return false
    const selected = permissionData.value[activeResTab.value]
    return current.every((r: any) => selected.includes(r.id))
})

// Actions

const fetchRoles = async () => {
    loading.value = true
    try {
        const params: any = {
            page: page.value,
            size: size.value,
            sort_by: sortBy.value,
            sort_order: sortOrder.value,
        }
        if (searchQuery.value) params.search = searchQuery.value

        const response = await axios.get('/api/portal/roles', {
            params
        })
        roles.value = response.data.items
        total.value = response.data.total
        totalPages.value = Math.ceil(total.value / size.value)
    } catch (e: any) {
        console.error('Fetch Roles Error:', e)
        showToast('获取角色列表失败', 'error')
    } finally {
        loading.value = false
    }
}

// 用户数列头：未排序时首点进入倒序；已是用户数排序则升降序互切
const toggleUserCountSort = () => {
    if (sortBy.value !== 'user_count') {
        sortBy.value = 'user_count'
        sortOrder.value = 'desc'
    } else {
        sortOrder.value = sortOrder.value === 'desc' ? 'asc' : 'desc'
    }
    page.value = 1
    fetchRoles()
}

// 移动端分段排序胶囊切回默认顺序（创建时间倒序）
const resetSortToDefault = () => {
    if (sortBy.value === 'created_at' && sortOrder.value === 'desc') return
    sortBy.value = 'created_at'
    sortOrder.value = 'desc'
    page.value = 1
    fetchRoles()
}

let searchTimeout: any = null
const debouncedSearch = () => {
    clearTimeout(searchTimeout)
    searchTimeout = setTimeout(() => {
        page.value = 1
        fetchRoles()
    }, 500)
}

// 探测序号：并发探测下只认最后一次结果。进入页面时的探测可能比「一键初始化」
// 更早发出、更晚返回，旧结果会把刚置成「已存在」的状态改回「缺失」，
// 于是出现「提示初始化成功/已存在，提示层却还在」的自相矛盾（线上截图复现）。
let defaultRoleProbeSeq = 0

const checkDefaultRole = async () => {
    const seq = ++defaultRoleProbeSeq
    checkingDefaultRole.value = true
    try {
        // 角色列表是分页的，这里按关键词检索后再精确匹配，避免只凭当前页误判
        const response = await axios.get('/api/portal/roles', {
            params: { page: 1, size: 1000, search: DEFAULT_ROLE_KEY }
        })
        if (seq !== defaultRoleProbeSeq) return
        const items: any[] = response.data?.items || []
        defaultRoleExists.value = items.some(matchesDefaultRole)
    } catch (e: any) {
        // 探测失败时不做提示，避免误报
        console.error('Check Default Role Error:', e)
        if (seq !== defaultRoleProbeSeq) return
        defaultRoleExists.value = true
    } finally {
        // 只有最新那次探测才允许关掉 loading，否则旧请求先返回会把新的探测态冲掉
        if (seq === defaultRoleProbeSeq) checkingDefaultRole.value = false
    }
}

const initializeDefaultRole = async () => {
    if (initializingDefaultRole.value) return
    initializingDefaultRole.value = true
    try {
        await axios.post('/api/portal/roles', {
            code: DEFAULT_ROLE_KEY,
            name: DEFAULT_ROLE_KEY,
            description: '新增用户时默认勾选的角色（初始不含任何权限）'
        })
        // 作废在飞的旧探测：那次请求早于创建，返回结果会把状态改回「缺失」
        defaultRoleProbeSeq++
        defaultRoleExists.value = true
        showToast('default 角色初始化成功，请按需分配权限', 'success')
        page.value = 1
        await fetchRoles()
    } catch (e: any) {
        const detail = e.response?.data?.detail || '初始化 default 角色失败'
        if (e.response?.status === 400) {
            // 400 不等于「已存在」：code 非法/保留同样走 400。一律按已存在处理会
            // 出现「提示已存在、列表里却没有」的假成功（线上实际出现过）。
            // 重新探测一次，确认真的存在才这么提示，否则把后端的 detail 原样抛出。
            await checkDefaultRole()
            if (defaultRoleExists.value) {
                page.value = 1
                showToast('default 角色已存在', 'warning')
                await fetchRoles()
            } else {
                showToast(detail, 'error')
            }
        } else {
            showToast(detail, 'error')
        }
    } finally {
        initializingDefaultRole.value = false
    }
}

const resetFilters = () => {
    searchQuery.value = ''
    page.value = 1
    fetchRoles()
}

const openCreateDialog = () => {
    formData.value = { code: '', name: '', description: '', blocked_ui_modes: '' }
    showCreateDialog.value = true
}

const editRole = (role: any) => {
    editingRoleId.value = role.id
    formData.value = {
        code: role.code,
        name: role.name,
        description: role.description,
        blocked_ui_modes: role.blocked_ui_modes || ''
    }
    showEditDialog.value = true
}

/** 列表徽标：一眼看出哪些角色被限制了模式，不用点开弹窗 */
const uiModeBadge = (role: any): { label: string; cls: string } | null => {
    const blocked = String(role?.blocked_ui_modes || '')
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean)
    if (!blocked.length || blocked.length > 1) return null
    const onlyPro = blocked.includes('user')
    return {
        label: onlyPro ? '仅专业模式' : '仅用户模式',
        cls: onlyPro ? 'bg-primary/5 text-primary-dark' : 'bg-amber-50 text-amber-700',
    }
}

const uiModeSwitchOptions: Array<{ value: 'user' | 'pro'; label: string; desc: string }> = [
    { value: 'user', label: '用户模式', desc: '简化侧栏：新建会话 / 专家技能 / 定时任务 / 知识库 / 工作空间' },
    { value: 'pro', label: '专业模式', desc: '完整工作台：按 menu:* 权限展示全部入口' },
]

/** 两个开关的开关态由 blocked_ui_modes 派生：列表里开着 = 没被禁 */
const uiModeSwitches = computed(() => {
    const blocked = String(formData.value.blocked_ui_modes || '')
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean)
    return { user: !blocked.includes('user'), pro: !blocked.includes('pro') }
})

/** admin 是保留角色：两个开关都锁死（后端也会拒绝非空值） */
const isEditingAdminRole = computed(
    () => String(formData.value.code || '').trim().toLowerCase() === 'admin',
)

const toggleUiMode = (mode: 'user' | 'pro') => {
    if (isEditingAdminRole.value) return
    const next = { ...uiModeSwitches.value, [mode]: !uiModeSwitches.value[mode] }
    if (!next.user && !next.pro) {
        // 两个都关等于把角色下的人锁死，挡在保存之前，别等 400
        error.value = '用户模式与专业模式至少保留一种，不能同时禁用'
        return
    }
    error.value = ''
    formData.value.blocked_ui_modes = [
        next.user ? '' : 'user',
        next.pro ? '' : 'pro',
    ].filter(Boolean).join(',')
}

const saveRole = async () => {
    if (!formData.value.code || !formData.value.name) {
        error.value = '代码和名称必填'
        return
    }
    if (!uiModeSwitches.value.user && !uiModeSwitches.value.pro) {
        error.value = '用户模式与专业模式至少保留一种，不能同时禁用'
        return
    }
    submitting.value = true
    error.value = ''

    try {
        if (showEditDialog.value && editingRoleId.value) {
            await axios.put(`/api/portal/roles/${editingRoleId.value}`, formData.value)
            showToast('更新成功', 'success')
        } else {
            // 新角色一律默认「两种模式都可用」，创建接口不接受该字段
            const { blocked_ui_modes: _ignored, ...createPayload } = formData.value
            await axios.post('/api/portal/roles', createPayload)
            showToast('创建成功', 'success')
        }
        closeDialogs()
        fetchRoles()
        // 新建/重命名可能正好补上或改掉 default 角色，重新探测提示层
        checkDefaultRole()
    } catch (e: any) {
        error.value = e.response?.data?.detail || '操作失败'
    } finally {
        submitting.value = false
    }
}

const confirmDelete = (role: any) => {
    roleToDelete.value = role
    showDeleteDialog.value = true
}

const deleteRole = async () => {
    if (!roleToDelete.value) return
    try {
        await axios.delete(`/api/portal/roles/${roleToDelete.value.id}`)
        showToast('删除成功', 'success')
        showDeleteDialog.value = false
        fetchRoles()
        // 删掉的若是 default 角色，需要重新提示初始化
        checkDefaultRole()
    } catch (e: any) {
        showToast(e.response?.data?.detail || '删除失败', 'error')
    }
}

const loadingPermissions = ref(false)
// 权限树来自接口：加载失败时不能退化成空树，否则保存会把角色权限整体清空。
const permissionTree = ref<PermissionNode[]>([])
const permissionTreeReady = ref(false)
const permissionTreeError = ref('')
const loadingPermissionTree = ref(false)

const loadPermissionTree = async () => {
    if (loadingPermissionTree.value) return
    loadingPermissionTree.value = true
    permissionTreeError.value = ''
    try {
        const response = await axios.get('/api/portal/menus/tree')
        const nodes = response.data?.nodes
        if (!Array.isArray(nodes) || nodes.length === 0) {
            throw new Error('权限树为空')
        }
        permissionTree.value = nodes.map(toPermissionNode)
        permissionTreeReady.value = true
    } catch (error: any) {
        permissionTreeReady.value = false
        permissionTreeError.value = error?.response?.data?.detail || error?.message || '加载失败'
    } finally {
        loadingPermissionTree.value = false
    }
}

/** 接口节点 → 权限树节点：`permission_code` 是唯一可提交 id，无码节点用 `code` */
const toPermissionNode = (node: any): PermissionNode => ({
    id: node.permission_code || node.code,
    label: node.label,
    children: (node.children || []).map(toPermissionNode),
})

const openPermissionDialog = async (role: any) => {
    currentRole.value = role
    showPermissionDialog.value = true
    activeMainTab.value = 'assets'
    // 上一个角色的智能体级限制计数与弹框目标必须复位，否则角标会跨角色残留
    agentRestrictionCounts.value = {}
    agentRestrictionTarget.value = null
    // 权限到位前禁止勾选：空树被点一下就会写进缓冲，保存时把角色权限清掉
    loadingPermissions.value = true
    try {
        await Promise.all([
            fetchResources(),
            fetchRolePermissions(role.id),
            loadPermissionTree()
        ])
    } finally {
        loadingPermissions.value = false
    }
}

const fetchResources = async () => {
    if (loadingResources.value) return
    loadingResources.value = true
    try {
        const results = await Promise.allSettled([
            // 与 Users 页同理：必须拿全量，否则 meta-* 库挤满第一页导致知识库全判失联
            axios.get('/api/portal/ragflow/datasets', { params: { page_size: 1000 } }),
            axios.get('/api/portal/management/resources/available'),
            modelApi.list(undefined, true)
        ])

         const handleResult = (result: PromiseSettledResult<any>) => result.status === 'fulfilled' ? result.value.data : null
         const extractItems = (data: any) => Array.isArray(data) ? data : (data?.data || [])

         const ragDatasets = extractItems(handleResult(results[0]))
         const available = handleResult(results[1])
         const models = handleResult(results[2])

         // 可用模型候选要连停用的一起拿：已勾选但停用的项需保留展示（标注「已停用」）
         if (models) {
             allResources.value.models = extractItems(models)
         }

         allResources.value.datasets = ragDatasets
         // 失联知识库**不**从勾选里剔除：它很可能正是之前授权过的库，
         // 剔掉会让卡片「看得见但没勾选」，一保存就把授权静默删掉
         const privateIds = collectPrivateDatasetIds()
         if (privateIds.size > 0) {
           permissionData.value.datasets = (permissionData.value.datasets || []).filter(
             (id: string) => !privateIds.has(id)
           )
         }

         if (available) {
             allResources.value.agents = available.agents || []
             allResources.value.metadata = (available.metadata || []).map((m: any) => ({ ...m, id: String(m.id) }))
             allResources.value.apis = available.apis || []
         }
    } catch (e) {
        console.error('Fetch Resources Error', e)
    } finally {
        loadingResources.value = false
    }
}

/**
 * 这次回显对应的权限版本。保存时原样带回：期间若有人在知识库页面给这个角色授过权，
 * 版本会变，后端拒绝这次全量重建返回 409 —— 否则那些新增授权会被静默删掉。
 */
const permissionsVersion = ref('')

const fetchRolePermissions = async (roleId: number) => {
     try {
        const response = await axios.get(`/api/portal/roles/${roleId}/permissions`)
        permissionsVersion.value = String((response.data as any)?.permissions_version || '')
        const perms = response.data.permissions
        // 只剔除私有库（授权对它无效）；失联库保留勾选状态，
        // 让用户一眼看到「这个库之前授权过，现在失联了」
        const privateIds = collectPrivateDatasetIds()
        permissionData.value = {
            agents: perms.agents || [],
            datasets: (perms.datasets || []).filter((id: string) => !privateIds.has(id)),
            metadata: perms.metadata || [],
            apis: perms.apis || [],
            menus: perms.menus || [],
            elements: perms.elements || [],
            forbidden_tools: perms.forbidden_tools || [],
            forbidden_commands: perms.forbidden_commands || [],
            forbidden_skills: perms.forbidden_skills || [],
            models: perms.models || []
        }
        forbiddenCommandsText.value = (perms.forbidden_commands || []).join(", ")
    } catch (e) {
        console.error('Fetch Permissions Failed', e)
        // 拉取失败不能留着旧指纹：拿它去保存只会换来一个 409
        permissionsVersion.value = ''
        permissionData.value = {
            agents: [],
            datasets: [],
            metadata: [],
            apis: [],
            menus: [],
            elements: [],
            forbidden_tools: [],
            forbidden_commands: [],
            forbidden_skills: [],
            models: []
        }
        forbiddenCommandsText.value = ""
    }
}

const savePermissions = async () => {
    if (!currentRole.value) return
    submittingPerms.value = true
    try {
        // 私有库授权不生效：别再把它写回数据库。
        // 失联库的授权必须原样提交，否则一次保存就把它丢了。
        const privateIds = collectPrivateDatasetIds()
        permissionData.value.forbidden_commands = parseForbiddenCommands(
          forbiddenCommandsText.value,
        )

        const payload = {
            ...permissionData.value,
            datasets: (permissionData.value.datasets || []).filter(
                (id: string) => !privateIds.has(id)
            ),
            // 字段名必须与后端 PermissionUpdate.models 一致（字符串数组，空 = 不限制）
            models: [...(permissionData.value.models || [])],
            // 技能是勾选式数组：显式带上，字段名与后端 PermissionUpdate.forbidden_skills 一致
            forbidden_skills: [...(permissionData.value.forbidden_skills || [])],
            permissions_version: permissionsVersion.value || undefined,
        }
        const permRes = await axios.put(
            `/api/portal/roles/${currentRole.value.id}/permissions`,
            payload
        )
        // 采纳服务端回的新版本，避免下次保存被自己的上一次提交判成冲突
        permissionsVersion.value = String(
            (permRes.data as any)?.permissions_version || ''
        )
        showToast('权限保存成功', 'success')
        closePermissionDialog()
    } catch (e: any) {
        // 原先只说「保存权限失败」：管理员既不知道坏在哪一项，也不知道是不是自己的输入问题。
        // 422 的 detail 是数组，经提取函数拼成一句人话（例如「禁用技能长度不能超过 255 个字符」）。
        const reason = extractApiErrorDetail(e?.response?.data, '操作失败')
        if (e?.response?.status === 409) {
            // 版本过期：这次提交基于旧快照，后端拒绝写入以免删掉并发新增的授权。
            // 拉回最新配置，管理员看到的就是"当前真实状态"，改完再存即可。
            showToast(reason, 'warning')
            if (currentRole.value) await fetchRolePermissions(currentRole.value.id)
            return
        }
        showToast(`权限保存失败：${reason}`, 'error')
    } finally {
        submittingPerms.value = false
    }
}

const toggleSelectAll = () => {
    const type = activeResTab.value
    if (type === 'forbidden_configs') return
    if (isAllSelected.value) {
        permissionData.value[type] = []
    } else {
        permissionData.value[type] = selectableResources.value.map((r: any) => r.id)
    }
}

const closeDialogs = () => {
    showCreateDialog.value = false
    showEditDialog.value = false
    error.value = ''
    editingRoleId.value = null
}

const closePermissionDialog = () => {
    showPermissionDialog.value = false
    currentRole.value = null
    // 智能体级限制属于「这个角色」的配置：计数与弹框目标一起复位
    agentRestrictionCounts.value = {}
    agentRestrictionTarget.value = null
    showAgentRestrictionDialog.value = false
}

const formatDate = (dateStr: string) => {
    if (!dateStr) return '-'
    return new Date(dateStr).toLocaleString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}

onMounted(() => {
    fetchRoles()
    checkDefaultRole()
})

</script>
