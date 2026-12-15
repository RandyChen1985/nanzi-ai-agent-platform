import assert from 'node:assert/strict'
import {
  filterDiscoveredModels,
  formatThinkingSummary,
  getModelSystemRoleBadges,
  inferModelType,
  modelRoleBadgeClass,
  shouldAutoFillModelType,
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


// 4. 按模型名推断类型（发现列表徽章 + 选中自动填类型）
//    断言用真实网关模型名：上游 /v1/models 不给类型，只能按名字猜
const inferCase = (id) => inferModelType(id).type
const inferMatched = (id) => inferModelType(id).matched

// 语音
assert.equal(inferCase('qwen3-asr-1.7b'), 'stt')
assert.equal(inferCase('whisper-1'), 'stt')
assert.equal(inferCase('FunAudioLLM/SenseVoiceSmall'), 'stt')
// 向量
assert.equal(inferCase('bge-m3'), 'embedding')
assert.equal(inferCase('text-embedding-3-small'), 'embedding')
assert.equal(inferCase('Qwen3-Embedding-8B'), 'embedding')
// 多模态
assert.equal(inferCase('Qwen3-VL-30B-A3B-Instruct'), 'multimodal')
assert.equal(inferCase('Qwen2.5-VL-32B-Instruct'), 'multimodal')
assert.equal(inferCase('gpt-4o'), 'multimodal')
// LLM 兜底（未命中 → 不自动填类型）
assert.equal(inferCase('DeepSeek-V3.2'), 'llm')
assert.equal(inferCase('DeepSeek-R1'), 'llm')
assert.equal(inferCase('Qwen3-32B'), 'llm')
assert.equal(inferCase('DeepSeek-R1-0528-Qwen3-8B-Instruct'), 'llm')
// 边界：常见名字不能被误伤
assert.equal(inferCase('qwen3.6-27b'), 'llm')
assert.equal(inferCase(''), 'llm')
// matched 决定「是否自动填类型」，必须准确
assert.equal(inferMatched('bge-m3'), true)
assert.equal(inferMatched('DeepSeek-V3.2'), false)
assert.equal(inferMatched('   '), false)
// 命中说明要能直接展示
assert.match(inferModelType('qwen3-asr-1.7b').reason, /asr|whisper|sensevoice/)
assert.match(inferModelType('DeepSeek-V3.2').reason, /兜底 LLM/)
// 边界：vision / omni 必须带边界，裸子串会把普通文本模型误判成多模态
assert.equal(inferCase('Qwen2.5-Omni'), 'multimodal')
assert.equal(inferCase('supervision-1'), 'llm')
assert.equal(inferCase('visionary-model'), 'llm')
assert.equal(inferCase('omniscient-7b'), 'llm')
assert.equal(inferCase('llava-v1.6'), 'multimodal')
assert.equal(inferCase('InternVL2-8B'), 'multimodal')

// 自动填类型只覆盖「不填就用不了」的类型：向量 / 语音
assert.equal(shouldAutoFillModelType(inferModelType('bge-m3')), true)
assert.equal(shouldAutoFillModelType(inferModelType('qwen3-asr-1.7b')), true)
// 多模态只标徽章不自动填：gpt-4o / claude / gemini 常被直接当对话主模型用
assert.equal(shouldAutoFillModelType(inferModelType('Qwen3-VL-30B-A3B-Instruct')), false)
assert.equal(shouldAutoFillModelType(inferModelType('gpt-4o')), false)
// 未命中规则（含兜底 LLM）一律不自动填
assert.equal(shouldAutoFillModelType(inferModelType('DeepSeek-V3.2')), false)
assert.equal(shouldAutoFillModelType(inferModelType('')), false)

// 已知局限（用户仍可在「模型类型」里手改）：rerank 会被判成向量 / 兜底 LLM
assert.equal(inferCase('bge-reranker-v2-m3'), 'embedding')
assert.equal(inferCase('rerank-v1'), 'llm')

// 5. 发现模型列表过滤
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
