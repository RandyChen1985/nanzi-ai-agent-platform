<template>
  <section class="flex h-full min-h-0 flex-col overflow-hidden rounded-xl border border-gray-200/80 bg-white shadow-xs dark:border-gray-800 dark:bg-gray-900/40">
    <header v-if="!widget.hide_header" class="flex shrink-0 items-center gap-2 border-b border-gray-100 px-3.5 py-2.5 dark:border-gray-800">
      <span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-amber-50 text-amber-600 dark:bg-amber-950/50 dark:text-amber-400" aria-hidden="true">
        <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z" />
          <path d="m9 12 2 2 4-4" />
        </svg>
      </span>
      <div class="min-w-0 flex-1">
        <h2 class="truncate text-[13px] font-semibold tracking-tight text-gray-900 dark:text-gray-100">
          {{ widget.title || "访问申请与审批" }}
        </h2>
        <p class="mt-0.5 truncate text-[10.5px] text-gray-400 dark:text-gray-500">知识库与数据集的访问权限</p>
      </div>
      <button
        type="button"
        class="rounded-md p-1 text-gray-400 transition-colors hover:bg-gray-100 hover:text-primary dark:hover:bg-gray-800"
        title="刷新申请"
        aria-label="刷新申请"
        :disabled="pendingLoading || mineLoading"
        @click="reloadAll"
      >
        <svg class="h-3.5 w-3.5" :class="{ 'animate-spin': pendingLoading || mineLoading }" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M4 4v5h.6m14.8 2A8 8 0 0 0 4.6 9m0 0H9m11 11v-5h-.6m0 0A8 8 0 0 1 4.6 13m14.8 2H15" />
        </svg>
      </button>
    </header>

    <div class="flex min-h-0 flex-1 flex-col gap-2.5 px-3.5 pb-3 pt-2.5">
      <div class="flex shrink-0 flex-wrap items-center justify-between gap-2">
        <div class="inline-flex items-center gap-0.5 rounded-lg bg-gray-100 p-0.5 dark:bg-gray-800" role="tablist" aria-label="访问申请列表">
          <button
            v-if="isAdmin"
            type="button"
            role="tab"
            :aria-selected="view === 'pending'"
            class="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[11.5px] font-medium transition-colors"
            :class="view === 'pending' ? 'bg-white text-gray-900 shadow-xs dark:bg-gray-700 dark:text-gray-100' : 'text-gray-500 hover:text-gray-700 dark:text-gray-400'"
            @click="setView('pending')"
          >
            待我审批
            <span class="rounded-full bg-amber-50 px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-amber-700 dark:bg-amber-950/50 dark:text-amber-300">{{ pendingTotal }}</span>
          </button>
          <button
            type="button"
            role="tab"
            :aria-selected="view === 'mine'"
            class="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[11.5px] font-medium transition-colors"
            :class="view === 'mine' ? 'bg-white text-gray-900 shadow-xs dark:bg-gray-700 dark:text-gray-100' : 'text-gray-500 hover:text-gray-700 dark:text-gray-400'"
            @click="setView('mine')"
          >
            我提交的
            <span class="rounded-full bg-gray-200/70 px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-gray-600 dark:bg-gray-700 dark:text-gray-300">{{ mineTotal }}</span>
          </button>
        </div>
        <span v-if="view === 'pending'" class="text-[10.5px] text-gray-400 dark:text-gray-500">仅显示我有权审批的资源</span>
        <span v-else class="text-[10.5px] text-gray-400 dark:text-gray-500">仅显示我提交的申请</span>
      </div>

      <div
        v-if="currentError"
        class="flex shrink-0 items-start gap-2 rounded-lg bg-amber-50 px-2.5 py-2 text-[11px] leading-relaxed text-amber-700 dark:bg-amber-950/30 dark:text-amber-300"
        role="alert"
      >
        <span class="min-w-0 flex-1 break-words">{{ currentError }}</span>
        <button type="button" class="shrink-0 font-semibold underline" @click="reloadCurrent">重试</button>
      </div>

      <div v-if="currentLoading && !currentLoaded" class="min-h-0 flex-1 space-y-2 overflow-y-auto py-0.5" aria-hidden="true">
        <div class="h-16 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
        <div class="h-16 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
      </div>

      <div v-else-if="!currentError && !currentItems.length" class="flex min-h-0 flex-1 flex-col items-center justify-center overflow-y-auto rounded-lg border border-dashed border-gray-200 px-4 py-8 text-center dark:border-gray-700">
        <span class="flex h-9 w-9 items-center justify-center rounded-xl" :class="view === 'pending' ? 'bg-emerald-50 text-emerald-600 dark:bg-emerald-950/40 dark:text-emerald-400' : 'bg-amber-50 text-amber-600 dark:bg-amber-950/40 dark:text-amber-400'" aria-hidden="true">
          <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M9 11l3 3L22 4" />
            <path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11" />
          </svg>
        </span>
        <p class="mt-2 text-xs font-medium text-gray-600 dark:text-gray-300">{{ view === 'pending' ? '今天没有待审批申请' : '还没有提交过访问申请' }}</p>
        <p class="mt-1 text-[11px] text-gray-400 dark:text-gray-500">
          {{ view === 'pending' ? '新的知识库或数据集访问申请会出现在这里。' : '需要知识库或数据集权限时，提交后会在这里显示进度。' }}
        </p>
      </div>

      <div
        v-else-if="!currentError"
        class="min-h-0 flex-1 space-y-2 overflow-y-auto pr-0.5"
        :class="widget.height_px ? '' : 'max-h-[440px]'"
      >
        <template v-if="view === 'pending'">
          <article
            v-for="item in currentItems"
            :key="item.id"
            class="rounded-xl border border-gray-100 bg-gray-50/70 px-3 py-2.5 dark:border-gray-800 dark:bg-gray-800/40"
          >
            <div class="flex flex-wrap items-start justify-between gap-2">
              <div class="flex min-w-0 items-center gap-2">
                <span class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-rose-50 text-[11px] font-semibold text-rose-600 dark:bg-rose-950/50 dark:text-rose-300" aria-hidden="true">{{ applicantInitial(item) }}</span>
                <div class="min-w-0">
                  <p class="truncate text-xs font-semibold text-gray-800 dark:text-gray-100">{{ item.applicant_user_name || '未命名申请人' }}</p>
                  <p class="text-[10.5px] text-gray-400 dark:text-gray-500">{{ formatTime(item.created_at) }}提交</p>
                </div>
              </div>
              <div class="flex items-center gap-1.5">
                <button type="button" class="rounded-md border border-gray-200 bg-white px-2.5 py-1 text-[11px] font-medium text-gray-600 hover:border-red-300 hover:text-red-600 disabled:cursor-not-allowed disabled:opacity-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300" :disabled="submitting" @click="openDecision('reject', item)">驳回</button>
                <button type="button" class="rounded-md bg-amber-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-amber-700 disabled:cursor-not-allowed disabled:opacity-50" :disabled="submitting" @click="openDecision('approve', item)">通过</button>
              </div>
            </div>
            <div class="mt-2 flex flex-wrap items-center gap-1.5">
              <span class="rounded bg-blue-50 px-1.5 py-0.5 text-[10px] font-medium text-blue-700 dark:bg-blue-950/50 dark:text-blue-300">{{ resourceKind(item) }}</span>
              <span class="min-w-0 break-words text-xs font-semibold text-gray-800 dark:text-gray-100">{{ item.resource_name || item.resource_id || '未命名资源' }}</span>
              <span v-if="resourceWarning(item)" class="rounded bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-700 dark:bg-amber-950/50 dark:text-amber-300">{{ resourceWarning(item) }}</span>
            </div>
            <p v-if="item.reason" class="mt-1.5 break-words text-[11.5px] leading-relaxed text-gray-500 dark:text-gray-400">“{{ item.reason }}”</p>
          </article>
        </template>

        <template v-else>
          <article
            v-for="item in currentItems"
            :key="item.id"
            class="rounded-xl border border-gray-100 bg-gray-50/70 px-3 py-2.5 dark:border-gray-800 dark:bg-gray-800/40"
          >
            <div class="flex flex-wrap items-center gap-1.5">
              <span class="rounded bg-blue-50 px-1.5 py-0.5 text-[10px] font-medium text-blue-700 dark:bg-blue-950/50 dark:text-blue-300">{{ resourceKind(item) }}</span>
              <span class="min-w-0 flex-1 break-words text-xs font-semibold text-gray-800 dark:text-gray-100">{{ item.resource_name || item.resource_id || '未命名资源' }}</span>
              <span class="shrink-0 rounded-full px-2 py-0.5 text-[10.5px] font-semibold" :class="statusClass(item.status)">{{ statusLabel(item.status) }}</span>
            </div>
            <p class="mt-1 text-[10.5px] text-gray-400 dark:text-gray-500">{{ formatTime(item.created_at) }}提交</p>
            <p v-if="item.reason" class="mt-1.5 break-words text-[11.5px] leading-relaxed text-gray-500 dark:text-gray-400">“{{ item.reason }}”</p>
            <div class="mt-2 flex flex-wrap items-center justify-between gap-2">
              <span class="min-w-0 break-words text-[10.5px] text-gray-400 dark:text-gray-500">
                <template v-if="item.review_comment">审批意见：{{ item.review_comment }}</template>
                <template v-else-if="item.status === 'approved'">已通过，可在对应资源中使用。</template>
                <template v-else-if="item.status === 'cancelled'">已撤回，不会继续审批。</template>
                <template v-else-if="item.status === 'rejected'">已驳回，未填写审批意见。</template>
                <template v-else>等待管理员处理</template>
              </span>
              <button
                v-if="item.status === 'pending'"
                type="button"
                class="shrink-0 rounded-md border border-red-200 bg-white px-2 py-0.5 text-[10.5px] font-medium text-red-600 hover:bg-red-50 disabled:opacity-50 dark:border-red-900/60 dark:bg-gray-900 dark:text-red-300"
                :disabled="submitting"
                @click="openDecision('withdraw', item)"
              >
                撤回申请
              </button>
            </div>
          </article>
        </template>
      </div>

      <p v-if="currentLoaded && currentTotal > currentItems.length" class="shrink-0 text-[10.5px] text-gray-400 dark:text-gray-500">
        还有 {{ currentTotal - currentItems.length }} 条，点击下方入口查看全部。
      </p>
    </div>

    <footer class="flex shrink-0 items-center justify-between gap-2 border-t border-gray-100 px-3.5 py-2 text-[10.5px] text-gray-400 dark:border-gray-800 dark:text-gray-500">
      <div class="flex min-w-0 items-center gap-2.5">
        <span class="truncate">沿用现有审批权限与通知</span>
        <button
          v-if="widget.hide_header"
          type="button"
          class="shrink-0 hover:text-primary disabled:opacity-50"
          :disabled="pendingLoading || mineLoading"
          @click="reloadAll"
        >
          {{ pendingLoading || mineLoading ? "刷新中…" : "刷新" }}
        </button>
      </div>
      <button type="button" class="shrink-0 font-medium text-primary hover:underline" @click="openAll">查看全部审批记录 →</button>
    </footer>

    <Teleport to="body">
      <div
        v-if="decision"
        class="fixed inset-0 z-[80] flex items-center justify-center bg-slate-900/45 p-3 backdrop-blur-sm"
        role="dialog"
        aria-modal="true"
        :aria-label="decisionTitle"
        @click.self="closeDecision"
      >
        <section
          ref="decisionDialogRef"
          data-testid="access-decision-dialog"
          tabindex="-1"
          class="w-full max-w-md rounded-2xl border border-gray-200 bg-white p-5 shadow-2xl outline-none dark:border-gray-700 dark:bg-gray-900"
        >
          <div class="flex items-start justify-between gap-3">
            <div>
              <p class="text-[10.5px] font-semibold text-amber-600 dark:text-amber-400">{{ decisionEyebrow }}</p>
              <h3 class="mt-1 text-base font-semibold text-gray-900 dark:text-gray-100">{{ decisionTitle }}</h3>
            </div>
            <button type="button" class="rounded-md border border-gray-200 px-2 py-1 text-xs text-gray-500 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-300 dark:hover:bg-gray-800" aria-label="关闭" @click="closeDecision">×</button>
          </div>
          <div class="mt-4 rounded-lg border border-gray-100 bg-gray-50 px-3 py-2 text-[11.5px] leading-relaxed text-gray-600 dark:border-gray-800 dark:bg-gray-800/60 dark:text-gray-300">
            <p class="text-gray-500 dark:text-gray-400">{{ decisionSummary }}</p>
            <p class="mt-1 break-words font-semibold text-gray-800 dark:text-gray-100">{{ decisionResource }}</p>
          </div>
          <p class="mt-2.5 text-[11px] leading-relaxed text-gray-500 dark:text-gray-400">{{ decisionDesc }}</p>
          <label v-if="decision.action === 'reject'" class="mt-3 block">
            <span class="mb-1.5 block text-xs font-medium text-gray-700 dark:text-gray-200">驳回原因</span>
            <textarea
              ref="rejectInput"
              v-model="rejectReason"
              rows="3"
              maxlength="200"
              class="w-full resize-y rounded-lg border border-gray-200 bg-white px-2.5 py-2 text-xs leading-relaxed outline-none focus:border-amber-500 focus:ring-2 focus:ring-amber-500/15 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
              placeholder="写清原因，申请人会在通知里看到"
              @input="decisionError = ''"
            />
          </label>
          <p v-if="decisionError" class="mt-2 text-[11px] text-red-600 dark:text-red-400" role="alert">{{ decisionError }}</p>
          <div class="mt-4 flex justify-end gap-2">
            <button ref="decisionCancelRef" type="button" class="rounded-lg border border-gray-200 bg-white px-3 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50 disabled:opacity-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-300" :disabled="submitting" @click="closeDecision">取消</button>
            <button
              type="button"
              class="rounded-lg px-3 py-1.5 text-xs font-semibold text-white transition-opacity disabled:cursor-not-allowed disabled:opacity-50"
              :class="decision.action === 'approve' ? 'bg-amber-600 hover:bg-amber-700' : 'bg-red-600 hover:bg-red-700'"
              :disabled="submitting"
              @click="submitDecision"
            >
              {{ submitting ? '处理中…' : decisionSubmitLabel }}
            </button>
          </div>
        </section>
      </div>
    </Teleport>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from "vue"
import axios from "@/utils/axios"
import { useToast } from "@/composables/useToast"
import { useUser } from "@/composables/useUser"
import { formatWorkbenchRelativeTime } from "@/utils/workbenchDisplay"
import { WORKBENCH_REFRESH_TOKEN_KEY, type WorkbenchWidget } from "@/types/workbench"
import { useWorkbenchDialogFocus } from "./useWorkbenchDialogFocus"

type AccessRequestStatus = "pending" | "approved" | "rejected" | "cancelled"
type AccessRequestView = "pending" | "mine"
type DecisionAction = "approve" | "reject" | "withdraw"

interface AccessRequestItem {
  id: number
  resource_type: string
  resource_id: string
  resource_name?: string | null
  applicant_user_id: number
  applicant_user_name?: string | null
  reason?: string | null
  status: AccessRequestStatus
  reviewer_user_name?: string | null
  review_comment?: string | null
  created_at?: string | null
  reviewed_at?: string | null
  resource_exists?: boolean
  resource_enabled?: boolean
}

interface DecisionState {
  action: DecisionAction
  item: AccessRequestItem
}

const props = defineProps<{ widget: WorkbenchWidget }>()
const emit = defineEmits<{
  (e: "navigate", url: string, newTab: boolean): void
}>()

const { isAdmin } = useUser()
const { showToast } = useToast()

const view = ref<AccessRequestView>(isAdmin.value ? "pending" : "mine")
const pendingItems = ref<AccessRequestItem[]>([])
const mineItems = ref<AccessRequestItem[]>([])
const pendingTotal = ref(0)
const mineTotal = ref(0)
const pendingLoading = ref(true)
const mineLoading = ref(true)
const pendingLoaded = ref(false)
const mineLoaded = ref(false)
const pendingError = ref("")
const mineError = ref("")
const submitting = ref(false)
const decision = ref<DecisionState | null>(null)
const rejectReason = ref("")
const decisionError = ref("")
const rejectInput = ref<HTMLTextAreaElement | null>(null)
const decisionDialogRef = ref<HTMLElement | null>(null)
const decisionCancelRef = ref<HTMLButtonElement | null>(null)
let pendingSeq = 0
let mineSeq = 0

useWorkbenchDialogFocus({
  visible: () => Boolean(decision.value),
  dialog: decisionDialogRef,
  initialFocus: () =>
    decision.value?.action === "reject" ? rejectInput.value : decisionCancelRef.value,
})

const limit = computed(() => {
  const value = Number(props.widget.config?.limit)
  return Number.isFinite(value) ? Math.max(3, Math.min(20, Math.round(value))) : 5
})
const currentItems = computed(() => {
  const items = view.value === "pending" ? pendingItems.value : mineItems.value
  return items.slice(0, limit.value)
})
const currentTotal = computed(() => view.value === "pending" ? pendingTotal.value : mineTotal.value)
const currentLoading = computed(() => view.value === "pending" ? pendingLoading.value : mineLoading.value)
const currentLoaded = computed(() => view.value === "pending" ? pendingLoaded.value : mineLoaded.value)
const currentError = computed(() => view.value === "pending" ? pendingError.value : mineError.value)
const allRequestsUrl = computed(() => (
  isAdmin.value ? "/dashboard/users?review=1" : "/dashboard/personal?tab=requests"
))

const decisionEyebrow = computed(() => {
  if (decision.value?.action === "reject") return "驳回申请"
  if (decision.value?.action === "withdraw") return "撤回申请"
  return "通过申请"
})
const decisionTitle = computed(() => {
  if (decision.value?.action === "reject") return "写下驳回原因"
  if (decision.value?.action === "withdraw") return "撤回这条访问申请？"
  return "确认通过这项访问申请？"
})
const decisionSummary = computed(() => {
  const item = decision.value?.item
  if (!item) return ""
  if (decision.value?.action === "withdraw") return `撤回 ${resourceKind(item)}访问申请`
  return `${item.applicant_user_name || "申请人"} · ${formatTime(item.created_at)}提交`
})
const decisionResource = computed(() => {
  const item = decision.value?.item
  if (!item) return ""
  return `${resourceKind(item)}「${item.resource_name || item.resource_id || "未命名资源"}」`
})
const decisionDesc = computed(() => {
  if (decision.value?.action === "reject") return "原因会发给申请人。驳回不会改变资源现有权限。"
  if (decision.value?.action === "withdraw") return "撤回后这条申请会停止审批，你之后可以重新提交。"
  return "通过后沿用现有授权流程并通知申请人，不额外扩大权限范围。"
})
const decisionSubmitLabel = computed(() => {
  if (decision.value?.action === "reject") return "确认驳回"
  if (decision.value?.action === "withdraw") return "确认撤回"
  return "通过申请"
})

function apiError(error: any, fallback: string): string {
  const detail = error?.response?.data?.detail
  if (typeof detail === "string" && detail.trim()) return detail
  if (Array.isArray(detail) && detail.length) return String(detail[0]?.msg || fallback)
  return fallback
}

function formatTime(value?: string | null): string {
  return formatWorkbenchRelativeTime(value) || ""
}

function resourceKind(item: AccessRequestItem): string {
  if (item.resource_type === "dataset") return "知识库"
  if (item.resource_type === "metadata") return "数据集"
  return "资源"
}

function resourceWarning(item: AccessRequestItem): string {
  if (item.resource_exists === false) return "资源已不存在"
  if (item.resource_enabled === false) return "资源已停用"
  return ""
}

function applicantInitial(item: AccessRequestItem): string {
  return String(item.applicant_user_name || "申").trim().slice(0, 1).toUpperCase()
}

function statusLabel(status: string): string {
  if (status === "pending") return "待审批"
  if (status === "approved") return "已通过"
  if (status === "rejected") return "已驳回"
  if (status === "cancelled") return "已撤回"
  return status
}

function statusClass(status: string): string {
  if (status === "pending") return "bg-amber-50 text-amber-700 dark:bg-amber-950/50 dark:text-amber-300"
  if (status === "approved") return "bg-emerald-50 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300"
  if (status === "rejected") return "bg-red-50 text-red-700 dark:bg-red-950/50 dark:text-red-300"
  return "bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400"
}

function normalizeItems(payload: any): AccessRequestItem[] {
  const raw = payload?.data?.items
  return Array.isArray(raw) ? raw as AccessRequestItem[] : []
}

async function loadPending() {
  const seq = ++pendingSeq
  if (!isAdmin.value) {
    pendingItems.value = []
    pendingTotal.value = 0
    pendingLoading.value = false
    return
  }
  pendingLoading.value = true
  pendingError.value = ""
  try {
    const response = await axios.get("/api/portal/access-requests/pending", {
      params: { page: 1, size: 20 },
    })
    if (seq !== pendingSeq) return
    pendingItems.value = normalizeItems(response.data)
    pendingTotal.value = Number(response.data?.data?.total ?? pendingItems.value.length) || 0
    pendingLoaded.value = true
  } catch (error: any) {
    if (seq !== pendingSeq) return
    pendingError.value = apiError(error, "暂时无法获取待审批申请")
  } finally {
    if (seq === pendingSeq) pendingLoading.value = false
  }
}

async function loadMine() {
  const seq = ++mineSeq
  mineLoading.value = true
  mineError.value = ""
  try {
    const response = await axios.get("/api/portal/access-requests/mine")
    if (seq !== mineSeq) return
    mineItems.value = normalizeItems(response.data)
    mineTotal.value = Number(response.data?.data?.total ?? mineItems.value.length) || 0
    mineLoaded.value = true
  } catch (error: any) {
    if (seq !== mineSeq) return
    mineError.value = apiError(error, "暂时无法获取我提交的访问申请")
  } finally {
    if (seq === mineSeq) mineLoading.value = false
  }
}

async function reloadAll() {
  await Promise.all([loadMine(), loadPending()])
}

async function reloadCurrent() {
  if (view.value === "pending") await loadPending()
  else await loadMine()
}

function setView(nextView: AccessRequestView) {
  if (nextView === "pending" && !isAdmin.value) return
  view.value = nextView
}

function openAll() {
  emit("navigate", allRequestsUrl.value, false)
}

function openDecision(action: DecisionAction, item: AccessRequestItem) {
  decision.value = { action, item }
  rejectReason.value = ""
  decisionError.value = ""
}

function closeDecision() {
  if (submitting.value) return
  decision.value = null
  decisionError.value = ""
}

function decisionPath(action: DecisionAction, requestId: number): string {
  if (action === "approve") return `/api/portal/access-requests/${requestId}/approve`
  if (action === "reject") return `/api/portal/access-requests/${requestId}/reject`
  return `/api/portal/access-requests/${requestId}/cancel`
}

async function submitDecision() {
  if (!decision.value || submitting.value) return
  const { action, item } = decision.value
  if (action === "reject" && !rejectReason.value.trim()) {
    decisionError.value = "请填写驳回原因"
    rejectInput.value?.focus()
    return
  }
  submitting.value = true
  decisionError.value = ""
  try {
    if (action === "reject") {
      await axios.post(decisionPath(action, item.id), { comment: rejectReason.value.trim() })
    } else {
      await axios.post(decisionPath(action, item.id), action === "approve" ? { comment: "" } : undefined)
    }
    showToast(
      action === "approve"
        ? `已通过「${item.resource_name || item.resource_id || "资源"}」的访问申请`
        : action === "reject"
          ? `已驳回「${item.resource_name || item.resource_id || "资源"}」的访问申请`
          : "访问申请已撤回",
      action === "reject" ? "info" : "success",
    )
    decision.value = null
    await reloadAll()
  } catch (error: any) {
    decisionError.value = apiError(error, "操作失败，请稍后重试")
  } finally {
    submitting.value = false
  }
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === "Escape" && decision.value) closeDecision()
}

watch(isAdmin, (admin) => {
  if (!admin) {
    pendingSeq += 1
    pendingItems.value = []
    pendingTotal.value = 0
    pendingLoaded.value = false
    pendingLoading.value = false
    pendingError.value = ""
    if (view.value === "pending") {
      view.value = "mine"
    }
    if (decision.value && decision.value.action !== "withdraw") {
      decision.value = null
      decisionError.value = ""
    }
  } else if (!pendingLoaded.value && !pendingLoading.value) {
    view.value = "pending"
    void loadPending()
  }
})

watch(
  () => decision.value?.item.id,
  () => { decisionError.value = "" },
)

const refreshToken = inject(WORKBENCH_REFRESH_TOKEN_KEY, null)
if (refreshToken) {
  watch(refreshToken, () => {
    void reloadAll()
  })
}

onMounted(() => {
  window.addEventListener("keydown", onKeydown)
  void Promise.all([loadMine(), loadPending()])
})

onBeforeUnmount(() => {
  pendingSeq += 1
  mineSeq += 1
  window.removeEventListener("keydown", onKeydown)
})
</script>
