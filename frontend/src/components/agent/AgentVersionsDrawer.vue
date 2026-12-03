<script setup lang="ts">
import { ref, computed, watch, nextTick, onMounted, onUnmounted } from 'vue';
import type { AIAgent, AIAgentVersion } from '../../api/agent';
import { agentApi, agentSystemApi } from '../../api/agent';
import { useToast } from '../../composables/useToast';
import { useBodyScrollLock } from '../../composables/useBodyScrollLock';
import ConfirmModal from '../ConfirmModal.vue';
import AgentVersionDiffModal from './AgentVersionDiffModal.vue';
import { TrashIcon } from '@heroicons/vue/24/outline';
import { useRouter } from 'vue-router';
import {
  findPublishedAgentVersion,
  getAgentVersionDiffPair,
} from '../../utils/agentVersionDiff';
// We'll reuse the Toast logic from parent or implementing a simple one, 
// for now let's assume props or simple alert, or inject a notification service. 
// But to keep it standalone, let's allow events.

const props = defineProps<{
  agent: AIAgent | null;
  isOpen: boolean;
}>();

const router = useRouter();
const { showToast } = useToast();

const submittingRelease = ref<string | null>(null);

/** 系统级智能体：所有者能改草稿但不能发布，通过申请让管理员把这一版放上线。 */
const canRequestRelease = (version: AIAgentVersion) =>
  version.status === 'DRAFT'
  && props.agent?.is_system === true
  && props.agent?.can_publish_version === false
  && props.agent?.can_edit_versions !== false
  && props.agent?.system_status !== 'PENDING_REVIEW';

const requestRelease = async (version: AIAgentVersion) => {
  if (!props.agent?.id || submittingRelease.value) return;
  submittingRelease.value = version.id;
  try {
    await agentSystemApi.submitReleaseRequest(props.agent.id, version.id);
    showToast(`已提交 V${version.version_number} 的上线申请，等待管理员审核`, 'success');
    emit('update');
    await loadVersions();
  } catch (e: any) {
    // 全局异常处理器把结构化 detail 放在 data 里，detail 只剩业务码字符串。
    const payload = e?.response?.data;
    const readiness = payload?.data;
    const missing = Array.isArray(readiness?.missing) ? readiness.missing : [];
    const labels: Record<string, string> = {
      published_version: '发布版本',
      primary_capability: '主类型能力',
      dataset_binding: '数据集绑定',
      data_query_tool: '查数工具',
      knowledge_base_binding: '知识库绑定',
      knowledge_base_tool: '知识库检索工具',
    };
    showToast(
      readiness?.code === 'AGENT_NOT_READY'
        ? `尚未就绪：${missing.map((item: string) => labels[item] || item).join('、')}`
        : (typeof payload?.detail === 'string' ? payload.detail : '提交上线申请失败'),
      'error',
    );
  } finally {
    submittingRelease.value = null;
  }
};

/** 带着版本跳到调试模块：AgentDebug 从 query 读 agent_id/version_id，
 *  进去就是「调试预览模式」，改完草稿能立刻验证，不用回列表再找一次。 */
const goDebug = (version: AIAgentVersion) => {
  if (!props.agent?.id) return;
  router.push({
    path: '/dashboard/agent-debug',
    query: { agent_id: props.agent.id, version_id: version.id },
  });
};

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'update'): void; // Trigger when something changes
  (e: 'edit-version', version: AIAgentVersion): void; // Request parent to open edit modal (since logic is complex)
  (e: 'create-version', baseVersion?: AIAgentVersion): void; // Request parent to open create modal, optionally with base version
  (e: 'publish-version', version: AIAgentVersion): void;
}>();

const versions = ref<AIAgentVersion[]>([]);
const loading = ref(false);

const activeVersions = computed(() => versions.value.filter((v) => v.status !== "ARCHIVED"));
const archivedVersions = computed(() => versions.value.filter((v) => v.status === "ARCHIVED"));
const showArchived = ref(false);
const diffVersion = ref<AIAgentVersion | null>(null);
const publishedVersion = computed(() => findPublishedAgentVersion(versions.value));
const mobileVersionMenu = ref<AIAgentVersion | null>(null);
const mobileVersionSheetPanelRef = ref<HTMLElement | null>(null);

useBodyScrollLock(() => Boolean(mobileVersionMenu.value));

watch(
  () => Boolean(mobileVersionMenu.value),
  (opened) => {
    if (opened) {
      void nextTick(() => mobileVersionSheetPanelRef.value?.focus());
    }
  },
);

const openMobileVersionMenu = (version: AIAgentVersion) => {
  mobileVersionMenu.value = version;
};

const closeMobileVersionMenu = () => {
  mobileVersionMenu.value = null;
};

const hasMobileMoreActions = (version: AIAgentVersion) => {
  if (version.status === 'PUBLISHED') return false;
  const canDiff = Boolean(publishedVersion.value);
  const canEdit = props.agent?.can_edit_versions !== false;
  return canDiff || canEdit;
};

const runMobileVersionAction = (action: 'diff' | 'clone' | 'delete') => {
  const target = mobileVersionMenu.value;
  mobileVersionMenu.value = null;
  if (!target) return;
  if (action === 'diff') openDiff(target);
  else if (action === 'clone') emit('create-version', target);
  else if (action === 'delete') requestDeleteVersion(target);
};

// 冒泡阶段监听 Escape，避免抢占 ConfirmModal（捕获阶段）；仅在抽屉打开期间挂载
const handleVersionDrawerKeydown = (event: KeyboardEvent) => {
  if (event.key !== 'Escape' || event.defaultPrevented) return;
  if (mobileVersionMenu.value) {
    event.preventDefault();
    mobileVersionMenu.value = null;
  }
};

let keydownListening = false;
const setKeydownListening = (active: boolean) => {
  if (typeof document === 'undefined') return;
  if (active && !keydownListening) {
    document.addEventListener('keydown', handleVersionDrawerKeydown);
    keydownListening = true;
  } else if (!active && keydownListening) {
    document.removeEventListener('keydown', handleVersionDrawerKeydown);
    keydownListening = false;
  }
};

let desktopMq: MediaQueryList | null = null;
const handleDesktopBreakpointChange = (event: MediaQueryListEvent) => {
  if (event.matches) {
    mobileVersionMenu.value = null;
  }
};

onMounted(() => {
  if (props.isOpen) setKeydownListening(true);
  if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
    desktopMq = window.matchMedia('(min-width: 640px)');
    desktopMq.addEventListener('change', handleDesktopBreakpointChange);
  }
});

onUnmounted(() => {
  setKeydownListening(false);
  desktopMq?.removeEventListener('change', handleDesktopBreakpointChange);
});

const openDiff = (version: AIAgentVersion) => {
  const pair = getAgentVersionDiffPair(versions.value, version.id);
  if (!pair) return;
  diffVersion.value = pair.sourceVersion;
};

const closeDiff = () => {
  diffVersion.value = null;
};

const loadVersions = async () => {
  if (!props.agent) return;
  loading.value = true;
  try {
    const res = await agentApi.listVersions(props.agent.id);
    versions.value = res.data || [];
  } catch (error) {
    console.error("Failed to load versions", error);
  } finally {
    loading.value = false;
  }
};

const publishVersion = async (version: AIAgentVersion) => {
  emit('publish-version', version);
};

// Expose refresh method
defineExpose({
    refresh: loadVersions
});

const deleteLoading = ref(false);
const showDeleteConfirm = ref(false);
const versionToDelete = ref<AIAgentVersion | null>(null);

const requestDeleteVersion = (version: AIAgentVersion) => {
    versionToDelete.value = version;
    showDeleteConfirm.value = true;
};

const confirmDeleteVersion = async () => {
    if (!props.agent || !versionToDelete.value) return;
    const deletedNumber = versionToDelete.value.version_number;
    deleteLoading.value = true;
    try {
        await agentApi.deleteVersion(props.agent.id, versionToDelete.value.id);
        showDeleteConfirm.value = false;
        versionToDelete.value = null;
        showToast(`版本 V${deletedNumber} 已删除`, 'success');
        emit('update');
        await loadVersions(); // Refresh list
    } catch (error: any) {
        console.error("Failed to delete version", error);
        showToast(error?.response?.data?.detail || "删除版本失败", 'error');
    } finally {
        deleteLoading.value = false;
    }
};

// Watch open state to load data
watch(() => props.isOpen, (newVal) => {
    setKeydownListening(newVal);
    if (newVal && props.agent) {
        loadVersions();
    } else if (!newVal) {
        closeDiff();
        closeMobileVersionMenu();
    }
});
</script>

<template>
  <!-- 弹层必须 Teleport 到 body：留在内容区内时，祖先一旦带上 transform（页面过渡的
       .page-enter-from 就是 translateY(4px)）会改写 fixed 的包含块，遮罩只盖住内容区，
       顶栏与左侧边栏都压不暗。层级同时抬到布局层之上（顶栏 z-30、移动端遮罩 z-40、侧边栏 z-50）。 -->
  <Teleport to="body">
    <div v-if="isOpen" class="fixed inset-0 overflow-hidden z-[100]">
      <div class="absolute inset-0 overflow-hidden">
        <!-- Overlay -->
        <div 
          class="absolute inset-0 bg-gray-500 bg-opacity-75 transition-opacity" 
          @click="emit('close')"
        ></div>

        <div class="fixed inset-y-0 right-0 pl-0 sm:pl-10 max-w-full flex">
          <div class="w-screen max-w-full sm:max-w-md transform transition-all ease-in-out duration-300 sm:duration-500">
            <div class="h-full flex flex-col bg-white shadow-xl overflow-y-auto">
            
              <!-- Header -->
              <div class="px-3.5 py-3 bg-gray-50 border-b border-gray-200 sm:px-6 sm:py-6">
                <div class="flex items-start justify-between gap-2">
                  <div class="min-w-0 flex-1">
                    <div class="flex items-center gap-2">
                      <button
                        type="button"
                        @click="emit('close')"
                        class="sm:hidden inline-flex items-center gap-1 -ml-1 px-1.5 py-1 rounded-md text-xs font-medium text-gray-600 hover:bg-gray-200/70 shrink-0"
                        aria-label="返回列表"
                      >
                        <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 19l-7-7 7-7" />
                        </svg>
                        <span>返回</span>
                      </button>
                      <h2 class="text-base sm:text-lg font-medium text-gray-900 truncate">配置与发布</h2>
                    </div>
                    <p class="mt-1 text-xs sm:text-sm text-gray-500 truncate" v-if="agent">
                       {{ agent.display_name }} ({{ agent.name }})
                    </p>
                  </div>
                  <div class="hidden sm:flex ml-2 h-7 items-center shrink-0">
                    <button 
                      @click="emit('close')"
                      class="bg-white rounded-md text-gray-400 hover:text-gray-500 focus:outline-none p-1"
                    >
                      <span class="sr-only">Close panel</span>
                      <svg class="h-5 w-5 sm:h-6 sm:w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                      </svg>
                    </button>
                  </div>
                </div>
              </div>

              <!-- Content -->
              <div class="relative flex-1 px-3.5 py-4 pb-[max(1.5rem,env(safe-area-inset-bottom))] sm:px-6 sm:py-6">
                  <!-- RAGFlow Managed Mode Warning -->
                  <div v-if="agent?.engine_type === 'RAGFLOW'" class="bg-primary/5 border border-primary/10 rounded-lg p-3.5 sm:p-4 mb-4 sm:mb-6">
                      <div class="flex">
                          <div class="flex-shrink-0">
                              <svg class="h-5 w-5 text-primary" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                              </svg>
                          </div>
                          <div class="ml-3">
                              <h3 class="text-sm font-bold text-primary-dark">托管模式 (Managed Mode)</h3>
                              <div class="mt-1 text-xs text-primary-dark leading-relaxed">
                                  此智能体由 RAGFlow 引擎驱动。其 Prompt、模型及知识库配置均在 RAGFlow 侧管理。本地版本仅用于历史记录，不影响实际对话。
                              </div>
                              <div class="mt-3">
                                  <button 
                                      @click="emit('close')"
                                      class="text-xs font-bold text-primary hover:text-primary-dark"
                                  >
                                      返回智能体设置 &rarr;
                                  </button>
                              </div>
                          </div>
                      </div>
                  </div>

                  <!-- Actions (Hidden for RAGFlow) -->
                  <div v-if="agent?.engine_type !== 'RAGFLOW'" class="flex flex-wrap justify-between items-center gap-2 mb-4 sm:mb-6">
                      <div class="flex items-center">
                           <label class="flex items-center space-x-2 text-sm text-gray-500 cursor-pointer select-none">
                              <input type="checkbox" v-model="showArchived" class="form-checkbox h-4 w-4 text-primary rounded border-gray-300 focus:ring-primary" />
                              <span>显示归档版本</span>
                          </label>
                      </div>
                      <button 
                          v-if="agent?.can_edit_versions !== false"
                          @click="emit('create-version')"
                          class="px-3 py-1.5 bg-primary text-white text-sm rounded-md shadow-sm hover:bg-primary-dark transition-colors"
                      >
                          + 新建版本
                      </button>
                  </div>

                  <div v-if="loading" class="text-center py-10 text-gray-400">
                      <svg class="animate-spin h-8 w-8 text-primary mx-auto mb-2" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24">
                          <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                          <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
                      </svg>
                      加载中...
                  </div>

                  <div v-else class="space-y-3 sm:space-y-4">
                      <!-- Active List -->
                      <div v-for="v in activeVersions" :key="v.id" class="bg-white border rounded-lg p-3.5 sm:p-4 shadow-sm hover:border-primary transition-colors relative">
                          <div class="flex justify-between items-start">
                               <!-- Left Content: Added flex-1 and min-w-0 to handle long text -->
                               <div class="flex-1 min-w-0">
                                  <div class="flex items-center space-x-2">
                                       <span class="text-lg font-bold text-gray-900">V{{ v.version_number }}</span>
                                       <span v-if="v.status === 'PUBLISHED'" class="px-2 py-0.5 rounded text-xs font-medium bg-green-100 text-green-800 border border-green-200">
                                           当前线上
                                       </span>
                                       <span v-else class="px-2 py-0.5 rounded text-xs font-medium bg-yellow-100 text-yellow-800 border border-yellow-200">
                                           草稿
                                       </span>
                                  </div>
                                  <div class="mt-1 text-xs text-gray-500">
                                      {{ new Date(v.created_at).toLocaleString() }}
                                  </div>
                                  <div class="mt-2 text-sm text-gray-700 font-mono bg-gray-50 p-2 rounded border border-gray-100 whitespace-pre-wrap overflow-y-auto max-h-32" v-if="v.comment">
                                      {{ v.comment }}
                                  </div>
                               </div>
                             
                               <!-- Desktop Right Actions: 桌面端原样保留竖排动作 -->
                               <div class="hidden sm:flex flex-col space-y-2 ml-4 flex-shrink-0">
                                   <button 
                                      @click="emit('edit-version', v)"
                                      class="text-xs text-primary hover:text-primary-dark font-medium"
                                   >
                                       {{ v.status === 'PUBLISHED' ? '查看' : '编辑' }}
                                   </button>
                                   <button
                                       v-if="publishedVersion && v.status !== 'PUBLISHED'"
                                       type="button"
                                       @click="openDiff(v)"
                                       class="text-xs text-primary hover:text-primary-dark font-medium"
                                       title="与当前线上版本对比"
                                   >
                                       Diff
                                   </button>
                                   <button
                                       @click="goDebug(v)"
                                       class="text-xs text-primary hover:text-primary-dark font-medium"
                                       title="在调试模块中加载此版本"
                                   >
                                       去调试
                                   </button>
                                   <button 
                                       v-if="agent?.can_edit_versions !== false"
                                       @click="emit('create-version', v)"
                                       class="text-xs text-primary hover:text-primary-dark font-medium"
                                       title="基于此版本新建"
                                   >
                                       克隆
                                   </button>
                                   <button 
                                      v-if="v.status === 'DRAFT' && agent?.can_publish_version !== false"
                                      @click="publishVersion(v)"
                                      class="text-xs text-green-600 hover:text-green-700 font-medium"
                                   >
                                       发布上线
                                   </button>
                                   <button
                                       v-else-if="canRequestRelease(v)"
                                       @click="requestRelease(v)"
                                       :disabled="submittingRelease === v.id"
                                       class="text-xs text-green-600 hover:text-green-700 font-medium disabled:opacity-50 disabled:cursor-not-allowed"
                                       title="系统级智能体的线上版本由管理员发布：提交申请后等待审核"
                                   >
                                       {{ submittingRelease === v.id ? '提交中…' : '申请上线' }}
                                   </button>
                                   <button 
                                       v-if="v.status === 'DRAFT' && agent?.can_edit_versions !== false"
                                       @click="requestDeleteVersion(v)"
                                       class="text-xs text-red-500 hover:text-red-700 font-medium flex items-center"
                                   >
                                       <TrashIcon class="w-3.5 h-3.5 mr-1" />
                                       删除
                                   </button>
                               </div>
                          </div>

                          <!-- Mobile Bottom Action Bar: 3+1 等宽触控栏（40px 热区），更多操作收进 Bottom Sheet -->
                          <div class="mt-3 pt-2.5 border-t border-gray-100 flex items-center gap-1.5 sm:hidden">
                              <button
                                  type="button"
                                  @click="emit('edit-version', v)"
                                  class="flex-1 min-h-[40px] px-2 rounded-lg border border-gray-200 bg-white text-xs font-medium text-gray-700 active:bg-gray-50 whitespace-nowrap"
                              >
                                  {{ v.status === 'PUBLISHED' ? '查看' : '编辑' }}
                              </button>
                              <button
                                  type="button"
                                  @click="goDebug(v)"
                                  class="flex-1 min-h-[40px] px-2 rounded-lg border border-primary/20 bg-primary/5 text-xs font-medium text-primary active:bg-primary/10 whitespace-nowrap"
                              >
                                  去调试
                              </button>
                              <button
                                  v-if="v.status === 'DRAFT' && agent?.can_publish_version !== false"
                                  type="button"
                                  @click="publishVersion(v)"
                                  class="flex-1 min-h-[40px] px-2 rounded-lg bg-emerald-600 text-xs font-semibold text-white active:bg-emerald-700 whitespace-nowrap"
                              >
                                  发布上线
                              </button>
                              <button
                                  v-else-if="canRequestRelease(v)"
                                  type="button"
                                  @click="requestRelease(v)"
                                  :disabled="submittingRelease === v.id"
                                  class="flex-1 min-h-[40px] px-2 rounded-lg bg-emerald-600 text-xs font-semibold text-white active:bg-emerald-700 disabled:opacity-50 whitespace-nowrap"
                              >
                                  {{ submittingRelease === v.id ? '提交中…' : '申请上线' }}
                              </button>
                              <button
                                  v-else-if="v.status === 'PUBLISHED' && agent?.can_edit_versions !== false"
                                  type="button"
                                  @click="emit('create-version', v)"
                                  class="flex-1 min-h-[40px] px-2 rounded-lg border border-gray-200 bg-white text-xs font-medium text-primary active:bg-gray-50 whitespace-nowrap"
                              >
                                  克隆
                              </button>
                              <button
                                  v-if="hasMobileMoreActions(v)"
                                  type="button"
                                  @click="openMobileVersionMenu(v)"
                                  class="w-10 h-10 shrink-0 rounded-lg border border-gray-200 bg-white text-gray-500 active:bg-gray-50 flex items-center justify-center"
                                  :aria-label="`V${v.version_number} 更多操作`"
                              >
                                  <svg class="w-4 h-4" fill="currentColor" viewBox="0 0 20 20">
                                      <path d="M6 10a2 2 0 11-4 0 2 2 0 014 0zM12 10a2 2 0 11-4 0 2 2 0 014 0zM16 12a2 2 0 100-4 2 2 0 000 4z" />
                                  </svg>
                              </button>
                          </div>
                      </div>

                      <!-- Archived List -->
                       <template v-if="showArchived">
                          <div class="relative py-2">
                              <div class="absolute inset-0 flex items-center" aria-hidden="true">
                                  <div class="w-full border-t border-gray-200"></div>
                              </div>
                              <div class="relative flex justify-center">
                                  <span class="px-2 bg-white text-sm text-gray-500">归档历史</span>
                              </div>
                          </div>

                          <div v-for="v in archivedVersions" :key="v.id" class="bg-gray-50 border border-gray-200 rounded-lg p-3 opacity-85 sm:opacity-75 hover:opacity-100 transition-opacity">
                               <div class="flex flex-col gap-2 sm:flex-row sm:justify-between sm:items-center">
                                  <div class="flex items-center justify-between sm:justify-start sm:gap-3">
                                      <span class="text-sm font-medium text-gray-600">V{{ v.version_number }}</span>
                                      <span class="text-xs text-gray-400">{{ new Date(v.created_at).toLocaleDateString() }}</span>
                                  </div>
                                   <div class="flex items-center justify-end space-x-3 border-t border-gray-200/70 pt-2 sm:border-0 sm:pt-0">
                                      <button 
                                          @click="emit('edit-version', v)"
                                          class="text-xs text-gray-500 hover:text-primary"
                                      >
                                          查看
                                      </button>
                                      <button
                                          v-if="publishedVersion && v.status !== 'PUBLISHED'"
                                          type="button"
                                          @click="openDiff(v)"
                                          class="text-xs text-primary hover:text-primary-dark font-medium"
                                          title="与当前线上版本对比"
                                      >
                                          Diff
                                      </button>
                                      <button
                                          v-if="agent?.can_edit_versions !== false"
                                          @click="emit('create-version', v)"
                                          class="text-xs text-primary hover:text-primary-dark font-medium"
                                          title="基于此版本新建"
                                      >
                                          克隆
                                      </button>
                                      <button 
                                          v-if="agent?.can_edit_versions !== false"
                                          @click="requestDeleteVersion(v)"
                                          class="text-xs text-red-400 hover:text-red-600 p-1"
                                          title="删除此版本"
                                      >
                                          <TrashIcon class="w-3.5 h-3.5" />
                                      </button>
                                   </div>
                               </div>
                          </div>
                       </template>
                  </div>
              </div>

            </div>
          </div>
        </div>
      </div>

      <!-- Mobile Version More Actions Bottom Sheet -->
      <div
        v-if="mobileVersionMenu"
        class="fixed inset-0 z-[130] flex items-end bg-slate-900/40 sm:hidden"
        @click.self="closeMobileVersionMenu"
      >
        <div
          ref="mobileVersionSheetPanelRef"
          id="agent-version-menu-sheet-panel"
          class="w-full rounded-t-2xl bg-white shadow-2xl overscroll-contain pb-[max(0.75rem,env(safe-area-inset-bottom))] outline-none"
          role="dialog"
          aria-modal="true"
          aria-labelledby="agent-version-menu-sheet-title"
          tabindex="-1"
        >
          <div class="flex justify-center pt-2.5 pb-1">
            <div class="h-1 w-9 rounded-full bg-gray-300"></div>
          </div>
          <div class="px-4 pb-2.5 pt-1 border-b border-gray-100 flex items-center justify-between">
            <div class="min-w-0">
              <p id="agent-version-menu-sheet-title" class="text-sm font-semibold text-gray-900 truncate">
                版本 V{{ mobileVersionMenu.version_number }}
              </p>
              <p class="text-[11px] text-gray-400">选择更多操作</p>
            </div>
            <button
              type="button"
              @click="closeMobileVersionMenu"
              class="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-600"
              aria-label="关闭菜单"
            >
              <svg class="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>
          <div class="divide-y divide-gray-100 px-2 py-1">
            <button
              v-if="publishedVersion && mobileVersionMenu.status !== 'PUBLISHED'"
              type="button"
              @click="runMobileVersionAction('diff')"
              class="w-full flex items-center justify-between px-3 py-3 text-left text-sm font-medium text-gray-800 active:bg-gray-50 rounded-lg"
            >
              <span>与当前线上对比（Diff）</span>
              <span class="text-xs text-gray-400">V{{ publishedVersion.version_number }}</span>
            </button>
            <button
              v-if="agent?.can_edit_versions !== false"
              type="button"
              @click="runMobileVersionAction('clone')"
              class="w-full flex items-center justify-between px-3 py-3 text-left text-sm font-medium text-gray-800 active:bg-gray-50 rounded-lg"
            >
              <span>克隆为新版本</span>
              <span class="text-xs text-gray-400">基于此配置</span>
            </button>
            <button
              v-if="mobileVersionMenu.status === 'DRAFT' && agent?.can_edit_versions !== false"
              type="button"
              @click="runMobileVersionAction('delete')"
              class="w-full flex items-center gap-2 px-3 py-3 text-left text-sm font-medium text-red-600 active:bg-red-50 rounded-lg"
            >
              <TrashIcon class="w-4 h-4" />
              <span>删除此草稿版本</span>
            </button>
          </div>
          <div class="px-3 pt-2">
            <button
              type="button"
              @click="closeMobileVersionMenu"
              class="w-full rounded-xl bg-gray-100 py-2.5 text-sm font-medium text-gray-700 active:bg-gray-200"
            >
              取消
            </button>
          </div>
        </div>
      </div>

      <!-- Delete Confirmation -->
      <ConfirmModal 
        v-if="showDeleteConfirm"
        title="确认删除版本？"
        :message="`确定要删除版本 V${versionToDelete?.version_number} 吗？此操作不可撤销。`"
        confirmText="确认删除"
        type="danger"
        @confirm="confirmDeleteVersion"
        @cancel="showDeleteConfirm = false"
      />

      <AgentVersionDiffModal
        :show="!!diffVersion"
        :source-version="diffVersion"
        :published-version="publishedVersion"
        @close="closeDiff"
      />
    </div>
  </Teleport>
</template>
