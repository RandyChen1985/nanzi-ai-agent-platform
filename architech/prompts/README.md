# 南孜智能体平台 · 提示词草稿库

本目录存放**运营/架构迭代用的提示词 Markdown 草稿**，便于版本对比与导入智能体管理后台。  
**运行时真相源**以代码与数据库为准：

| 类型 | 运行时位置 |
|------|------------|
| 平台全局守则 | `app/services/ai/agent_prompts.py` → `PLATFORM_GLOBAL_SYSTEM_PROMPT` |
| 编码场景守则（动态段） | `app/services/ai/agent_prompts.py` → `_PLATFORM_CODING_DISCIPLINE_SECTION` |
| Main 智能委派 / 意图 | `agent_prompts.py`、`agent_service.py`、`intent_service.py`（内置，不可 DB 配置） |
| 编排注入（技能/LTM/记忆） | `agent_prompts.py` + `agent_service.py` |
| ChatBI / 通用对话护栏 | `app/services/ai/executors/prompts.py` |
| 智能体主提示 | DB `ai_agent_versions.system_prompt` |

**流程文档**：[../design/chat/README.md](../design/chat/README.md)

---

## 当前推荐草稿（`system_agents/`）

| 智能体 | 文件 | 说明 |
|--------|------|------|
| ChatBI | [system_agents/chatbi/V8_chatbi_runner_aligned.md](system_agents/chatbi/V8_chatbi_runner_aligned.md) | 面向 DataAgentRunner 门控分工优化的 ChatBI 草稿 |
| DevOps | [system_agents/devops/system_prompt_V5.md](system_agents/devops/system_prompt_V5.md) | 当前保留的最新运维助手草稿 |
| 通用对话 | [system_agents/generl/general_chat_v2.md](system_agents/generl/general_chat_v2.md) | 通用对话 v2（目录名 `generl` 为历史拼写） |
| 知识库 | [system_agents/knowledge/knowledge_base.md](system_agents/knowledge/knowledge_base.md) | 知识库助手 |
| 元数据 | [system_agents/metadata/metadata_specialist.md](system_agents/metadata/metadata_specialist.md) | 元数据专家 |
| 元数据生成 | [meta/metadata_generator.md](meta/metadata_generator.md) | DDL/Markdown 解析 |
| 查数底线分层 | [system_agents/chatbi/data_query_guardrails.md](system_agents/chatbi/data_query_guardrails.md) | `GLOBAL_GUARDRAILS` 规则 10.1/16 与 Schema chunk 的分层约定：字段语义随 Schema 走、行为规则只留代码 |
| 编码场景守则（平台级） | [system_agents/platform/coding_discipline.md](system_agents/platform/coding_discipline.md) | 绑定 `Bash/Write/Edit` 时注入的动态段：先读后改、最小改动、改完必须真验证、git 与副作用边界、交付口径 |

## 已归档（勿再作为线上依据）

旧版 ChatBI（V2–V6）、DevOps（V2–V4）已移至 [archive/](archive/README.md)，仅作历史对照。

---

## 调优说明

1. **ChatBI**：数据集目录由平台在数据查询轮次**静默注入**——智能体 `system_prompt` 不需要写 `{dataset_menu}`，平台会把目录拼在提示词最前面（本轮已挂载数据集的会话不注入全量目录；智能体工具上的数据集绑定不参与此判断，只收窄 `get_dataset_schema`）。历史模板里的 `{dataset_menu}` 仍然原位替换、不会重复注入两份，保留即可。
2. **智能委派**：默认请求直接进入 Main，由 `sub_agent_call` / `sub_agent_batch_call` 按需委派；`RouterService` 仅兼容保留。产品说明见 `design/AGENT_ROUTING_DESIGN.md`。
3. **全局安全/工具/记忆对照**：优先改代码中的 `PLATFORM_GLOBAL_SYSTEM_PROMPT`（含 memory_search、知识库、仅调用已绑定工具等），避免在每个智能体草稿里重复冗长安全段。
4. **编码场景守则**：只在智能体绑定了 `Bash` / `Write` / `Edit` 任一工具时才注入（`_PLATFORM_CODING_CAPABLE_TOOLS`）。若某个智能体希望它在改代码时生效，需在智能体配置里绑定写文件或命令执行类工具；只绑 `Read`/`Grep`/`Glob` 不会触发，因为它改不了文件、也跑不了验证。文案与文档的一致性由 `tests/ai/test_coding_discipline_prompt.py` 双向守住。
