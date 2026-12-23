# 模型管理 API Key 来源二选一 Implementation Plan

> **For agentic workers:** 按顺序执行；本轮由主代理内联实现。步骤使用 `- [ ]` 跟踪。

**Goal:** 模型编辑抽屉的 API Key 支持「手动输入 / 从凭据选择」二选一：手动路径保持现状；凭据路径只存凭据引用，运行时解析当前值；凭据失效时明确报错而不是回退。

**Architecture:** `ai_models.api_key_credential_id` 保存可空引用。新增 `app/services/ai/model_credential_resolver.py` 统一校验（系统共享 / 凭据类型 / 单值 / 启用 `model` 场景 / 未停用未过期）并解析值；模型列表/测试/发现与运行时（LLM runtime info、`get_llm_async`、Embedding、STT）都走它。前端复用 `CredentialPicker.vue`（新增可选 `item-filter` / `empty-hint`）并实现来源 tab、失效阻断、切来源确认与复制语义。

**Tech Stack:** FastAPI + SQLAlchemy 2 + Pydantic 2；Vue 3 + TS + Vite 7 + Tailwind 3。迁移必须同时给 `db-prod/`（MySQL）与 `db-prod-pg/`（PostgreSQL）各一份。

---

### Task 1: 场景常量与数据列

**Files:**
- Modify: `app/services/secrets/policy.py`（`SCENE_MODEL = "model"` + `ALL_SCENES`）
- Modify: `app/models/ai_model.py`（`api_key_credential_id = Column(String(36), nullable=True)`）
- Create: `db-prod/V239-add-ai-model-api-key-credential.sql`
- Create: `db-prod-pg/V137-add-ai-model-api-key-credential.sql`
- Modify: `frontend/src/views/AdminSecretCenter.vue`、`frontend/src/views/SecretCenter.vue`（场景 label + 创建场景清单）

- [ ] 两份迁移都可幂等重复执行：列可空、无外键、`AFTER api_key`，并建 `idx_ai_models_api_key_credential_id` 索引。
- [ ] 场景清单同时补「模型管理」：`key: 'model'`。

### Task 2: 统一的凭据校验与解析（TDD）

**Files:**
- Create: `app/services/ai/model_credential_resolver.py`
- Create: `tests/services/test_model_credential_resolver.py`

- [ ] 先写失败测试：`model_credential_issue` 覆盖可用 / 停用 / 过期 / 非系统 / 非 credential / json / 未勾场景 / 无值；`resolve_model_api_key` 覆盖「有引用走凭据、无引用走手动解密、失效抛 `ModelCredentialError`」。
- [ ] 实现：
  - `model_credential_issue(secret) -> str | None`（返回中文原因）；
  - `describe_model_credential(secret) -> dict`（`name/status/reason`，`status` 为 `active` / `unavailable`）；
  - `async resolve_model_credential_value(credential_id, *, session=None) -> str`
  - `async resolve_model_api_key(model, *, session=None) -> str | None`
- [ ] 解析顺序唯一：`api_key_credential_id` 存在就只解析凭据（失败抛错，**不回落**到手填 `api_key`）；否则 `decrypt_model_api_key(api_key)`。
- [ ] 过期判断沿用 `expires_at` + `previous_expires_at`（轮换窗口内仍可用）；解密失败也抛 `ModelCredentialError`。
- [ ] 场景校验用 `SCENE_MODEL`；不按调用者再做 SecretGrant 二次授权（模型是平台级配置，选择入口只展示当前操作者可见的凭据；原型约定「系统共享 = 全平台生效」）。
- [ ] 跑 `.venv/bin/python -m pytest tests/services/test_model_credential_resolver.py -q` → PASS。

### Task 3: 模型接口与响应

**Files:**
- Modify: `app/schemas/ai_model.py`
- Modify: `app/api/portal/endpoints/models.py`
- Create: `tests/api/portal/test_model_credential_source_api.py`（无基础设施单测，直接调 helper）

- [ ] Schema：Create/Update/Discover/TestRequest 都加 `api_key_credential_id: Optional[str]`；Response 加 `api_key_credential_id / api_key_credential_name / api_key_credential_status / api_key_credential_reason`。
- [ ] Create/Update：`api_key` 与 `api_key_credential_id` 非空同时出现 → 400；保存前用 `model_credential_issue` 校验；凭据引用成功写入时清掉 `api_key`，手填非空时清掉引用；不传的字段不动（保持 partial update 语义）。
- [ ] 保存时要求所选凭据对当前操作者可见（管理员或 `list_visible_secrets` 命中；用 `user_id` + `dept_code`）。
- [ ] list/create/update 响应带凭据元信息（批量查询 UserSecret；缺失/停用/场景不对 → reason 文案）。
- [ ] discover / test-config / test 走 `resolve_model_api_key`（`api_key_credential_id` 优先于 `model_config_id`，但 `api_key` 非空优先）；解析失败返回可读错误 / structured error。
- [ ] 测试：互斥校验、保存清除旧来源、partial update 不动来源、失效拒绝、序列化字段。

### Task 4: 运行时读取收口

**Files:**
- Modify: `app/services/ai/config.py`
- Modify: `app/core/llm/client.py`
- Modify: `app/services/ai/embedding_client.py`
- Modify: `app/services/ai/stt_service.py`
- Create: `tests/ai/test_model_credential_runtime.py`

- [ ] `resolve_runtime_model_info` → `api_key=await resolve_model_api_key(registered)`；捕获 `ModelCredentialError` 写 `credential_error` 字段并让 `AgentConfigProvider.get_configured_llm` 在退回 `llm_api_key` 前抛出。
- [ ] `get_llm_async` 仅当 kwargs 未给 api_key 时解析模型；错误不吞。
- [ ] `EmbeddingClient.embed_text` 的模型注册表分支用 resolver，`ModelCredentialError` 不再被泛 except 吞掉。
- [ ] `resolve_default_stt_model` 捕获 `ModelCredentialError` 存 `credential_error`（`ResolvedSTTModel` 默认 None）；`stt_model_config_issue` 优先返回它。
- [ ] 现有 manual key 行为保持；`RuntimeModelInfo.public_dict()` 不暴露密钥。

### Task 5: 凭据中心引用数

**Files:**
- Modify: `app/api/portal/endpoints/secrets.py`（admin_list 返回 `model_ref_count`）
- Modify: `frontend/src/views/AdminSecretCenter.vue`（类型 + 卡片/列表展示）
- 测试：`tests/frontend/test_model_credential_source_contract.py`

- [ ] 一次 group by 查询 `ai_models.api_key_credential_id` 得到每个系统凭据的模型引用数；不加进 SecretBinding 的 `binding_count`。
- [ ] 卡片/列表显示「模型引用 N」；删除确认若 `model_ref_count > 0` 提到模型会失效，不阻断。
- [ ] 未绑定时提示不把模型引用当成无消费者。

### Task 6: 前端类型 / 通用选择器扩展

**Files:**
- Modify: `frontend/src/api/model.ts`
- Modify: `frontend/src/components/secrets/CredentialPicker.vue`
- Create: `frontend/src/utils/modelCredentialSource.ts`
- Create: `tests/frontend/model_credential_source.mjs` + `tests/frontend/test_model_credential_source_contract.py`

- [ ] `AIModel` / Create / Update / Test / Discover 类型加新字段；`api_key_credential_status` 用 `'active' | 'unavailable'`。
- [ ] `CredentialPicker` 增加 `itemFilter?: (item) => boolean` 与 `emptyHint?: string`（默认行为不变）；过滤同时作用于 rows 与 counts；空态/命中计数用过滤后结果。
- [ ] 纯函数：`isModelCredentialEligible(item)`（system + credential + 单值 + allowed_scenarios 含 model + active）、`resolveApiKeySource(model)`、`credentialStatusShortLabel(model)`。
- [ ] 先写 Node assertion 测试并跑失败 → 实现 → pass。

### Task 7: ModelRegistry.vue 来源二选一

**Files:**
- Modify: `frontend/src/components/system/ModelRegistry.vue`
- 测试：同上 contract 文件

- [ ] 状态：`apiKeySource`（manual/credential）、`initialApiKeySource`、`credentialSelectedItem`；打开现有模型时 `api_key_credential_id` 决定来源；新建默认 manual；复制保留凭据引用（手填 key 仍清空）。
- [ ] 来源 tab（`role="tablist"`），手动面板保留原输入框 + eye + placeholder；凭据面板用 `CredentialPicker`（`:scene="'model'"` + `:item-filter="isModelCredentialEligible"`），附「引用，不复制密钥」说明。
- [ ] 失效凭据：红色提示（用 `api_key_credential_reason`）+「改为手动输入」；保存/测试/发现用 `ensureApiKeySourceReady()` 阻断并聚焦，凭据空 → 「请选择一条用于模型的凭据」。
- [ ] 手填 Key 已保存时切凭据：保存前二次确认（新 modal），确认后后端会自动清 `api_key`；切回手动必须重填，保存时提交 `api_key_credential_id: null`。
- [ ] 保存 payload：来源互斥；manual 留空仍按现有「去掉 api_key」语义保留旧 key；create/update 都带 `api_key_credential_id`；成功后重置/刷新。
- [ ] discover/testConfig/请求带 `api_key_credential_id`；提示文案区分两种来源，不再对凭据模式提示「系统默认密钥」。
- [ ] 列表来源徽标（来源 / 类型列下）：`手动输入` / `凭据 · 名称` / `凭据已失效`（title 带 reason）。
- [ ] 保持既有关键契约字符串（apiKeyPlaceholder / apiKeyMissing / 复制警告文案）不变或同步更新相关既有合约测试。

### Task 8: 验证

- [ ] 后端定向：`tests/services/test_model_credential_resolver.py`、`tests/api/portal/test_model_credential_source_api.py`、`tests/ai/test_model_credential_runtime.py`、`tests/ai/test_runtime_model_info.py`、`tests/services/test_stt_service.py`、`tests/ai/runtime/test_model_registry_p1.py`、`tests/ai/runtime/test_agentscope_llm_factory.py`、`tests/api/portal/test_models_scope_chat.py`、`tests/test_model_thinking_schema_contract.py`
- [ ] 前端：`tests/frontend -k "model_registry or model_credential or credential_picker"`；`node tests/frontend/model_credential_source.mjs`；`node tests/frontend/compile_vue_templates.cjs`；`cd frontend && node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b`
- [ ] 更新 `tests/CHECKLIST.md` 的原型待确认行；不执行 `./dev.sh`、不 git commit。
