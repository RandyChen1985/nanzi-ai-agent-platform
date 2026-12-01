# 泛微流程取数工具 + 差旅技能

| 项 | 内容 |
| :--- | :--- |
| 日期 | 2026-12-01 |
| 状态 | 已交付（2026-12-01） |
| 相关 | [差旅技能化事件中心](./2026-12-01-travel-review-skill-event-center-design.md)、凭据中心 |

## 1. 心智

```
入站(request_id)
  → Agent 挂 travel-review-checklist
  → get_weaver_workflow_detail(request_id)   # 取数：平台工具
  → travel-review-checklist 技能             # 规则 + 语义：技能
  → 完整结论卡 → dispatch → picc 查结局
```

原则：

1. **取数（工具）**：`get_weaver_workflow_detail(request_id)` —— 所有泛微流程共用。
2. **鉴权**：凭据中心身份凭据（约定 key `oa-portal-oidc` / 绑到智能体）。
3. **规则（技能脚本）**：`travel-review-checklist/scripts/run_travel_rule_checks.py`；Agent 挂通用 `exec_command` 执行；**不**把规则做成业务工具勾选项。
4. **语义（技能）**：仅脚本返回的 `llm_check_ids`（`purpose_quality` / `reject_addressed`）。
5. **真相源**：事件 dispatch；picc 查结局。

## 2. 切割

| 停用 | 正法 |
| :--- | :--- |
| ReviewRunner 读单塞 Agent prompt | Agent 调取数工具 |
| 规则挂成 Agent 业务工具 `run_travel_rule_checks` | 规则落技能 `scripts/`，用通用 `exec_command` 执行 |
| travel 专用取数、写死 workflow=63 | 泛微通用；workflow 从详情透出 |
| 派发预跑 rule_checks 塞 prompt | prompt 只给 request_id 线索 |

ReviewRunner 仍可：触发入站、轮询、降级出卡。不可再当 Agent 数据源。  
降级：共享 weaver 取数函数 + Rule-only + `degraded`。

## 3. 工具契约

- **名**：`get_weaver_workflow_detail`
- **归属**：**系统工具管理**（`sys_api_tools`），**不是** AgentScope 运行时内置勾选硬编码项。与 `jira_search` 同口径：库表负责可见/启停/分组；Python 实现仍在平台 registry（`internal://` 占位 URL，不走 Generic HTTP）。
- **入参**：`request_id`（必填）；`secret_key`（可选，默认 `oa-portal-oidc`）
- **出参**：`{ok, detail?, error?}`；detail 含 `fields` / `approval_trail` 等
- **实现**：`app/services/ai/tools/weaver_workflow_detail_tool.py` → `weaver_gateway.fetch_detail`
- **种子**：`db-prod/V250-*.sql`、`db-prod-pg/V150-*.sql`；分组名「数据获取」


## 4. 身份凭据

1. 凭据中心：`secret_key=oa-portal-oidc`
2. 值：JSON `{"OidcAuthorization":"...","OidcAuthorizationMode":"public"}` 或纯 token
3. 场景勾选 **agent**（可兼 api_tool）
4. 绑到 `sys-agent-travel-review` 槽位 `OidcAuthorization`，或对派发用户可见后按 key 解析
5. PCC/ESB 仍用 `KSYUN_OA_*` 应用级环境变量

解析顺序：Agent 绑定槽位 → 约定 key → 联调环境兜底。

### 本地手顺（联调）

1. 确认系统配置 → **工具管理** 可见 `get_weaver_workflow_detail`（迁移 V150/V250；可启停）
2. 凭据中心建系统凭据 `oa-portal-oidc`（JSON 含 `OidcAuthorization`），场景勾选 `agent`
3. 授权全体用户；绑定消费者 `agent` / `sys-agent-travel-review` / 槽位 `header:OidcAuthorization`（`value_path=OidcAuthorization`）
4. Agent 已发布版本 tools = `get_weaver_workflow_detail` + `exec_command`；skills 含 `travel-review-checklist`
5. 冒烟：`get_weaver_workflow_detail(request_id=…)` 应 `ok=true` 且带回 `fields`；再用 `exec_command` 跑技能脚本

## 5. Agent / 技能

- skills: `travel-review-checklist`（`scripts/run_travel_rule_checks.py` + 语义项）
- tools: `get_weaver_workflow_detail`（取数）+ `exec_command`（跑技能脚本）
- 迁移：`db-prod-pg/V151-*.sql`、`db-prod/V251-*.sql`

## 6. 非目标

- 不在本切片做报销等新技能（只保证取数可复用）
- 不删 picc `review/runs` 编排
- 不把规则再挂回 Agent tools 勾选
