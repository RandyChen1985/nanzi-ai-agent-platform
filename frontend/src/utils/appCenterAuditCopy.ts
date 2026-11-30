/**
 * 应用中心审计文案：给管理员看的一句话，不用暴露 action 码。
 */

const LISTING_LABEL: Record<string, string> = {
  draft: '草稿',
  published: '已上架',
  unpublished: '已下架',
}

export type AppCenterAuditCopyInput = {
  action: string
  appId: string
  appName?: string | null
  detail?: Record<string, unknown> | null
  statusCode?: number | null
}

function displayName(appId: string, appName?: string | null): string {
  const name = String(appName || '').trim()
  return name || String(appId || '').trim() || '未知应用'
}

function listingLabel(value: unknown): string {
  const key = String(value ?? '')
  return LISTING_LABEL[key] || key || '未知状态'
}

function isTruthy(value: unknown): boolean {
  return value === true || value === 'true' || value === 1 || value === '1'
}

/** 生成「谁对哪个应用做了什么」的中文一句。 */
export function formatAppCenterAuditLine(input: AppCenterAuditCopyInput): string {
  const action = String(input.action || '').trim()
  const name = displayName(input.appId, input.appName)
  const detail = (input.detail || {}) as Record<string, unknown>
  const failed = typeof input.statusCode === 'number' && input.statusCode >= 400
  const fail = failed ? '（未成功）' : ''

  switch (action) {
    case 'open_security': {
      const op = String(detail.op || '')
      if (op === 'rotate') return `轮换了「${name}」的开放凭证${fail}`
      return `更新了「${name}」的开放安全设置${fail}`
    }
    case 'listing':
      return `将「${name}」改为${listingLabel(detail.after)}${fail}`
    case 'runtime':
      return `${isTruthy(detail.after) ? '启用' : '停用'}了「${name}」的运行${fail}`
    case 'binding': {
      const after = detail.after
      if (after == null || after === '') return `解绑了「${name}」的分析能力${fail}`
      return `为「${name}」绑定了分析能力${fail}`
    }
    case 'review': {
      const after = listingLabel(detail.after)
      if (detail.after != null && detail.after !== '') {
        return `审核「${name}」：${after}${fail}`
      }
      return `审核了「${name}」${fail}`
    }
    case 'create':
      return `登记了应用「${name}」${fail}`
    case 'meta':
      return `更新了「${name}」的基本信息${fail}`
    case 'publish_submit':
      return `「${name}」已提交上架审核${fail}`
    default:
      return `调整了「${name}」的配置${fail}`
  }
}
