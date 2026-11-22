<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'

const props = withDefaults(
  defineProps<{
    /** admin=应用管理台；user=用户工作台 */
    mode?: 'user' | 'admin'
  }>(),
  { mode: 'user' },
)

const emit = defineEmits<{
  (e: 'action', type: 'register' | 'admin' | 'open-expense' | 'refresh'): void
  (e: 'close'): void
  (e: 'dismiss'): void
}>()

const router = useRouter()
const isCollapsed = ref(true)

const userSteps = [
  {
    step: 1,
    title: '浏览与发现',
    subtitle: '按分类找场景应用',
    desc: '在工作台按分类浏览企业场景应用；用搜索快速定位名称或能力标签。',
    tag: '发现',
    tagClass: 'bg-blue-50 text-blue-700 border-blue-200',
    iconBg: 'bg-blue-600 text-white font-bold',
    actionText: '',
    actionType: null as null | string,
    hintText: '使用上方搜索与分类筛选',
  },
  {
    step: 2,
    title: '钉到常用',
    subtitle: '个人维度置顶',
    desc: '点击磁贴右上角图钉，把高频应用固定到「常用」，下次一键直达。',
    tag: '效率',
    tagClass: 'bg-amber-50 text-amber-700 border-amber-200',
    iconBg: 'bg-amber-600 text-white font-bold',
    actionText: '',
    actionType: null,
    hintText: '磁贴右上角图钉',
  },
  {
    step: 3,
    title: '打开应用',
    subtitle: '站内页或外链',
    desc: '单击磁贴即可打开；外链应用会签发短期票据后跳转，结果可追溯。',
    tag: '打开',
    tagClass: 'bg-emerald-50 text-emerald-700 border-emerald-200',
    iconBg: 'bg-emerald-600 text-white font-bold',
    actionText: '打开费用分析',
    actionType: 'open-expense',
    hintText: '',
  },
  {
    step: 4,
    title: '运行与结果',
    subtitle: '分析与历史记录',
    desc: '在应用内发起分析；完成后可在「近期记录」回看 execution 状态。',
    tag: '消费',
    tagClass: 'bg-purple-50 text-purple-700 border-purple-200',
    iconBg: 'bg-purple-600 text-white font-bold',
    actionText: '',
    actionType: null,
    hintText: '应用内「分析 / 近期记录」',
  },
  {
    step: 5,
    title: '治理入口',
    subtitle: '上架与绑定由管理员完成',
    desc: '若应用显示暂不可用，请联系管理员在应用管理中完成上架、启用与能力绑定。',
    tag: '治理',
    tagClass: 'bg-teal-50 text-teal-700 border-teal-200',
    iconBg: 'bg-teal-600 text-white font-bold',
    actionText: '应用管理',
    actionType: 'admin',
    hintText: '',
  },
]

const adminSteps = [
  {
    step: 1,
    title: '登记应用',
    subtitle: '写入目录身份',
    desc: '填写标识、名称与入口路径，登记后进入配置页完善展示信息。',
    tag: '登记',
    tagClass: 'bg-orange-50 text-orange-700 border-orange-200',
    iconBg: 'bg-orange-600 text-white font-bold',
    actionText: '登记应用',
    actionType: 'register' as const,
    hintText: '',
  },
  {
    step: 2,
    title: '上架与可见',
    subtitle: 'listing 与目录发现',
    desc: '在配置页设置上架状态；仅已上架应用会出现在用户应用中心。',
    tag: '可见',
    tagClass: 'bg-blue-50 text-blue-700 border-blue-200',
    iconBg: 'bg-blue-600 text-white font-bold',
    actionText: '',
    actionType: null,
    hintText: '配置页「上架状态」',
  },
  {
    step: 3,
    title: '运行启停',
    subtitle: 'runtime 门禁',
    desc: '运行开关独立于上架：停用后用户无法发起新执行，但目录仍可按策略展示。',
    tag: '运行',
    tagClass: 'bg-teal-50 text-teal-700 border-teal-200',
    iconBg: 'bg-teal-600 text-white font-bold',
    actionText: '',
    actionType: null,
    hintText: '配置页「运行」开关',
  },
  {
    step: 4,
    title: '绑定能力',
    subtitle: 'Agent / 外链',
    desc: '为站内应用绑定已发布智能体；外链应用配置地址后可签发 ticket 打开。',
    tag: '绑定',
    tagClass: 'bg-purple-50 text-purple-700 border-purple-200',
    iconBg: 'bg-purple-600 text-white font-bold',
    actionText: '',
    actionType: null,
    hintText: '配置页「绑定」',
  },
  {
    step: 5,
    title: '审计回看',
    subtitle: '操作可追溯',
    desc: '上架、启停、绑定与调用均写入审计；侧栏可按应用查看近期操作。',
    tag: '审计',
    tagClass: 'bg-emerald-50 text-emerald-700 border-emerald-200',
    iconBg: 'bg-emerald-600 text-white font-bold',
    actionText: '刷新列表',
    actionType: 'refresh',
    hintText: '',
  },
]

const steps = props.mode === 'admin' ? adminSteps : userSteps
const accent = props.mode === 'admin' ? 'orange' : 'blue'

const handleAction = (type: string | null) => {
  if (!type) return
  if (type === 'admin') {
    router.push('/dashboard/app-center-admin')
    return
  }
  if (type === 'open-expense') {
    router.push('/dashboard/apps/expense')
    return
  }
  emit('action', type as 'register' | 'admin' | 'open-expense' | 'refresh')
}
</script>

<template>
  <section
    :aria-label="mode === 'admin' ? '应用管理全流程指引' : '应用中心全流程指引'"
    class="relative overflow-hidden rounded-2xl border p-4 shadow-sm transition-all sm:p-5"
    :class="
      accent === 'orange'
        ? 'border-orange-100 bg-gradient-to-r from-orange-50/70 via-amber-50/40 to-slate-50/60'
        : 'border-blue-100 bg-gradient-to-r from-blue-50/70 via-sky-50/40 to-slate-50/60'
    "
  >
    <div
      class="pointer-events-none absolute -right-16 -top-16 h-48 w-48 rounded-full blur-3xl"
      :class="accent === 'orange' ? 'bg-orange-200/30' : 'bg-blue-200/30'"
      aria-hidden="true"
    />

    <div class="relative z-10 flex flex-wrap items-center justify-between gap-3">
      <div class="flex items-center gap-3">
        <div
          class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-white shadow-md"
          :class="accent === 'orange' ? 'bg-orange-600 shadow-orange-600/30' : 'bg-blue-600 shadow-blue-600/30'"
        >
          <svg class="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M4 6a2 2 0 012-2h2a2 2 0 012 2v2a2 2 0 01-2 2H6a2 2 0 01-2-2V6zM14 6a2 2 0 012-2h2a2 2 0 012 2v2a2 2 0 01-2 2h-2a2 2 0 01-2-2V6zM4 16a2 2 0 012-2h2a2 2 0 012 2v2a2 2 0 01-2 2H6a2 2 0 01-2-2v-2zM14 16a2 2 0 012-2h2a2 2 0 012 2v2a2 2 0 01-2 2h-2a2 2 0 01-2-2v-2z" />
          </svg>
        </div>
        <div>
          <div class="flex items-center gap-2">
            <h3 class="text-sm font-bold text-gray-900 sm:text-base">
              {{ mode === 'admin' ? '应用管理全流程构建指引' : '应用中心全流程使用指引' }}
            </h3>
            <span
              class="rounded-full px-2 py-0.5 text-[11px] font-semibold"
              :class="accent === 'orange' ? 'bg-orange-100/80 text-orange-700' : 'bg-blue-100/80 text-blue-700'"
            >
              5 步闭环
            </span>
          </div>
          <p class="mt-0.5 text-xs text-gray-500">
            {{
              mode === 'admin'
                ? '从登记、上架、启停到绑定与审计，完成企业场景应用运营'
                : '从发现、置顶到打开与回看结果，对齐企业工作台使用习惯'
            }}
          </p>
        </div>
      </div>

      <div class="flex items-center gap-1.5 sm:gap-2">
        <button
          type="button"
          class="inline-flex items-center gap-1 rounded-lg border border-gray-200 bg-white/80 px-2.5 py-1 text-xs font-medium text-gray-600 shadow-2xs transition-colors hover:bg-white hover:text-gray-900"
          @click="isCollapsed = !isCollapsed"
        >
          <span>{{ isCollapsed ? '展开流程' : '收起' }}</span>
          <svg
            class="h-3.5 w-3.5 transition-transform duration-200"
            :class="{ 'rotate-180': !isCollapsed }"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
          >
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
          </svg>
        </button>
        <button
          type="button"
          class="inline-flex items-center gap-1 rounded-lg border border-gray-200 bg-white/80 px-2.5 py-1 text-xs font-medium text-gray-500 shadow-2xs transition-colors hover:bg-white hover:text-amber-600"
          title="下次进入不再主动弹出此引导"
          @click="emit('dismiss')"
        >
          <span>不再提示</span>
        </button>
        <button
          type="button"
          class="flex h-7 w-7 items-center justify-center rounded-lg text-gray-400 transition-colors hover:bg-gray-200/50 hover:text-gray-700"
          title="关闭本次指引"
          @click="emit('close')"
        >
          <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>
      </div>
    </div>

    <div
      v-show="!isCollapsed"
      class="relative z-10 mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5"
    >
      <div
        v-for="(item, idx) in steps"
        :key="item.step"
        class="group relative flex flex-col justify-between rounded-xl border border-white/80 bg-white/85 p-3 shadow-2xs backdrop-blur-xs transition-all duration-200 hover:-translate-y-0.5 hover:bg-white hover:shadow-md"
        :class="accent === 'orange' ? 'hover:border-orange-200' : 'hover:border-blue-200'"
      >
        <div
          v-if="idx < steps.length - 1"
          class="pointer-events-none absolute -right-2 top-1/2 z-20 hidden -translate-y-1/2 lg:block"
          :class="accent === 'orange' ? 'text-orange-300' : 'text-blue-300'"
        >
          <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M9 5l7 7-7 7" />
          </svg>
        </div>
        <div>
          <div class="flex items-start justify-between gap-1.5">
            <div class="flex min-w-0 items-center gap-1.5">
              <span
                class="flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[11px] font-bold shadow-2xs"
                :class="item.iconBg"
              >
                {{ item.step }}
              </span>
              <span class="truncate text-xs font-bold leading-tight text-gray-900" :title="item.title">{{ item.title }}</span>
            </div>
            <span
              class="shrink-0 whitespace-nowrap rounded-md border px-1.5 py-0.5 text-[10px] font-semibold leading-none"
              :class="item.tagClass"
            >
              {{ item.tag }}
            </span>
          </div>
          <div class="mt-2.5">
            <p
              class="text-[11px] font-medium"
              :class="accent === 'orange' ? 'text-orange-900/80' : 'text-blue-900/80'"
            >
              {{ item.subtitle }}
            </p>
            <p class="mt-1 text-[11px] leading-relaxed text-gray-500">{{ item.desc }}</p>
          </div>
        </div>
        <div class="mt-3.5 border-t border-gray-100/80 pt-2.5">
          <button
            v-if="item.actionType"
            type="button"
            class="inline-flex w-full items-center justify-center gap-1 rounded-lg border py-1 text-xs font-medium transition-colors"
            :class="
              accent === 'orange'
                ? 'border-orange-200 bg-orange-50/60 text-orange-700 hover:bg-orange-600 hover:text-white'
                : 'border-blue-200 bg-blue-50/60 text-blue-700 hover:bg-blue-600 hover:text-white'
            "
            @click="handleAction(item.actionType)"
          >
            <span>{{ item.actionText }}</span>
            <svg class="h-3 w-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7" />
            </svg>
          </button>
          <div
            v-else
            class="flex items-center justify-center rounded-lg bg-gray-50/80 py-1 text-[11px] font-medium text-gray-400"
          >
            <span>{{ item.hintText }}</span>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>
