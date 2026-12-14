import assert from 'node:assert/strict'
import {
  buildNonDefaultSummaryMarkdown,
  getBooleanFlagLabels,
  getCategoryStatusBadge,
} from '../../frontend/src/utils/configUxHelpers.ts'

// 1. 左栏模块状态胶囊
assert.deepEqual(
  getCategoryStatusBadge('email', (k) => (k === 'email_service_enabled' ? 'false' : '')),
  { text: '已关闭', tone: 'off' },
)
assert.deepEqual(
  getCategoryStatusBadge('email', (k) => (k === 'email_service_enabled' ? 'true' : '')),
  { text: '已启用', tone: 'on' },
)
assert.deepEqual(
  getCategoryStatusBadge('image', (k) => (k === 'image_generation_enabled' ? '1' : '0')),
  { text: '已启用', tone: 'on' },
)
assert.deepEqual(
  getCategoryStatusBadge('sandbox', (k) => (k === 'sandbox_policy' ? 'docker' : '')),
  { text: 'Docker', tone: 'mode' },
)
assert.deepEqual(
  getCategoryStatusBadge('metadata', (k) => (k === 'metadata_provider' ? 'ragflow' : '')),
  { text: 'RAGFlow', tone: 'mode' },
)
assert.equal(getCategoryStatusBadge('agent', () => ''), null)

// 2. 布尔开关语义文案
assert.deepEqual(getBooleanFlagLabels('secret_policy_allow_script_env'), {
  on: '允许读取',
  off: '整类拒绝',
})
assert.deepEqual(getBooleanFlagLabels('unknown_flag'), {
  on: '已开启',
  off: '已关闭',
})

// 3. 非默认摘要（密钥自动脱敏）
const md = buildNonDefaultSummaryMarkdown([
  {
    categoryLabel: '智能体设置',
    title: '默认温度',
    key: 'llm_temperature',
    currentValue: '0.2',
    defaultValue: '0.0',
  },
  {
    categoryLabel: '智能体设置',
    title: 'Embedding API Key',
    key: 'embed_api_key',
    currentValue: 'sk-real-secret-value',
    defaultValue: '',
    isSecret: true,
  },
])
assert.match(md, /# 非默认系统参数摘要（2 项）/)
assert.match(md, /默认温度 \(llm_temperature\): 0\.2/)
assert.match(md, /已填写（已脱敏）/)
assert.doesNotMatch(md, /sk-real-secret-value/)

console.log('ok')
