/**
 * 参数配置页 UI/UX 辅助纯函数：
 * - 左栏模块状态胶囊（一眼看清开启/关闭与运行模式）
 * - 跨分组非默认配置排障摘要生成
 * - 布尔开关语义文案映射
 */

export interface CategoryStatusBadge {
  text: string
  tone: 'on' | 'off' | 'mode'
}

const SANDBOX_MODE_SHORT: Record<string, string> = {
  local: '本地',
  docker: 'Docker',
  k8s: 'K8s',
  e2b: 'E2B',
  ssh: 'SSH',
}

/** 根据当前参数值计算左栏分组状态胶囊；无主开关/主模式的分组返回 null（展示参数数）。 */
export function getCategoryStatusBadge(
  cat: string,
  getValue: (key: string) => string,
): CategoryStatusBadge | null {
  if (cat === 'email') {
    const on = getValue('email_service_enabled').trim().toLowerCase() === 'true'
    return on ? { text: '已启用', tone: 'on' } : { text: '已关闭', tone: 'off' }
  }
  if (cat === 'knowledge') {
    const on = getValue('knowledge_base_enabled').trim().toLowerCase() === 'true'
    return on ? { text: '已启用', tone: 'on' } : { text: '已关闭', tone: 'off' }
  }
  if (cat === 'image') {
    const raw = getValue('image_generation_enabled').trim().toLowerCase()
    const on = raw === '1' || raw === 'true'
    return on ? { text: '已启用', tone: 'on' } : { text: '已关闭', tone: 'off' }
  }
  if (cat === 'sandbox') {
    const raw = getValue('sandbox_policy').trim().toLowerCase() || 'local'
    return { text: SANDBOX_MODE_SHORT[raw] || raw, tone: 'mode' }
  }
  if (cat === 'metadata') {
    const raw = getValue('metadata_provider').trim().toLowerCase() || 'local'
    return { text: raw === 'ragflow' ? 'RAGFlow' : '本地', tone: 'mode' }
  }
  return null
}

/** 布尔开关语义文案：替代统一写死的「允许 / 不允许」。 */
const BOOLEAN_LABEL_MAP: Record<string, { on: string; off: string }> = {
  secret_policy_allow_external_host: { on: '允许注入', off: '整类拒绝' },
  secret_policy_allow_script_env: { on: '允许读取', off: '整类拒绝' },
  image_generation_enabled: { on: '已启用', off: '已关闭' },
  knowledge_base_enabled: { on: '已启用', off: '已关闭' },
  email_service_enabled: { on: '已启用', off: '已关闭' },
  knowledge_scope_gate_enabled: { on: '开启确认', off: '直接全库检索' },
  agent_graceful_finish_enabled: { on: '开启优雅收尾', off: '达上限直接中断' },
  agent_context_compaction_enabled: { on: '开启压缩', off: '直接截断' },
  agent_context_llm_summary_enabled: { on: '开启摘要', off: '仅规则截断' },
  agentscope_inject_runtime_state: { on: '开启注入', off: '关闭注入' },
  resource_square_show_datasets: { on: '展示数据集', off: '隐藏数据集' },
  embedchat_watermark_enabled: { on: '已启用', off: '已关闭' },
  sandbox_k8s_delete_pvc_on_close: { on: '关闭时删除', off: '保留独立卷' },
}

export function getBooleanFlagLabels(key: string): { on: string; off: string } {
  return BOOLEAN_LABEL_MAP[key] || { on: '已开启', off: '已关闭' }
}

export interface NonDefaultSummaryEntry {
  categoryLabel: string
  title: string
  key: string
  currentValue: string
  defaultValue: string
  isSecret?: boolean
}

/** 生成用于排障分享的「非默认系统参数摘要」纯文本（自动脱敏密钥）。 */
export function buildNonDefaultSummaryMarkdown(entries: NonDefaultSummaryEntry[]): string {
  if (!entries.length) {
    return '# 非默认系统参数摘要（0 项）\n全站参数均与出厂默认值一致。'
  }
  const lines = entries.map((e) => {
    const cur = e.isSecret ? (e.currentValue ? '已填写（已脱敏）' : '未填写') : (e.currentValue || '空')
    return `- [${e.categoryLabel}] ${e.title} (${e.key}): ${cur}（默认: ${e.defaultValue}）`
  })
  return `# 非默认系统参数摘要（${entries.length} 项）\n${lines.join('\n')}`
}
