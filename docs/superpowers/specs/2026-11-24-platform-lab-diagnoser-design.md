# 平台能力验收台 · 专用诊断 Agent 设计

日期：2026-11-24  
状态：方案 A 已落地首版（种子 Agent + tools + Lab 改绑 + 内部读日志）  
关联：`2026-11-24-platform-lab-design.md`、Lab 前端 `MoziApp/platform-lab`

## 1. 问题

Lab 失败诊断当前默认打 `main` Agent：走通用对话 / 知识库召回，耗时长（实测 >90s 触发前端超时），且不会主动查 Lab 调用日志或平台审计，结论飘、不可复现。

目标：在**主平台**落地专用诊断能力——**系统 Agent + system tools + Skill**；由 Agent **自行决定**是否查 Lab 日志、平台审计/执行痕迹、契约摘要，再给出结构化结论。Lab 只换 `agent_id` 与提示契约，本地可判定错误仍短路。

## 2. 非目标

- 不替代完整对话工作台；不重做 SSE 聊天 UI。
- 不自动改开放安全 / 轮换密钥 / 写生产配置；结论均为建议，需人工确认。
- 不把通用 `main` 绑死知识库当「假诊断」。
- 首版不做多 Agent 委派链（diagnoser 不再 delegate 给 main）。

## 3. 架构

```text
Lab UI「AI 分析」
  │  本地短路：missing_source_secret / missing_source_key / gap / 401
  ▼（需模型时）
POST /api/v1/chat/agents/platform-lab-diagnoser/chat
  stream=false · enable_multi_agent=false · knowledge_dataset_ids=[]
  │
  ▼
系统 Agent platform-lab-diagnoser
  · Skill：platform-lab-diagnose（工作流说明）
  · Tools（按需）：
      lab_call_logs_search
      platform_audit_search
      app_executions_lookup
      lab_contract_lookup
  │
  ▼
结构化 JSON 结论 → Lab parseRepairSuggestion → 抽屉展示
```

**默认配置**

| 项 | 值 |
|---|---|
| `agent_id` | `platform-lab-diagnoser` |
| 模型 | 平台默认（与环境一致，不单独绑知识库） |
| Lab 超时 | 180s（诊断可含 1～N 次 tool call） |
| 输出 | 单 JSON：`diagnosis` / `pathParams` / `body` / `canRetry` / 可选 `evidence[]` |

## 4. 组件

### 4.1 系统 Agent（种子）

- **ID**：`platform-lab-diagnoser`
- **类型**：系统级（种子写入 DB 或启动时 ensure；本地可直接 chat；若环境强制发布流，则补「发布为系统可用」步骤）
- **系统提示要点**：
  - 只做验收失败诊断与修正入参建议；
  - 需要事实时先调 tools，禁止臆造 HTTP 状态或密钥；
  - 缺密钥/权限时 `canRetry=false` 并写清去哪配；
  - 最终只输出一个 JSON（可先有极短 tool 轨迹，对 Lab 侧仍以 extract 后的 JSON 为准）。

### 4.2 System Tools

| Tool | 数据源 | 能力 |
|---|---|---|
| `lab_call_logs_search` | Lab API `GET /lab-api/call-logs`（HTTP，默认 `http://127.0.0.1:5175`，可用 env `PLATFORM_LAB_API_BASE`） | 按 user/cell/ok/时间窗查最近失败；返回裁剪后的 request/response |
| `platform_audit_search` | 主平台审计服务（现有 admin audit / app-center audit 读路径） | 按 app_id / 时间 / 关键字查相关审计 |
| `app_executions_lookup` | `GET` 应用 executions / 单条 outcome 已有服务 | 按 `app_id` + 可选 `execution_id` 查执行痕迹 |
| `lab_contract_lookup` | 打包进平台的 Lab 契约摘要（由 catalog/IO 生成的静态 JSON 或短 API） | 返回某 `cell_id` 的 path/auth/errors/示例 |

实现约束：

- 注册为 **system / static** 工具，仅挂在 diagnoser（或显式 allowlist），避免污染普通用户 Agent。
- 所有返回做长度裁剪（单字段 ≤2KB，列表 ≤20 条）。
- `lab_call_logs_search`：**不直连 Lab MySQL**；走 Lab HTTP，避免主平台持有 Lab DB 账号。Lab API 需增加「服务间」或管理员可读范围（见 §5）。
- 工具失败返回结构化错误给模型，不抛垮整轮 chat。

### 4.3 Skill

- **名称**：`platform-lab-diagnose`（公共技能目录或系统技能种子）
- **内容**：何时先 `lab_contract_lookup`、何时查日志/审计/executions、如何写 `evidence`、JSON schema、禁止编密钥。
- Agent 配置启用该 skill；不依赖 RAGFlow dataset。

### 4.4 Lab 前端

- 默认 `ctx.agentId` / 诊断调用改为 `platform-lab-diagnoser`（可 env `VITE_LAB_DIAGNOSER_AGENT_ID` 覆盖）。
- 继续：`localRepairSuggestion` 短路；短 prompt；`knowledge_dataset_ids: []`。
- UI 展示 `agent=platform-lab-diagnoser`；若有 `evidence` 可折叠展示（次要）。

## 5. Lab 日志读取鉴权

首版推荐：

1. Lab `server` 增加内部查询口或扩展现有 `GET /lab-api/call-logs`：支持 `X-Lab-Internal-Token`（env 双边共享）时按 `user_id` 或 `all` 查询（默认仍 Cookie 用户隔离）。
2. 主平台 tool 使用该 token + 当前诊断用户 id（从 chat 会话透传）只读本人日志；管理员会话可查更宽（可选，首版可仅本人）。

若内部 token 未配置：tool 返回「Lab API 未配置」，Agent 退化为仅契约 + 本次失败响应诊断。

## 6. 数据流（成功路径）

1. 用户试跑失败 → 点「分析失败原因」。
2. 非本地短路 → Lab `askAgentText('platform-lab-diagnoser', prompt)`。
3. Agent 读 Skill → 可能调用 contract / logs / audit / executions（顺序自定）。
4. 产出 JSON → Lab 解析 → 展示诊断与建议入参。

## 7. 错误处理

| 情况 | 行为 |
|---|---|
| 本地缺密钥等 | 不调 Agent |
| Lab API 不可达 | tool 报错；Agent 仍可基于本次响应给结论 |
| Agent 超时 | Lab 展示超时文案；可提示缩短上下文后重试 |
| 非 JSON 回复 | 现有 `parseRepairSuggestion` 降级为 prose diagnosis，`canRetry=false` |
| 401 | 不调 Agent，提示登录 |

## 8. 测试

- 单元：各 tool 入参校验与裁剪；Skill 文件存在；Lab 默认 agent_id；`localRepairSuggestion` 仍优先。
- 契约：前端不再默认写死 `main` 作为唯一诊断 Agent（允许 env 覆盖）。
- 集成（有环境时）：对一次真实失败调用 diagnoser，断言响应含 `diagnosis` 且曾出现 tool span（可查 trace / process_timeline）。

## 9. 交付切片

1. **Tools + Skill 骨架**（可 mock 数据）挂到临时/种子 Agent。  
2. **种子 Agent `platform-lab-diagnoser`** + Lab 改绑。  
3. **Lab HTTP 鉴权读日志** + `lab_call_logs_search` 接通。  
4. **audit / executions** 接通真实读路径。  
5. **契约 lookup**（静态摘要生成进平台包或小 API）。

## 10. 待你确认的环境默认（无异议即按此做）

- Lab API：`http://127.0.0.1:5175`，内部 token 名 `LAB_INTERNAL_TOKEN` / `PLATFORM_LAB_INTERNAL_TOKEN` 同值。  
- 模型：平台默认。  
- 系统 Agent：种子 ensure 即可用；若贵司强制审核流，实现后补发布步骤说明。
