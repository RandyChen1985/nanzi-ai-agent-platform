# 差旅预审检查清单 · 混合判定设计（方案 C）

| 项 | 内容 |
| --- | --- |
| 状态 | **已定口径**（可实施） |
| 日期 | 2026-11-27 |
| 范围 | 出差申请 `workflowId=63`；`oa-test`；不自动 submit |
| 相关 | [差旅审核 Agent](./2026-11-26-travel-review-agent-design.md)、[每待办一次](./2026-11-26-travel-review-once-per-todo-design.md) |
| 样本 | 2026-11-27 实拉：待办 50、标题含「出差」候选 17；详情 8 单中**真出差字段齐全 3 单**（`2107180` / `2126163` / `2131132`），其余多为「职场门禁」混入 |

## 0. 为什么必须加深（相对上一刀）

上一刀只把「链路跑通 + 薄提示词出 JSON」做成了壳，问题有三：

1. **证据链反了**：人要先看「查了什么」，不是先看一句 headline。  
2. **规则引擎读错详情形态**：线上详情是 `fields` + `approval_trail`，旧规则读 `field_values` + `approval_values` → 实单上规则几乎空转。  
3. **待办标题不可信**：名称带「出差」的未必是出差单（门禁单也有「是否来自金山云出差申请」），必须用**字段指纹**识别。

因此本设计把预审改成：**固定清单 → 分引擎判定 → 代码汇总 → 同一份 checks 喂 UI 与队列**。

## 1. 目标与成功标准

1. 每单输出完整 `checks[]`（每项 `pass|warn|fail|skip` + `note` + `engine`）。  
2. 审批人在 picc 决策区能回答：「系统查了哪些？哪些过了？哪些要我盯？」  
3. 队列（decide/confirm/auto）由**同一份** checks/decision 推导，无第二套私有口径。  
4. 确定性检查不依赖模型是否调工具；模型只负责指定语义项与人话。

## 2. 已定决策

| 决策 | 选择 |
| --- | --- |
| 架构 | **C 混合**：Rule 硬事实 → LLM 指定语义 → 代码汇总 |
| 读者 | **两者都要**：UI + 队列 |
| 目录 | **固定 9 项**；LLM 不得增删 id |
| 主从关系 | **Rule 永远先跑且必留痕**；Agent 是 enrichment，不是唯一真相源 |
| 与旧「Agent 主 / 规则 fallback」 | **废止该主从**：即使 Agent 失败，只要 Rule 跑完即可出卡（语义项 skip/warn） |
| Skill | 规则可封装为 Skill 供调试；**生产主路径不调用「等模型调 Skill」** |
| 自动 submit | 不做 |

## 3. 详情归一化（实现前提）

### 3.1 输入形态

| 来源 | 字段 | 轨迹 | 附件 |
| --- | --- | --- | --- |
| 现行 Portal 客户端 | `fields: dict[str, Any]` | `approval_trail: list[dict]` | `attachments: list` |
| 旧 fixture / 规则 | `field_values` | `approval_values`（中文键：操作类型/签字意见…） | `附件` 字符串 |

归一化输出 `TravelDetailView`：

```text
request_id, workflow_id, node_id, flow_name, status_label,
fields: dict[str, Any],          # 键为中文表单名；值已做空白清洗
trail: list[TrailRow],           # status/approver_name/node_name/comment/acted_at
attachments: list
is_travel_form: bool             # 字段指纹，见下
```

空白清洗：`strip`、把 `\xa0` / `&nbsp;` / HTML 实体去干净（样本商机编号、城市名常见）。

### 3.2 是否出差单（字段指纹）

`is_travel_form = True` 当且仅当同时满足：

- `fields` 中存在键「出差说明」**或**「出差明细」；  
- 且不把「仅有『是否来自金山云出差申请』」的门禁单当成出差单。

`form_is_travel`：指纹为真 → `pass`；否则 → `fail`（本 Agent 应跳过预审主路径，见 §5.3）。

### 3.3 轨迹归一

| 新键 | 旧中文键 |
| --- | --- |
| `status` | `操作类型` |
| `approver_name` | `操作人员` |
| `node_name` | `节点名称` |
| `comment` | `签字意见` |
| `acted_at` | `操作时间` |
| `node_id` | `节点ID` |

退回类：`status ∈ {退回, 驳回, 强制收回}`。

## 4. 检查目录（钉死）

| id | 标题 | 引擎 | 严重度 | 触发 | pass | warn | fail | skip |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `form_is_travel` | 是否出差单 | rule | hard | 总是 | 指纹真 | — | 指纹假 | — |
| `prior_reject` | 历史退回/驳回 | rule | hard | 总是 | 无退回类 | — | 有退回类（note 列最近一条意见） | — |
| `purpose_present` | 出差说明非空 | rule | hard | 出差单 | 非空 | — | 空 | 非出差 |
| `purpose_quality` | 事由是否说清 | llm | soft | 出差单且 purpose 非空 | 模型认为充分 | 过短/空泛 | —（软项一般不 fail） | 无事由或非出差 |
| `itinerary_present` | 出差明细齐全 | rule | hard | 出差单 | ≥1 行且每行有交通/起止/开始日期 | 有行但缺列 | 无行或非 list | 非出差 |
| `date_consistency` | 天数与起止一致 | rule | soft | 出差单且日期可解析 | 天数≈跨度且明细不越界 | 不一致或越界 | — | 缺日期 |
| `project_meta` | 项目出差元数据 | rule | hard* | `是否项目出差=是` | 商机编号/名称/项目类型任一非空 | — | 全空 | 非「是」 |
| `attachment_hint` | 附件提示 | rule | soft | 出差单 | 有附件字段或 attachments | 皆空 | — | 非出差 |
| `reject_addressed` | 退回是否已回应 | llm | hard* | `prior_reject=fail` | 模型认为已回应 | 含糊 | 明显未回应 | 无退回 |

天数一致：`span_days = (最终返回日期 - 出发日期).days + 1`，与 `float(出差天数)` 差的绝对值 ≤ 0.5 视为一致。

## 5. 执行链路（加深版）

```text
fetch_detail
  → normalize_travel_detail
  → if not is_travel_form: 标记 skip_travel_review（不入出差 Agent 主路径）
  → rule_checks = run_travel_rule_checks(view)   # 同步、可单测
  → agent_input = {
        detail_digest,          # 关键字段摘要，非整包 dump
        rule_checks,            # 已判定结果，只读
        llm_check_ids           # ["purpose_quality", "reject_addressed"?]
     }
  → agent_partial = run_agent(...)  # 只允许输出语义项 + headline/comment
  → card = merge_travel_review_card(view, rule_checks, agent_partial)
  → persist review_content / dispatch.summary
```

### 5.1 为何 Rule 必须在 Agent 之前、且在平台侧

- 日期算术、空值、轨迹枚举：**模型会漂**；平台函数可回归。  
- 把 rule 结果放进 prompt，等于给模型「已查事实」，减少幻觉改写。  
- merge 时 **rule hard 结果不可被 agent JSON 覆盖**（同 id 冲突以 rule 为准）。

### 5.2 Agent 输出契约（只许这些键）

```json
{
  "checks": [
    {"id": "purpose_quality", "result": "warn", "note": "…"},
    {"id": "reject_addressed", "result": "fail", "note": "…"}
  ],
  "headline": "…",
  "suggested_comment": "…"
}
```

- 其它 id 出现 → **忽略**。  
- 缺语义项 → 该项 `skip` 或 `warn` + note「模型未给出」。  
- 允许外层仍包一层完整 v0.1；merge 时只抽取上述字段。

### 5.3 Agent 失败

| 情况 | 行为 |
| --- | --- |
| 超时 / 非 JSON / 校验失败 | 保留全部 rule checks；语义项 `warn`+「模型未给出」；代码汇总出卡；run **succeeded** |
| 非出差单 | 不调用出差 Agent；或出卡仅 `form_is_travel=fail` 且 decision 不进出差队列逻辑 |

> 与旧 `TRAVEL_REVIEW_RULES_FALLBACK`：本切片后 Rule **始终执行**；该环境变量可保留为「Agent 全挂时是否仍写卡」的兼容开关，默认视为开启「rule-only 可成功」。

### 5.4 喂给模型的详情摘要（防噪声）

只摘：

- 标题、申请人、部门、是否项目出差、商机三件套  
- 出差说明、起止日期、天数、城市、明细行摘要  
- 附件有无  
- 轨迹中退回/驳回行（全文）+ 当前节点  
- **已完成的 rule checks 表**

不整包塞门禁字段、身份证空列等。

## 6. 汇总算法（纯函数）

输入：`checks[]`（已 merge）。令：

- `hard_fails` = result=fail 且该项严重度为 hard（含条件 hard 已触发）  
- `soft_warns` = result=warn  
- `has_unresolved_reject` = `prior_reject=fail` 且 `reject_addressed` ∈ {fail, warn, skip}

```text
if form_is_travel == fail:
    decision = reject_suggest; action = return; risk = red; conf = high
    # 或上层直接 skip，不进出差队列
elif has_unresolved_reject:
    decision = challenge; action = reject; risk = yellow; conf = medium
elif hard_fails:
    decision = reject_suggest; action = return; risk = red; conf = high
elif soft_warns:
    decision = pass; action = approve; risk = yellow; conf = medium
else:
    decision = pass; action = approve; risk = green; conf = high
```

- `reasons` ← 所有 fail/warn 的 `{code:id, text:note, evidence}`  
- `headline` / `suggested_comment`：优先用 Agent；缺省则模板生成（退回意见原文必须进批注草稿）  
- `field_checks`（兼容）：由 checks 映射 `field/title → value 可空, result, note`

## 7. 队列映射（修正旧逻辑）

旧 `map_travel_card_to_queue`：任意 `reasons` 非空 → confirm。  
新清单下 fail 也会进 reasons，会导致**红单进 confirm** —— 必须改。

新规则（与 §6 对齐）：

| 条件 | 队列 |
| --- | --- |
| `decision ∈ {challenge, reject_suggest}` 或 risk=red 或存在 hard fail | **decide** |
| `decision=pass` 且 risk=yellow（仅 soft warn） | **confirm** |
| `decision=pass` 且 risk=green | **auto** |
| 已办结 | **done** |

`confidence` **不再**单独把单子打进 decide（避免「模型谦虚 low」误伤）；仅排序。

`travel_card_list_fields` 增加：`checks_summary`（如 `2 fail · 1 warn · 5 pass`）供列表一瞥。

## 8. picc / 人侧

决策区默认：

1. 总览：headline + risk 色 + 建议动作  
2. **检查清单**：按目录顺序；✓ pass / ⚠ warn / ✗ fail / — skip；展示 note；可标 `engine` 小字（规则/AI）  
3. 建议批注可编辑后 submit  

列表：用 `checks_summary` + badge，不假绿灯。

## 9. 与现网文件的改造点

| 文件 | 改动 |
| --- | --- |
| `travel_review.py` | 归一化、rule checks、merge、汇总；修 fields 读取 |
| `travel_events.py` | prompt 改为摘要+rule_checks；解析走 merge |
| `review_runner.py` | 入站前/后跑 rule；Agent 失败仍可 rule 出卡 |
| `queueing.py` | 按 §7 改映射；列表带 checks_summary |
| Agent 种子 | 新版本 system_prompt：只评语义 id |
| picc | 决策区渲染 checks |

## 10. 测试

- 归一化：新/旧详情形态、`&nbsp;` 清洗、门禁单指纹假。  
- Rule：`2107180` 类退回、`2126163` 项目出差绿底+附件 warn、无明细 fail。  
- Merge：agent 试图改写 `prior_reject` → 仍以 rule 为准。  
- Agent 失败：仍 succeeded + 语义 skip。  
- 队列：hard fail → decide；仅附件 warn → confirm；全绿 → auto。  
- 契约：picc/前端读 `checks`。

## 11. 非目标

- 自动 submit / 写回 / 报销 exp  
- LLM 维护检查目录  
- 用模型做日期算术  
- 生产 MQ

## 12. 验收

1. `2107180`：清单可见退回原文；`reject_addressed` 有语义结果或「模型未给出」；decision=challenge；队列 decide。  
2. `2126163`：项目元数据 pass；附件 warn；无退回 → confirm 或 auto（视其它项）。  
3. 门禁混入单：`form_is_travel=fail`，不因「缺出差说明」刷一屏红。  
4. 决策区能逐项勾选式阅读；列表与详情同一口径。
