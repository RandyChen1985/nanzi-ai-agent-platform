<script setup lang="ts">
/**
 * MCP 参数「上下文属性」结构化选择器（方案 A）。
 *
 * - 只允许选择单一的非敏感用户属性（内置 7 项 + extra_data 扩展字段），杜绝拼错；
 * - 浮层使用 Teleport 挂载到 body 并按触发按钮动态定位，避免在滚动弹窗表格中被裁切；
 * - 实时展示当前登录用户的取值预览与缺失提醒，所见即所得。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { ChevronDownIcon, MagnifyingGlassIcon, UserIcon } from '@heroicons/vue/24/outline'
import { useUser } from '@/composables/useUser'
import {
  BUILTIN_USER_VARIABLES,
  collectExtraDataVariables,
  extractUserVariableKey,
  labelForUserVariable,
  resolveCurrentUserVariableValues,
  type UserVariable,
} from '@/utils/userVariables'

const props = withDefaults(defineProps<{
  modelValue?: string
  /** 远端 JSON Schema 声明的标量类型（string / integer / number / boolean） */
  paramType?: string
  /** 外部汇总好的 extra_data 扩展字段；缺省时自动从当前登录用户兜底 */
  extraVariables?: UserVariable[]
  disabled?: boolean
}>(), {
  modelValue: '',
  paramType: '',
  extraVariables: () => [],
  disabled: false,
})

const emit = defineEmits<{
  (e: 'update:modelValue', value: string): void
}>()

const { userInfo, refreshUser } = useUser()
const triggerRef = ref<HTMLElement | null>(null)
const dropdownRef = ref<HTMLElement | null>(null)
const searchInputRef = ref<HTMLInputElement | null>(null)

const open = ref(false)
const search = ref('')
const menuPos = ref<{ top: number; left: number; width: number }>({
  top: 0,
  left: 0,
  width: 300,
})

const currentValues = computed(() =>
  resolveCurrentUserVariableValues(userInfo.value as Record<string, any> | null),
)

const currentUserName = computed(() =>
  String(userInfo.value?.user_name || currentValues.value.user_name || '当前用户'),
)

const mergedExtraVariables = computed<UserVariable[]>(() => {
  const seen = new Set<string>()
  const list: UserVariable[] = []
  const fallback = collectExtraDataVariables(
    userInfo.value ? [{ extra_data: (userInfo.value as any).extra_data }] : [],
    { excludeSensitive: true },
  )
  for (const item of [...(props.extraVariables || []), ...fallback]) {
    if (!seen.has(item.value)) {
      seen.add(item.value)
      list.push(item)
    }
  }
  return list
})

const filteredBuiltins = computed(() => {
  const kw = search.value.trim().toLowerCase()
  if (!kw) return BUILTIN_USER_VARIABLES
  return BUILTIN_USER_VARIABLES.filter(
    (v) => v.label.toLowerCase().includes(kw) || v.value.toLowerCase().includes(kw),
  )
})

const filteredExtras = computed(() => {
  const kw = search.value.trim().toLowerCase()
  if (!kw) return mergedExtraVariables.value
  return mergedExtraVariables.value.filter(
    (v) =>
      v.label.toLowerCase().includes(kw) ||
      v.value.toLowerCase().includes(kw) ||
      (v.sample && v.sample.toLowerCase().includes(kw)),
  )
})

const selectedKey = computed(() => extractUserVariableKey(props.modelValue))
const selectedLabel = computed(() =>
  props.modelValue ? labelForUserVariable(props.modelValue) : '',
)

const previewValue = computed(() => {
  if (!selectedKey.value) return undefined
  return currentValues.value[selectedKey.value]
})

const hasPreviewValue = computed(
  () => previewValue.value !== undefined && previewValue.value !== null && String(previewValue.value).trim() !== '',
)

const formattedPreview = computed(() => {
  if (!hasPreviewValue.value) return ''
  const raw = previewValue.value
  if (props.paramType === 'integer') {
    const n = Number(raw)
    if (Number.isInteger(n)) return String(n)
  }
  if (props.paramType === 'number') {
    const n = Number(raw)
    if (!Number.isNaN(n)) return String(n)
  }
  return typeof raw === 'object' ? JSON.stringify(raw) : String(raw)
})

const typeMismatchHint = computed(() => {
  if (!hasPreviewValue.value || !props.paramType) return ''
  const raw = previewValue.value
  if (props.paramType === 'integer') {
    const s = String(raw).trim()
    if (!/^-?\d+$/.test(s)) return `当前值不是整数，可能无法转为 ${props.paramType}`
  } else if (props.paramType === 'number') {
    if (Number.isNaN(Number(raw))) return `当前值不是数字，可能无法转为 ${props.paramType}`
  } else if (props.paramType === 'boolean') {
    const s = String(raw).trim().toLowerCase()
    if (!['true', 'false', '1', '0', 'yes', 'no', 'on', 'off'].includes(s)) {
      return '当前值不是布尔值，可能无法转为 boolean'
    }
  }
  return ''
})

function valueOfVariable(expr: string): string | null {
  const key = extractUserVariableKey(expr)
  if (!key) return null
  const val = currentValues.value[key]
  if (val === undefined || val === null || String(val).trim() === '') return null
  return typeof val === 'object' ? JSON.stringify(val) : String(val)
}

function updatePosition() {
  const el = triggerRef.value
  if (!el) return
  const rect = el.getBoundingClientRect()
  const dropdownWidth = Math.max(300, Math.min(340, rect.width + 60))
  const dropdownHeight = 320
  const spaceBelow = window.innerHeight - rect.bottom
  const top =
    spaceBelow < dropdownHeight && rect.top > dropdownHeight
      ? Math.max(12, rect.top - dropdownHeight - 6)
      : Math.min(window.innerHeight - dropdownHeight - 12, rect.bottom + 6)
  const left = Math.min(window.innerWidth - dropdownWidth - 12, Math.max(12, rect.left))
  menuPos.value = { top, left, width: dropdownWidth }
}

function toggleMenu() {
  if (props.disabled) return
  if (open.value) {
    open.value = false
    return
  }
  refreshUser()
  search.value = ''
  updatePosition()
  open.value = true
  void nextTick(() => {
    updatePosition()
    searchInputRef.value?.focus()
  })
}

function selectVariable(expr: string) {
  emit('update:modelValue', expr)
  open.value = false
}

function onDocumentClick(event: MouseEvent) {
  if (!open.value) return
  const target = event.target as Node | null
  if (
    target &&
    (triggerRef.value?.contains(target) || dropdownRef.value?.contains(target))
  ) {
    return
  }
  open.value = false
}

function onWindowReposition() {
  if (open.value) updatePosition()
}

function onKeydown(event: KeyboardEvent) {
  if (open.value && event.key === 'Escape') {
    event.stopPropagation()
    open.value = false
  }
}

onMounted(() => {
  document.addEventListener('click', onDocumentClick, true)
  window.addEventListener('resize', onWindowReposition)
  window.addEventListener('scroll', onWindowReposition, true)
  document.addEventListener('keydown', onKeydown)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', onDocumentClick, true)
  window.removeEventListener('resize', onWindowReposition)
  window.removeEventListener('scroll', onWindowReposition, true)
  document.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <div class="flex min-w-0 flex-1 flex-col items-start">
    <button
      ref="triggerRef"
      type="button"
      :disabled="disabled"
      class="inline-flex h-8 w-full max-w-[290px] items-center justify-between gap-2 rounded-md border px-2.5 text-left text-xs shadow-sm transition-colors disabled:cursor-not-allowed disabled:opacity-50"
      :class="modelValue
        ? 'border-sky-200 bg-sky-50/90 text-sky-900 hover:border-sky-300 hover:bg-sky-100/70'
        : 'border-dashed border-sky-400 bg-white font-medium text-sky-700 hover:bg-sky-50'"
      @click.stop="toggleMenu"
    >
      <span class="flex min-w-0 items-center gap-1.5 truncate">
        <UserIcon class="h-3.5 w-3.5 shrink-0 text-sky-600" />
        <template v-if="modelValue">
          <span class="truncate font-medium">{{ selectedLabel }}</span>
          <code class="shrink-0 rounded bg-white/90 px-1.5 py-0.5 font-mono text-[10px] leading-none text-sky-700 ring-1 ring-inset ring-sky-200/70">
            {{ modelValue }}
          </code>
        </template>
        <span v-else class="truncate">选择上下文属性…</span>
      </span>
      <ChevronDownIcon class="h-3.5 w-3.5 shrink-0 text-sky-500" />
    </button>

    <!-- 实时取值预览：紧贴选择器下方左对齐，视觉层次轻量不抢主行 -->
    <div v-if="modelValue" class="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px] leading-4">
      <template v-if="hasPreviewValue">
        <span class="inline-block h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-500"></span>
        <span class="text-gray-400">当前用户（{{ currentUserName }}）取值</span>
        <code class="rounded border border-sky-100 bg-sky-50/80 px-1.5 py-0.5 font-mono text-[11px] text-sky-800">
          {{ formattedPreview }}
        </code>
        <span
          v-if="typeMismatchHint"
          class="rounded border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[10px] text-amber-700"
        >{{ typeMismatchHint }}</span>
      </template>
      <span
        v-else
        class="inline-flex items-center gap-1 rounded border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[10px] text-amber-700"
      >
        <span class="inline-block h-1.5 w-1.5 shrink-0 rounded-full bg-amber-500"></span>
        当前用户（{{ currentUserName }}）此属性为空，调用时将拦截报错
      </span>
    </div>
    <span v-else class="mt-1 text-[10px] text-gray-400">请选择一个用户上下文属性</span>

    <Teleport to="body">
      <div
        v-if="open"
        ref="dropdownRef"
        class="fixed z-[9999] flex max-h-80 flex-col overflow-hidden rounded-xl border border-gray-200 bg-white shadow-xl"
        :style="{
          top: `${menuPos.top}px`,
          left: `${menuPos.left}px`,
          width: `${menuPos.width}px`,
        }"
        @click.stop
      >
        <div class="border-b border-gray-100 bg-gray-50/70 p-2">
          <div class="relative">
            <MagnifyingGlassIcon class="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-gray-400" />
            <input
              ref="searchInputRef"
              v-model="search"
              type="search"
              placeholder="搜索属性名或变量（如 email / dept）…"
              class="h-7 w-full rounded-md border border-gray-300 bg-white pl-7 pr-2 text-xs text-gray-800 focus:border-sky-500 focus:outline-none focus:ring-1 focus:ring-sky-500"
            />
          </div>
        </div>

        <div class="flex-1 overflow-y-auto">
          <template v-if="filteredBuiltins.length">
            <div class="flex items-center justify-between border-b border-gray-100 bg-gray-50 px-2.5 py-1 text-[10px] font-semibold text-gray-500">
              <span>内置用户属性（{{ filteredBuiltins.length }}）</span>
              <span>当前用户值</span>
            </div>
            <button
              v-for="item in filteredBuiltins"
              :key="item.value"
              type="button"
              class="flex w-full flex-col gap-0.5 border-b border-gray-50 px-3 py-2 text-left transition-colors hover:bg-sky-50"
              :class="modelValue === item.value ? 'bg-sky-50/90' : 'bg-white'"
              @click="selectVariable(item.value)"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="text-xs font-medium text-gray-800">{{ item.label }}</span>
                <span
                  v-if="valueOfVariable(item.value) !== null"
                  class="max-w-[130px] truncate font-mono text-[10px] text-emerald-700"
                  :title="valueOfVariable(item.value) || ''"
                >{{ valueOfVariable(item.value) }}</span>
                <span v-else class="text-[10px] text-amber-600">当前用户为空</span>
              </div>
              <code class="font-mono text-[10px] text-sky-700">{{ item.value }}</code>
            </button>
          </template>

          <template v-if="filteredExtras.length">
            <div class="flex items-center justify-between border-y border-sky-100 bg-sky-50/70 px-2.5 py-1 text-[10px] font-semibold text-sky-800">
              <span>extra_data 扩展字段（已过滤敏感键）</span>
              <span>当前用户值</span>
            </div>
            <button
              v-for="item in filteredExtras"
              :key="item.value"
              type="button"
              class="flex w-full flex-col gap-0.5 border-b border-sky-50/70 px-3 py-2 text-left transition-colors hover:bg-sky-50"
              :class="modelValue === item.value ? 'bg-sky-50/90' : 'bg-white'"
              @click="selectVariable(item.value)"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="flex items-center gap-1 text-xs font-medium text-sky-900">
                  {{ item.label }}
                  <span class="rounded bg-sky-100 px-1 py-0.5 text-[9px] font-semibold text-sky-700">扩展</span>
                </span>
                <span
                  v-if="valueOfVariable(item.value) !== null"
                  class="max-w-[130px] truncate font-mono text-[10px] text-emerald-700"
                  :title="valueOfVariable(item.value) || ''"
                >{{ valueOfVariable(item.value) }}</span>
                <span v-else class="text-[10px] text-amber-600">当前用户未配置</span>
              </div>
              <code class="font-mono text-[10px] text-sky-700">{{ item.value }}</code>
            </button>
          </template>

          <div
            v-if="!filteredBuiltins.length && !filteredExtras.length"
            class="px-3 py-6 text-center text-xs text-gray-400"
          >
            没有匹配的上下文属性
          </div>
          <div
            v-else-if="!mergedExtraVariables.length && !search.trim()"
            class="border-t border-gray-100 bg-gray-50/50 px-3 py-2 text-[10px] leading-relaxed text-gray-400"
          >
            暂无 extra_data 扩展字段。可在用户管理或第三方同步中配置非敏感扩展属性。
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>
