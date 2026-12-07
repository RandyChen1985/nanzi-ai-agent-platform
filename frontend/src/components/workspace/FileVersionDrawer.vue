<!--
  团队文件的历史版本抽屉。

  **为什么需要**：覆盖写前平台会自动把旧内容留在 `<space>/.versions/`，但在此之前
  没有任何读取入口——用户看不见、也没法退回去，那份副本等于不存在（出事只能让运维
  进机器捞文件）。这个抽屉把「改过几次 / 每次长什么样 / 能不能退回去」暴露出来。

  **三条不变**：
  1. 列表按新 → 旧展示，时间戳来自备份文件名（`<原文件名>.<YYYYmmdd-HHMMSS>`），
     同一秒的多次覆盖带 `-1`/`-2` 序号，所以排序即时间序。
  2. **回滚是一次覆盖写**，后端会在回滚前把当前内容再备份一份。所以 UI 上要明确告诉
     用户「回滚也能退回来」，否则没人敢点。
  3. 预览走独立请求（`/versions/preview`），不预加载全部内容——一个文件可能有 20 个
     版本，每个都拉一遍既慢又浪费。

  权限由页面传 `canRestore` 决定（= 该目录写权限）：只读成员能看历史，但回滚按钮不出现
  （后端也会再拦一次，前端隐藏只是不让用户点了才被拒）。
-->
<template>
  <Teleport to="body">
    <div v-if="open" class="fixed inset-0 z-[130] bg-slate-900/34" @click="requestClose"></div>
    <aside
      v-if="open"
      class="fixed right-0 top-0 z-[131] flex h-full w-[min(520px,94vw)] flex-col bg-white shadow-2xl dark:bg-gray-900"
      role="dialog"
      aria-modal="true"
      aria-label="文件历史版本"
    >
      <header class="border-b border-gray-200 px-4 py-3 dark:border-gray-700">
        <div class="flex items-center gap-2">
          <h3 class="truncate text-sm font-bold text-gray-900 dark:text-gray-100">
            历史版本 · {{ fileName }}
          </h3>
          <button
            class="ml-auto shrink-0 text-gray-400 hover:text-gray-600 dark:hover:text-gray-300"
            type="button"
            aria-label="关闭"
            @click="requestClose"
          >✕</button>
        </div>
        <p class="mt-1 text-[11.5px] text-gray-500 dark:text-gray-400">
          每次被覆盖前，平台会把旧内容存一份到这里（同一文件最多保留 20 份）。
        </p>
      </header>

      <div class="flex-1 overflow-auto px-4 py-3 text-[12.5px] text-gray-700 dark:text-gray-200">
        <p v-if="errorText" class="mb-2 rounded-lg border border-red-200 bg-red-50 px-2.5 py-1.5 text-[11.5px] text-red-700 dark:border-red-800/60 dark:bg-red-950/40 dark:text-red-300">
          {{ errorText }}
        </p>
        <p v-if="loading" class="py-4 text-center text-[11.5px] text-gray-400">版本加载中…</p>

        <p v-else-if="!versions.length" class="py-6 text-center text-[11.5px] text-gray-400">
          还没有历史版本。文件第一次被覆盖时会自动生成。
        </p>

        <ul v-else class="space-y-1.5">
          <li
            v-for="version in versions"
            :key="version.version_id"
            class="rounded-xl border border-gray-200 dark:border-gray-700"
          >
            <div class="flex items-center gap-2 px-3 py-2">
              <div class="min-w-0 flex-1">
                <div class="flex items-center gap-1.5">
                  <span class="font-semibold text-gray-900 dark:text-gray-100">
                    {{ formatStamp(version.stamp) }}
                  </span>
                  <span
                    v-if="version.is_latest"
                    class="rounded-full border border-emerald-300 px-1.5 text-[10px] font-semibold text-emerald-700 dark:border-emerald-700 dark:text-emerald-400"
                  >最近一次覆盖前</span>
                </div>
                <p class="mt-0.5 text-[11px] text-gray-400">{{ formatBytes(version.size) }}</p>
              </div>
              <button
                type="button"
                class="shrink-0 rounded-md border border-gray-300 px-1.5 py-0.5 text-[11px] font-semibold hover:bg-gray-50 dark:border-gray-600 dark:hover:bg-gray-800"
                :disabled="previewLoading && previewingId === version.version_id"
                @click="togglePreview(version)"
              >{{ previewingId === version.version_id ? '收起' : '预览' }}</button>
              <button
                v-if="canRestore"
                type="button"
                class="shrink-0 rounded-md border border-primary/40 px-1.5 py-0.5 text-[11px] font-semibold text-primary hover:bg-primary/5"
                :disabled="restoringId === version.version_id"
                @click="askRestore(version)"
              >{{ restoringId === version.version_id ? '回滚中…' : '回滚' }}</button>
            </div>
            <!-- 预览：文本直接展示，二进制只说明类型（用文本域展示乱码没有意义） -->
            <div
              v-if="previewingId === version.version_id"
              class="border-t border-gray-100 dark:border-gray-800"
            >
              <p v-if="previewLoading" class="px-3 py-2 text-[11px] text-gray-400">内容加载中…</p>
              <p v-else-if="previewKind === 'binary'" class="px-3 py-2 text-[11px] text-gray-400">
                该版本是二进制文件（如 Word / Excel），无法在此直接预览内容。
                可以回滚后再打开查看。
              </p>
              <pre
                v-else
                class="max-h-64 overflow-auto whitespace-pre-wrap break-words px-3 py-2 text-[11.5px] leading-relaxed text-gray-700 dark:text-gray-300"
              >{{ previewContent }}</pre>
            </div>
          </li>
        </ul>
      </div>

      <footer class="border-t border-gray-200 px-4 py-2.5 text-[11px] text-gray-400 dark:border-gray-700">
        回滚前的当前内容也会自动备份一份，所以回滚之后还能再退回来。
      </footer>
    </aside>
  </Teleport>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

import {
  listFileVersions,
  previewFileVersion,
  restoreFileVersion,
  type FileVersion,
} from '@/api/fsTeam'
import { useConfirm } from '@/composables/useConfirm'

const props = defineProps<{
  open: boolean
  filePath: string
  fileName: string
  /** 该目录是否有写权限。只读成员能看历史但看不到回滚按钮（后端也会拦）。 */
  canRestore?: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  /** 已回滚：页面据此刷新列表（文件大小与修改时间都变了）。 */
  (e: 'restored'): void
}>()

const { state: confirmState, confirm } = useConfirm()

const versions = ref<FileVersion[]>([])
const loading = ref(false)
const errorText = ref('')
const previewingId = ref('')
const previewLoading = ref(false)
const previewContent = ref('')
const previewKind = ref<'text' | 'binary'>('text')
const restoringId = ref('')
let loadSeq = 0
let previewSeq = 0

function formatBytes(bytes: number): string {
  const value = Number(bytes || 0)
  if (!Number.isFinite(value) || value <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB']
  let size = value
  let unit = 0
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024
    unit += 1
  }
  return `${unit === 0 ? Math.round(size) : size.toFixed(1)} ${units[unit]}`
}

/** `20261204-153012` → `2026-12-04 15:30:12`；同秒序号 `-1` 保留在末尾便于区分。 */
function formatStamp(stamp: string): string {
  const raw = String(stamp || '')
  const match = raw.match(/^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})(-\d+)?$/)
  if (!match) return raw
  const [, y, mo, d, h, mi, sec, suffix] = match
  return `${y}-${mo}-${d} ${h}:${mi}:${sec}${suffix || ''}`
}

async function load(): Promise<void> {
  const seq = ++loadSeq
  previewSeq += 1
  previewingId.value = ''
  previewLoading.value = false
  previewContent.value = ''
  if (!props.open || !props.filePath) {
    loading.value = false
    return
  }
  const targetPath = props.filePath
  loading.value = true
  errorText.value = ''
  try {
    const result = await listFileVersions(targetPath)
    if (seq !== loadSeq) return
    versions.value = result.versions || []
  } catch (err: any) {
    if (seq !== loadSeq) return
    versions.value = []
    errorText.value =
      err?.response?.data?.detail || '版本列表加载失败，请稍后重试'
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

async function togglePreview(version: FileVersion): Promise<void> {
  if (previewingId.value === version.version_id) {
    // 收起时顺手复位加载态：加载中途收起会让 finally 里的比对失配，
    // previewLoading 卡在 true 上，下一轮预览按钮就一直是禁用的。
    previewSeq += 1
    previewingId.value = ''
    previewLoading.value = false
    return
  }
  const reqSeq = ++previewSeq
  const targetPath = props.filePath
  previewingId.value = version.version_id
  previewContent.value = ''
  previewKind.value = 'text'
  previewLoading.value = true
  try {
    const result = await previewFileVersion(targetPath, version.version_id)
    // 过期响应丢弃：用户可能在等待期间点了另一个版本或切换了文件
    if (reqSeq !== previewSeq || previewingId.value !== version.version_id) return
    previewKind.value = result.kind
    previewContent.value = result.content
  } catch (err: any) {
    if (reqSeq !== previewSeq || previewingId.value !== version.version_id) return
    errorText.value = err?.response?.data?.detail || '该版本内容加载失败'
  } finally {
    if (reqSeq === previewSeq && previewingId.value === version.version_id) {
      previewLoading.value = false
    }
  }
}

async function askRestore(version: FileVersion): Promise<void> {
  if (restoringId.value) return
  // 确认弹窗期间 props 可能变化，先冻结本次回滚目标
  const targetPath = props.filePath
  const targetName = props.fileName
  if (!targetPath) return
  const ok = await confirm({
    title: '回滚到这个版本？',
    message:
      `文件「${targetName}」将被替换为 ${formatStamp(version.stamp)} 的内容。\n`
      + '当前内容会自动备份一份，所以还能再退回来。',
    confirmText: '回滚',
    cancelText: '取消',
  })
  if (!ok) return
  restoringId.value = version.version_id
  errorText.value = ''
  try {
    await restoreFileVersion(targetPath, version.version_id)
    emit('restored')
    if (props.open && props.filePath === targetPath) {
      await load()
    }
  } catch (err: any) {
    if (props.filePath === targetPath) {
      errorText.value = err?.response?.data?.detail || '回滚失败，请稍后重试'
    }
  } finally {
    restoringId.value = ''
  }
}

function requestClose(): void {
  if (restoringId.value) return
  emit('close')
}

function onKeydown(event: KeyboardEvent): void {
  if (!props.open || event.key !== 'Escape') return
  if (confirmState.open) return
  event.preventDefault()
  event.stopImmediatePropagation()
  if (restoringId.value) return
  requestClose()
}

onMounted(() => {
  document.addEventListener('keydown', onKeydown, true)
})

watch(
  () => [props.open, props.filePath] as const,
  () => {
    void load()
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeydown, true)
  loadSeq += 1
  previewSeq += 1
  previewingId.value = ''
  previewContent.value = ''
})
</script>
