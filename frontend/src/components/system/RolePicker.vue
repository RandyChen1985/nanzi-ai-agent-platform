<template>
  <div class="relative" @click.stop>
    <button
      type="button"
      class="flex w-full items-center justify-between gap-2 rounded-lg border bg-white px-2.5 py-1.5 text-left text-[12.5px] transition-colors disabled:bg-gray-100"
      :class="open ? 'border-primary ring-2 ring-primary/15' : 'border-gray-300 hover:border-primary/50'"
      :disabled="disabled"
      @click="open = !open"
    >
      <span v-if="picked.length === 0" class="text-gray-400">未选择（建号时不分配业务角色）</span>
      <span v-else class="flex min-w-0 flex-wrap gap-1">
        <span
          v-for="role in picked.slice(0, 3)"
          :key="role.id"
          class="rounded bg-primary/10 px-1.5 py-0.5 text-[11px] text-primary"
        >{{ role.name }}</span>
        <span v-if="picked.length > 3" class="text-[11px] text-gray-400">+{{ picked.length - 3 }}</span>
      </span>
      <span class="shrink-0 text-[10px] text-gray-400">{{ open ? '▲' : '▼' }}</span>
    </button>

    <div
      v-if="open"
      class="absolute left-0 right-0 z-40 mt-1 overflow-hidden rounded-lg border border-gray-200 bg-white shadow-lg"
    >
      <div class="border-b border-gray-100 p-2">
        <input
          v-model="keyword"
          type="search"
          placeholder="搜索角色名"
          class="w-full rounded border border-gray-200 px-2 py-1 text-[12px] outline-none focus:border-primary"
        />
      </div>
      <div class="max-h-56 overflow-y-auto p-1">
        <label
          v-for="role in filtered"
          :key="role.id"
          class="flex cursor-pointer items-center gap-2 rounded px-2 py-1 text-[12px] hover:bg-gray-50"
        >
          <input
            type="checkbox"
            class="h-3.5 w-3.5 accent-primary"
            :checked="modelValue.includes(role.id)"
            @change="toggle(role.id)"
          />
          <span class="truncate text-gray-700">{{ role.name }}</span>
        </label>
        <p v-if="filtered.length === 0" class="px-2 py-3 text-center text-[11px] text-gray-400">
          {{ roles.length === 0 ? (loading ? loadingText : emptyText) : '没有匹配的角色' }}
        </p>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'

/**
 * 业务角色多选下拉。
 *
 * 用下拉而不是 chip 平铺：角色数量可能上百（含测试残留），平铺会把抽屉撑到几屏高，
 * 而且根本翻不到目标。收起态只显示前 3 个已选，展开后带搜索。
 */
interface Role {
  id: number
  name: string
}

const props = withDefaults(
  defineProps<{
    modelValue: number[]
    roles: Role[]
    disabled?: boolean
    loadingText?: string
    loading?: boolean
    emptyText?: string
  }>(),
  {
    disabled: false,
    loadingText: '正在加载角色…',
    loading: false,
    emptyText: '暂无可用业务角色',
  },
)
const emit = defineEmits<{ (e: 'update:modelValue', value: number[]): void }>()

const open = ref(false)
const keyword = ref('')

const picked = computed(() =>
  props.modelValue
    .map((id) => props.roles.find((r) => r.id === id))
    .filter((r): r is Role => Boolean(r)),
)

const filtered = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  const list = kw ? props.roles.filter((r) => (r.name || '').toLowerCase().includes(kw)) : props.roles
  return list.slice(0, 50)
})

function toggle(roleId: number) {
  const next = props.modelValue.includes(roleId)
    ? props.modelValue.filter((id) => id !== roleId)
    : [...props.modelValue, roleId]
  emit('update:modelValue', next)
}
</script>
