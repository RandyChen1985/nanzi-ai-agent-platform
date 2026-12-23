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
  has_credential_ref?: boolean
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
 * 判断模型管理里的 Embedding 模型是否自身绑定了鉴权配置（凭据引用或手填 API Key）。
 * 存量环境（embed_source=''）下，只要模型绑定了凭据引用（即使凭据已失效 `unavailable`）
 * 或配置了 API Key，运行时就会走模型管理解析（凭据失效直接抛 ModelCredentialError，
 * 绝不回退旧 `embed_api_key`）；仅当模型既无凭据引用也无 API Key 时才会回退读取手填 Key。
 */
export function hasRegistryModelAuthBinding(model: EmbedRegistryCandidate): boolean {
  const credId = String(model.api_key_credential_id || '').trim()
  if (credId || model.has_credential_ref) {
    return true
  }
  return Boolean(model.has_api_key)
}

/**
 * 推导初始展示的 Embedding 配置来源与预选模型：
 * 1. 库里已有显式 `embed_source`（registry / manual）时严格尊重；
 * 2. 存量老环境没有 `embed_source` 时，推导优先级与旧运行时保持严格一致：
 *    旧运行时命中活跃模型管理记录后，URL 优先级为 `registered.api_base_url || fallback_url`，
 *    Key 优先级为 `resolve_model_api_key(registered) || fallback_key`（凭据失效直接报错，不回退）。
 *    因此命中活跃模型且满足：
 *    - URL 由模型管理接管（模型本身配置了 `api_base_url`，或库里未填 `embed_api_url`）；
 *    - 鉴权由模型管理接管（模型绑定了凭据引用或 API Key，或库里未填 `embed_api_key`）
 *    时展示在 `registry`（凭据失效时界面直接暴露红色阻断告警）；
 *    其余（模型缺地址而靠自定义 `embed_api_url`、或模型无鉴权绑定而靠手填 `embed_api_key`）
 *    展示在 `manual`（保持三态「未指定」，不自动落库覆盖）。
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

  // 后端 legacy 分支未显式配置 embed_model_name 时按 bge-m3 查找；
  // 前端必须复用同一默认名，否则会把本可由模型管理接管的配置误判成 manual。
  const legacyMatched = matchRegisteredEmbedModel(
    input.models,
    String(input.embedModelName || '').trim() || 'bge-m3',
  )
  const manualKeyFilled = String(input.embedApiKey || '').trim().length > 0
  if (legacyMatched) {
    // 命中绑定了凭据引用（无论 active 或 unavailable）的模型时，无论其是否单独配置 api_base_url，
    // 运行时都会使用该凭据（失效时直接抛 ModelCredentialError）；必须归到 registry 清晰展示凭据状态。
    const hasCredentialBinding =
      Boolean(String(legacyMatched.api_key_credential_id || '').trim())
      || Boolean(legacyMatched.has_credential_ref)
    if (hasCredentialBinding) {
      return { source: 'registry', matchedModelId: legacyMatched.id }
    }
    const configuredUrl = normalizeEmbedUrl(input.embedApiUrl)
    const modelUrl = normalizeEmbedUrl(legacyMatched.api_base_url)
    const urlControlledByRegistry = Boolean(modelUrl) || !configuredUrl
    const keyControlledByRegistry = hasRegistryModelAuthBinding(legacyMatched) || !manualKeyFilled
    if (urlControlledByRegistry && keyControlledByRegistry) {
      return { source: 'registry', matchedModelId: legacyMatched.id }
    }
  }
  return { source: 'manual', matchedModelId: legacyMatched?.id || '' }
}

/**
 * 判断当前是否仍处于「存量未显式指定来源（embed_source=''）」且用户未改动来源或连接三要素的状态。
 * 在此状态下：
 * - 只改 `embed_dimensions`（或采纳实测维度）保存时，不得把 `embed_source` 固化为 `manual`；
 * - 直接点「测试 Embedding 连接」时，应沿用 `embed_source=''` 让后端保持 `embed_* -> llm_*` 兼容回退。
 */
export function isLegacyImplicitEmbedSource(input: {
  storedSource?: string | null
  embedSourceTouched: boolean
  modifiedKeys: ReadonlyArray<string>
}): boolean {
  if (normalizeStoredEmbedSource(input.storedSource)) return false
  if (input.embedSourceTouched) return false
  return !input.modifiedKeys.some(
    (k) => k === EMBED_SOURCE_CONFIG_KEY || EMBED_MANUAL_ONLY_KEYS.has(k),
  )
}

/**
 * 保存系统配置时，决定是否应把原本为空串的 `embed_source` 显式固化落库：
 * 只有用户明确点选过来源 tab 才落库。仅修改连接三要素或向量维度不得替用户
 * 把存量的混合来源拍平为 manual/registry，否则会静默改变真实运行配置。
 */
export function shouldPersistEmbedSourceOnSave(input: {
  storedSource?: string | null
  embedSourceTouched: boolean
  changedKeys: ReadonlyArray<string>
}): boolean {
  if (normalizeStoredEmbedSource(input.storedSource)) return false
  return input.embedSourceTouched
}

/**
 * 描述所选模型管理 Embedding 模型的鉴权状态（用于摘要卡徽标与保存/测试门控）。
 *
 * ``strict=true``（默认，对应显式选择「从模型管理选择」）：非免 Key 供应商且未配置密钥/凭据时
 * 直接阻断（``blocked: true``），与运行时 ``embed_source='registry'`` 必报未配置保持一致；
 * ``strict=false``（存量 ``embed_source=''`` 隐式态）：保持告警不阻断，允许沿用历史 ``llm_*`` 回退。
 */
export function describeEmbedModelAuth(
  model: EmbedRegistryCandidate,
  options?: { strict?: boolean },
): EmbedModelAuthDisplay {
  const strict = options?.strict !== false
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
  if (model.has_credential_ref) {
    return {
      tone: 'ok',
      label: '模型管理已引用系统凭据（运行时自动解析）',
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
  if (strict) {
    return {
      tone: 'err',
      label: '模型管理未配置密钥（请先补充 API Key 或凭据）',
      blocked: true,
    }
  }
  return {
    tone: 'warn',
    label: '模型管理未配置密钥（存量模式将回退系统默认 Key）',
    blocked: false,
  }
}
