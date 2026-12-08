<script setup lang="ts">
/**
 * 管理员邮件群发面板（仅 admin 可见，入口在「系统配置与运维 → 系统运维」二级栏）。
 *
 * 形态与站内信一致：**默认视图是历史列表**，点「新建邮件群发」弹四步向导
 * （收件人 → 内容 → 预览与试发 → 确认发送）。两个通道各自独立：弹窗里没有
 * 任何切通道控件，列表也不提供不分通道的混合视图（channel 写死 email）。
 *
 * 与站内信共用同一套收件人范围解析，差异是投递方式：邮件逐人 SMTP、可能跑十几分钟。
 * 因此这里有三个站内信面板没有的约束：
 *
 * 1. **三个数必须一起出现**：命中 X / 跳过 Y（没填邮箱）/ 实际发信 Z。只给「命中 X」
 *    会让管理员以为 X 封都发出去了 —— 这是本功能最容易被误解的地方。
 * 2. **发送是异步的**：点发送后后端只落一条排队记录，真正的投递在后台。前端拿
 *    record_id 轮询进度，页面上必须能看出「发到第几封」，也必须有「中止剩余」。
 * 3. **SMTP 没配好就不让人填完正文再失败**：进面板先查一次就绪状态，未就绪直接禁用
 *    预览、发送，以及「试发」——试发同样要过 SMTP，不拦只是让人多失败一次。
 *
 * 沿用的护栏（与站内信一致）：任何范围或正文改动都作废预览；发送带两个确认人数，
 * 后端重新解析后不一致返回 409，要求重新预览；每步不满足条件时底栏左侧说清缺什么。
 */
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import axios from '../../utils/axios'
import { renderMarkdownPreview } from '../../utils/markdown'
import { extractApiErrorDetail } from '../../utils/apiErrorDetail'
import DepartmentPicker from '../department/DepartmentPicker.vue'
import BroadcastWizardSteps from './BroadcastWizardSteps.vue'
import BroadcastTemplatePicker from './BroadcastTemplatePicker.vue'
import HelpModalButton from './HelpModalButton.vue'
import type { BroadcastTemplate } from '../../utils/broadcastTemplates'

interface ReadyInfo {
  ready: boolean
  message: string
  host: string
  port: number | null
  security: string
  from_address: string
  sender_name: string
}

interface PreviewInfo {
  total: number
  mailable: number
  skipped: number
  sample: Array<{
    user_id: number
    user_name: string
    real_name?: string | null
    email?: string | null
    has_email: boolean
  }>
}

interface ProgressInfo {
  record_id: number
  status: string
  total: number
  mailable: number
  skipped: number
  sent: number
  failed: number
  started_at?: string | null
  finished_at?: string | null
  /** 后台任务心跳：用来判断「进度很久没动了」 */
  progress_at?: string | null
  /** 心跳距今秒数（后端算，避免浏览器与服务端时区不一致时误报） */
  heartbeat_age_seconds?: number | null
}

// ---- 向导骨架 ----
const WIZARD_STEPS = ['收件人', '内容', '预览与试发', '确认发送']
const wizardOpen = ref(false)
const step = ref(1)
// 到达过的最大步数：步骤条只允许点回走过的步骤，防止一步点到「确认发送」绕过校验
const maxReachedStep = ref(1)

const goStep = (target: number) => {
  if (target < 1 || target > WIZARD_STEPS.length) return
  // 发送请求在飞时不允许跳步（含回退）：回退改了范围会清空预览，而发送失败
  // （409/网络）的原因只渲染在第 3/4 步 —— 人停在第 1/2 步时那条原因谁都看不见。
  // 「上一步」按钮本来就因为 submitting 置灰，步骤条也必须同一口径。
  if (submitting.value) return
  if (target > maxReachedStep.value) return
  // 回退可以随时退，往前跳必须重新过一遍判定：改了范围 / 清空正文后
  // maxReachedStep 不会收缩，只看「到达过」就能一脚点进第 4 步看到一个
  // 「将向 0 个启用账号发送」的确认页
  if (target > step.value && blockerForStep(target)) return
  step.value = target
}

// ---- 收件人范围 ----
/**
 * 面板用途说明。放在 ? 气泡里而不是标题下方常驻：
 * 这类「这个页面是干什么的」文案对老用户是噪音，对新用户看一次就够。
 */
const PANEL_INTRO =
  '把同一封邮件发给多个用户的注册邮箱。SMTP 取「参数配置 → 邮件服务」，' +
  '没有填写邮箱的用户会被自动跳过（不计为失败）。'

const userIds = ref<number[]>([])
const deptIds = ref<number[]>([])
const roleIds = ref<number[]>([])

const subject = ref('')

/** 第 2 步的模板选取：填充后 watch 会自动作废预览（内容变了，之前的人数不再可信） */
const hasContentDraft = computed(
  () => subject.value.trim().length > 0 || content.value.trim().length > 0,
)

const applyTemplate = (template: BroadcastTemplate) => {
  subject.value = template.title
  content.value = template.content
  // 插入模板后一定是要接着改的：从预览态切回编辑态，否则用户以为没生效
  contentTab.value = 'edit'
}
const content = ref('')

// ---- SMTP 就绪 ----
const readyInfo = ref<ReadyInfo | null>(null)
const readyError = ref('')
const readyLoading = ref(false)

const smtpReady = computed(() => Boolean(readyInfo.value?.ready))

const loadReady = async () => {
  readyLoading.value = true
  readyError.value = ''
  try {
    const res = await axios.get('/api/portal/broadcast/email/ready')
    readyInfo.value = res.data?.data || null
  } catch (error: any) {
    readyInfo.value = null
    readyError.value = extractApiErrorDetail(error.response?.data, '读取邮件服务配置失败')
  } finally {
    readyLoading.value = false
  }
}

// ---- 用户搜索：结果里带邮箱，没填邮箱的直接标出来 ----
const userKeyword = ref('')
const userResults = ref<any[]>([])
const userSearching = ref(false)
const selectedUsers = ref<Record<number, string>>({})
let searchTimer: ReturnType<typeof setTimeout> | null = null

const searchUsers = async () => {
  const keyword = userKeyword.value.trim()
  if (!keyword) {
    userResults.value = []
    return
  }
  userSearching.value = true
  try {
    const res = await axios.get('/api/portal/management/users', {
      params: { search: keyword, size: 20, status: 1 },
    })
    userResults.value = res.data?.items || []
  } catch {
    userResults.value = []
  } finally {
    userSearching.value = false
  }
}

const onUserKeywordInput = () => {
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = setTimeout(searchUsers, 300)
}

const userLabel = (user: any) => `${user.real_name || user.user_name}（${user.user_name}）`
const userEmail = (user: any) => String(user.email || '').trim()

const toggleUser = (user: any) => {
  const id = Number(user.id)
  const next = [...userIds.value]
  const index = next.indexOf(id)
  if (index >= 0) {
    next.splice(index, 1)
    delete selectedUsers.value[id]
  } else {
    next.push(id)
    selectedUsers.value[id] = userLabel(user)
  }
  userIds.value = next
}

const removeSelectedUser = (id: number) => {
  userIds.value = userIds.value.filter((item) => item !== id)
  delete selectedUsers.value[id]
}

// ---- 角色 ----
const roles = ref<any[]>([])
const rolesLoading = ref(false)

const loadRoles = async () => {
  rolesLoading.value = true
  try {
    const res = await axios.get('/api/portal/roles', { params: { page: 1, size: 200 } })
    roles.value = res.data?.items || []
  } catch {
    roles.value = []
  } finally {
    rolesLoading.value = false
  }
}

// ---- 预览 ----
const preview = ref<PreviewInfo | null>(null)
const previewLoading = ref(false)
const previewError = ref('')
// 回填期间抑制「改动即清空预览」，否则刚跑出来的预览会被赋值动作立刻冲掉
let suppressPreviewReset = false
// 预览请求世代：只接受「最后一次发起」的响应（同 loadRecords 的 loadSeq）
let previewSeq = 0

const audiencePayload = () => ({
  user_ids: userIds.value,
  dept_ids: deptIds.value,
  role_ids: roleIds.value,
})

const hasAudience = computed(
  () => userIds.value.length > 0 || deptIds.value.length > 0 || roleIds.value.length > 0,
)

const resetPreview = () => {
  // 作废**在途**的预览请求：见 runPreview 里的 seq 说明。
  // 同时必须自己把 loading 关掉：在途请求回来时 seq 已对不上，它的 finally 会
  // 跳过收尾 —— 不在这里关，按钮就会永远停在「解析中…」且 canPreview 恒为 false，
  // 第 3 步彻底死锁（只能关窗重开）。
  previewSeq += 1
  previewLoading.value = false
  preview.value = null
  previewError.value = ''
  // 试发结论只对「刚才那份内容」有效：主题 / 正文一动，卡片上的「已试发」就是假信息
  testResult.value = null
  testError.value = ''
}

const runPreview = async () => {
  if (!hasAudience.value || previewLoading.value) return
  // 请求世代：点「预览」→ 还没回包就回上一步改了范围 → 旧响应必须丢弃。
  // 不判世代的话，旧范围的人数会写回 preview，而第 4 步实际用的是新范围 ——
  // 两个范围人数恰好相同时后端 confirm_total 也拦不住，等于「看到的名单」
  // 和「实际收件人」不是同一批。
  const seq = ++previewSeq
  previewLoading.value = true
  previewError.value = ''
  try {
    const res = await axios.post('/api/portal/broadcast/email/preview', {
      audience: audiencePayload(),
      limit: 10,
    })
    if (disposed || seq !== previewSeq) return
    preview.value = res.data?.data || { total: 0, mailable: 0, skipped: 0, sample: [] }
    // 重新预览成功 = 人数已对上，上一次 409 的红字作废（否则会在第 4 步常驻）
    sendError.value = ''
  } catch (error: any) {
    if (disposed || seq !== previewSeq) return
    preview.value = null
    previewError.value = extractApiErrorDetail(error.response?.data, '预览失败，请稍后重试')
  } finally {
    // 只有最后一次请求有资格关 loading
    if (seq === previewSeq) previewLoading.value = false
  }
}

// 范围或正文一变，之前的三个数就不可信了 —— 必须重新预览。
// 回填（resendRecord）时会一次性改一堆值，用 suppressPreviewReset 抑制，
// 否则刚跑出来的预览会被赋值动作立刻冲掉。
watch(
  [userIds, deptIds, roleIds, subject, content],
  () => {
    if (!suppressPreviewReset) resetPreview()
  },
  { deep: true },
)

// ---- 试发（只发给自己）----
// 前端 60 秒冷却与服务端节流对齐：服务端超频返回 429，前端先自己拦住，
// 免得「按钮能点、点一次必然报错」。
const TEST_COOLDOWN_SECONDS = 60
const testSending = ref(false)
const testResult = ref<{ at: string; target: string } | null>(null)
const testError = ref('')
const testCooldown = ref(0)
let testTimer: ReturnType<typeof setInterval> | null = null

const stopTestCooldown = () => {
  if (testTimer) {
    clearInterval(testTimer)
    testTimer = null
  }
  testCooldown.value = 0
}

const startTestCooldown = (seconds = TEST_COOLDOWN_SECONDS) => {
  // 组件已卸载就别再建定时器：请求可能在切走页签之后才回包，
  // 那时 onUnmounted 已经跑过，这里新建的 interval 再也没人清
  if (disposed) return
  stopTestCooldown()
  testCooldown.value = Math.max(1, Math.round(seconds))
  testTimer = setInterval(() => {
    testCooldown.value -= 1
    if (testCooldown.value <= 0) stopTestCooldown()
  }, 1000)
}

const clockNow = () =>
  new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })

/** 试发结论只对「发出去的那份内容」有效，用内容指纹判断在途响应是否已过期。 */
const testContentKey = () => `${subject.value.trim()}\u0000${content.value.trim()}`

const testBlocker = computed(() => {
  if (!smtpReady.value) return '邮件服务未就绪，试发同样发不出去：先到「参数配置 → 邮件服务」补齐 SMTP 配置'
  if (!subject.value.trim()) return '主题还没填，填完才能试发'
  if (!content.value.trim()) return '正文还没填，填完才能试发'
  return ''
})

const canTest = computed(
  () => !testSending.value && testCooldown.value <= 0 && testBlocker.value === '',
)

const sendTest = async () => {
  if (!canTest.value) return
  // 发出去的是「这一刻的内容」：回来时若内容已被改过，结论就不能再挂到新内容上
  const snapshot = testContentKey()
  testSending.value = true
  testError.value = ''
  try {
    // 请求体里刻意没有收件人字段：试发对象由服务端固定为当前操作者本人，
    // 前端不给「填个地址」的入口，就没有借平台 SMTP 往任意外部地址发信的口子。
    const res = await axios.post('/api/portal/broadcast/test/email', {
      subject: subject.value.trim(),
      content: content.value.trim(),
    })
    if (disposed) return
    // 服务端这一次已经记了节流打卡，前端一律进冷却（内容改了也照样冷却）
    startTestCooldown()
    if (snapshot !== testContentKey()) return
    const data = res.data?.data || {}
    if (data.sent) {
      testResult.value = { at: clockNow(), target: data.target || '你的注册邮箱' }
    } else {
      // 200 + sent:false = 投递失败（SMTP 拒绝 / 超时），服务端给了具体原因
      testError.value = data.message || '试发没有投递成功，请稍后重试'
    }
  } catch (error: any) {
    if (disposed) return
    // 429（试太频）/ 400（本人没填邮箱 / SMTP 未就绪）的 detail 是给人看的
    const detail = extractApiErrorDetail(error.response?.data, '试发失败，请稍后重试')
    if (error.response?.status === 429) {
      const wait = Number(/请\s*(\d+)\s*秒/.exec(String(detail))?.[1] || TEST_COOLDOWN_SECONDS)
      startTestCooldown(wait)
    }
    if (snapshot !== testContentKey()) return
    testError.value = detail
  } finally {
    testSending.value = false
  }
}

// ---- 发送 ----
// 「请求在飞」和「后台任务在跑」是两件完全不同的事，必须拆开：
//   submitting  = 这一次 POST /email/send 还没回包（最多几秒）；
//   taskRunning = 后台逐封 SMTP 还在跑（可能十几分钟）。
// 早先把两者合成一个 sending，结果任务跑着的时候向导连关都关不掉（✕ 禁用、
// 遮罩点不动），整个后台被一块 z-[300] 的遮罩挡死，只能刷新页面。
// 现在的规则：**disable 入口可以，但绝不出现关不掉的弹窗** —— closeWizard 只拦
// submitting（请求在飞、关掉会让人以为没提交），任务在跑时随时可关，
// 发送结果由列表上方的进度卡兜底。
const submitting = ref(false)
const taskRunning = ref(false)
const sendBusy = computed(() => submitting.value || taskRunning.value)
const sendError = ref('')
const resultMessage = ref('')
const progress = ref<ProgressInfo | null>(null)
let pollTimer: ReturnType<typeof setInterval> | null = null
// 连续轮询失败计数：网络抖动不该一直静静转圈，连续失败到阈值就停下并提示
let pollFailures = 0
// 组件已卸载：卸载后所有异步回调（轮询 / 恢复轮询）必须立刻退出，
// 否则会对已销毁的组件写状态，还会留下一个没人清的定时器
let disposed = false

const audienceSummary = computed(() => {
  const parts: string[] = []
  if (userIds.value.length) parts.push(`指定用户 ${userIds.value.length} 人`)
  if (deptIds.value.length) parts.push(`部门 ${deptIds.value.length} 个（含下级）`)
  if (roleIds.value.length) parts.push(`角色 ${roleIds.value.length} 个`)
  return parts.join(' + ') || '未选择'
})

const canPreview = computed(
  () => hasAudience.value && !previewLoading.value && smtpReady.value && !sendBusy.value
)

/**
 * 「走到某一步需要满足什么」的单一事实来源。
 *
 * 参数是目标步号而不是直接读 step，原因有两个：
 * 1. 底栏文案与按钮 disabled 必须由**同一个**判定驱动（第 4 步按钮灰着、底栏却说
 *    「已就绪」是最糟的那种不一致）——所以第 3/4 步会把标题、正文、SMTP、预览
 *    人数、任务状态全部一起算上，而不是只查 preview；
 * 2. 步骤条回跳时要用它判定「目标步现在还能不能进」：回退改了范围后
 *    maxReachedStep 不会收缩，不做这个判定就能直接点进第 4 步看到
 *    「将向 0 个启用账号发送」。
 */
const blockerForStep = (target: number) => {
  if (!hasAudience.value) return '先选至少一种收件人范围（指定用户 / 部门 / 角色）'
  if (target === 1) return ''
  if (!subject.value.trim()) return '主题还没填'
  if (!content.value.trim()) return '正文还没填'
  if (target === 2) return ''
  if (!smtpReady.value) return '邮件服务未就绪，先到「参数配置 → 邮件服务」补齐 SMTP 配置'
  if (!preview.value) {
    // 人就在第 3 步时别说「回上一步」（原来写反了方向）
    return target === 3
      ? '还没预览实际发信人数，点上面的「预览实际发信人数」'
      : '还没预览实际发信人数，请回到第 3 步重新预览'
  }
  if (preview.value.mailable <= 0) return '命中的人都没填邮箱，没有可发送的收件人'
  // 后端同一时刻只允许一个邮件任务：上一单还在跑时先别让人白填一遍
  if (taskRunning.value) return '上一次群发还在发送中，先等它结束或点「中止剩余」'
  if (submitting.value) return '正在提交发送请求…'
  return ''
}

/** 底栏左侧那句话 & 底部按钮 disabled 的唯一依据。 */
const stepBlocker = computed(() => blockerForStep(step.value))

/**
 * 发送按钮是否可用 = 底栏那句「缺什么」为空。
 *
 * 刻意从 stepBlocker 派生而不是各写一套条件：两套条件迟早漂移成
 * 「按钮灰着、底栏却说已就绪」或者反过来（后者更危险，会让人以为能发）。
 */
const canSend = computed(() => stepBlocker.value === '')

const goNext = () => {
  if (stepBlocker.value) return
  if (step.value >= WIZARD_STEPS.length) return
  step.value += 1
  maxReachedStep.value = Math.max(maxReachedStep.value, step.value)
}

const goPrev = () => {
  if (step.value <= 1) return
  step.value -= 1
}

const resetForm = () => {
  userIds.value = []
  deptIds.value = []
  roleIds.value = []
  subject.value = ''
  content.value = ''
  selectedUsers.value = {}
  // 搜索词与结果列表也要清：只清勾选态会让重开的弹窗第 1 步显示上次的关键字和名单，
  // 「已选 0 人」与「列表里那些勾选框」对不上，很容易被当成选择丢失
  userKeyword.value = ''
  userResults.value = []
  if (searchTimer) {
    clearTimeout(searchTimer)
    searchTimer = null
  }
  resetPreview()
}

const openWizard = () => {
  // 发送请求在飞时不允许新开一单：否则上一次的回执回来会 closeWizard + resetForm，
  // 把新写了一半的草稿静默清空（请求还在飞时关窗是允许的，所以这条必须拦住）
  if (submitting.value) return
  resetForm()
  sendError.value = ''
  resultMessage.value = ''
  step.value = 1
  maxReachedStep.value = 1
  wizardOpen.value = true
}

const closeWizard = () => {
  // 任何状态下都必须能关。
  // 早先这里写了 `if (sending.value) return`：邮件群发跑十几分钟期间弹窗开着、
  // ✕ 禁用、遮罩点不动、Esc 没接，整个后台被一块 z-[300] 遮罩锁死，只能刷新页面。
  // 现在无条件关闭：请求还在飞也没关系——结果会落到列表头部的提示与进度卡上。
  wizardOpen.value = false
  resetForm()
}

const stopPolling = () => {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

const isRunning = (status?: string) => status === 'queued' || status === 'running'

/** 连续失败到这个次数就停：网络断了还一直转圈，只会让人以为「快好了」。 */
const POLL_MAX_FAILURES = 5

/** 心跳超过这么久没动就提示「可能卡住了」。
 *  正常最坏间隔是 3 封 × 60s（间隔可配上限）= 3 分钟，取 5 分钟留出余量；
 *  后端判活阈值是 15 分钟，这里只是给人看的提示，不是判定。 */
const PROGRESS_STALL_MINUTES = 5
const stallMinutes = ref(0)

/** 「多久没动了」：优先用后端算好的秒数。
 *
 * 后端存的是 naive 本地时间（`datetime.now()`），若容器 TZ 与浏览器不同
 * （很常见：容器 UTC、浏览器 +08:00），前端 `Date.parse` 这个无时区字符串会
 * 按浏览器本地解析 —— 差 8 小时，一进来就报「已 480 分钟没有进度变化」。
 * 所以只把时间戳当兜底（同机部署时才对得上）。 */
const syncStallMinutes = (data: ProgressInfo) => {
  const ageSeconds = Number(data.heartbeat_age_seconds)
  if (Number.isFinite(ageSeconds) && ageSeconds >= 0) {
    stallMinutes.value = Math.floor(ageSeconds / 60)
    return
  }
  const beat = data.progress_at ? Date.parse(data.progress_at) : NaN
  stallMinutes.value = Number.isFinite(beat)
    ? Math.max(0, Math.floor((Date.now() - beat) / 60000))
    : 0
}

const pollProgress = async (recordId: number) => {
  // 卸载后（disposed）一律不再写状态，否则会对已销毁的组件赋值
  if (disposed) return
  try {
    const res = await axios.get(`/api/portal/broadcast/records/${recordId}/progress`)
    if (disposed) return
    const data = res.data?.data
    if (!data) {
      // 200 但拿不到进度体：不能把 progress 置空（进度卡会凭空消失），按失败计
      pollFailures += 1
      if (pollFailures >= POLL_MAX_FAILURES) {
        stopPolling()
        taskRunning.value = false
        sendError.value = '读取发送进度多次失败，已停止自动刷新；进度可能仍在后台继续，稍后点「刷新」再核对'
      }
      return
    }
    pollFailures = 0
    progress.value = data
    syncStallMinutes(data)
    if (!isRunning(data.status)) {
      stopPolling()
      taskRunning.value = false
      const p = data
      // 三种终态要说三句不同的话：failed（熔断 / SMTP 中途不可用）绝不是「发送完成」
      resultMessage.value =
        p.status === 'aborted'
          ? `已中止：成功 ${p.sent} 封，剩余 ${p.mailable - p.sent - p.failed} 封未发出`
          : p.status === 'failed'
            ? `发送中断：成功 ${p.sent} 封 · 失败 ${p.failed} 封 · 跳过 ${p.skipped} 人；原因见历史记录的失败明细`
            : `发送完成：成功 ${p.sent} 封 · 失败 ${p.failed} 封 · 跳过 ${p.skipped} 人（未填邮箱）`
      // 发完后刷新历史；进度卡保留本次结果，供核对
      await refreshLatest()
    }
  } catch {
    pollFailures += 1
    if (pollFailures >= POLL_MAX_FAILURES) {
      stopPolling()
      taskRunning.value = false
      sendError.value = '读取发送进度多次失败，已停止自动刷新；进度可能仍在后台继续，稍后点「刷新」再核对'
    }
  }
}

const startPolling = (recordId: number) => {
  if (disposed) return
  stopPolling()
  pollFailures = 0
  stallMinutes.value = 0
  taskRunning.value = true
  void pollProgress(recordId)
  pollTimer = setInterval(() => void pollProgress(recordId), 1500)
}

const doSend = async () => {
  if (!preview.value || sendBusy.value) return
  if (stepBlocker.value) return
  submitting.value = true
  sendError.value = ''
  try {
    const res = await axios.post('/api/portal/broadcast/email/send', {
      audience: audiencePayload(),
      subject: subject.value.trim(),
      content: content.value.trim(),
      // 两个人数都带回去：只带一个会漏掉「有人被停用、同时另一个人补了邮箱」的漂移
      confirm_mailable: preview.value.mailable,
      confirm_total: preview.value.total,
    })
    const data = res.data?.data || {}
    resultMessage.value = ''
    progress.value = {
      record_id: data.record_id,
      status: 'queued',
      total: data.total ?? 0,
      mailable: data.mailable ?? 0,
      skipped: data.skipped ?? 0,
      sent: 0,
      failed: 0,
    }
    // 已经落库排队：关窗清掉草稿，后续由进度卡 + 轮询接上
    submitting.value = false
    wizardOpen.value = false
    resetForm()
    startPolling(Number(data.record_id))
    await loadRecords(1)
  } catch (error: any) {
    const status = error.response?.status
    submitting.value = false
    if (!error.response) {
      // 网络中断 / 超时：**不知道后端到底收没收到**。此时既不能报「发送失败」
      // （管理员会重发一遍 → 重复群发），也不能凭空说成功。
      // 做法：立刻拉一次列表找 queued/running 记录，找到就挂上轮询，让进度卡说话。
      sendError.value = ''
      const items = await loadRecords(1)
      const running = items.find((item: any) => isRunning(item.status))
      if (running) {
        resultMessage.value = '请求已发出但未收到回执，请看下方进度'
        startPolling(Number(running.id))
      } else {
        sendError.value = '请求已发出但未收到回执：可能已提交也可能没提交，请刷新历史确认后再决定是否重发'
      }
      return
    }
    const detail = extractApiErrorDetail(error.response?.data, '发送失败，请稍后重试')
    sendError.value = detail
    if (status === 409) {
      // 人数漂移或已有任务在跑：作废预览并退回第 3 步重新来一遍
      resetPreview()
      goStep(3)
    }
  }
}

const abortSend = async () => {
  const current = progress.value
  if (!current) return
  try {
    await axios.post(`/api/portal/broadcast/records/${current.record_id}/abort`)
    resultMessage.value = '已请求中止，剩余邮件不再发送（已发出的无法撤回）'
    await pollProgress(current.record_id)
  } catch (error: any) {
    if (error.response?.status === 409) {
      // 任务刚好已经跑完 / 已被别人中止：这不是「出错」，只是来晚了一步。
      // 拉一次进度把真实状态显示出来，别拿红色报错吓人。
      resultMessage.value = '这次群发已经结束了，中止请求未生效；下方显示的是真实结果'
      await pollProgress(current.record_id)
      return
    }
    sendError.value = extractApiErrorDetail(error.response?.data, '中止失败，请稍后重试')
  }
}

// ---- 历史列表（默认视图）----
const records = ref<any[]>([])
const recordsTotal = ref(0)
const recordsPage = ref(1)
const RECORDS_PAGE_SIZE = 10
const recordsLoading = ref(false)
const recordsError = ref('')
const recordDetail = ref<any | null>(null)
const resendLoadingId = ref<number | null>(null)

// 搜索走服务端（标题 / 发送人模糊匹配）：历史会越攒越多，
// 只过滤当前页会让人「搜不到明明发过的通知」
const searchKeyword = ref('')
let recordsSearchTimer: ReturnType<typeof setTimeout> | null = null

const onSearchInput = () => {
  if (recordsSearchTimer) clearTimeout(recordsSearchTimer)
  recordsSearchTimer = setTimeout(() => {
    void loadRecords(1)
  }, 300)
}

// 状态筛选留在前端：它是「当前这页里的分类视图」，为它加后端参数不划算
const statusFilter = ref<'all' | 'ok' | 'part' | 'aborted' | 'running'>('all')
const statusFilterOptions = [
  { value: 'all', label: '全部状态' },
  { value: 'ok', label: '全部成功' },
  { value: 'part', label: '有失败' },
  { value: 'aborted', label: '已中止' },
  { value: 'running', label: '发送中' },
] as const

const matchesStatusFilter = (record: any) => {
  const status = String(record.status || '')
  if (statusFilter.value === 'all') return true
  if (statusFilter.value === 'running') return isRunning(status)
  if (statusFilter.value === 'aborted') return status === 'aborted'
  if (statusFilter.value === 'part') return Number(record.failed_count || 0) > 0
  // ok = 真的跑完、也没失败过一封
  return (
    !isRunning(status) &&
    status !== 'aborted' &&
    status !== 'failed' &&
    Number(record.failed_count || 0) === 0
  )
}

const filteredRecords = computed(() => records.value.filter(matchesStatusFilter))
const hasActiveFilter = computed(
  () => Boolean(searchKeyword.value.trim()) || statusFilter.value !== 'all',
)

const clearFilters = () => {
  const hadKeyword = Boolean(searchKeyword.value.trim())
  searchKeyword.value = ''
  statusFilter.value = 'all'
  // 关键字是服务端过滤条件，清空后必须重新拉一次第 1 页，否则列表还停在旧结果上
  if (hadKeyword) void loadRecords(1)
}

/** 后端对 page 有上限（`Query(1, ge=1, le=500)`）：前端不封顶的话，记录超过
 *  5000 条时点「下一页」会拿到 422，界面显示一串 JSON 校验错误。 */
const RECORDS_MAX_PAGE = 500

const recordsPageCount = computed(() =>
  Math.min(RECORDS_MAX_PAGE, Math.max(1, Math.ceil(recordsTotal.value / RECORDS_PAGE_SIZE))),
)

// 请求序号：搜索（防抖）/ 刷新 / 翻页 / 发送后刷新会并发，
// 早到晚到的旧响应会把新结果覆盖掉（recordsTotal / recordsPage 也跟着回写）。
// 只接受「最后一次发起」的响应。
let loadSeq = 0

const loadRecords = async (page = recordsPage.value) => {
  const seq = ++loadSeq
  recordsLoading.value = true
  recordsError.value = ''
  try {
    const keyword = searchKeyword.value.trim()
    const res = await axios.get('/api/portal/broadcast/records', {
      params: {
        page,
        size: RECORDS_PAGE_SIZE,
        // 只取邮件通道：混通道浏览会让「回填重发」把站内信记录装进邮件向导
        channel: 'email',
        ...(keyword ? { search: keyword } : {}),
      },
    })
    // 迟到的响应直接丢弃：它描述的是上一次搜索/上一页的结果
    if (seq !== loadSeq) return []
    records.value = res.data?.data?.items || []
    recordsTotal.value = Number(res.data?.data?.total || 0)
    recordsPage.value = page
    return records.value
  } catch (error: any) {
    // 已经被更新的请求取代时，旧请求的失败也不该覆盖界面
    if (seq !== loadSeq) return []
    recordsError.value = extractApiErrorDetail(error.response?.data, '历史记录加载失败')
    return []
  } finally {
    // 只有最后一次请求才有资格关掉 loading，否则先回来的那个会把 loading 提前关掉
    if (seq === loadSeq) recordsLoading.value = false
  }
}

/** 刷新历史并恢复轮询：切走页面再回来时，正在跑的群发不能被「忘掉」。 */
const refreshLatest = async () => {
  // 卸载后（例如刚好在请求飞行中就切走了）不要再去挂轮询
  if (disposed) return
  const items = await loadRecords(recordsPage.value)
  if (disposed) return
  const latest = items.find((item: any) => isRunning(item.status))
  if (latest && !pollTimer) {
    startPolling(Number(latest.id))
    // 进度卡需要立刻有个"底"来显示，否则第一轮轮询回来之前是空白
    if (!progress.value) {
      progress.value = {
        record_id: Number(latest.id),
        status: 'running',
        total: Number(latest.recipient_count || 0),
        mailable: Number(latest.mailable_count || 0),
        skipped: Number(latest.skipped_count || 0),
        sent: Number(latest.sent_count || 0),
        failed: Number(latest.failed_count || 0),
      }
    }
  }
}

const statusLabel = (record: any) => {
  const status = String(record.status || '')
  if (status === 'queued') return '排队中'
  if (status === 'running') return '发送中'
  if (status === 'aborted') return '已中止'
  if (status === 'failed') return '失败'
  if (Number(record.failed_count || 0) > 0) return '部分失败'
  return '全部成功'
}

const statusClass = (record: any) => {
  const status = String(record.status || '')
  if (status === 'queued' || status === 'running') return 'bg-blue-50 text-blue-600 border-blue-200'
  if (status === 'aborted') return 'bg-gray-100 text-gray-500 border-gray-200'
  if (status === 'failed' || Number(record.failed_count || 0) > 0) return 'bg-amber-50 text-amber-700 border-amber-200'
  return 'bg-emerald-50 text-emerald-700 border-emerald-200'
}

const audienceLabel = (audience: any) => {
  const parts: string[] = []
  if (audience?.user_ids?.length) parts.push(`指定 ${audience.user_ids.length} 人`)
  if (audience?.dept_ids?.length) parts.push(`${audience.dept_ids.length} 个部门`)
  if (audience?.role_ids?.length) parts.push(`${audience.role_ids.length} 个角色`)
  return parts.join(' + ') || '未指定范围'
}

const formatTime = (value?: string | null) =>
  value ? new Date(value).toLocaleString('zh-CN') : ''

const openRecordDetail = async (record: any) => {
  try {
    const res = await axios.get(`/api/portal/broadcast/records/${record.id}`)
    recordDetail.value = res.data?.data || null
  } catch (error: any) {
    recordsError.value = extractApiErrorDetail(error.response?.data, '详情加载失败')
  }
}

/**
 * 「回填重发」= 把历史主题/正文/范围装回向导第 1 步并自动预览，不直接发送。
 * 范围解析规则可能已经变了（有人入职、部门调整），必须让管理员再看一次三个数。
 */
const resendRecord = async (record: any) => {
  if (resendLoadingId.value !== null) return
  // 提交中不允许回填：上一次的回执会关窗清草稿，且回填本身会另开一单向导
  if (submitting.value) return
  resendLoadingId.value = Number(record.id)
  sendError.value = ''
  try {
    const res = await axios.get(`/api/portal/broadcast/records/${record.id}`)
    const detail = res.data?.data
    if (!detail) throw new Error('记录不存在')

    resetForm()
    suppressPreviewReset = true
    subject.value = detail.title || ''
    content.value = detail.content || ''
    userIds.value = [...(detail.audience?.user_ids || [])]
    deptIds.value = [...(detail.audience?.dept_ids || [])]
    roleIds.value = [...(detail.audience?.role_ids || [])]
    selectedUsers.value = {}
    progress.value = null
    resultMessage.value = ''
    // 等 watch 跑完再放行，否则赋值动作会把下面刚跑出来的预览清掉
    await nextTick()
    suppressPreviewReset = false

    step.value = 1
    maxReachedStep.value = 1
    wizardOpen.value = true
    await runPreview()
  } catch (error: any) {
    suppressPreviewReset = false
    sendError.value = extractApiErrorDetail(error.response?.data, '回填失败，请稍后重试')
  } finally {
    resendLoadingId.value = null
  }
}

const previewHtml = computed(() =>
  content.value.trim() ? renderMarkdownPreview(content.value) : '',
)

/** 历史记录详情里的正文同样渲染：管理员点「查看」是想知道当时发了什么，
 *  不是想看 Markdown 源码（要说源码，下面有可展开的原文）。 */
const recordDetailHtml = computed(() => {
  const raw = String(recordDetail.value?.content || '')
  return raw.trim() ? renderMarkdownPreview(raw) : ''
})

/**
 * 正文区在「编辑 / 预览」之间切换，而不是上下堆叠。
 *
 * 堆叠的代价是两边都吃不饱：正文 textarea 只能 8 行（再高就把预览顶出屏幕），
 * 预览又被压成一条细缝，谁都不好用。做成 tab 后两个视图各自占满同一块区域，
 * 正文能写十几行、预览能完整看到排版，代价只是切换一次点击 —— 而写正文和看效果
 * 本来就是两件事，很少需要同时盯着。
 */
const contentTab = ref<'edit' | 'preview'>('edit')

/** Esc 关闭弹窗：弹窗开着一块 fixed 遮罩时，键盘是最自然的逃生通道。 */
const onKeydown = (event: KeyboardEvent) => {
  if (event.key !== 'Escape') return
  // 先关最上层（详情叠在向导之上时优先关详情）
  if (recordDetail.value) {
    recordDetail.value = null
    return
  }
  if (wizardOpen.value) closeWizard()
}

onMounted(() => {
  void loadReady()
  void loadRoles()
  void refreshLatest()
  window.addEventListener('keydown', onKeydown)
})

onUnmounted(() => {
  // 面板是 v-if 挂载的：切走之后轮询与各类定时器都必须停，否则一直在后台跑
  disposed = true
  window.removeEventListener('keydown', onKeydown)
  stopPolling()
  stopTestCooldown()
  if (searchTimer) clearTimeout(searchTimer)
  if (recordsSearchTimer) clearTimeout(recordsSearchTimer)
})
</script>

<template>
  <div class="flex min-h-0 min-w-0 flex-1 flex-col gap-4 overflow-y-auto overflow-x-hidden custom-scrollbar pb-6">
    <!-- 顶部说明 + SMTP 状态 + 新建入口 -->
    <div class="rounded-xl border border-gray-200/80 bg-white px-4 py-3 shadow-xs">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="min-w-0">
          <div class="flex min-w-0 items-center gap-1.5">
            <h2 class="text-sm font-bold text-gray-800">邮件群发</h2>
            <!-- 入口说明收进 ? 点击弹层：它只在第一次进来时有用，常驻会一直挤占列表上方的版面 -->
            <HelpModalButton title="邮件群发" :text="PANEL_INTRO" />
          </div>
        </div>
        <div class="flex items-center gap-2">
          <span class="rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[10px] font-bold text-amber-700">仅管理员可用</span>
          <button
            type="button"
            class="whitespace-nowrap rounded-lg border border-gray-200 px-2 py-2 text-[11px] font-bold text-gray-500 hover:bg-gray-50 disabled:opacity-50"
            :disabled="readyLoading"
            title="重新检查「参数配置 → 邮件服务」是否已可用（刚补完配置时不必刷新整页）"
            @click="loadReady()"
          >{{ readyLoading ? '检测中…' : '重新检测' }}</button>
          <button
            type="button"
            class="whitespace-nowrap rounded-lg bg-primary px-3 py-2 text-xs font-bold text-white hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="!smtpReady || taskRunning || submitting"
            :title="taskRunning
              ? '上一次群发还在发送中，结束后才能新建（同一时刻只允许一个邮件任务）'
              : submitting
                ? '正在提交发送请求，回执回来后才能新建'
                : ''"
            @click="openWizard"
          >＋ 新建邮件群发</button>
        </div>
      </div>
      <p class="mt-2 rounded-lg bg-gray-50 px-3 py-2 text-[10.5px] leading-relaxed text-gray-500">
        发送后不可撤回；邮件<b class="text-gray-700">逐人单独发送</b>，收件人之间互不可见。
        <b class="text-gray-700">没有填写邮箱的用户会被自动忽略</b>（不计为失败）。
        部门范围自动包含全部下级部门，同一个人只会收到一封。
      </p>
      <p
        v-if="smtpReady"
        class="mt-2 flex flex-wrap items-center gap-2 rounded-lg bg-emerald-50 px-3 py-2 text-[10.5px] leading-relaxed text-emerald-700"
      >
        <span class="font-bold">SMTP 已就绪</span>
        <span>{{ readyInfo?.host }}:{{ readyInfo?.port }}（{{ readyInfo?.security }}）</span>
        <span class="text-gray-500">发件人 {{ readyInfo?.from_address || readyInfo?.sender_name }}</span>
      </p>
      <div
        v-else-if="readyLoading"
        class="mt-2 rounded-lg bg-gray-50 px-3 py-2 text-[10.5px] text-gray-400"
      >正在检查邮件服务配置…</div>
      <div
        v-else
        class="mt-2 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-[10.5px] leading-relaxed text-red-700"
      >
        <span class="font-bold">邮件服务未就绪，无法群发。</span>
        {{ readyError || readyInfo?.message || '请到「参数配置 → 邮件服务」补齐 SMTP 配置并发送测试邮件' }}
      </div>
      <p v-if="resultMessage" class="mt-2 text-[11px] font-bold text-emerald-600">{{ resultMessage }}</p>
      <p v-if="sendError && !wizardOpen" class="mt-2 text-[11px] text-red-500">{{ sendError }}</p>
    </div>

    <!-- 发送进度：异步任务跑起来后常驻在列表上方 -->
    <div v-if="progress" class="rounded-xl border border-gray-200/80 bg-white p-4 shadow-xs">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h3 class="text-xs font-bold uppercase tracking-widest text-gray-400">
          {{ isRunning(progress.status) ? '正在发送' : '发送结果' }}
        </h3>
        <span
          class="rounded-full border px-2 py-0.5 text-[10px] font-bold"
          :class="statusClass({ status: progress.status, failed_count: progress.failed })"
        >
          {{ statusLabel({ status: progress.status, failed_count: progress.failed }) }}
        </span>
      </div>
      <div class="mt-2 h-1.5 overflow-hidden rounded-full bg-gray-100">
        <div
          class="h-full rounded-full transition-all"
          :class="progress.failed ? 'bg-amber-400' : 'bg-emerald-500'"
          :style="{ width: `${progress.mailable ? Math.round(((progress.sent + progress.failed) / progress.mailable) * 100) : 0}%` }"
        ></div>
      </div>
      <div class="mt-2 flex flex-wrap items-end gap-x-6 gap-y-2">
        <div>
          <p class="text-lg font-bold leading-tight text-emerald-600">{{ progress.sent }}</p>
          <p class="text-[10px] text-gray-400">成功</p>
        </div>
        <div>
          <p class="text-lg font-bold leading-tight text-red-600">{{ progress.failed }}</p>
          <p class="text-[10px] text-gray-400">失败</p>
        </div>
        <div>
          <p class="text-lg font-bold leading-tight text-amber-600">{{ progress.skipped }}</p>
          <p class="text-[10px] text-gray-400">跳过（无邮箱）</p>
        </div>
        <div>
          <p class="text-lg font-bold leading-tight text-gray-800">{{ progress.sent + progress.failed }} / {{ progress.mailable }}</p>
          <p class="text-[10px] text-gray-400">已处理 / 应发</p>
        </div>
      </div>
      <div v-if="isRunning(progress.status)" class="mt-2 flex flex-wrap items-center gap-2">
        <button
          type="button"
          class="rounded-lg border border-red-200 px-2 py-1 text-[11px] font-bold text-red-600 hover:bg-red-50"
          @click="abortSend"
        >中止剩余</button>
        <span class="text-[10px] text-gray-400">已发出的邮件无法撤回；中止只影响尚未投递的部分。</span>
      </div>
      <!-- 后端心跳很久没动：状态还是 running，但任务多半已经不在了（进程被杀 / 线程卡死）。
           只说清楚「可能卡住了 + 出口在哪」，不替用户点中止（可能真的只是这一封很慢）。 -->
      <p
        v-if="isRunning(progress.status) && stallMinutes >= PROGRESS_STALL_MINUTES"
        class="mt-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-1.5 text-[10.5px] leading-relaxed text-amber-700"
      >
        已有 {{ stallMinutes }} 分钟没有进度变化，后台任务可能已中断（服务重启 / 卡住）。
        可点「中止剩余」结束这条记录，再按历史记录里的「回填重发」重新发起。
      </p>
    </div>

    <!-- 历史列表：默认视图 -->
    <div class="rounded-xl border border-gray-200/80 bg-white p-4 shadow-xs">
      <div class="flex flex-wrap items-center gap-2">
        <input
          v-model="searchKeyword"
          type="search"
          placeholder="搜索标题 / 发送人"
          class="min-w-0 flex-1 rounded-lg border border-gray-300 px-2.5 py-1.5 text-xs focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary/30 sm:max-w-xs"
          @input="onSearchInput"
        />
        <select
          v-model="statusFilter"
          class="rounded-lg border border-gray-300 px-2 py-1.5 text-[11px] font-bold text-gray-600 focus:border-primary focus:outline-none"
        >
          <option v-for="option in statusFilterOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
        </select>
        <button
          v-if="hasActiveFilter"
          type="button"
          class="rounded-lg border border-gray-200 px-2 py-1.5 text-[11px] font-bold text-gray-500 hover:bg-gray-50"
          @click="clearFilters"
        >清空筛选</button>
        <span class="ml-auto text-[11px] text-gray-400">共 {{ recordsTotal }} 次</span>
        <button
          type="button"
          class="rounded-lg border border-gray-200 px-2 py-1.5 text-[11px] font-bold text-gray-500 hover:bg-gray-50 disabled:opacity-50"
          :disabled="recordsLoading"
          @click="refreshLatest()"
        >{{ recordsLoading ? '加载中…' : '刷新' }}</button>
      </div>

      <p v-if="recordsError" class="mt-2 text-[11px] text-red-500">{{ recordsError }}</p>
      <p v-else-if="recordsLoading && !records.length" class="mt-3 text-[11px] text-gray-400">加载中…</p>
      <p v-else-if="!records.length" class="mt-3 text-[11px] text-gray-400">
        {{ hasActiveFilter ? '没有匹配的记录。' : '还没有邮件群发记录，点右上角「新建邮件群发」发第一封。' }}
      </p>
      <p v-else-if="!filteredRecords.length" class="mt-3 text-[11px] text-gray-400">
        没有匹配的记录，换个状态筛选或清空筛选再看看。
      </p>
      <div v-else class="mt-3 space-y-1.5">
        <div
          v-for="record in filteredRecords"
          :key="record.id"
          class="flex flex-wrap items-center gap-2 rounded-lg border border-gray-100 px-3 py-2"
        >
          <div class="min-w-0 flex-1">
            <p class="truncate text-[12px] font-bold text-gray-700">{{ record.title }}</p>
            <p class="mt-0.5 truncate text-[10.5px] text-gray-400">
              {{ formatTime(record.created_at) }} · {{ audienceLabel(record.audience) }} ·
              命中 {{ record.recipient_count }} · 实际发信 {{ record.mailable_count }} ·
              已发 {{ record.sent_count }}
              <template v-if="record.failed_count"> · 失败 {{ record.failed_count }}</template>
              · 跳过 {{ record.skipped_count }} ·
              {{ record.sender_real_name || record.sender_user_name || '管理员' }}
            </p>
          </div>
          <span class="shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-bold" :class="statusClass(record)">
            {{ statusLabel(record) }}
          </span>
          <button
            type="button"
            class="rounded-lg border border-gray-200 px-2 py-1 text-[11px] font-bold text-gray-500 hover:bg-gray-50"
            @click="openRecordDetail(record)"
          >查看</button>
          <button
            type="button"
            class="rounded-lg bg-gray-100 px-2 py-1 text-[11px] font-bold text-gray-600 hover:bg-gray-200 disabled:opacity-50"
            :disabled="resendLoadingId !== null || taskRunning || submitting"
            :title="taskRunning ? '上一次群发还在发送中，结束后才能回填重发' : ''"
            @click="resendRecord(record)"
          >{{ resendLoadingId === Number(record.id) ? '准备中…' : '回填重发' }}</button>
        </div>
      </div>

      <div v-if="recordsTotal > RECORDS_PAGE_SIZE" class="mt-3 flex items-center justify-end gap-2 text-[11px] text-gray-500">
        <button
          type="button"
          class="rounded-lg border border-gray-200 px-2 py-1 font-bold disabled:opacity-40"
          :disabled="recordsPage <= 1 || recordsLoading"
          @click="loadRecords(recordsPage - 1)"
        >上一页</button>
        <span>{{ recordsPage }} / {{ recordsPageCount }}</span>
        <button
          type="button"
          class="rounded-lg border border-gray-200 px-2 py-1 font-bold disabled:opacity-40"
          :disabled="recordsPage >= recordsPageCount || recordsLoading"
          @click="loadRecords(recordsPage + 1)"
        >下一页</button>
      </div>
      <p class="mt-2 text-[10px] text-gray-400">
        「回填重发」把历史主题与正文装回向导并重新预览，不会直接发出——范围解析规则可能已经变了。
      </p>
    </div>

    <!-- 记录详情 -->
    <teleport to="body">
      <div
        v-if="recordDetail"
        class="fixed inset-0 z-[280] flex items-center justify-center bg-black/35 p-4 backdrop-blur-[1px]"
        role="dialog"
        aria-modal="true"
        aria-label="群发记录详情"
        @click.self="recordDetail = null"
      >
        <div class="max-h-[calc(var(--app-height,100dvh)-2rem)] w-full max-w-lg overflow-y-auto rounded-2xl bg-white p-5 shadow-2xl">
          <div class="flex items-start justify-between gap-3">
            <h3 class="min-w-0 text-sm font-bold text-gray-800">{{ recordDetail.title }}</h3>
            <button
              type="button"
              class="shrink-0 rounded-full p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-600"
              aria-label="关闭"
              @click="recordDetail = null"
            >✕</button>
          </div>
          <p class="mt-1 text-[11px] text-gray-400">
            {{ formatTime(recordDetail.created_at) }} · {{ audienceLabel(recordDetail.audience) }} ·
            命中 {{ recordDetail.recipient_count }} 人 ·
            {{ recordDetail.sender_real_name || recordDetail.sender_user_name || '管理员' }}
          </p>
          <div class="mt-2 grid grid-cols-2 gap-1 rounded-lg bg-gray-50 px-3 py-2 text-[11px] text-gray-600">
            <p>实际发信：<b class="text-gray-800">{{ recordDetail.mailable_count }}</b></p>
            <p>成功：<b class="text-emerald-600">{{ recordDetail.sent_count }}</b></p>
            <p>失败：<b :class="recordDetail.failed_count ? 'text-red-600' : 'text-gray-800'">{{ recordDetail.failed_count }}</b></p>
            <p>跳过（无邮箱）：<b class="text-amber-600">{{ recordDetail.skipped_count }}</b></p>
          </div>
          <div class="mt-3 overflow-hidden rounded-lg border border-gray-200">
            <p class="border-b border-gray-100 bg-gray-50/60 px-3 py-1.5 text-[10px] font-bold text-gray-400">当时发出去的内容（渲染后）</p>
            <div class="max-h-56 overflow-y-auto px-3 py-2">
              <div
                v-if="recordDetailHtml"
                class="prose prose-sm max-w-none text-xs leading-relaxed text-gray-700"
                v-html="recordDetailHtml"
              ></div>
              <p v-else class="text-[11px] text-gray-400">（正文为空）</p>
            </div>
            <details class="border-t border-gray-100">
              <summary class="cursor-pointer select-none px-3 py-1.5 text-[10px] font-bold text-gray-400 hover:text-gray-600">查看 Markdown 原文</summary>
              <pre class="max-h-40 overflow-y-auto whitespace-pre-wrap border-t border-gray-100 bg-gray-50 px-3 py-2 text-[11px] leading-relaxed text-gray-600">{{ recordDetail.content }}</pre>
            </details>
          </div>
          <div v-if="recordDetail.failed_samples?.length" class="mt-2 rounded-lg border border-red-100 bg-red-50 px-3 py-2">
            <p class="text-[10px] font-bold text-red-700">失败明细（最多展示 50 条）</p>
            <p
              v-for="(item, index) in recordDetail.failed_samples"
              :key="index"
              class="mt-0.5 break-all text-[10.5px] leading-relaxed text-red-700"
            >
              {{ item.email || item.user_name || '整体失败' }}：{{ item.reason }}
            </p>
          </div>
          <div class="mt-4 flex justify-end gap-2">
            <button
              type="button"
              class="rounded-lg border px-3 py-2 text-xs font-bold text-gray-600"
              @click="recordDetail = null"
            >关闭</button>
            <button
              type="button"
              class="rounded-lg bg-primary px-3 py-2 text-xs font-bold text-white disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="taskRunning || submitting"
              :title="taskRunning ? '上一次群发还在发送中，结束后才能回填重发' : ''"
              @click="resendRecord(recordDetail); recordDetail = null"
            >回填重发</button>
          </div>
        </div>
      </div>
    </teleport>

    <!-- 新建群发向导 -->
    <teleport to="body">
      <div
        v-if="wizardOpen"
        class="fixed inset-0 z-[300] flex items-center justify-center bg-black/35 p-2 backdrop-blur-[1px] sm:p-4"
        role="dialog"
        aria-modal="true"
        aria-label="新建邮件群发"
        @click.self="closeWizard"
      >
        <div class="flex h-[calc(var(--app-height,100dvh)-1rem)] max-h-[52rem] w-full max-w-4xl flex-col overflow-hidden rounded-xl bg-white shadow-2xl sm:h-[calc(var(--app-height,100dvh)-3rem)] sm:rounded-2xl lg:max-w-5xl">
          <!-- 头部 -->
          <div class="flex items-start justify-between gap-3 border-b border-gray-100 px-4 py-3">
            <div class="min-w-0">
              <h3 class="text-sm font-bold text-gray-800">新建邮件群发</h3>
              <p class="mt-0.5 text-[11px] text-gray-500">
                第 {{ step }} 步 / 共 {{ WIZARD_STEPS.length }} 步 · {{ WIZARD_STEPS[step - 1] }}
              </p>
            </div>
            <button
              type="button"
              class="shrink-0 rounded-full p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-600"
              aria-label="关闭"
              @click="closeWizard"
            >✕</button>
          </div>

          <div class="px-4 pt-3">
            <BroadcastWizardSteps
              :steps="WIZARD_STEPS"
              :current="step"
              :reachable="maxReachedStep"
              @select="goStep"
            />
          </div>

          <!-- 跨步骤错误横幅：409（人数漂移/已有任务在跑）与网络失败都可能发生在
               第 4 步，而人可能已经点回第 1/2 步。只把错误写在某一屏里，等于让那几条
               最该被看见的原因凭空消失（底栏只会显示「先选范围 / 标题还没填」）。 -->
          <p
            v-if="sendError"
            class="mx-4 mt-2 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-[11px] leading-relaxed text-red-700"
          >{{ sendError }}</p>

          <!-- 步骤内容 -->
          <div class="min-h-0 flex-1 overflow-y-auto px-4 py-3">
            <!-- 第 1 步：收件人 -->
            <div v-if="step === 1" class="space-y-3">
              <p class="rounded-lg bg-gray-50 px-3 py-2 text-[10.5px] leading-relaxed text-gray-500">
                三种范围取并集后按账号去重，只命中启用账号；<b class="text-gray-700">没填邮箱的人会被跳过，不计为失败</b>。
              </p>
              <div class="flex flex-wrap items-center gap-2">
                <span class="text-[11px] font-bold text-gray-600">{{ audienceSummary }}</span>
                <span v-if="!hasAudience" class="text-[10.5px] text-gray-400">至少选一种范围才能继续</span>
              </div>
              <div class="grid gap-3 lg:grid-cols-3">
                <!-- 指定用户：结果里直接标出「未填邮箱 · 将跳过」 -->
                <div class="rounded-lg border border-gray-200 p-3">
                  <p class="mb-2 text-[11px] font-bold text-gray-600">指定用户<span class="ml-1 font-normal text-gray-400">（可按邮箱搜）</span></p>
                  <input
                    v-model="userKeyword"
                    type="search"
                    placeholder="搜索姓名 / 登录名 / 邮箱"
                    class="w-full rounded-lg border border-gray-300 px-2.5 py-1.5 text-xs focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary/30"
                    @input="onUserKeywordInput"
                  />
                  <div v-if="userSearching" class="mt-2 text-[10px] text-gray-400">搜索中…</div>
                  <div v-else-if="userKeyword.trim() && !userResults.length" class="mt-2 text-[10px] text-gray-400">
                    没有匹配的启用账号
                  </div>
                  <div v-else-if="userResults.length" class="mt-2 max-h-40 space-y-0.5 overflow-y-auto">
                    <label
                      v-for="user in userResults"
                      :key="user.id"
                      class="flex cursor-pointer items-center gap-1.5 rounded px-1 py-1 text-[11px] text-gray-700 hover:bg-gray-50"
                    >
                      <input
                        type="checkbox"
                        class="h-3.5 w-3.5 rounded border-gray-300"
                        :checked="userIds.includes(Number(user.id))"
                        @change="toggleUser(user)"
                      />
                      <span class="truncate">{{ userLabel(user) }}</span>
                      <span
                        class="ml-auto shrink-0 text-[10px]"
                        :class="userEmail(user) ? 'text-gray-400' : 'font-bold text-red-500'"
                      >
                        {{ userEmail(user) || '未填邮箱 · 将跳过' }}
                      </span>
                    </label>
                  </div>
                  <div v-if="userIds.length" class="mt-2 flex flex-wrap gap-1 border-t border-gray-100 pt-2">
                    <button
                      v-for="id in userIds"
                      :key="id"
                      type="button"
                      class="inline-flex items-center gap-1 rounded-full bg-gray-100 px-2 py-0.5 text-[10px] font-bold text-gray-600 hover:bg-red-50 hover:text-red-600"
                      :title="`移除 ${selectedUsers[id] || id}`"
                      @click="removeSelectedUser(id)"
                    >
                      {{ selectedUsers[id] || `用户 ${id}` }}
                      <span aria-hidden="true">×</span>
                    </button>
                  </div>
                </div>

                <!-- 部门 -->
                <div class="rounded-lg border border-gray-200 p-3">
                  <p class="mb-2 text-[11px] font-bold text-gray-600">部门<span class="ml-1 font-normal text-gray-400">（含下级）</span></p>
                  <!-- menu-max-class 收窄下拉高度：向导的步骤内容区是 overflow-y-auto，
                       下拉超出下沿会被裁掉（列表最后几个部门只显示半行） -->
                  <DepartmentPicker v-model="deptIds" menu-max-class="max-h-[11rem]" />
                  <p class="mt-2 text-[10px] leading-relaxed text-gray-400">
                    已选 {{ deptIds.length }} 个部门，其下级部门成员会一并命中；其中没填邮箱的人会被跳过。
                  </p>
                </div>

                <!-- 角色 -->
                <div class="rounded-lg border border-gray-200 p-3">
                  <p class="mb-2 text-[11px] font-bold text-gray-600">角色</p>
                  <div v-if="rolesLoading" class="text-[10px] text-gray-400">加载中…</div>
                  <div v-else-if="!roles.length" class="text-[10px] text-gray-400">暂无业务角色</div>
                  <div v-else class="max-h-40 space-y-0.5 overflow-y-auto">
                    <label
                      v-for="role in roles"
                      :key="role.id"
                      class="flex cursor-pointer items-center gap-1.5 rounded px-1 py-1 text-[11px] text-gray-700 hover:bg-gray-50"
                    >
                      <input
                        v-model="roleIds"
                        type="checkbox"
                        :value="Number(role.id)"
                        class="h-3.5 w-3.5 rounded border-gray-300"
                      />
                      <span class="truncate">{{ role.name }}</span>
                    </label>
                  </div>
                  <p class="mt-2 text-[10px] leading-relaxed text-gray-400">角色成员同样按账号去重。</p>
                </div>
              </div>
            </div>

            <!-- 第 2 步：内容 -->
            <div v-else-if="step === 2" class="space-y-3">
              <BroadcastTemplatePicker :has-draft="hasContentDraft" @pick="applyTemplate" />
              <div>
                <label class="mb-1 block text-[11px] font-bold text-gray-600">主题</label>
                <input
                  v-model="subject"
                  maxlength="200"
                  placeholder="例如：平台将于今晚 22:00 进行维护"
                  class="w-full rounded-lg border border-gray-300 px-3 py-2 text-xs focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary/30"
                />
                <p class="mt-1 text-[10px] text-gray-400">
                  {{ subject.length }} / 200
                  <span class="ml-2">发件人：{{ readyInfo?.sender_name || '平台通知' }}{{ readyInfo?.from_address ? ` <${readyInfo.from_address}>` : '' }}</span>
                </p>
              </div>
              <div>
                <!-- 正文区：编辑 / 预览二选一，各自占满同一块高度 -->
                <div class="mb-1 flex items-center gap-1" role="tablist" aria-label="正文与预览">
                  <button
                    type="button"
                    role="tab"
                    :aria-selected="contentTab === 'edit'"
                    class="rounded-t-lg border-b-2 px-2.5 py-1 text-[11px] font-bold transition-colors"
                    :class="contentTab === 'edit' ? 'border-primary text-primary' : 'border-transparent text-gray-400 hover:text-gray-600'"
                    @click="contentTab = 'edit'"
                  >编辑正文</button>
                  <button
                    type="button"
                    role="tab"
                    :aria-selected="contentTab === 'preview'"
                    class="rounded-t-lg border-b-2 px-2.5 py-1 text-[11px] font-bold transition-colors"
                    :class="contentTab === 'preview' ? 'border-primary text-primary' : 'border-transparent text-gray-400 hover:text-gray-600'"
                    @click="contentTab = 'preview'"
                  >收件人看到的</button>
                  <span class="ml-auto text-[10px] text-gray-400">Markdown 会渲染成邮件 HTML</span>
                </div>

                <div v-show="contentTab === 'edit'">
                  <textarea
                    v-model="content"
                    rows="14"
                    maxlength="10000"
                    placeholder="支持 Markdown：标题、列表、表格、加粗等"
                    class="w-full resize-y rounded-lg border border-gray-300 px-3 py-2 text-xs leading-relaxed focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary/30"
                    role="tabpanel"
                  ></textarea>
                  <p class="mt-1 text-[10px] text-gray-400">
                    {{ content.length }} / 10000 · 以纯文本 + HTML 双格式发送，末尾会自动加一行「本邮件由平台管理员发送，请勿直接回复」
                  </p>
                </div>

                <div
                  v-show="contentTab === 'preview'"
                  class="min-h-[19rem] rounded-lg border border-gray-200 px-3 py-2.5"
                  role="tabpanel"
                >
                  <p class="border-b border-gray-100 pb-1.5 text-xs font-bold text-gray-800">
                    {{ subject.trim() || '（未填写主题）' }}
                  </p>
                  <div
                    v-if="previewHtml"
                    class="prose prose-sm mt-2 max-w-none text-xs leading-relaxed text-gray-700"
                    v-html="previewHtml"
                  ></div>
                  <p v-else class="mt-2 text-[11px] text-gray-400">
                    填写正文后这里会显示渲染效果。
                    <button type="button" class="ml-1 font-bold text-primary hover:underline" @click="contentTab = 'edit'">去写正文</button>
                  </p>
                  <p class="mt-3 border-t border-dashed border-gray-100 pt-2 text-[10px] text-gray-400">
                    本邮件由平台管理员发送，请勿直接回复。
                  </p>
                </div>
              </div>
              <p class="rounded-lg bg-gray-50 px-3 py-2 text-[10.5px] leading-relaxed text-gray-500">
                改了主题 / 正文，之前预览的三个数就会作废：范围和内容必须成对确认。
              </p>
            </div>

            <!-- 第 3 步：预览与试发 -->
            <div v-else-if="step === 3" class="space-y-3">
              <!-- 409 等发送失败会被退回本步重新预览：原因要在这里也看得见 -->
              <div class="rounded-xl border border-gray-200 p-3">
                <div class="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    class="whitespace-nowrap rounded-lg bg-gray-100 px-3 py-2 text-xs font-bold text-gray-600 hover:bg-gray-200 disabled:cursor-not-allowed disabled:opacity-50"
                    :disabled="!canPreview"
                    @click="runPreview"
                  >{{ previewLoading ? '解析中…' : '预览实际发信人数' }}</button>
                  <span v-if="!preview" class="text-[11px] text-gray-400">
                    先预览：看清「命中 / 跳过（无邮箱）/ 实际发信」三个数再发
                  </span>
                </div>
                <p v-if="previewError" class="mt-2 text-[11px] text-red-500">{{ previewError }}</p>

                <div v-if="preview" class="mt-3 border-t border-gray-100 pt-3">
                  <div class="flex flex-wrap items-end gap-x-6 gap-y-2">
                    <div>
                      <p class="text-lg font-bold leading-tight text-gray-800">{{ preview.total }}</p>
                      <p class="text-[10px] text-gray-400">命中启用账号</p>
                    </div>
                    <div>
                      <p class="text-lg font-bold leading-tight text-amber-600">{{ preview.skipped }}</p>
                      <p class="text-[10px] text-gray-400">未填邮箱 · 跳过</p>
                    </div>
                    <div>
                      <p class="text-lg font-bold leading-tight text-emerald-600">{{ preview.mailable }}</p>
                      <p class="text-[10px] text-gray-400">实际发信</p>
                    </div>
                  </div>
                  <div v-if="preview.sample.length" class="mt-2 rounded-lg bg-gray-50 px-3 py-2">
                    <p class="text-[10px] font-bold text-gray-400">抽样名单（前 {{ preview.sample.length }} 人）</p>
                    <div
                      v-for="user in preview.sample"
                      :key="user.user_id"
                      class="mt-0.5 flex items-center gap-2 text-[11px] text-gray-600"
                    >
                      <span>{{ user.real_name || user.user_name }}</span>
                      <span
                        class="ml-auto"
                        :class="user.has_email ? 'text-gray-400' : 'font-bold text-amber-600'"
                      >
                        {{ user.has_email ? user.email : '未填邮箱 · 跳过' }}
                      </span>
                    </div>
                  </div>
                  <p v-if="preview.skipped" class="mt-2 text-[10.5px] leading-relaxed text-amber-700">
                    这 {{ preview.skipped }} 人没有邮箱，本次不发信、也不计为失败；需要他们收到通知请改用站内信群发。
                  </p>
                </div>
              </div>

              <!-- 试发：只发给自己 -->
              <div class="rounded-xl border border-gray-200 p-3">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <h4 class="text-xs font-bold text-gray-700">试发一封给自己</h4>
                  <span v-if="testResult" class="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-700">
                    已试发 · {{ testResult.at }} · {{ testResult.target }}
                  </span>
                </div>
                <p class="mt-1 text-[10.5px] leading-relaxed text-gray-500">
                  内容与正式发送完全一致，只发给操作者本人，不进群发历史、不计入命中人数。
                </p>
                <div class="mt-2 flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    class="whitespace-nowrap rounded-lg bg-gray-100 px-3 py-2 text-xs font-bold text-gray-600 hover:bg-gray-200 disabled:cursor-not-allowed disabled:opacity-50"
                    :disabled="!canTest"
                    @click="sendTest"
                  >
                    {{ testSending
                      ? '试发中…'
                      : testCooldown > 0
                        ? `冷却中 ${testCooldown}s`
                        : '试发到我的邮箱' }}
                  </button>
                  <span v-if="testBlocker" class="text-[10.5px] text-amber-600">{{ testBlocker }}</span>
                  <span v-else class="text-[10.5px] text-gray-400">60 秒内不可重复试发</span>
                </div>
                <p v-if="testError" class="mt-2 text-[11px] leading-relaxed text-red-500">{{ testError }}</p>
              </div>
            </div>

            <!-- 第 4 步：确认发送 -->
            <div v-else class="space-y-3">
              <div class="rounded-xl border border-gray-200 p-3">
                <h4 class="text-xs font-bold text-gray-700">确认发送这封邮件？</h4>
                <p class="mt-1 text-[11px] leading-relaxed text-gray-500">
                  将向 <b class="text-gray-800">{{ preview?.mailable ?? 0 }}</b> 人逐个发送，发送后不可撤回。
                  <template v-if="preview?.skipped">
                    另有 <b class="text-amber-600">{{ preview.skipped }}</b> 人未填写邮箱，会被跳过。
                  </template>
                </p>
                <div class="mt-2 space-y-1 rounded-lg bg-gray-50 px-3 py-2 text-[11px] text-gray-600">
                  <p><span class="text-gray-400">范围：</span>{{ audienceSummary }}</p>
                  <p><span class="text-gray-400">命中：</span>{{ preview?.total ?? 0 }} 人（启用账号，已去重）</p>
                  <p><span class="text-gray-400">跳过：</span>{{ preview?.skipped ?? 0 }} 人 · 未填邮箱</p>
                  <p><span class="text-gray-400">发信：</span><b>{{ preview?.mailable ?? 0 }} 封</b> · 逐人单独发送</p>
                  <p class="truncate"><span class="text-gray-400">主题：</span>{{ subject.trim() }}</p>
                  <p><span class="text-gray-400">试发：</span>
                    <template v-if="testResult">已试发（{{ testResult.at }} · {{ testResult.target }}）</template>
                    <template v-else>未试发（不强制，但建议先看一眼收件效果）</template>
                  </p>
                </div>
                <!-- 最后一步是「再核对一遍」，所以给人看的是**收件人实际收到的那封**。
                     原来这里直接贴 Markdown 原文，屏幕上是一片 `**…**` / `##`：
                     既看不出成品长什么样，也判断不了表格、列表有没有排坏。
                     原文不丢，收进 <details> 给需要核对源码的人。 -->
                <div class="mt-2 overflow-hidden rounded-lg border border-gray-200">
                  <p class="border-b border-gray-100 bg-gray-50/60 px-3 py-1.5 text-[10px] font-bold text-gray-400">收件人看到的（渲染后）</p>
                  <div class="max-h-56 overflow-y-auto px-3 py-2">
                    <p class="border-b border-gray-100 pb-1.5 text-xs font-bold text-gray-800">{{ subject.trim() || '（未填写主题）' }}</p>
                    <div
                      v-if="previewHtml"
                      class="prose prose-sm mt-2 max-w-none text-xs leading-relaxed text-gray-700"
                      v-html="previewHtml"
                    ></div>
                    <p v-else class="mt-2 text-[11px] text-gray-400">（正文为空）</p>
                    <p class="mt-3 border-t border-dashed border-gray-100 pt-2 text-[10px] text-gray-400">本邮件由平台管理员发送，请勿直接回复。</p>
                  </div>
                  <details class="border-t border-gray-100">
                    <summary class="cursor-pointer select-none px-3 py-1.5 text-[10px] font-bold text-gray-400 hover:text-gray-600">查看 Markdown 原文</summary>
                    <pre class="max-h-40 overflow-y-auto whitespace-pre-wrap border-t border-gray-100 bg-gray-50 px-3 py-2 text-[11px] leading-relaxed text-gray-600">{{ content.trim() }}</pre>
                  </details>
                </div>
              </div>
            </div>
          </div>

          <!-- 底栏：固定；左侧说明缺什么，右侧上一步 / 下一步（末步为确认发送） -->
          <div class="flex flex-wrap items-center gap-2 border-t border-gray-100 bg-white px-4 py-3">
            <p v-if="stepBlocker" class="min-w-0 flex-1 text-[11px] font-bold text-amber-600">{{ stepBlocker }}</p>
            <p v-else class="min-w-0 flex-1 text-[11px] text-gray-400">
              {{ step === WIZARD_STEPS.length ? '发送后不可撤回，请再核对一遍人数与正文' : '这一步已就绪，可以继续' }}
            </p>
            <div class="grid w-full grid-cols-2 gap-2 sm:flex sm:w-auto sm:items-center">
              <button
                type="button"
                class="whitespace-nowrap rounded-lg border border-gray-200 px-3 py-2 text-xs font-bold text-gray-600 disabled:opacity-40"
                :disabled="step <= 1 || submitting"
                @click="goPrev"
              >上一步</button>
              <button
                v-if="step < WIZARD_STEPS.length"
                type="button"
                class="whitespace-nowrap rounded-lg bg-primary px-3 py-2 text-xs font-bold text-white hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-50"
                :disabled="Boolean(stepBlocker)"
                @click="goNext"
              >下一步</button>
              <button
                v-else
                type="button"
                class="whitespace-nowrap rounded-lg bg-primary px-3 py-2 text-xs font-bold text-white hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-60"
                :disabled="!canSend"
                @click="doSend"
              >{{ submitting ? '提交中…' : '确认发送' }}</button>
            </div>
          </div>
        </div>
      </div>
    </teleport>
  </div>
</template>
