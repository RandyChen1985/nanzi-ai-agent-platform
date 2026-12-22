import assert from 'node:assert/strict'
import {
  isModelCredentialEligible,
  modelApiKeySourceLabel,
  modelApiKeySourceTitle,
  modelCredentialIssueText,
  resolveApiKeySource,
} from '../../frontend/src/utils/modelCredentialSource.ts'

const usable = {
  id: 'sec-1',
  secret_key: 'zhipu_prod',
  name: '智谱 · 生产 Key',
  secret_type: 'credential',
  category: 'AI 模型',
  status: 'active',
  allowed_scenarios: ['model'],
  value_masked: '••••',
  owner_scope: 'system',
  value_format: 'text',
}

// 1. 候选过滤：只要系统共享 + 凭据 + 单值 + model 场景 + 启用
assert.equal(isModelCredentialEligible(usable), true)
assert.equal(isModelCredentialEligible({ ...usable, owner_scope: 'user' }), false)
assert.equal(isModelCredentialEligible({ ...usable, secret_type: 'variable' }), false)
assert.equal(isModelCredentialEligible({ ...usable, value_format: 'json' }), false)
assert.equal(isModelCredentialEligible({ ...usable, status: 'disabled' }), false)
assert.equal(isModelCredentialEligible({ ...usable, allowed_scenarios: ['mcp'] }), false)
assert.equal(isModelCredentialEligible({ ...usable, allowed_scenarios: undefined }), false)

// 2. 打开抽屉时还原来源
assert.equal(resolveApiKeySource({ api_key_credential_id: 'sec-1' }), 'credential')
assert.equal(resolveApiKeySource({ api_key_credential_id: '  ' }), 'manual')
assert.equal(resolveApiKeySource({}), 'manual')
assert.equal(resolveApiKeySource(null), 'manual')

// 3. 列表徽标：手动 / 凭据 · 名称 / 凭据已失效 / 只读引用凭据 / 未配置
assert.equal(modelApiKeySourceLabel({ has_api_key: true }), '手动输入')
assert.equal(modelApiKeySourceLabel({ has_api_key: false }), '未配置')
assert.equal(modelApiKeySourceLabel({ has_api_key: false, has_credential_ref: true }), '引用凭据')
assert.equal(
  modelApiKeySourceTitle({ has_api_key: false, has_credential_ref: true }),
  'API Key 引用系统共享凭据（当前账号无权查看凭据详情）',
)
assert.equal(
  modelApiKeySourceLabel({
    api_key_credential_id: 'sec-1',
    api_key_credential_name: '智谱 · 生产 Key',
    api_key_credential_status: 'active',
  }),
  '凭据 · 智谱 · 生产 Key',
)
assert.equal(
  modelApiKeySourceLabel({
    api_key_credential_id: 'sec-1',
    api_key_credential_name: '旧 Key',
    api_key_credential_status: 'unavailable',
  }),
  '凭据已失效',
)
// 有引用但后台没给状态时，不能误报成 active
assert.equal(
  modelApiKeySourceLabel({ api_key_credential_id: 'sec-1', api_key_credential_name: '旧 Key' }),
  '凭据已失效',
)

// 4. title 要把后端原因原样带出来
const unavailable = {
  api_key_credential_id: 'sec-1',
  api_key_credential_status: 'unavailable',
  api_key_credential_reason: '已停用',
}
assert.equal(modelApiKeySourceTitle(unavailable), '引用的凭据不可用：已停用')
assert.equal(
  modelApiKeySourceTitle({ api_key_credential_id: 'sec-1', api_key_credential_status: 'active', api_key_credential_name: 'A' }),
  'API Key 引用系统共享凭据「A」的当前值',
)
assert.equal(modelApiKeySourceTitle({ has_api_key: true }), 'API Key 为模型里手动填写的密钥（已加密保存）')
assert.equal(modelApiKeySourceTitle({ has_api_key: false }), '尚未配置 API Key')

// 5. 失效原因文案
assert.equal(modelCredentialIssueText(unavailable), '已停用')
assert.equal(modelCredentialIssueText({ api_key_credential_id: 'sec-1', api_key_credential_status: 'active' }), '')
assert.equal(modelCredentialIssueText({ has_api_key: true }), '')
assert.equal(
  modelCredentialIssueText({ api_key_credential_id: 'sec-1', api_key_credential_status: 'unavailable' }),
  '所选凭据不可用，请重新选择，或改为手动输入',
)

console.log('model_credential_source: all assertions passed')
