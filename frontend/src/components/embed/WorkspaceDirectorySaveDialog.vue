<script setup lang="ts">
import { FolderIcon } from "@heroicons/vue/24/outline";
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import axios from '@/utils/axios'
import { useConfirm } from '@/composables/useConfirm'
import { inferDataBaseDir } from '@/utils/workspacePath'

type DirectoryItem = {
  name: string
  path: string
  is_dir: boolean
  is_user_workspace?: boolean
}

export interface DirectorySaveTeamSpace {
  id: string
  slug: string
  name: string
  status?: number
  can_write?: boolean
  my_permission?: string | null
}

const props = withDefaults(
  defineProps<{
    visible: boolean
    conversationId?: string | null
    defaultFilename: string
    /** 标题文案：保存文件与解压共用同一个目录树，靠这几项区分语义。 */
    title?: string
    subtitle?: string
    nameLabel?: string
    submitLabel?: string
    /** 打开时优先定位到的目录；不在允许的根内时回退到根目录。 */
    defaultPath?: string | null
    /** 请求进行中：禁用提交并改文案，避免重复点击。 */
    submitting?: boolean
    /** 解压场景允许留空 = 直接解到当前目录。 */
    allowEmptyName?: boolean
    /** 仅选择目标目录模式（移动 / 复制到目录）：隐藏文件名输入框。 */
    hideNameInput?: boolean
    /**
     * 目标根限制：只允许在该目录及其子目录里选（团队空间内移动 / 复制到团队空间用）。
     *
     * `null` = 老行为（本人工作区根，或在 `allowTeamSpaces=true` 时允许切换团队空间）。
     */
    restrictRootPath?: string | null
    /** 限制目标根时的自定义提示文案；不传时使用「团队空间内移动」默认文案。 */
    restrictHint?: string
    /** 移动文件夹时排除源目录及其子目录，防止选到自身内部导致后端 400。 */
    excludePaths?: string[]
    /** 可选的团队空间列表（需配合 `allowTeamSpaces=true` 生效，例如解压到团队空间）。 */
    teamSpaces?: DirectorySaveTeamSpace[]
    /** 是否允许在「我的目录」与「可写且启用中的团队空间」之间切换目标根。 */
    allowTeamSpaces?: boolean
    /** 顶层是否存在更高优先级的确认弹窗（如 409 覆盖确认 ConfirmModal），为 true 时放行 Esc 给顶层弹窗。 */
    blockedByOverlay?: boolean
  }>(),
  {
    conversationId: null,
    title: '保存到目录',
    subtitle: '仅可保存到当前用户的 AI 工作区',
    nameLabel: '文件名',
    submitLabel: '保存',
    defaultPath: null,
    submitting: false,
    allowEmptyName: false,
    hideNameInput: false,
    restrictRootPath: null,
    restrictHint: '',
    excludePaths: () => [],
    teamSpaces: () => [],
    allowTeamSpaces: false,
    blockedByOverlay: false,
  },
)

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'save', payload: { parentPath: string; name: string }): void
}>()

const loading = ref(false)
const errorMessage = ref('')
const currentPath = ref('')
const userWorkspaceRoot = ref('')
const personalRootPath = ref('')
const dataBaseDir = ref('')
const activeRootKey = ref<string>('mine')
const parentPath = ref<string | null>(null)
const directories = ref<DirectoryItem[]>([])
const filename = ref('')
/** 当前选中目录是否可写（读取 `/fs/list` 返回的 `data.writable`）。 */
const currentDirWritable = ref(true)
/** 递增请求序号：切目录 / 切目标根 / 关闭重开时丢弃过期响应，避免错位覆盖。 */
let loadSeq = 0
/** 最近一次加载失败的目标：点「重试」重试的是失败的那个目录，而不是上一个已加载的 currentPath。 */
const lastFailedTarget = ref<{ path: string; root?: string } | null>(null)

const normalizePath = (path: string) => String(path || '').replace(/\\/g, '/').replace(/\/+$/, '')

const normalizedExcludePaths = computed(() =>
  (props.excludePaths || []).map((p) => normalizePath(p)).filter(Boolean),
)

const isExcludedPath = (targetPath: string): boolean => {
  const norm = normalizePath(targetPath)
  if (!norm) return false
  return normalizedExcludePaths.value.some(
    (excluded) => norm === excluded || norm.startsWith(`${excluded}/`),
  )
}

const selectableTeamSpaces = computed(() => {
  if (!props.allowTeamSpaces || props.restrictRootPath) return []
  return (props.teamSpaces || []).filter(
    (space) =>
      space.status !== 0 &&
      (space.can_write === true || (space.can_write === undefined && space.my_permission === 'write')),
  )
})

const spaceRootFor = (space: DirectorySaveTeamSpace): string => {
  if (!dataBaseDir.value || !space.slug) return ''
  return `${dataBaseDir.value}/team/${space.slug}`
}

const isWithinRoot = (target: string, root: string): boolean =>
  Boolean(target && root && (target === root || target.startsWith(`${root}/`)))

const loadDirectory = async (path: string, expectedRoot?: string) => {
  const seq = ++loadSeq
  loading.value = true
  errorMessage.value = ''
  nameErrorMessage.value = ''
  try {
    const response = await axios.get('/api/v1/chat/fs/list', { params: { path } })
    if (seq !== loadSeq) return
    const data = response.data?.data
    // 限定了目标根（团队空间内移动 / 复制到团队空间 / 解压切到团队空间）时，
    // 边界是那个根而不是本人工作区根：团队目录本来就不在 `user_workspace_root` 下。
    const restrictedRoot = normalizePath(expectedRoot || props.restrictRootPath || '')
    if (!data?.current_path || (!restrictedRoot && !data?.user_workspace_root)) {
      throw new Error(restrictedRoot ? '无法解析目标根目录' : '无法解析当前用户的工作目录')
    }
    const root = restrictedRoot || normalizePath(data.user_workspace_root)
    const resolvedPath = normalizePath(data.current_path)
    if (!isWithinRoot(resolvedPath, root)) {
      throw new Error(restrictedRoot ? '目录不在当前团队空间内' : '目录不在当前用户工作区内')
    }
    userWorkspaceRoot.value = root
    currentPath.value = resolvedPath
    lastFailedTarget.value = null
    currentDirWritable.value = typeof data.writable === 'boolean' ? data.writable : true
    parentPath.value = resolvedPath === root ? null : normalizePath(data.parent_path || root)
    directories.value = (data.items || []).filter(
      (item: DirectoryItem) =>
        item.is_dir && item.name !== '.trash' && !isExcludedPath(item.path),
    )
  } catch (error: any) {
    if (seq !== loadSeq) return
    lastFailedTarget.value = {
      path: normalizePath(path),
      root: normalizePath(expectedRoot || props.restrictRootPath || '') || undefined,
    }
    errorMessage.value = error?.response?.data?.detail || error?.message || '读取目录失败'
    directories.value = []
    currentDirWritable.value = false
    const targetRoot = normalizePath(expectedRoot || props.restrictRootPath || '')
    if (!currentPath.value || (targetRoot && !isWithinRoot(currentPath.value, targetRoot))) {
      currentPath.value = ''
      parentPath.value = null
      userWorkspaceRoot.value = ''
    }
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

const loadRoot = async (options?: { ignoreDefaultPath?: boolean; preserveFilename?: boolean }) => {
  const seq = ++loadSeq
  loading.value = true
  errorMessage.value = ''
  nameErrorMessage.value = ''
  lastFailedTarget.value = null
  currentPath.value = ''
  parentPath.value = null
  directories.value = []
  currentDirWritable.value = true
  activeRootKey.value = 'mine'
  if (!options?.preserveFilename) {
    filename.value = props.defaultFilename
  }
  const restrictedRoot = normalizePath(props.restrictRootPath || '')
  const preferred = options?.ignoreDefaultPath ? '' : normalizePath(props.defaultPath || '')
  try {
    if (restrictedRoot) {
      // 限定根：不回退到本人工作区根（那会让团队移动「选了就 403」），优先落在
      // 调用方给的 defaultPath（仍在限定根内才认），否则直接落在限定根。
      const target = isWithinRoot(preferred, restrictedRoot) ? preferred : restrictedRoot
      await loadDirectory(target, restrictedRoot)
      return
    }
    const response = await axios.get('/api/v1/chat/fs/list')
    if (seq !== loadSeq) return
    const data = response.data?.data
    const root = normalizePath(data?.user_workspace_root || '')
    const rootItem = (data?.items || []).find((item: DirectoryItem) => item.is_user_workspace)
    const resolvedRoot = root || normalizePath(rootItem?.path || '')
    if (!resolvedRoot) throw new Error('当前用户没有可用的工作目录')
    personalRootPath.value = resolvedRoot
    dataBaseDir.value = inferDataBaseDir(resolvedRoot)

    // 解压等允许选择团队空间的场景：若 defaultPath 落在某个启用且可写的团队空间内，默认定位过去
    if (preferred && selectableTeamSpaces.value.length && dataBaseDir.value) {
      const matchedSpace = selectableTeamSpaces.value.find((space) => {
        const sRoot = spaceRootFor(space)
        return isWithinRoot(preferred, sRoot)
      })
      if (matchedSpace) {
        const sRoot = spaceRootFor(matchedSpace)
        activeRootKey.value = matchedSpace.id
        await loadDirectory(preferred, sRoot)
        return
      }
    }

    activeRootKey.value = 'mine'
    if (isWithinRoot(preferred, resolvedRoot)) {
      await loadDirectory(preferred, resolvedRoot)
    } else {
      // 公共只读目录、会话目录等不在本人工作区内：回退到根目录，由用户自己下钻
      await loadDirectory(resolvedRoot, resolvedRoot)
    }
  } catch (error: any) {
    if (seq !== loadSeq) return
    errorMessage.value = error?.response?.data?.detail || error?.message || '读取用户工作目录失败'
    loading.value = false
  }
}

const retryLoadDirectory = () => {
  const failed = lastFailedTarget.value
  if (failed?.path) {
    void loadDirectory(failed.path, failed.root || userWorkspaceRoot.value || undefined)
    return
  }
  if (currentPath.value) {
    void loadDirectory(currentPath.value, userWorkspaceRoot.value || undefined)
    return
  }
  if (activeRootKey.value !== 'mine' && activeRootKey.value) {
    const space = selectableTeamSpaces.value.find((item) => item.id === activeRootKey.value)
    const sRoot = space ? spaceRootFor(space) : ''
    if (sRoot) {
      void loadDirectory(sRoot, sRoot)
      return
    }
  }
  void loadRoot({ ignoreDefaultPath: false, preserveFilename: true })
}

const returnToRootDirectory = () => {
  if (activeRootKey.value !== 'mine' && activeRootKey.value) {
    const space = selectableTeamSpaces.value.find((item) => item.id === activeRootKey.value)
    const sRoot = space ? spaceRootFor(space) : ''
    if (sRoot) {
      void loadDirectory(sRoot, sRoot)
      return
    }
  }
  void loadRoot({ ignoreDefaultPath: true, preserveFilename: true })
}

const switchTargetRoot = (key: string) => {
  if (loading.value || props.submitting) return
  nameErrorMessage.value = ''
  if (key === 'mine') {
    if (!personalRootPath.value) return
    activeRootKey.value = 'mine'
    currentPath.value = ''
    parentPath.value = null
    userWorkspaceRoot.value = ''
    directories.value = []
    currentDirWritable.value = false
    void loadDirectory(personalRootPath.value, personalRootPath.value)
    return
  }
  const space = selectableTeamSpaces.value.find((item) => item.id === key)
  if (!space) return
  const sRoot = spaceRootFor(space)
  if (!sRoot) return
  activeRootKey.value = space.id
  currentPath.value = ''
  parentPath.value = null
  userWorkspaceRoot.value = ''
  directories.value = []
  currentDirWritable.value = false
  void loadDirectory(sRoot, sRoot)
}

const goUp = () => {
  if (props.submitting || loading.value) return
  if (parentPath.value && userWorkspaceRoot.value) {
    void loadDirectory(parentPath.value, userWorkspaceRoot.value)
  }
}

const selectDirectory = (directory: DirectoryItem) => {
  if (props.submitting || loading.value) return
  if (directory.is_dir && !isExcludedPath(directory.path)) {
    void loadDirectory(directory.path, userWorkspaceRoot.value || undefined)
  }
}

const requestClose = () => {
  if (props.submitting) return
  emit('close')
}

const nameErrorMessage = ref('')

const submit = () => {
  if (props.submitting || loading.value || !currentDirWritable.value) return
  nameErrorMessage.value = ''
  if (props.hideNameInput) {
    if (!currentPath.value) return
    emit('save', { parentPath: currentPath.value, name: '' })
    return
  }
  const name = filename.value.trim()
  if (!name && !props.allowEmptyName) {
    nameErrorMessage.value = `请输入${props.nameLabel}`
    return
  }
  if (name && (name === '.' || name === '..' || /[\\/]/.test(name))) {
    nameErrorMessage.value = `${props.nameLabel}不能包含路径分隔符`
    return
  }
  if (!currentPath.value) return
  emit('save', { parentPath: currentPath.value, name })
}

const resetState = () => {
  loadSeq += 1
  loading.value = false
  errorMessage.value = ''
  nameErrorMessage.value = ''
  lastFailedTarget.value = null
  currentPath.value = ''
  parentPath.value = null
  directories.value = []
  currentDirWritable.value = true
  activeRootKey.value = 'mine'
}

const { state: confirmState } = useConfirm()

const onKeydown = (event: KeyboardEvent) => {
  if (!props.visible || event.key !== 'Escape') return
  if (confirmState.open || props.blockedByOverlay) return
  event.preventDefault()
  event.stopImmediatePropagation()
  requestClose()
}

let escListenerBound = false
const bindEscListener = () => {
  if (escListenerBound) return
  document.addEventListener('keydown', onKeydown, true)
  escListenerBound = true
}
const unbindEscListener = () => {
  if (!escListenerBound) return
  document.removeEventListener('keydown', onKeydown, true)
  escListenerBound = false
}

onBeforeUnmount(() => {
  unbindEscListener()
  loadSeq += 1
})

watch(
  () => props.visible,
  (visible) => {
    if (visible) {
      bindEscListener()
      void loadRoot()
    } else {
      unbindEscListener()
      resetState()
    }
  },
  { immediate: true },
)
</script>

<template>
  <Teleport to="body">
  <div
    v-if="visible"
    class="fixed inset-0 z-[360] flex items-center justify-center bg-black/35 p-4"
    @click.self="requestClose"
  >
    <div class="w-full max-w-lg rounded-2xl bg-white p-5 shadow-2xl dark:bg-gray-800">
      <div class="flex items-center justify-between">
        <div>
          <h3 class="text-sm font-bold text-gray-900 dark:text-gray-100">{{ title }}</h3>
          <p class="mt-1 text-[11px] text-gray-500 dark:text-gray-400">{{ subtitle }}</p>
        </div>
        <button
          type="button"
          class="rounded-lg p-1.5 text-gray-400 hover:bg-gray-100 disabled:opacity-40 dark:hover:bg-gray-700"
          :disabled="submitting"
          aria-label="关闭"
          @click="requestClose"
        >✕</button>
      </div>

      <!-- 限定目标根时必须说清楚「为什么只能选这里」，否则用户会以为目录树加载不全 -->
      <p
        v-if="restrictRootPath"
        class="mt-3 rounded-lg border border-amber-200/70 bg-amber-50 px-2.5 py-1.5 text-[11px] leading-relaxed text-amber-700 dark:border-amber-500/25 dark:bg-amber-500/10 dark:text-amber-300"
      >
        <template v-if="restrictHint">{{ restrictHint }}</template>
        <template v-else>
          团队资料只能在<b>同一个空间内</b>移动，这里只列当前团队空间的目录。
          要移到别处请用「复制到我的目录」。
        </template>
      </p>

      <!-- 解压等场景允许在「我的目录」与「可写且启用中的团队空间」之间切换目标根 -->
      <div
        v-if="allowTeamSpaces && selectableTeamSpaces.length && !restrictRootPath"
        class="mt-3 flex flex-wrap items-center gap-1.5"
      >
        <span class="text-[11px] font-semibold text-gray-500 dark:text-gray-400">目标位置：</span>
        <button
          type="button"
          class="rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors"
          :class="activeRootKey === 'mine'
            ? 'border-primary bg-primary/10 text-primary'
            : 'border-gray-200 bg-white text-gray-600 hover:border-gray-300 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300'"
          :disabled="loading || submitting"
          @click="switchTargetRoot('mine')"
        >我的目录</button>
        <button
          v-for="space in selectableTeamSpaces"
          :key="`target-root-${space.id}`"
          type="button"
          class="max-w-[160px] truncate rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors"
          :class="activeRootKey === space.id
            ? 'border-primary bg-primary/10 text-primary'
            : 'border-gray-200 bg-white text-gray-600 hover:border-gray-300 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300'"
          :title="`团队空间：${space.name}`"
          :disabled="loading || submitting"
          @click="switchTargetRoot(space.id)"
        >团队 · {{ space.name }}</button>
      </div>

      <div class="mt-4 rounded-lg border border-gray-200 bg-gray-50 px-3 py-2 dark:border-gray-700 dark:bg-gray-900/50">
        <div class="flex items-center justify-between gap-2">
          <span class="text-xs font-semibold text-gray-700 dark:text-gray-200">选择目录</span>
          <button
            type="button"
            class="text-[11px] text-primary disabled:cursor-default disabled:text-gray-400"
            :disabled="!parentPath || loading || submitting"
            @click="goUp"
          >上一级</button>
        </div>
        <div class="mt-1 truncate font-mono text-[11px] text-gray-500 dark:text-gray-400" :title="currentPath">
          {{ currentPath || '加载中...' }}
        </div>
      </div>

      <p
        v-if="!loading && !errorMessage && currentPath && !currentDirWritable"
        class="mt-2 rounded-lg border border-amber-200/80 bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-700 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-300"
      >
        当前目录为只读，无法写入，请进入下级可写目录或切换其他目录。
      </p>

      <div class="mt-3 max-h-40 overflow-y-auto rounded-lg border border-gray-200 dark:border-gray-700">
        <div v-if="loading" class="px-3 py-5 text-center text-xs text-gray-400">正在读取目录…</div>
        <div v-else-if="errorMessage" class="px-3 py-5 text-center text-xs text-rose-500">
          <p>{{ errorMessage }}</p>
          <div class="mt-2.5 flex items-center justify-center gap-2">
            <button
              type="button"
              class="rounded border border-gray-300 bg-white px-2.5 py-1 text-[11px] font-medium text-gray-700 hover:bg-gray-50 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-200 dark:hover:bg-gray-700"
              @click="retryLoadDirectory"
            >重试</button>
            <button
              type="button"
              class="rounded border border-primary/40 bg-primary/5 px-2.5 py-1 text-[11px] font-medium text-primary hover:bg-primary/10"
              @click="returnToRootDirectory"
            >返回根目录</button>
          </div>
        </div>
        <div v-else-if="!directories.length" class="px-3 py-5 text-center text-xs text-gray-400">当前目录没有子目录，可直接选择这里</div>
        <button
          v-for="directory in directories"
          :key="directory.path"
          type="button"
          class="flex w-full items-center gap-2 px-3 py-2 text-left text-xs text-gray-700 hover:bg-primary/5 disabled:cursor-not-allowed disabled:opacity-50 dark:text-gray-200 dark:hover:bg-primary/10"
          :disabled="submitting"
          @click="selectDirectory(directory)"
        >
          <FolderIcon class="h-3.5 w-3.5 shrink-0 text-amber-500" aria-hidden="true" /><span class="truncate">{{ directory.name }}</span>
        </button>
      </div>

      <label v-if="!hideNameInput" class="mt-4 block text-xs font-semibold text-gray-700 dark:text-gray-200">
        {{ nameLabel }}
        <input
          v-model="filename"
          type="text"
          class="mt-1 w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs outline-none focus:border-primary disabled:cursor-not-allowed disabled:opacity-60 dark:border-gray-600 dark:bg-gray-900 dark:text-gray-100"
          :placeholder="allowEmptyName ? '留空则直接解压到当前目录' : ''"
          :disabled="submitting"
          @input="nameErrorMessage = ''"
          @keyup.enter="submit"
        />
        <p v-if="nameErrorMessage" class="mt-1 text-[11px] font-normal text-rose-500">{{ nameErrorMessage }}</p>
      </label>

      <div class="mt-5 flex justify-end gap-2">
        <button
          type="button"
          class="rounded-lg px-3 py-2 text-xs text-gray-500 hover:bg-gray-100 disabled:opacity-40 dark:hover:bg-gray-700"
          :disabled="submitting"
          @click="requestClose"
        >取消</button>
        <button
          type="button"
          class="rounded-lg bg-primary px-4 py-2 text-xs font-bold text-white hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-50"
          :disabled="loading || !currentPath || !currentDirWritable || submitting"
          @click="submit"
        >{{ submitting ? '处理中…' : submitLabel }}</button>
      </div>
    </div>
  </div>
  </Teleport>
</template>
