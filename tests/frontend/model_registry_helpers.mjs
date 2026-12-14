import assert from 'node:assert/strict'
import {
  filterDiscoveredModels,
  formatThinkingSummary,
  getModelSystemRoleBadges,
  modelRoleBadgeClass,
} from '../../frontend/src/utils/modelRegistryHelpers.ts'

// 1. 思考能力摘要
assert.equal(formatThinkingSummary({ type: 'embedding', thinking_enable: true }), '')
assert.equal(formatThinkingSummary({ type: 'stt', thinking_enable: true }), '')
assert.equal(formatThinkingSummary({ type: 'llm', thinking_enable: false }), '')
assert.equal(formatThinkingSummary({ type: 'llm', thinking_enable: true, thinking_only: true }), '思考·强制')
assert.equal(formatThinkingSummary({ type: 'llm', thinking_enable: true, reasoning_effort: 'high' }), '思考·高')
assert.equal(formatThinkingSummary({ type: 'llm', thinking_enable: true, reasoning_effort: null }), '思考·可切换')

// 2. 系统默认角色角标
assert.deepEqual(
  getModelSystemRoleBadges(
    { name: 'DeepSeek-V3.2', model_id: 'deepseek-chat', type: 'llm' },
    { llm: 'DeepSeek-V3.2', multimodal: 'Qwen2.5-VL', embedding: 'bge-m3' },
  ),
  [{ text: '默认对话', tone: 'primary' }],
)
assert.deepEqual(
  getModelSystemRoleBadges(
    { name: 'Qwen 视觉', model_id: 'qwen2.5-vl', type: 'multimodal' },
    { llm: 'DeepSeek-V3.2', multimodal: 'qwen2.5-vl', embedding: 'bge-m3' },
  ),
  [{ text: '识图兜底', tone: 'violet' }],
)
assert.deepEqual(
  getModelSystemRoleBadges(
    { name: 'BGE M3', model_id: 'bge-m3', type: 'embedding' },
    { llm: 'DeepSeek-V3.2', multimodal: 'qwen2.5-vl', embedding: 'bge-m3' },
  ),
  [{ text: '全局向量', tone: 'emerald' }],
)
assert.deepEqual(
  getModelSystemRoleBadges(
    { name: 'SenseVoiceSmall', model_id: 'FunAudioLLM/SenseVoiceSmall', type: 'stt' },
    { llm: 'DeepSeek-V3.2', multimodal: 'qwen2.5-vl', embedding: 'bge-m3', stt: 'FunAudioLLM/SenseVoiceSmall' },
  ),
  [{ text: '默认语音', tone: 'cyan' }],
)

// 3. 角标配色：tone 必须真的换算成不同色板，否则新角色加进来也看不出来
assert.equal(modelRoleBadgeClass('primary'), 'bg-primary/10 text-primary-dark')
assert.equal(modelRoleBadgeClass('violet'), 'bg-violet-50 text-violet-700')
assert.equal(modelRoleBadgeClass('emerald'), 'bg-emerald-50 text-emerald-700')
assert.equal(modelRoleBadgeClass('cyan'), 'bg-cyan-50 text-cyan-700')
assert.equal(modelRoleBadgeClass(undefined), 'bg-primary/10 text-primary-dark')
assert.equal(
  new Set(['primary', 'violet', 'emerald', 'cyan'].map((tone) => modelRoleBadgeClass(tone))).size,
  4,
)

// 4. 发现模型列表过滤
const discovered = [
  { name: 'DeepSeek V3', model_id: 'deepseek-chat' },
  { name: 'Qwen3 Coder', model_id: 'qwen3-coder-plus' },
]
assert.equal(filterDiscoveredModels(discovered, '').length, 2)
assert.deepEqual(
  filterDiscoveredModels(discovered, 'coder').map((x) => x.model_id),
  ['qwen3-coder-plus'],
)

console.log('ok')
