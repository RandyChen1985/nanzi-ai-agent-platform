import type { AgentModelIssue } from '@/api/agent'

export interface AgentModelIssueBadge {
  label: string
  severity: 'warning' | 'error'
  tooltip: string
}

export interface ComposerModelIssueState {
  visible: boolean
  severity: 'warning' | 'error'
  blockSend: boolean
  title: string
  subtitle: string
  fallbackLabel: string
  canSwitchModel: boolean
  switchButtonLabel: string
  sendButtonTitle: string
  issue: AgentModelIssue | null
}

function resolveFallbackLabel(issue: AgentModelIssue | null | undefined): string {
  if (!issue) return ''
  const displayName = String(issue.fallback_model_name || '').trim()
  const modelId = String(issue.fallback_model_id || '').trim()
  return displayName || modelId || '系统默认模型'
}

/**
 * 聊天页智能体列表 / 下拉选项中的柔和异常徽章信息。
 * - 可自动回退系统默认模型：琥珀色「模型异常」
 * - 彻底无可用回退：红色「不可用」
 */
export function getAgentModelIssueBadge(
  issue: AgentModelIssue | null | undefined,
): AgentModelIssueBadge | null {
  if (!issue || !issue.code) return null
  const canFallback = issue.fallback_available === true
  const fallbackLabel = resolveFallbackLabel(issue)
  const detail = String(issue.message || '绑定模型不可用').trim()
  if (canFallback) {
    return {
      label: '模型异常',
      severity: 'warning',
      tooltip: `${detail}（发送时将自动回退至系统默认模型：${fallbackLabel}）`,
    }
  }
  return {
    label: '不可用',
    severity: 'error',
    tooltip: `${detail}（且当前无可用系统默认模型）`,
  }
}

/**
 * 方案 A（轻量无打断）：计算输入框上方贴合横幅与发送按钮的状态。
 *
 * 规则：
 * 1. 若用户已在当前会话手动选择了可用临时模型，则横幅自动收起，正常发送；
 * 2. 若绑定模型不可用但系统默认模型健康（fallback_available === true）：
 *    展示琥珀色横幅告知将自动回退，并允许直接发送或临时切换模型；
 * 3. 若绑定模型不可用且无可用系统默认模型：
 *    展示红色横幅，未临时切换可用模型前阻断发送，避免明知必败仍白发。
 */
export function resolveComposerModelIssueState(params: {
  issue?: AgentModelIssue | null
  selectedModel?: string | null
  availableModels?: Array<{ model_id?: string }> | null
  allowModelSwitch?: boolean
}): ComposerModelIssueState {
  const empty: ComposerModelIssueState = {
    visible: false,
    severity: 'warning',
    blockSend: false,
    title: '',
    subtitle: '',
    fallbackLabel: '',
    canSwitchModel: false,
    switchButtonLabel: '临时切换模型',
    sendButtonTitle: '发送',
    issue: null,
  }

  const models = params.availableModels || []
  const canSwitchModel = params.allowModelSwitch !== false && models.length > 0
  const overrideModel = String(params.selectedModel || '').trim()
  if (overrideModel) {
    // 只有当临时选择的模型真实存在于当前可用模型列表中时，才认为已有效覆盖并收起告警；
    // 若列表已加载但当前覆盖模型不在其中（例如旧缓存模型已被禁用/移除），后端会因显式覆盖直接报错，
    // 绝不能提示「将自动回退」，应直接阻断并引导重选。
    if (models.some((m) => m.model_id === overrideModel)) {
      return empty
    }
    if (models.length > 0) {
      const overrideTitle = `当前临时选择的模型「${overrideModel}」不可用`
      return {
        visible: true,
        severity: 'error',
        blockSend: true,
        title: overrideTitle,
        subtitle: canSwitchModel
          ? '该模型已停用或不在可用列表中，请重新选择一个可用模型后再发送。'
          : '该模型已停用或不在可用列表中，请联系管理员处理。',
        fallbackLabel: '',
        canSwitchModel,
        switchButtonLabel: '选择可用模型',
        sendButtonTitle: canSwitchModel
          ? '当前模型不可用，请重新选择可用模型'
          : '当前模型不可用，请联系管理员修复',
        issue: params.issue ?? {
          code: 'disabled',
          message: overrideTitle,
          model_name: overrideModel,
          fallback_available: false,
        },
      }
    }
  }

  const issue = params.issue
  if (!issue || !issue.code) return empty

  const canFallback = issue.fallback_available === true
  const fallbackLabel = resolveFallbackLabel(issue)
  const title = String(issue.message || '当前智能体绑定的模型不可用').trim()

  if (canFallback) {
    const isMissingBinding = issue.code === 'missing'
    const fallbackVerb = isMissingBinding ? '将使用' : '将自动回退至'
    return {
      visible: true,
      severity: 'warning',
      blockSend: false,
      title,
      subtitle: canSwitchModel
        ? `发送时${fallbackVerb}系统默认模型 ${fallbackLabel}；你也可以先临时切换模型。`
        : `发送时${fallbackVerb}系统默认模型 ${fallbackLabel}。`,
      fallbackLabel,
      canSwitchModel,
      switchButtonLabel: '临时切换模型',
      sendButtonTitle: `使用系统默认模型 ${fallbackLabel} 发送`,
      issue,
    }
  }

  return {
    visible: true,
    severity: 'error',
    blockSend: true,
    title,
    subtitle: canSwitchModel
      ? '系统默认模型同样不可用，请先临时选择一个可用模型后再发送，或联系管理员修复。'
      : '系统默认模型同样不可用，且当前没有可切换的可用模型，请联系管理员修复模型配置。',
    fallbackLabel: '',
    canSwitchModel,
    switchButtonLabel: '选择可用模型',
    sendButtonTitle: canSwitchModel
      ? '当前模型不可用，请先选择可用模型'
      : '当前模型不可用，请联系管理员修复',
    issue,
  }
}
