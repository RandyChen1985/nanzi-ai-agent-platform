import assert from 'node:assert/strict'
import {
  EMBED_DIMENSION_PRESETS,
  EMBED_MANUAL_ONLY_KEYS,
  describeEmbedModelAuth,
  hasRegistryModelAuthBinding,
  isLegacyImplicitEmbedSource,
  matchRegisteredEmbedModel,
  resolveInitialEmbedSource,
  shouldPersistEmbedSourceOnSave,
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
  {
    id: 'm-no-url',
    name: '无地址模型',
    model_id: 'custom-no-url-embed',
    provider: 'siliconflow',
    api_base_url: '',
    has_api_key: true,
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

// 3. 存量老环境：推导优先级与旧运行时一致
// 3a. 命中模型管理且模型自身已具备可用凭据/Key（旧运行时优先走模型管理），即使残留手填 Key 掩码也应落到 registry
assert.equal(hasRegistryModelAuthBinding(MODELS[0]), true)
assert.deepEqual(
  resolveInitialEmbedSource({
    storedSource: '',
    embedModelName: 'bge-m3',
    embedApiUrl: 'https://api.siliconflow.cn/v1',
    embedApiKey: 'sk-12****89',
    models: MODELS,
  }),
  { source: 'registry', matchedModelId: 'm-bge' },
)
// 3b. 命中模型管理但模型自身无凭据引用也无 API Key，而库里填了独立 Key（旧运行时实际靠手填 Key 鉴权）→ 留在 manual
assert.equal(hasRegistryModelAuthBinding(MODELS[2]), false)
assert.deepEqual(
  resolveInitialEmbedSource({
    storedSource: '',
    embedModelName: 'nomic-embed-text',
    embedApiUrl: 'http://localhost:11434/v1',
    embedApiKey: 'sk-12****89',
    models: MODELS,
  }),
  { source: 'manual', matchedModelId: 'm-ollama' },
)
// 3c. 命中模型管理且绑定了已失效凭据：运行时会直接抛 ModelCredentialError 不会回退旧 Key → 落到 registry 暴露失效阻断提示
assert.equal(hasRegistryModelAuthBinding(MODELS[1]), true)
assert.deepEqual(
  resolveInitialEmbedSource({
    storedSource: '',
    embedModelName: 'text-embedding-v3',
    embedApiUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    embedApiKey: 'sk-12****89',
    models: MODELS,
  }),
  { source: 'registry', matchedModelId: 'm-broken' },
)

// 4. 存量老环境 URL 优先级与旧运行时一致：
// 4a. 模型管理已配置 api_base_url 且具可用凭据时，旧运行时实际优先走模型地址（无视库里旧 embed_api_url）→ 归 registry
assert.deepEqual(
  resolveInitialEmbedSource({
    storedSource: '',
    embedModelName: 'bge-m3',
    embedApiUrl: 'https://private.corp.local/v1',
    embedApiKey: '',
    models: MODELS,
  }),
  { source: 'registry', matchedModelId: 'm-bge' },
)
// 4b. 模型管理未配置 api_base_url 而库里填了自定义网关 → 旧运行时实际走 embed_api_url → 留在 manual
assert.deepEqual(
  resolveInitialEmbedSource({
    storedSource: '',
    embedModelName: 'custom-no-url-embed',
    embedApiUrl: 'https://private.corp.local/v1',
    embedApiKey: '',
    models: MODELS,
  }),
  { source: 'manual', matchedModelId: 'm-no-url' },
)

// 4c. 存量 embed_model_name 为空时，后端按 bge-m3 查找模型；前端不能因此误判 manual。
const PLAIN_BGE = {
  ...MODELS[0],
  id: 'm-bge-plain',
  has_api_key: false,
  api_key_credential_id: null,
  has_credential_ref: false,
}
assert.deepEqual(
  resolveInitialEmbedSource({
    storedSource: '',
    embedModelName: '',
    embedApiUrl: 'https://api.siliconflow.cn/v1',
    embedApiKey: '',
    models: [PLAIN_BGE],
  }),
  { source: 'registry', matchedModelId: 'm-bge-plain' },
)

// 5. 存量三态保护：embed_source='' 且未切来源/未改连接三要素时，只改维度不落库 embed_source，测试连接保持兼容态
assert.equal(
  shouldPersistEmbedSourceOnSave({
    storedSource: '',
    embedSourceTouched: false,
    changedKeys: ['embed_dimensions'],
  }),
  false,
)
assert.equal(
  shouldPersistEmbedSourceOnSave({
    storedSource: '',
    embedSourceTouched: false,
    changedKeys: ['embed_api_url'],
  }),
  false,
)
assert.equal(
  shouldPersistEmbedSourceOnSave({
    storedSource: '',
    embedSourceTouched: true,
    changedKeys: ['embed_dimensions'],
  }),
  true,
)
assert.equal(
  shouldPersistEmbedSourceOnSave({
    storedSource: 'manual',
    embedSourceTouched: false,
    changedKeys: ['embed_api_url'],
  }),
  false,
)
assert.equal(
  isLegacyImplicitEmbedSource({
    storedSource: '',
    embedSourceTouched: false,
    modifiedKeys: ['embed_dimensions'],
  }),
  true,
)
assert.equal(
  isLegacyImplicitEmbedSource({
    storedSource: '',
    embedSourceTouched: false,
    modifiedKeys: ['embed_api_key'],
  }),
  false,
)
assert.equal(
  isLegacyImplicitEmbedSource({
    storedSource: 'manual',
    embedSourceTouched: false,
    modifiedKeys: [],
  }),
  false,
)

// 5. matchRegisteredEmbedModel：按 model_id / id / name 匹配
assert.equal(matchRegisteredEmbedModel(MODELS, 'bge-m3')?.id, 'm-bge')
assert.equal(matchRegisteredEmbedModel(MODELS, 'Ollama 本地向量')?.id, 'm-ollama')
assert.equal(matchRegisteredEmbedModel(MODELS, 'unknown'), null)

// 6. 鉴权状态描述：正常凭据 / 失效凭据（阻断）/ 本地免 Key / 显式 registry 无 Key（阻断）与只读 has_credential_ref
assert.equal(describeEmbedModelAuth(MODELS[0]).tone, 'ok')
assert.equal(describeEmbedModelAuth(MODELS[0]).blocked, false)
assert.equal(describeEmbedModelAuth(MODELS[1]).tone, 'err')
assert.equal(describeEmbedModelAuth(MODELS[1]).blocked, true)
assert.equal(describeEmbedModelAuth(MODELS[2]).tone, 'warn')
assert.equal(describeEmbedModelAuth(MODELS[2]).blocked, false)

const NO_KEY_CLOUD_MODEL = {
  id: 'm-openai-nokey',
  name: 'OpenAI 无 Key 模型',
  model_id: 'text-embedding-3-small',
  provider: 'openai',
  api_base_url: 'https://api.openai.com/v1',
  has_api_key: false,
}
assert.equal(describeEmbedModelAuth(NO_KEY_CLOUD_MODEL, { strict: true }).tone, 'err')
assert.equal(describeEmbedModelAuth(NO_KEY_CLOUD_MODEL, { strict: true }).blocked, true)
assert.equal(describeEmbedModelAuth(NO_KEY_CLOUD_MODEL, { strict: false }).tone, 'warn')
assert.equal(describeEmbedModelAuth(NO_KEY_CLOUD_MODEL, { strict: false }).blocked, false)

// 只读用户拿到 has_credential_ref=true 但隐藏了 api_key_credential_id 时，不误判为未配置
assert.equal(
  describeEmbedModelAuth({ ...NO_KEY_CLOUD_MODEL, has_credential_ref: true }).tone,
  'ok',
)
assert.equal(
  describeEmbedModelAuth({ ...NO_KEY_CLOUD_MODEL, has_credential_ref: true }).blocked,
  false,
)

// 7. 绑定了凭据的模型（无论 active 还是 unavailable），即使 api_base_url 为空且库里有旧 embed_api_url，均归 registry
const BROKEN_NO_URL = { ...MODELS[1], id: 'm-broken-nourl', api_base_url: '' }
assert.deepEqual(
  resolveInitialEmbedSource({
    storedSource: '',
    embedModelName: 'text-embedding-v3',
    embedApiUrl: 'https://old-gateway.example/v1',
    embedApiKey: 'sk-old',
    models: [BROKEN_NO_URL],
  }),
  { source: 'registry', matchedModelId: 'm-broken-nourl' },
)
const ACTIVE_CRED_NO_URL = { ...MODELS[0], id: 'm-active-nourl', api_base_url: '' }
assert.deepEqual(
  resolveInitialEmbedSource({
    storedSource: '',
    embedModelName: 'bge-m3',
    embedApiUrl: 'https://old-gateway.example/v1',
    embedApiKey: '',
    models: [ACTIVE_CRED_NO_URL],
  }),
  { source: 'registry', matchedModelId: 'm-active-nourl' },
)

assert.deepEqual([...EMBED_DIMENSION_PRESETS], [512, 768, 1024, 1536, 3072])
assert.equal(EMBED_MANUAL_ONLY_KEYS.has('embed_api_url'), true)
assert.equal(EMBED_MANUAL_ONLY_KEYS.has('embed_dimensions'), false)

console.log('embed_config_source: all assertions passed')
