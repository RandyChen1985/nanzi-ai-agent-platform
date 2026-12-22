/**
 * 模型管理 › API Key 来源二选一的纯函数。
 *
 * 界面里「手动输入 / 从凭据选择」是互斥的；这里集中放：
 * - 凭据候选过滤（只有系统共享、凭据类型、单值、启用 model 场景、启用中）；
 * - 从模型行还原当前来源；
 * - 列表来源徽标的短文案与 title。
 * 后端仍会重新校验（保存/测试/发现），前端过滤只是体验，不当作权限边界。
 */
import type { CredentialPickerItem } from './credentialPicker'

export type ModelApiKeySource = 'manual' | 'credential'

export interface ModelCredentialView {
  api_key_credential_id?: string | null
  api_key_credential_name?: string | null
  api_key_credential_status?: 'active' | 'unavailable' | null
  api_key_credential_reason?: string | null
  has_api_key?: boolean
  has_credential_ref?: boolean
}

/** 凭据中心 ›「模型管理」场景的 key，与后端 SCENE_MODEL 对齐。 */
export const MODEL_CREDENTIAL_SCENE = 'model'

/** 模型编辑页的候选过滤条件（与后端 model_credential_issue 可用口径对齐）。 */
export function isModelCredentialEligible(item: CredentialPickerItem): boolean {
  return (
    item.owner_scope === 'system' &&
    item.secret_type === 'credential' &&
    (item.value_format || 'text') === 'text' &&
    item.status === 'active' &&
    Array.isArray(item.allowed_scenarios) &&
    item.allowed_scenarios.includes(MODEL_CREDENTIAL_SCENE)
  )
}

/** 打开模型编辑抽屉时：有凭据引用就落凭据来源，否则落手动输入。 */
export function resolveApiKeySource(model: Pick<ModelCredentialView, 'api_key_credential_id'> | null | undefined): ModelApiKeySource {
  return model && String(model.api_key_credential_id || '').trim() ? 'credential' : 'manual'
}

/** 列表「来源 / 类型」下方的密钥来源短徽标。 */
export function modelApiKeySourceLabel(model: ModelCredentialView | null | undefined): string {
  if (!model) return ''
  if (String(model.api_key_credential_id || '').trim()) {
    if (model.api_key_credential_status === 'active') {
      const name = String(model.api_key_credential_name || '').trim() || '凭据'
      return `凭据 · ${name}`
    }
    return '凭据已失效'
  }
  if (model.has_credential_ref) {
    return '引用凭据'
  }
  return model.has_api_key ? '手动输入' : '未配置'
}

/** 徽标 title：失效时把后台给的原因原样带出来，列表上不用再点进抽屉才知道。 */
export function modelApiKeySourceTitle(model: ModelCredentialView | null | undefined): string {
  if (!model) return ''
  if (String(model.api_key_credential_id || '').trim()) {
    if (model.api_key_credential_status === 'active') {
      return `API Key 引用系统共享凭据「${model.api_key_credential_name || model.api_key_credential_id}」的当前值`
    }
    return `引用的凭据不可用：${model.api_key_credential_reason || '请到编辑模型重新选择'}`
  }
  if (model.has_credential_ref) {
    return 'API Key 引用系统共享凭据（当前账号无权查看凭据详情）'
  }
  return model.has_api_key ? 'API Key 为模型里手动填写的密钥（已加密保存）' : '尚未配置 API Key'
}

/** 编辑抽屉里失效凭据的引导文案；可用时返回空串。 */
export function modelCredentialIssueText(model: ModelCredentialView | null | undefined): string {
  if (!model || !String(model.api_key_credential_id || '').trim()) return ''
  if (model.api_key_credential_status === 'active') return ''
  return String(model.api_key_credential_reason || '').trim() || '所选凭据不可用，请重新选择，或改为手动输入'
}
