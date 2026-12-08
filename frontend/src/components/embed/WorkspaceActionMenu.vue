<template>
  <Teleport to="body">
    <!-- 视觉与工作空间页的 `⋯` 菜单共用 `workspaceActionMenuStyles`：
         同一份面板宽度/行高/配色，避免「同一个文件在抽屉里和在工作空间页里长得不一样」。
         这里只额外承担两件抽屉特有的事：按锚点限宽限高（贴边时向上翻）与移动端触控热区。 -->
    <div
      v-if="open && entries.length"
      ref="menuRef"
      role="menu"
      aria-label="文件操作"
      class="fixed z-[130] overflow-y-auto custom-scrollbar"
      :class="[ACTION_MENU_WIDTH_CLASS, ACTION_MENU_PANEL_CLASS]"
      :style="{ left: `${position.left}px`, top: `${position.top}px`, maxHeight: `${maxHeight}px` }"
      @keydown.esc.stop.prevent="emit('close')"
      @keydown.down.stop.prevent="focusItem(1)"
      @keydown.up.stop.prevent="focusItem(-1)"
      @keydown.tab="emit('close')"
      @click.stop
      @contextmenu.prevent.stop
    >
      <template v-for="(entry, index) in entries" :key="`${entry.key}-${index}`">
        <div
          v-if="entry.separatorBefore"
          :class="ACTION_MENU_SEPARATOR_CLASS"
        />
        <div
          v-if="entry.key === 'header'"
          :class="[ACTION_MENU_HEADER_CLASS, 'flex items-center gap-1']"
        >
          <WorkspaceActionIcon :name="entry.icon" class="inline-block align-[-2px]" />
          <span>{{ entry.label }}</span>
        </div>
        <button
          v-else
          type="button"
          role="menuitem"
          class="min-h-[40px] md:min-h-0 focus:outline-none focus:bg-gray-50 dark:focus:bg-gray-800"
          :class="[
            ACTION_MENU_ITEM_CLASS,
            entry.danger ? ACTION_MENU_ITEM_TONE_CLASS.danger : ACTION_MENU_ITEM_TONE_CLASS.normal,
          ]"
          :disabled="entry.disabled"
          :aria-disabled="entry.disabled ? 'true' : undefined"
          :title="entry.disabledHint || entry.label"
          @click="onSelect(entry)"
        >
          <WorkspaceActionIcon :name="entry.icon" />
          <span class="truncate">{{ entry.label }}</span>
        </button>
      </template>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { WorkspaceActionEntry, WorkspaceActionKey } from '@/utils/workspaceActionEntries'
import WorkspaceActionIcon from '@/components/workspace/WorkspaceActionIcon.vue'
import {
  ACTION_MENU_HEADER_CLASS,
  ACTION_MENU_ITEM_CLASS,
  ACTION_MENU_ITEM_TONE_CLASS,
  ACTION_MENU_PANEL_CLASS,
  ACTION_MENU_SEPARATOR_CLASS,
  ACTION_MENU_WIDTH_CLASS,
} from '@/utils/workspaceActionMenuStyles'

const props = defineProps<{
  open: boolean
  entries: WorkspaceActionEntry[]
  anchor: { x: number; y: number } | null
}>()

const emit = defineEmits<{
  select: [key: WorkspaceActionKey]
  close: []
}>()

// 与抽屉里原右键菜单一致的边距：贴着视口边缘会显得像被裁掉
const MENU_MARGIN = 8

const menuRef = ref<HTMLElement | null>(null)
const position = ref({ left: 0, top: 0 })
const maxHeight = ref(typeof window === 'undefined' ? 0 : window.innerHeight)

/**
 * 按实测尺寸决定落点：下方放不下就向上翻，右侧放不下就向左收，最后夹进视口。
 * 只翻转是不够的——菜单本身高于剩余空间时，翻上去照样露不全，所以还要限制高度。
 */
const adjustPosition = () => {
  const element = menuRef.value
  const anchor = props.anchor
  if (!element || !anchor) return

  const margin = MENU_MARGIN
  const { width } = element.getBoundingClientRect()
  const available = Math.max(120, window.innerHeight - margin * 2)
  const height = Math.min(element.scrollHeight, available)
  maxHeight.value = height

  let left = anchor.x
  let top = anchor.y
  if (left + width > window.innerWidth - margin) {
    left = Math.max(margin, window.innerWidth - width - margin)
  }
  if (top + height > window.innerHeight - margin) {
    top = anchor.y - height
  }
  if (top < margin) top = margin
  if (top + height > window.innerHeight - margin) {
    top = Math.max(margin, window.innerHeight - height - margin)
  }
  position.value = { left, top }
}

/** 只在可用（未禁用）项之间移动焦点，避免键盘用户停在灰掉的项上。 */
const focusItem = (direction: 1 | -1) => {
  const buttons = Array.from(
    menuRef.value?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not([disabled])') || [],
  )
  if (!buttons.length) return
  const current = document.activeElement as HTMLElement | null
  const index = buttons.indexOf(current as HTMLButtonElement)
  const next = index < 0
    ? (direction === 1 ? 0 : buttons.length - 1)
    : (index + direction + buttons.length) % buttons.length
  const target = buttons[next]
  if (!target) return
  target.focus()
}

const onSelect = (entry: WorkspaceActionEntry) => {
  if (entry.disabled) return
  emit('select', entry.key)
}

const onDocumentMousedown = (event: MouseEvent) => {
  if (!props.open) return
  if (menuRef.value?.contains(event.target as Node)) return
  emit('close')
}

watch(
  () => [props.open, props.anchor] as const,
  async ([open]) => {
    if (!open) return
    await nextTick()
    adjustPosition()
    focusItem(1)
  },
  { immediate: true },
)

onMounted(() => {
  document.addEventListener('mousedown', onDocumentMousedown)
})

onBeforeUnmount(() => {
  document.removeEventListener('mousedown', onDocumentMousedown)
})
</script>
