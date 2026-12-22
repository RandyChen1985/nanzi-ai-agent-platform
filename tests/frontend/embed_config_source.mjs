import assert from 'node:assert/strict'
import {
  EMBED_DIMENSION_PRESETS,
  EMBED_MANUAL_ONLY_KEYS,
  describeEmbedModelAuth,
  matchRegisteredEmbedModel,
  resolveInitialEmbedSource,
} from '../../frontend/src/utils/embedConfigSource.ts'

const MODELS = [
  {
    id: 'm-bge',
    name: 'BGE-M3 中文向量',
    model_id: 'bge-m3',
    provider: 'siliconflow',
    api_base_url: 'https://api.siliconflow.cn/v1/',
    has_api_key: false,
    api_key_credential_id: 'cred-1',
    api_key_credential_name: 'SILICONFLOW_KEY',
    api_key_credential_status: 'active',
  },
  {
    id: 'm-broken',
    name: '失效凭据模型',
    model_id: 'text-embedding-v3',
    provider: 'dashscope',
    api_base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    has_api_key: false,
    api_key_credential_id: 'cred-dead',
    api_key_credential_name: 'OLD_KEY',
    api_key_credential_status: 'unavailable',
    api_key_credential_reason: '凭据已停用',
  },
  {
    id: 'm-ollama',
    name: 'Ollama 本地向量',
    model_id: 'nomic-embed-text',
    provider: 'ollama',
    api_base_url: 'http://localhost:11434/v1',
    has_api_key: false,
  },
]

// 1. 显式 storedSource 优先
assert.deepEqual(
  resolveInitialEmbedSource({
    storedSource: 'registry',
    embedModelName: 'bge-m3',
    embedApiUrl: 'https://other.example/v1',
    embedApiKey: 'sk-old',
    models: MODELS,
  }),
  { source: 'registry', matchedModelId: 'm-bge' },
)
assert.deepEqual(
  resolveInitialEmbedSource({
    storedSource: 'manual',
    embedModelName: 'bge-m3',
    embedApiUrl: 'https://api.siliconflow.cn/v1',
    embedApiKey: '',
    models: MODELS,
  }),
  { source: 'manual', matchedModelId: 'm-bge' },
)

// 2. 存量老环境（storedSource 为空）：命中模型且无手填 Key 且 URL 一致（忽略末尾 /）→ 自动进 registry
assert.deepEqual(
  resolveInitialEmbedSource({
    storedSource: '',
    embedModelName: 'bge-m3',
    embedApiUrl: 'https://api.siliconflow.cn/v1',
    embedApiKey: '',
    models: MODELS,
  }),
  { source: 'registry', matchedModelId: 'm-bge' },
)

// 3. 存量老环境：有手填独立 Key（含脱敏掩码）→ 留在 manual，防止静默清空原手填 Key
assert.deepEqual(
  resolveInitialEmbedSource({
    storedSource: '',
    embedModelName: 'bge-m3',
    embedApiUrl: 'https://api.siliconflow.cn/v1',
    embedApiKey: 'sk-12****89',
    models: MODELS,
  }),
  { source: 'manual', matchedModelId: 'm-bge' },
)

// 4. 存量老环境：同名模型但填了私有网关 URL → 留在 manual
assert.deepEqual(
  resolveInitialEmbedSource({
    storedSource: '',
    embedModelName: 'bge-m3',
    embedApiUrl: 'https://private.corp.local/v1',
    embedApiKey: '',
    models: MODELS,
  }),
  { source: 'manual', matchedModelId: 'm-bge' },
)

// 5. matchRegisteredEmbedModel：按 model_id / id / name 匹配
assert.equal(matchRegisteredEmbedModel(MODELS, 'bge-m3')?.id, 'm-bge')
assert.equal(matchRegisteredEmbedModel(MODELS, 'Ollama 本地向量')?.id, 'm-ollama')
assert.equal(matchRegisteredEmbedModel(MODELS, 'unknown'), null)

// 6. 鉴权状态描述：正常凭据 / 失效凭据（阻断）/ 本地免 Key
assert.equal(describeEmbedModelAuth(MODELS[0]).tone, 'ok')
assert.equal(describeEmbedModelAuth(MODELS[0]).blocked, false)
assert.equal(describeEmbedModelAuth(MODELS[1]).tone, 'err')
assert.equal(describeEmbedModelAuth(MODELS[1]).blocked, true)
assert.equal(describeEmbedModelAuth(MODELS[2]).tone, 'warn')
assert.equal(describeEmbedModelAuth(MODELS[2]).blocked, false)

assert.deepEqual([...EMBED_DIMENSION_PRESETS], [512, 768, 1024, 1536, 3072])
assert.equal(EMBED_MANUAL_ONLY_KEYS.has('embed_api_url'), true)
assert.equal(EMBED_MANUAL_ONLY_KEYS.has('embed_dimensions'), false)

console.log('embed_config_source: all assertions passed')
