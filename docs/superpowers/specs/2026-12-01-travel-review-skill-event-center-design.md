# 差旅预审统一到「事件中心 + Agent 自治 Skill/Tools + 查结局轮询」

| 项 | 内容 |
| :--- | :--- |
| 日期 | 2026-12-01 |
| 状态 | 已交付（2026-12-01 Task1–6）；计划见 `docs/superpowers/plans/2026-12-01-travel-review-skill-event-center.md` |
| 相关 | [差旅审核 Agent](./2026-11-26-travel-review-agent-design.md)、[检查清单方案 C](./2026-11-27-travel-review-checklist-design.md)（**本切片废止「服务内硬编码规则为主路径」**） |

## 1. 目标心智模型（统一后）

```
picc → 事件中心入站
    → Agent（自决是否调 skill / tools）跑完判定
    → 结局写入事件派发（dispatch）
    → picc 查结局轮询 → 本地 ai_card / UI
```

原则：

1. **确定性规则卡归属平台技能**，挂在 `sys-agent-travel-review` 上，不在审批服务里「偷偷跑」当真路径。
2. **Agent 自治**：派发后由模型按 SKILL.md 决定调用检查工具 / 技能能力，再产出结论 JSON。
3. **事件中心是真相源**：完整 checks 落在入站事件 dispatch；查结局 `GET /api/v1/events/{id}` + 来源 Bearer 是 picc 取结果主路径。
4. 门户 `review/runs` / `review/latest` 降为编排与过渡兼容，不再替代事件中心存取结论。

## 2. 现网 picc 调用路径 vs 目标（有差异）

### 2.1 现网（分层绕）

| 步骤 | 现网实际 |
| :--- | :--- |
| 触发 | picc UI / 台账 tick → Vite → **picc `:8010`** |
| 启动 | `:8010` 对未实现路由 **反代 nanzi** → `POST …/trial-runs` 或 `POST …/review/runs`（门户鉴权 + OIDC），**不是**直接 `POST /api/v1/events/in/…` |
| 执行 | nanzi `ReviewRunner` 读 OA → 入站 `approval.travel_review` → worker 调 `sys-agent-travel-review`（**skills/tools 空**） |
| 出卡 | Agent 多只吐语义 partial → **服务端** `run_travel_rule_checks` + `merge_travel_review_card` 拼完整卡 |
| 取数 | picc 主轮询 **`GET …/review/runs/{run_id}`**，必要时 **`review/latest`**；结果写入 picc MySQL `ai_card` |
| 查结局 | 仅作**附加审计**（`SAC_TRAVEL_REVIEW_SOURCE_BEARER` + V1），**不是**展示真相源；inbox/`get_case` 在 picc 本地，不经事件中心出卡 |

### 2.2 目标（统一）

| 步骤 | 目标 |
| :--- | :--- |
| 触发 | picc 仍可经薄封装启动，但语义是 **事件入站**（拿到稳定 UUID `event_id`） |
| 执行 | 同一 Agent；挂 `travel-review-checklist`；工具只取数 `get_weaver_workflow_detail`；规则在技能内；见 [weaver 取数设计](./2026-12-01-weaver-workflow-detail-tool-design.md) |
| 存结果 | **仅**事件 dispatch / 查结局应答中的完整结论卡（服务端 merge 不再当主路径） |
| 取数 | picc **主轮询** `GET /api/v1/events/{event_id}`（来源密钥）；写 `ai_card`、渲 UI |
| 兼容 | `review/runs` 可保留为「是否还在跑」的编排信号；结论内容以查结局为准 |

**结论：picc 调用路径有实质差异**——从「门户 review 轮询 + 本地台账」迁到「事件中心查结局轮询」；触发层可暂时保留 trial 封装，但取数与能力归属必须改。

## 3. 架构组件

| 件 | 职责 |
| :--- | :--- |
| 技能 `travel-review-checklist` | 强制：先调取数工具，再按技能目录做规则 + 语义 |
| 工具 `get_weaver_workflow_detail` | 泛微通用流程取数（任意 request_id）；身份凭据 `oa-portal-oidc` |
| Agent `sys-agent-travel-review` | `skills`=该技能；`tools`=`get_weaver_workflow_detail`；prompt 只给 request_id 线索 |
| 事件中心 | 入站 → 派发 → 存 dispatch；查结局写 `ai_event_outcome_query_logs` |
| picc | 保存 `event_id`；终态/展示以查结局 JSON 映射 `ai_card`；台账 tick 同步改主取数路径 |

## 3.1 技能怎么「设计」（必须加载规范，禁止凭空想 SKILL.md）

实现本切片时 **必须先加载并遵守**：

1. 仓库 [`.agent/skills/writing-skills/SKILL.md`](../../../.agent/skills/writing-skills/SKILL.md)（技能写作 = TDD：先压测失败基线 → 再写 SKILL → 再验证合规）
2. 平台种子范例 [`app/services/ai/skill_seeds/invoice-recognition/`](../../../app/services/ai/skill_seeds/invoice-recognition/)（`SKILL.md` 强制流程 + 专用工具；可附 `references/`）

对 `travel-review-checklist` 的约束（来自上述规范，不是口头发明）：

| 项 | 要求 |
| :--- | :--- |
| 目录 | `skill_seeds/travel-review-checklist/SKILL.md`（+ 可选 `references/check-catalog.md`） |
| description | 写「何时用」触发条件；**不要**在 description 里摘要整段流程（writing-skills CSO） |
| 正文 | Overview / When to Use / **强制流程**（先取数工具，再技能规则，再语义） |
| 分工 | 取数→工具 `get_weaver_workflow_detail`；规则→技能（非 Agent 勾选业务规则工具） |
| 验证 | 按 writing-skills：无技能时的违规基线 → 挂上技能后 Agent 遵守；事件派发路径也要有契约测 |

**禁止**：只改 `travel_review.py` / Agent system_prompt、不落技能包、不跑技能写作验证，却宣称「已技能化」。

## 4. 数据流（目标）

```
picc 触发（trial 或等价入站封装）
  → 事件中心 queued/dispatched
  → Agent：get_weaver_workflow_detail(request_id) → skill 规则+语义 → 结论 JSON
  → dispatch 落库（完整 checks + headline/批注 + 汇总字段）
  → picc：Bearer 查结局 → review_content_to_routing_card → ai_card → CaseView boundary
```

失败降级（显式，非静默）：

- Agent / 工具失败时，允许 **Rule-only** 出卡并标记 `degraded=true` / `engine` 提示，写入同一事件结局；禁止无标记地假装「Agent 完整自治成功」。

## 5. 迁移与兼容

1. **nanzi**：技能种子 + Agent 新版本（skills/tools 非空）；路由 `prompt_template` 与 Agent system_prompt 对齐「先工具后语义」。
2. **废止主路径**：服务内「必跑 rule + merge partial」；保留模块仅作工具实现或降级。
3. **picc**：
   - 主轮询改为查结局；`review/runs` 仅看 status / 是否结束。
   - 已具备 Bearer 与 `record_travel_review_outcome_query` 的，升级为**取数**而不只是审计。
4. **历史数据**：旧 partial + 服务端 merge 卡只读兼容；新跑必须走技能路径。
5. **双面板**：继续 `checks→boundary`、`reasons→findings`；新卡以 checks 目录为准，reasons 不替代清单。

## 6. 非目标

- 不要求 picc 直连 nanzi 业务库。
- 不在本切片改 OA Weaver 读单协议。
- 不强制一次删光 `review/*` API（可后期再收）。

## 7. 验收

1. Agent 挂 `travel-review-checklist`；tools **仅** `get_weaver_workflow_detail`。
2. 新跑一单：先取数再技能规则；查结局 body 含完整 checks；过程有取数工具调用。
3. picc UI 清单与查结局 checks 一致；事件中心「已查结局 N 次」随 picc 轮询增加。
4. 关掉技能/工具时行为可测（失败或显式降级），而不是静默回到「服务内偷跑规则」且无标记。
5. 定向单测：技能工具、Agent 版本契约、picc 查结局取数映射；不依赖「服务 merge 必出 7+2」旧断言。

## 8. 开放问题（实现前可再钉）

1. trial-runs 是否保留为「批量入站门面」，还是 picc 改为直接调事件入站 URL + 密钥。
2. Agent 单轮 tool-call 是否够用，或事件派发需显式允许多步 tool。
3. 完整卡 schema：继续由 Agent 输出汇总字段，还是工具出 rule 后仍允许极薄平台汇总（须在卡上区分）。
