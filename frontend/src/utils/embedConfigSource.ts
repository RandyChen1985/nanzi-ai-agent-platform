/**
 * 系统配置 › AI 能力 › Embedding 向量：配置来源二选一（模型管理 / 手动填写）纯函数。
 *
 * 单独抽离为无框架依赖模块，便于直接用 node 跑行为测试并锁住存量兼容口径。
 */

export type EmbedConfigSource = 'registry' | 'manual'

export const EMBED_SOURCE_CONFIG_KEY = 'embed_source'

export const EMBED_MANUAL_ONLY_KEYS: ReadonlySet<string> = new Set([
  'embed_api_url',
  'embed_api_key',
  'embed_model_name',
])

export const EMBED_DIMENSION_PRESETS = [512, 768, 1024, 1536, 3072] as const

const KEY_OPTIONAL_PROVIDERS = new Set(['ollama', 'other'])

export interface EmbedRegistryCandidate {
  id: string
  name: string
  model_id: string
  provider: string
  api_base_url?: string | null
  has_api_key?: boolean
  api_key_credential_id?: string | null
  api_key_credential_name?: string | null
  api_key_credential_status?: 'active' | 'unavailable' | null
  api_key_credential_reason?: string | null
}

export interface EmbedSourceResolution {
  source: EmbedConfigSource
  matchedModelId: string
}

export interface EmbedModelAuthDisplay {
  tone: 'ok' | 'manual' | 'warn' | 'err'
  label: string
  blocked: boolean
}

export function normalizeEmbedUrl(url?: string | null): string {
  return String(url || '').trim().replace(/\/+$/, '')
}

export function normalizeStoredEmbedSource(raw?: string | null): EmbedConfigSource | '' {
  const val = String(raw || '').trim().toLowerCase()
  if (val === 'registry' || val === 'manual') return val
  return ''
}

export function matchRegisteredEmbedModel<T extends EmbedRegistryCandidate>(
  models: ReadonlyArray<T>,
  modelRef?: string | null,
): T | null {
  const target = String(modelRef || '').trim()
  if (!target) return null
  return (
    models.find((m) => String(m.model_id || '').trim() === target)
    || models.find((m) => String(m.id || '').trim() === target)
    || models.find((m) => String(m.name || '').trim() === target)
    || null
  )
}

/**
 * 推导初始展示的 Embedding 配置来源与预选模型：
 * 1. 库里已有显式 `embed_source`（registry / manual）时严格尊重；
 * 2. 存量老环境没有 `embed_source` 时：只有当 `embed_model_name` 精确命中模型管理里已启用的
 *    Embedding 模型、且未填写独立手填 Key、且地址为空或与模型管理地址一致时，才默认落到「从模型管理选择」；
 *    其余情况默认落在「手动填写」，确保存量手填配置不会被意外清空或覆盖。
 */
export function resolveInitialEmbedSource(input: {
  storedSource?: string | null
  embedModelName?: string | null
  embedApiUrl?: string | null
  embedApiKey?: string | null
  models: ReadonlyArray<EmbedRegistryCandidate>
}): EmbedSourceResolution {
  const stored = normalizeStoredEmbedSource(input.storedSource)
  const matched = matchRegisteredEmbedModel(input.models, input.embedModelName)

  if (stored === 'registry') {
    return { source: 'registry', matchedModelId: matched?.id || '' }
  }
  if (stored === 'manual') {
    return { source: 'manual', matchedModelId: matched?.id || '' }
  }

  const manualKeyFilled = String(input.embedApiKey || '').trim().length > 0
  if (matched && !manualKeyFilled) {
    const configuredUrl = normalizeEmbedUrl(input.embedApiUrl)
    const modelUrl = normalizeEmbedUrl(matched.api_base_url)
    if (!configuredUrl || !modelUrl || configuredUrl === modelUrl) {
      return { source: 'registry', matchedModelId: matched.id }
    }
  }
  return { source: 'manual', matchedModelId: matched?.id || '' }
}

/**
 * 描述所选模型管理 Embedding 模型的鉴权状态（用于摘要卡徽标与保存/测试门控）。
 */
export function describeEmbedModelAuth(model: EmbedRegistryCandidate): EmbedModelAuthDisplay {
  const credId = String(model.api_key_credential_id || '').trim()
  if (credId) {
    const credName = String(model.api_key_credential_name || '系统共享凭据').trim()
    if (model.api_key_credential_status === 'unavailable') {
      return {
        tone: 'err',
        label: `凭据已失效 · ${credName}`,
        blocked: true,
      }
    }
    return {
      tone: 'ok',
      label: `引用凭据 · ${credName}（自动同步）`,
      blocked: false,
    }
  }
  if (model.has_api_key) {
    return {
      tone: 'manual',
      label: '模型管理已配置 API Key（运行时自动解析）',
      blocked: false,
    }
  }
  const provider = String(model.provider || '').trim().toLowerCase()
  if (KEY_OPTIONAL_PROVIDERS.has(provider)) {
    return {
      tone: 'warn',
      label: '免 Key / 未配置密钥（本地网关可留空）',
      blocked: false,
    }
  }
  return {
    tone: 'warn',
    label: '模型管理未配置密钥（运行时可能回退系统默认 Key）',
    blocked: false,
  }
}
