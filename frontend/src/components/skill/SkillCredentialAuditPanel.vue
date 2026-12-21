<script setup lang="ts">
/**
 * Skill 技能脚本凭据规范扫描体检面板。
 *
 * 复用场景：
 * 1. 技能详情抽屉「凭据体检」Tab（个人技能 / 平台技能）
 * 2. 发布审核详情卡内嵌「脚本凭据体检」门禁区（reviewMode = true）
 *
 * 规范替换代码直接复用 `utils/secretScriptSnippet.ts` 的 `generateScriptSnippet`，
 * 保证与个人/系统凭据中心一键生成的 Python / Bash 示例代码 100% 同口径。
 */
import { computed, onMounted, ref, watch } from 'vue'
import axios from '../../utils/axios'
import { copyToClipboard } from '../../utils/clipboard'
import { useToast } from '../../composables/useToast'
import {
  generateScriptSnippet,
  sanitizeVarIdentifier,
  suggestVarName,
  type ScriptSnippetLang,
  type ScriptSnippetSecret,
} from '../../utils/secretScriptSnippet'

export type AuditSeverity = 'critical' | 'error' | 'warn' | 'pass'

export interface AuditSnippetLine {
  line: number
  text: string
  hit?: 'bad' | 'warn' | 'good' | ''
}

export interface AuditFinding {
  id: string
  severity: AuditSeverity
  rule_code: string
  var_name: string
  file: string
  line: number
  lang: 'python' | 'bash'
  source_kind: string
  secret_key?: string | null
  field_path?: string | null
  env_var?: string | null
  center_check: string
  title: string
  reason: string
  advice: string
  snippet_lines: AuditSnippetLine[]
}

export interface AuditAvailableSecret {
  id: string
  secret_key: string
  name: string
  owner_scope: 'user' | 'system'
  value_format: 'text' | 'json'
  value_template?: string | null
  fields: string[]
  script_allowed: boolean
  status: string
}

export interface AuditSummaryPayload {
  score: number
  critical: number
  error: number
  warn: number
  pass: number
  total: number
  scanned_files: number
  truncated: boolean
}

export interface AuditReport {
  skill_id: string
  score: number
  summary: {
    critical: number
    error: number
    warn: number
    pass: number
    total: number
    scanned_files: number
    truncated: boolean
  }
  scanned_files: string[]
  findings: AuditFinding[]
  available_secrets: AuditAvailableSecret[]
}

const props = withDefaults(
  defineProps<{
    /** 后端只读体检 GET 地址（含个人 / 平台 / 发布快照三种入口） */
    endpoint: string
    skillName?: string
    skillId?: string
    /** 发布审核模式：展示安全门禁条与「填入驳回意见」动作 */
    reviewMode?: boolean
    /** 挂载及 endpoint 变更时是否自动拉取 */
    autoLoad?: boolean
  }>(),
  {
    skillName: '',
    skillId: '',
    reviewMode: false,
    autoLoad: true,
  },
)

const emit = defineEmits<{
  (e: 'fill-reject-comment', text: string): void
  (e: 'loaded', summary: AuditSummaryPayload): void
  (e: 'open-file', path: string): void
  (e: 'bind-env', varName: string): void
}>()

const { showToast } = useToast()

const loading = ref(false)
const errorMsg = ref('')
const report = ref<AuditReport | null>(null)
const severityFilter = ref<'all' | AuditSeverity>('all')
const activeView = ref<'diag' | 'table'>('diag')
const selectedFindingId = ref<string>('')
const expandedInReview = ref(true)

/** 右侧改写建议区的目标凭据/字段选择 */
const pickedSecretId = ref<string>('')
const pickedFieldPath = ref<string>('')
const pickedLangOverride = ref<ScriptSnippetLang | null>(null)
const copiedFix = ref(false)
const copiedReport = ref(false)

let requestSeq = 0

const SEVERITY_META: Record<
  AuditSeverity,
  {
    label: string
    shortLabel: string
    badgeClass: string
    dotClass: string
    cardActiveClass: string
  }
> = {
  critical: {
    label: '高危拦截',
    shortLabel: '高危',
    badgeClass: 'bg-red-50 text-red-700 border-red-200',
    dotClass: 'bg-red-500',
    cardActiveClass: 'border-red-300 bg-red-50/40 ring-1 ring-red-200',
  },
  error: {
    label: '凭据异常',
    shortLabel: '异常',
    badgeClass: 'bg-amber-50 text-amber-700 border-amber-200',
    dotClass: 'bg-amber-500',
    cardActiveClass: 'border-amber-300 bg-amber-50/40 ring-1 ring-amber-200',
  },
  warn: {
    label: '规范建议',
    shortLabel: '建议',
    badgeClass: 'bg-sky-50 text-sky-700 border-sky-200',
    dotClass: 'bg-sky-500',
    cardActiveClass: 'border-sky-300 bg-sky-50/40 ring-1 ring-sky-200',
  },
  pass: {
    label: '合规通过',
    shortLabel: '合规',
    badgeClass: 'bg-emerald-50 text-emerald-700 border-emerald-200',
    dotClass: 'bg-emerald-500',
    cardActiveClass: 'border-emerald-300 bg-emerald-50/40 ring-1 ring-emerald-200',
  },
}

const scoreColor = computed(() => {
  const s = report.value?.score ?? 100
  if (report.value?.summary.truncated && s >= 85) return '#d97706'
  if (s >= 85) return '#059669'
  if (s >= 60) return '#d97706'
  return '#dc2626'
})

const scoreLabel = computed(() => {
  const sum = report.value?.summary
  if (!sum) return '等待体检'
  if (sum.scanned_files === 0) return sum.truncated ? '存在未扫描脚本' : '无可执行脚本'
  if (sum.critical > 0) return '存在高危明文或泄露风险'
  if (sum.error > 0) return '存在凭据配置或调用异常'
  if (sum.truncated) return '存在未扫描脚本，结果不完整'
  if (sum.warn > 0) return '整体可用，有健壮性建议'
  return '脚本凭据取用完全合规'
})

const envBoundPassCount = computed(() => {
  return (report.value?.findings ?? []).filter(
    (item) => item.rule_code === 'ENV_BOUND_COMPLIANT',
  ).length
})

function findingBadgeLabel(item: AuditFinding): string {
  if (item.rule_code === 'ENV_BOUND_COMPLIANT') return '已绑定托管 · 合规'
  return SEVERITY_META[item.severity].label
}

function findingShortLabel(item: AuditFinding): string {
  if (item.rule_code === 'ENV_BOUND_COMPLIANT') return '绑定合规'
  return SEVERITY_META[item.severity].shortLabel
}

const filteredFindings = computed<AuditFinding[]>(() => {
  const list = report.value?.findings ?? []
  if (severityFilter.value === 'all') return list
  return list.filter((item) => item.severity === severityFilter.value)
})

const selectedFinding = computed<AuditFinding | null>(() => {
  const list = filteredFindings.value
  if (!list.length) return null
  const hit = list.find((item) => item.id === selectedFindingId.value)
  return hit ?? list[0] ?? null
})

const selectedSecret = computed<AuditAvailableSecret | null>(() => {
  const secrets = report.value?.available_secrets ?? []
  if (!secrets.length) return null
  const found = secrets.find((s) => s.id === pickedSecretId.value)
  return found ?? secrets[0] ?? null
})

const effectiveLang = computed<ScriptSnippetLang>(() => {
  if (pickedLangOverride.value) return pickedLangOverride.value
  return selectedFinding.value?.lang === 'bash' ? 'bash' : 'python'
})

/** 根据当前发现项自动推断最匹配的凭据与字段 */
function syncFixTargetFromFinding(finding: AuditFinding | null) {
  pickedLangOverride.value = null
  if (!finding) {
    pickedSecretId.value = ''
    pickedFieldPath.value = ''
    return
  }
  const secrets = report.value?.available_secrets ?? []
  if (!secrets.length) {
    pickedSecretId.value = ''
    pickedFieldPath.value = finding.field_path || ''
    return
  }

  // 1. 优先精确匹配 secret_key
  const keyLower = (finding.secret_key || '').trim().toLowerCase()
  let matched = keyLower
    ? secrets.find((s) => s.secret_key.toLowerCase() === keyLower)
    : undefined

  // 2. 否则按变量名关键词模糊匹配 secret_key / name
  if (!matched && finding.var_name) {
    const tokens = finding.var_name
      .toLowerCase()
      .split(/[^a-z0-9]+/)
      .filter((t) => t.length >= 3 && !['api', 'key', 'token', 'secret', 'pass', 'password'].includes(t))
    if (tokens.length) {
      matched = secrets.find((s) => {
        const hay = `${s.secret_key} ${s.name}`.toLowerCase()
        return tokens.some((tok) => hay.includes(tok))
      })
    }
  }

  const chosen = matched ?? secrets[0]
  pickedSecretId.value = chosen?.id ?? ''
  if (chosen && chosen.value_format === 'json' && chosen.fields.length > 0) {
    if (finding.field_path && chosen.fields.includes(finding.field_path)) {
      pickedFieldPath.value = finding.field_path
    } else {
      pickedFieldPath.value = chosen.fields[0] ?? ''
    }
  } else {
    pickedFieldPath.value = ''
  }
}

watch(
  selectedFinding,
  (finding) => {
    syncFixTargetFromFinding(finding)
  },
  { immediate: true },
)

watch(pickedSecretId, () => {
  const sec = selectedSecret.value
  if (sec && sec.value_format === 'json' && sec.fields.length > 0) {
    if (!sec.fields.includes(pickedFieldPath.value)) {
      pickedFieldPath.value = sec.fields[0] ?? ''
    }
  } else {
    pickedFieldPath.value = ''
  }
})

/** 生成规范替换示例代码（100% 复用凭据中心同款生成器） */
const replacementSnippet = computed(() => {
  const finding = selectedFinding.value
  if (!finding) return ''

  const varName = sanitizeVarIdentifier(finding.var_name || 'SECRET_VALUE', 'SECRET_VALUE')
  const chosen = selectedSecret.value
  const secretForGen: ScriptSnippetSecret = chosen
    ? {
        id: chosen.id,
        name: chosen.name,
        secret_key: chosen.secret_key,
        owner_scope: chosen.owner_scope,
        value_format: chosen.value_format,
        value_template: chosen.value_template,
        status: chosen.status,
        allowed_scenarios: chosen.script_allowed ? ['script_env'] : [],
      }
    : {
        id: '__placeholder__',
        name: finding.secret_key || '待创建凭据',
        secret_key: finding.secret_key || 'my.service.token',
        owner_scope: 'user',
        value_format: finding.field_path ? 'json' : 'text',
        status: 'active',
        allowed_scenarios: ['script_env'],
      }

  const isJson = secretForGen.value_format === 'json'
  const fieldToPick = isJson
    ? pickedFieldPath.value || finding.field_path || chosen?.fields?.[0] || ''
    : ''

  // 结构化凭据拆字段时，generateScriptSnippet 会拼接 `${varName}_${field}`；
  // 若原变量名本身已带该字段后缀（如 SMTP_PASSWORD + password），裁掉重复后缀避免生成 SMTP_PASSWORD_PASSWORD。
  let targetVarPrefix = varName
  if (isJson && fieldToPick) {
    const fieldIdent = sanitizeVarIdentifier(fieldToPick, '')
    if (fieldIdent) {
      if (targetVarPrefix === fieldIdent) {
        targetVarPrefix = suggestVarName(secretForGen)
      } else if (targetVarPrefix.endsWith(`_${fieldIdent}`)) {
        const trimmed = targetVarPrefix.slice(0, -(fieldIdent.length + 1))
        if (trimmed) targetVarPrefix = trimmed
      }
    }
  }

  return generateScriptSnippet(
    [secretForGen],
    {
      [secretForGen.id]: {
        varName: targetVarPrefix,
        unpackMode: isJson && fieldToPick ? 'fields' : 'dict',
        pickedFields: fieldToPick ? [fieldToPick] : [],
      },
    },
    {
      lang: effectiveLang.value,
      pythonStyle: 'helper',
      pythonIncludeUsage: false,
      bashJsonParser: 'python3',
    },
  )
})

async function runAudit() {
  if (!props.endpoint) return
  const mySeq = ++requestSeq
  loading.value = true
  errorMsg.value = ''
  try {
    const res = await axios.get(props.endpoint)
    if (mySeq !== requestSeq) return
    const data: AuditReport = res.data?.data ?? res.data
    report.value = data
    severityFilter.value = 'all'
    selectedFindingId.value = data.findings?.[0]?.id ?? ''
    // 审核模式下：有风险自动展开，纯无脚本或全合规时默认紧凑展开展示绿标
    expandedInReview.value = true
    emit('loaded', {
      score: data.score,
      critical: data.summary?.critical ?? 0,
      error: data.summary?.error ?? 0,
      warn: data.summary?.warn ?? 0,
      pass: data.summary?.pass ?? 0,
      total: data.summary?.total ?? 0,
      scanned_files: data.summary?.scanned_files ?? 0,
      truncated: Boolean(data.summary?.truncated),
    })
  } catch (err: any) {
    if (mySeq !== requestSeq) return
    report.value = null
    errorMsg.value = err?.response?.data?.detail || err?.message || '脚本凭据体检失败，请稍后重试'
  } finally {
    if (mySeq === requestSeq) {
      loading.value = false
    }
  }
}

watch(
  () => props.endpoint,
  (next, prev) => {
    if (next !== prev) {
      // 切换目标技能或发布申请时立即清空旧报告，避免新结果返回前误展示上一个技能的体检数据
      report.value = null
      selectedFindingId.value = ''
      errorMsg.value = ''
      severityFilter.value = 'all'
    }
    if (props.autoLoad && next) {
      void runAudit()
    }
  },
)

onMounted(() => {
  if (props.autoLoad && props.endpoint) {
    void runAudit()
  }
})

function toggleSeverityFilter(sev: AuditSeverity) {
  severityFilter.value = severityFilter.value === sev ? 'all' : sev
  const first = filteredFindings.value[0]
  if (first) selectedFindingId.value = first.id
}

function jumpToFinding(finding: AuditFinding) {
  severityFilter.value = 'all'
  selectedFindingId.value = finding.id
  activeView.value = 'diag'
}

async function handleCopyFix() {
  if (!replacementSnippet.value) return
  const ok = await copyToClipboard(replacementSnippet.value)
  if (ok) {
    copiedFix.value = true
    showToast('已复制规范取用代码', 'success')
    window.setTimeout(() => {
      copiedFix.value = false
    }, 1800)
  } else {
    showToast('复制失败，请手动选中代码复制', 'error')
  }
}

function buildMarkdownReport(): string {
  const rep = report.value
  if (!rep) return ''
  const title = props.skillName || props.skillId || rep.skill_id
  const lines: string[] = [
    `# Skill 脚本凭据规范体检报告：${title}`,
    '',
    `- **健康评分**：${rep.score} / 100`,
    `- **扫描脚本数**：${rep.summary.scanned_files}（${rep.scanned_files.join('、') || '无'}）`,
    `- **问题分布**：高危拦截 ${rep.summary.critical} · 凭据异常 ${rep.summary.error} · 规范建议 ${rep.summary.warn} · 合规通过 ${rep.summary.pass}`,
    '',
  ]
  if (rep.summary.truncated) {
    lines.push('- **扫描完整性**：存在未扫描脚本（超过 512KB 或数量超限），本报告未覆盖全量。')
  }
  if (rep.findings.length === 0) {
    lines.push(
      rep.summary.truncated
        ? '本次仅扫描了部分脚本，仍存在未扫描脚本，不能仅凭此报告判定通过。'
        : '未检测到疑似凭据变量或明文风险。',
    )
    return lines.join('\n')
  }
  lines.push('| 级别 | 文件:行号 | 变量名 | 获取方式 | 凭据中心核验 | 诊断结论 |')
  lines.push('| --- | --- | --- | --- | --- | --- |')
  for (const item of rep.findings) {
    const sevLabel = SEVERITY_META[item.severity]?.label ?? item.severity
    const safeTitle = item.title.replace(/\|/g, '\\|')
    const safeCheck = item.center_check.replace(/\|/g, '\\|')
    lines.push(
      `| ${sevLabel} | \`${item.file}:${item.line}\` | \`${item.var_name}\` | ${item.source_kind} | ${safeCheck} | ${safeTitle} |`,
    )
  }
  return lines.join('\n')
}

async function handleCopyMarkdownReport() {
  const md = buildMarkdownReport()
  if (!md) return
  const ok = await copyToClipboard(md)
  if (ok) {
    copiedReport.value = true
    showToast('已复制 Markdown 体检报告', 'success')
    window.setTimeout(() => {
      copiedReport.value = false
    }, 1800)
  } else {
    showToast('复制失败', 'error')
  }
}

/** 审核模式：将高危与异常项汇总成清晰可执行的驳回意见 */
function handleFillRejectComment() {
  const rep = report.value
  if (!rep) return
  const issues = rep.findings.filter((f) => f.severity === 'critical' || f.severity === 'error')
  if (!issues.length) {
    emit('fill-reject-comment', '脚本凭据规范体检存在待改进项，请参考体检建议优化后重新提交。')
    showToast('已填入驳回建议', 'success')
    return
  }
  const bulletLines = issues.slice(0, 6).map((item, idx) => {
    const tag = item.severity === 'critical' ? '【高危】' : '【异常】'
    return `${idx + 1}. ${tag} ${item.file}:${item.line}（${item.var_name}）：${item.title}。${item.advice}`
  })
  const tail = issues.length > 6 ? `\n（其余还有 ${issues.length - 6} 项，请查看技能凭据体检报告一并整改）` : ''
  const text = `脚本凭据规范体检未通过（评分 ${rep.score}/100），请先整改以下问题后再提交发布：\n${bulletLines.join('\n')}${tail}`
  emit('fill-reject-comment', text)
  showToast('已将体检风险填入驳回原因', 'success')
}

defineExpose({
  runAudit,
})
</script>

<template>
  <div class="skill-credential-audit-panel flex flex-col gap-3 text-gray-800">
    <!-- 顶部栏：审核模式可折叠，详情模式常驻工具栏 -->
    <div
      class="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3.5 py-2.5"
      :class="
        reviewMode
          ? 'border-gray-200 bg-white'
          : 'border-gray-200 bg-white shadow-2xs'
      "
    >
      <div class="flex min-w-0 items-center gap-2.5">
        <span
          class="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-sm"
          :class="
            report && report.summary.critical > 0
              ? 'bg-red-50 text-red-600'
              : report && (report.summary.error > 0 || report.summary.truncated)
                ? 'bg-amber-50 text-amber-600'
                : 'bg-primary/10 text-primary'
          "
        >
          <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path
              stroke-linecap="round"
              stroke-linejoin="round"
              stroke-width="2"
              d="M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z"
            />
          </svg>
        </span>
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <span class="text-xs font-bold text-gray-900 sm:text-sm">脚本凭据规范体检</span>
            <span
              v-if="report && !loading"
              class="rounded-full border px-2 py-0.5 text-[10px] font-bold"
              :class="
                report.summary.critical > 0
                  ? 'border-red-200 bg-red-50 text-red-700'
                  : report.summary.error > 0 || report.summary.truncated
                    ? 'border-amber-200 bg-amber-50 text-amber-700'
                    : 'border-emerald-200 bg-emerald-50 text-emerald-700'
              "
            >
              <template v-if="report.summary.truncated">
                {{ report.score }} 分 · {{ report.summary.scanned_files }} 个脚本 · 存在未扫描脚本
              </template>
              <template v-else>
                {{ report.score }} 分 · {{ report.summary.scanned_files }} 个脚本
              </template>
            </span>
          </div>
          <p class="truncate text-[11px] text-gray-500">
            纯静态扫描 `.py` / `.sh` 并核验凭据中心元数据（绝不读取或暴露明文）
          </p>
        </div>
      </div>

      <div class="flex shrink-0 items-center gap-1.5">
        <button
          v-if="report && !loading"
          type="button"
          class="rounded-lg border border-gray-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-gray-600 transition-colors hover:bg-gray-50 hover:text-gray-900"
          @click="handleCopyMarkdownReport"
        >
          {{ copiedReport ? '已复制报告' : '复制报告' }}
        </button>
        <button
          type="button"
          class="inline-flex items-center gap-1 rounded-lg border border-gray-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-gray-700 transition-colors hover:bg-gray-50 disabled:opacity-50"
          :disabled="loading"
          @click="runAudit"
        >
          <svg
            class="h-3.5 w-3.5"
            :class="{ 'animate-spin': loading }"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
          >
            <path
              stroke-linecap="round"
              stroke-linejoin="round"
              stroke-width="2"
              d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"
            />
          </svg>
          {{ loading ? '扫描中…' : '重新扫描' }}
        </button>
        <button
          v-if="reviewMode"
          type="button"
          class="rounded-lg border border-gray-200 bg-gray-50 px-2 py-1 text-[11px] font-semibold text-gray-600 hover:bg-gray-100"
          @click="expandedInReview = !expandedInReview"
        >
          {{ expandedInReview ? '收起' : '展开详情' }}
        </button>
      </div>
    </div>

    <!-- 加载态 -->
    <div
      v-if="loading && !report"
      class="flex flex-col items-center justify-center rounded-xl border border-gray-200 bg-white py-10 text-center"
    >
      <div class="h-7 w-7 animate-spin rounded-full border-3 border-primary border-t-transparent" />
      <p class="mt-2.5 text-xs font-medium text-gray-500">正在解析脚本 AST 并核验凭据中心元数据…</p>
    </div>

    <!-- 错误态 -->
    <div
      v-else-if="errorMsg"
      class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-red-200 bg-red-50/70 px-4 py-3 text-xs text-red-700"
    >
      <span>{{ errorMsg }}</span>
      <button
        type="button"
        class="rounded-lg border border-red-200 bg-white px-2.5 py-1 font-semibold text-red-700 hover:bg-red-50"
        @click="runAudit"
      >
        重试
      </button>
    </div>

    <!-- 体检正文 -->
    <template v-else-if="report && (!reviewMode || expandedInReview)">
      <!-- 审核模式门禁提示条 -->
      <div
        v-if="reviewMode"
        class="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3.5 py-2.5 text-xs"
        :class="
          report.summary.critical > 0
            ? 'border-red-200 bg-red-50 text-red-800'
            : report.summary.error > 0 || report.summary.truncated
              ? 'border-amber-200 bg-amber-50 text-amber-800'
              : 'border-emerald-200 bg-emerald-50 text-emerald-800'
        "
      >
        <div class="min-w-0 flex-1 leading-relaxed">
          <template v-if="report.summary.critical > 0">
            <strong>发布门禁提醒：</strong>检测到 {{ report.summary.critical }} 处高危凭据问题（如明文密钥硬编码或敏感打印），强烈建议驳回并要求作者改用 <code class="font-mono">nanzi-credential get</code>。
          </template>
          <template v-else-if="report.summary.error > 0">
            <strong>发布门禁提醒：</strong>检测到 {{ report.summary.error }} 处凭据配置或调用异常，批准后可能影响用户执行，建议核实后再通过。
          </template>
          <template v-else-if="report.summary.truncated">
            <strong>发布门禁提醒：</strong>存在未扫描脚本（超过 512KB 或超过单次扫描数量上限），本次体检未覆盖全量，请人工核查后再决定是否放行。
          </template>
          <template v-else-if="report.summary.scanned_files === 0">
            <strong>扫描完成：</strong>该技能快照中未包含可执行脚本（.py / .sh），无脚本凭据泄露风险。
          </template>
          <template v-else>
            <strong>安全通过：</strong>已扫描 {{ report.summary.scanned_files }} 个脚本文件，未发现明文密钥或严重凭据规范问题。
          </template>
        </div>
        <button
          v-if="report.summary.critical > 0 || report.summary.error > 0"
          type="button"
          class="shrink-0 rounded-lg border border-red-300 bg-white px-2.5 py-1 text-[11px] font-bold text-red-700 shadow-2xs transition-colors hover:bg-red-50"
          @click="handleFillRejectComment"
        >
          一键填入驳回意见
        </button>
      </div>

      <!-- 无脚本文件或因超限跳过告警态 -->
      <div
        v-if="report.summary.scanned_files === 0"
        class="rounded-xl border px-5 py-8 text-center"
        :class="
          report.summary.truncated
            ? 'border-amber-300 bg-amber-50'
            : 'border-dashed border-gray-200 bg-white'
        "
      >
        <template v-if="report.summary.truncated">
          <p class="text-sm font-bold text-amber-800">
            存在超过单文件大小上限（512KB）的脚本被跳过，未能完成凭据体检
          </p>
          <p class="mt-1 text-xs text-amber-700">
            请先人工检查技能包内的超大脚本文件是否包含硬编码明文凭据，切勿直接绿灯放行。
          </p>
        </template>
        <template v-else>
          <p class="text-sm font-semibold text-gray-700">当前技能包内没有 .py / .sh / .bash 脚本文件</p>
          <p class="mt-1 text-xs text-gray-500">
            纯提示词或文档型技能无需脚本凭据体检；若后续新增可执行脚本，可随时点击「重新扫描」。
          </p>
        </template>
      </div>

      <!-- 有脚本文件：评分摘要 + 4 格 KPI + 双视图 -->
      <template v-else>
        <div class="grid gap-2.5 sm:grid-cols-[minmax(0,1.2fr)_repeat(4,minmax(0,1fr))]">
          <!-- 评分卡 -->
          <div class="flex items-center gap-3 rounded-xl border border-gray-200 bg-white p-3">
            <div
              class="relative flex h-12 w-12 shrink-0 items-center justify-center rounded-full"
              :style="{
                background: `conic-gradient(${scoreColor} ${report.score * 3.6}deg, #e5e7eb 0deg)`,
              }"
            >
              <div class="flex h-9 w-9 items-center justify-center rounded-full bg-white text-sm font-extrabold" :style="{ color: scoreColor }">
                {{ report.score }}
              </div>
            </div>
            <div class="min-w-0">
              <div class="truncate text-xs font-bold text-gray-900">{{ scoreLabel }}</div>
              <div class="mt-0.5 truncate text-[11px] text-gray-500">
                共扫 {{ report.summary.scanned_files }} 个脚本 · {{ report.summary.total }} 条提取项
              </div>
              <div v-if="envBoundPassCount > 0" class="mt-0.5 truncate text-[10px] font-medium text-emerald-700">
                含 {{ envBoundPassCount }} 项因「环境变量绑定」已托管而合规
              </div>
              <div v-if="report.summary.truncated" class="mt-0.5 text-[10px] text-amber-600">
                存在未扫描脚本（超大文件或数量超限），仅展示前 {{ report.summary.scanned_files }} 个脚本
              </div>
            </div>
          </div>

          <!-- 4 个可点击筛选的严重级别 KPI -->
          <button
            v-for="sev in (['critical', 'error', 'warn', 'pass'] as AuditSeverity[])"
            :key="sev"
            type="button"
            class="flex flex-col justify-between rounded-xl border bg-white p-3 text-left transition-all hover:border-gray-300"
            :class="severityFilter === sev ? SEVERITY_META[sev].cardActiveClass : 'border-gray-200'"
            @click="toggleSeverityFilter(sev)"
          >
            <div class="flex items-center justify-between gap-1">
              <span class="text-[11px] font-semibold text-gray-500">{{ SEVERITY_META[sev].label }}</span>
              <span class="h-2 w-2 rounded-full" :class="SEVERITY_META[sev].dotClass" />
            </div>
            <div class="mt-1.5 flex items-baseline justify-between">
              <span class="text-xl font-extrabold text-gray-900">{{ report.summary[sev] }}</span>
              <span class="text-[10px] text-gray-400">
                {{ severityFilter === sev ? '已筛选' : '点击筛选' }}
              </span>
            </div>
          </button>
        </div>

        <!-- 扫描了脚本但完全无敏感变量发现 -->
        <div
          v-if="report.findings.length === 0"
          class="rounded-xl border border-emerald-200 bg-emerald-50/50 px-5 py-6 text-center"
        >
          <p class="text-sm font-bold text-emerald-800">
            已扫描 {{ report.summary.scanned_files }} 个脚本，未发现疑似凭据变量或明文风险
          </p>
          <p class="mt-1 text-xs text-emerald-700/80">
            扫描文件：{{ report.scanned_files.join('、') }}
          </p>
        </div>

        <!-- 有提取项：双视图切换 + 诊断区 / 全景表 -->
        <template v-else>
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="inline-flex rounded-lg border border-gray-200 bg-gray-100/80 p-0.5 text-xs">
              <button
                type="button"
                class="rounded-md px-3 py-1 font-semibold transition-all"
                :class="activeView === 'diag' ? 'bg-white text-primary shadow-2xs' : 'text-gray-600 hover:text-gray-900'"
                @click="activeView = 'diag'"
              >
                逐项诊断与改写建议
              </button>
              <button
                type="button"
                class="rounded-md px-3 py-1 font-semibold transition-all"
                :class="activeView === 'table' ? 'bg-white text-primary shadow-2xs' : 'text-gray-600 hover:text-gray-900'"
                @click="activeView = 'table'"
              >
                提取变量全景表（{{ report.findings.length }}）
              </button>
            </div>

            <div class="flex items-center gap-2 text-[11px] text-gray-500">
              <span v-if="severityFilter !== 'all'">
                当前筛选：{{ SEVERITY_META[severityFilter].label }}（{{ filteredFindings.length }}）
              </span>
              <button
                v-if="severityFilter !== 'all'"
                type="button"
                class="font-semibold text-primary hover:underline"
                @click="severityFilter = 'all'"
              >
                显示全部
              </button>
            </div>
          </div>

          <!-- 视图 1：左右分栏逐项诊断与规范改写 -->
          <div
            v-if="activeView === 'diag'"
            class="grid gap-3 lg:grid-cols-[minmax(0,0.92fr)_minmax(0,1.25fr)]"
          >
            <!-- 左侧问题清单 -->
            <div class="flex max-h-[540px] flex-col gap-2 overflow-y-auto pr-0.5">
              <div
                v-if="!filteredFindings.length"
                class="rounded-xl border border-dashed border-gray-200 bg-white px-4 py-8 text-center text-xs text-gray-400"
              >
                当前筛选级别下没有记录
              </div>
              <button
                v-for="item in filteredFindings"
                :key="item.id"
                type="button"
                class="rounded-xl border bg-white p-3 text-left transition-all hover:border-gray-300"
                :class="
                  selectedFinding?.id === item.id
                    ? SEVERITY_META[item.severity].cardActiveClass
                    : 'border-gray-200'
                "
                @click="selectedFindingId = item.id"
              >
                <div class="flex items-center justify-between gap-2">
                  <span
                    class="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-bold"
                    :class="SEVERITY_META[item.severity].badgeClass"
                  >
                    <span class="h-1.5 w-1.5 rounded-full" :class="SEVERITY_META[item.severity].dotClass" />
                    {{ findingBadgeLabel(item) }}
                  </span>
                  <span class="truncate font-mono text-[10px] text-gray-400">
                    {{ item.file }}:{{ item.line }}
                  </span>
                </div>
                <div class="mt-1.5 text-xs font-bold leading-snug text-gray-900">
                  {{ item.title }}
                </div>
                <div class="mt-1.5 flex flex-wrap items-center gap-1.5 text-[10px] text-gray-500">
                  <code class="rounded bg-gray-100 px-1.5 py-0.5 font-mono text-gray-700">{{ item.var_name }}</code>
                  <span>·</span>
                  <span>{{ item.source_kind }}</span>
                  <template v-if="item.secret_key">
                    <span>·</span>
                    <code class="font-mono text-primary">{{ item.secret_key }}</code>
                  </template>
                </div>
              </button>
            </div>

            <!-- 右侧选中项详情：原因 + 源码预览（已脱敏） + 一键规范改写代码 -->
            <div
              v-if="selectedFinding"
              class="flex flex-col gap-3 rounded-xl border border-gray-200 bg-white p-4"
            >
              <div class="flex flex-wrap items-start justify-between gap-2 border-b border-gray-100 pb-3">
                <div class="min-w-0">
                  <div class="flex flex-wrap items-center gap-2">
                    <span
                      class="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-bold"
                      :class="SEVERITY_META[selectedFinding.severity].badgeClass"
                    >
                      {{ findingBadgeLabel(selectedFinding) }}
                    </span>
                    <span class="rounded bg-gray-100 px-1.5 py-0.5 font-mono text-[10px] text-gray-600">
                      {{ selectedFinding.rule_code }}
                    </span>
                    <span class="font-mono text-[11px] text-gray-500">
                      {{ selectedFinding.file }}:{{ selectedFinding.line }}
                    </span>
                  </div>
                  <h4 class="mt-1.5 text-sm font-bold text-gray-900">{{ selectedFinding.title }}</h4>
                </div>
                <div v-if="!reviewMode" class="flex shrink-0 items-center gap-1.5">
                  <button
                    v-if="['ENV_VAR_UNAVAILABLE_IN_SKILL', 'CUSTOM_ENV_VAR_IN_SKILL', 'ENV_BINDING_NOT_READY', 'ENV_BOUND_COMPLIANT', 'ENV_CONTEXT_ON_SENSITIVE'].includes(selectedFinding.rule_code)"
                    type="button"
                    class="rounded-lg border px-2.5 py-1 text-[11px] font-bold"
                    :class="
                      selectedFinding.rule_code === 'ENV_BOUND_COMPLIANT'
                        ? 'border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-100'
                        : 'border-primary/30 bg-primary/5 text-primary hover:bg-primary/10'
                    "
                    @click="emit('bind-env', selectedFinding.env_var || selectedFinding.var_name)"
                  >
                    {{ selectedFinding.rule_code === 'ENV_BOUND_COMPLIANT' ? '管理环境变量绑定' : '⚡ 去环境变量绑定' }}
                  </button>
                  <button
                    type="button"
                    class="rounded-lg border border-gray-200 bg-gray-50 px-2.5 py-1 text-[11px] font-semibold text-gray-700 hover:bg-gray-100"
                    @click="emit('open-file', selectedFinding.file)"
                  >
                    打开脚本文件
                  </button>
                </div>
              </div>

              <!-- 绑定托管专属说明条：明确告知是因环境变量绑定才判定为绿色合规 -->
              <div
                v-if="selectedFinding.rule_code === 'ENV_BOUND_COMPLIANT'"
                class="rounded-lg border border-emerald-200 bg-emerald-50/70 px-3 py-2 text-[11px] leading-relaxed text-emerald-800"
              >
                <strong>合规说明：</strong>该变量通过环境变量读取，未配置绑定时本会提示未托管；由于你已在「环境变量绑定」中关联就绪凭据，运行期将按单命令作用域自动注入，故判定为绿色合规（移除绑定后将恢复提示）。
              </div>

              <!-- 诊断说明与凭据中心核验 -->
              <div class="space-y-1.5 text-xs leading-relaxed text-gray-600">
                <p><strong class="text-gray-800">诊断原因：</strong>{{ selectedFinding.reason }}</p>
                <p><strong class="text-gray-800">凭据中心核验：</strong>{{ selectedFinding.center_check }}</p>
                <p><strong class="text-gray-800">整改建议：</strong>{{ selectedFinding.advice }}</p>
              </div>

              <!-- 源码上下文（硬编码明文已由后端打码） -->
              <div v-if="selectedFinding.snippet_lines?.length">
                <div class="mb-1 flex items-center justify-between text-[11px] font-semibold text-gray-500">
                  <span>源码定位预览（硬编码敏感值已自动脱敏）</span>
                  <span class="font-mono uppercase">{{ selectedFinding.lang }}</span>
                </div>
                <div class="overflow-x-auto rounded-lg bg-slate-900 py-2 font-mono text-[11px] leading-relaxed text-slate-200">
                  <div
                    v-for="sline in selectedFinding.snippet_lines"
                    :key="sline.line"
                    class="flex gap-3 px-3 py-0.5"
                    :class="
                      sline.hit === 'bad'
                        ? 'bg-red-500/20 text-red-100'
                        : sline.hit === 'warn'
                          ? 'bg-amber-500/20 text-amber-100'
                          : sline.hit === 'good'
                            ? 'bg-emerald-500/20 text-emerald-100'
                            : ''
                    "
                  >
                    <span class="w-8 shrink-0 select-none text-right text-slate-500">{{ sline.line }}</span>
                    <span class="whitespace-pre">{{ sline.text || ' ' }}</span>
                  </div>
                </div>
              </div>

              <!-- 规范改写代码生成器（合规通过项可收起，非合规项直接展示） -->
              <div
                v-if="selectedFinding.severity !== 'pass'"
                class="rounded-xl border border-primary/20 bg-primary/[0.03] p-3"
              >
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <span class="text-xs font-bold text-gray-900">规范替换代码（复用凭据中心规范）</span>
                  <div class="flex items-center gap-1.5">
                    <div class="inline-flex rounded-md border border-gray-200 bg-white p-0.5 text-[10px]">
                      <button
                        type="button"
                        class="rounded px-2 py-0.5 font-semibold"
                        :class="effectiveLang === 'python' ? 'bg-primary text-white' : 'text-gray-600'"
                        @click="pickedLangOverride = 'python'"
                      >
                        Python
                      </button>
                      <button
                        type="button"
                        class="rounded px-2 py-0.5 font-semibold"
                        :class="effectiveLang === 'bash' ? 'bg-primary text-white' : 'text-gray-600'"
                        @click="pickedLangOverride = 'bash'"
                      >
                        Bash
                      </button>
                    </div>
                    <button
                      type="button"
                      class="rounded-lg bg-primary px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-primary-dark"
                      @click="handleCopyFix"
                    >
                      {{ copiedFix ? '已复制' : '复制替换代码' }}
                    </button>
                  </div>
                </div>

                <!-- 关联目标凭据与结构化字段选择 -->
                <div class="mt-2.5 grid gap-2 sm:grid-cols-2">
                  <label class="flex flex-col gap-1 text-[11px]">
                    <span class="font-medium text-gray-600">绑定已有凭据（可选）</span>
                    <select
                      v-if="report.available_secrets.length"
                      v-model="pickedSecretId"
                      class="rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs text-gray-800 outline-none focus:border-primary"
                    >
                      <option
                        v-for="sec in report.available_secrets"
                        :key="sec.id"
                        :value="sec.id"
                      >
                        {{ sec.secret_key }} · {{ sec.name }}{{ sec.script_allowed ? '' : '（未开脚本可用）' }}
                      </option>
                    </select>
                    <span v-else class="rounded-lg border border-dashed border-gray-300 bg-white px-2.5 py-1.5 text-[11px] text-gray-500">
                      暂无可用凭据，已使用占位标识生成模板
                    </span>
                  </label>

                  <label
                    v-if="selectedSecret && selectedSecret.value_format === 'json' && selectedSecret.fields.length"
                    class="flex flex-col gap-1 text-[11px]"
                  >
                    <span class="font-medium text-gray-600">结构化字段路径</span>
                    <select
                      v-model="pickedFieldPath"
                      class="rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 font-mono text-xs text-gray-800 outline-none focus:border-primary"
                    >
                      <option v-for="fld in selectedSecret.fields" :key="fld" :value="fld">
                        {{ fld }}
                      </option>
                    </select>
                  </label>
                </div>

                <p
                  v-if="selectedSecret && !selectedSecret.script_allowed"
                  class="mt-2 text-[11px] text-amber-700"
                >
                  提示：凭据 <code class="font-mono">{{ selectedSecret.secret_key }}</code> 尚未勾选「脚本可用」场景，请记得在凭据中心编辑开启后再运行。
                </p>

                <pre class="mt-2.5 max-h-60 overflow-auto rounded-lg bg-slate-900 p-3 font-mono text-[11px] leading-relaxed text-slate-100">{{ replacementSnippet }}</pre>
              </div>
            </div>
          </div>

          <!-- 视图 2：提取变量全景表 -->
          <div
            v-else
            class="overflow-x-auto rounded-xl border border-gray-200 bg-white"
          >
            <table class="min-w-full divide-y divide-gray-200 text-left text-xs">
              <thead class="bg-gray-50 text-[11px] font-semibold text-gray-500">
                <tr>
                  <th class="px-3 py-2.5">级别</th>
                  <th class="px-3 py-2.5">脚本位置</th>
                  <th class="px-3 py-2.5">提取变量</th>
                  <th class="px-3 py-2.5">获取方式</th>
                  <th class="px-3 py-2.5">引用凭据标识</th>
                  <th class="px-3 py-2.5">凭据中心核验</th>
                  <th class="px-3 py-2.5 text-right">操作</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-gray-100">
                <tr
                  v-for="item in filteredFindings"
                  :key="item.id"
                  class="hover:bg-gray-50/70"
                >
                  <td class="whitespace-nowrap px-3 py-2.5">
                    <span
                      class="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-bold"
                      :class="SEVERITY_META[item.severity].badgeClass"
                    >
                      {{ findingShortLabel(item) }}
                    </span>
                  </td>
                  <td class="whitespace-nowrap px-3 py-2.5 font-mono text-[11px] text-gray-600">
                    {{ item.file }}:{{ item.line }}
                  </td>
                  <td class="whitespace-nowrap px-3 py-2.5">
                    <code class="rounded bg-gray-100 px-1.5 py-0.5 font-mono text-[11px] text-gray-800">{{ item.var_name }}</code>
                  </td>
                  <td class="whitespace-nowrap px-3 py-2.5 text-[11px] text-gray-600">
                    {{ item.source_kind }}
                  </td>
                  <td class="whitespace-nowrap px-3 py-2.5 font-mono text-[11px] text-primary">
                    <template v-if="item.secret_key">
                      {{ item.secret_key }}<span v-if="item.field_path" class="text-gray-400">.{{ item.field_path }}</span>
                    </template>
                    <span v-else class="text-gray-400">—</span>
                  </td>
                  <td class="max-w-[220px] truncate px-3 py-2.5 text-[11px] text-gray-600" :title="item.center_check">
                    {{ item.center_check }}
                  </td>
                  <td class="whitespace-nowrap px-3 py-2.5 text-right">
                    <button
                      type="button"
                      class="font-semibold text-primary hover:underline"
                      @click="jumpToFinding(item)"
                    >
                      查看建议
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </template>
      </template>
    </template>
  </div>
</template>
