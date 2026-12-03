<template>
  <div class="overflow-hidden rounded-2xl border border-[#e5e9f0] bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
    <div class="flex items-center justify-between gap-2 border-b border-gray-100 px-4 py-3 dark:border-slate-800 sm:px-5">
      <div class="flex min-w-0 items-center gap-2">
        <h3 class="truncate text-sm font-bold text-gray-900 dark:text-slate-100">最近活跃用户</h3>
        <span class="inline-flex shrink-0 items-center whitespace-nowrap rounded-full bg-primary/10 px-2 py-0.5 text-[10.5px] font-semibold text-primary dark:bg-primary/20 dark:text-primary-bright">
          实时最新
        </span>
      </div>
      <button
        v-if="onlineCount !== undefined"
        type="button"
        class="shrink-0 whitespace-nowrap text-xs font-semibold text-primary hover:underline dark:text-primary-bright"
        @click="emit('open-online')"
      >
        查看在线 ({{ onlineCount }})
      </button>
    </div>

    <div class="px-4 py-3 sm:px-5">
      <div v-if="users?.length > 0" class="flex flex-col gap-1.5">
        <div
          v-for="user in users"
          :key="user.user_name"
          class="flex items-center gap-3 rounded-xl px-1.5 py-1.5 transition-colors hover:bg-slate-50 dark:hover:bg-slate-800/50"
        >
          <div class="relative flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-xs font-bold text-primary dark:bg-primary/20 dark:text-primary-bright">
            {{ userInitialOf(user.real_name || user.user_name, 'U') }}
            <span
              v-if="isOnline(user.user_name)"
              class="absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full border-2 border-white bg-emerald-500 dark:border-slate-900"
              title="当前在线"
            ></span>
          </div>
          <div class="min-w-0 flex-1">
            <div class="flex items-center gap-1.5">
              <p class="truncate text-[13px] font-semibold text-gray-900 dark:text-slate-100">
                {{ user.real_name || user.user_name }}
              </p>
              <span class="inline-flex shrink-0 whitespace-nowrap rounded-full bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-gray-500 dark:bg-slate-800 dark:text-slate-400">
                {{ user.role === 'admin' ? '管理员' : '普通用户' }}
              </span>
            </div>
            <p v-if="user.real_name && user.real_name !== user.user_name" class="truncate font-mono text-[11px] text-gray-400 dark:text-slate-500">
              {{ user.user_name }}
            </p>
          </div>
          <div class="shrink-0 whitespace-nowrap text-[11.5px] text-gray-400 tabular-nums dark:text-slate-400">
            {{ formatDate(user.last_active) }}
          </div>
        </div>
      </div>
      <div v-else class="py-10 text-center text-xs text-gray-400 dark:text-slate-500">
        暂无数据
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { formatDate } from '../../utils/date'
import { userInitialOf } from '../../utils/userInitial'

const props = defineProps<{
  users: Array<any>
  onlineUserNames?: Set<string>
  onlineCount?: number
}>()

const emit = defineEmits<{
  (e: 'open-online'): void
}>()

const isOnline = (userName?: string) => {
  if (!userName || !props.onlineUserNames) return false
  return props.onlineUserNames.has(userName)
}
</script>
