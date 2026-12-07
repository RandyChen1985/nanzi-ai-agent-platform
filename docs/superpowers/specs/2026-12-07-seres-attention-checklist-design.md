# 赛力斯 POC · 关注点结构化检查卡（方案 A）

| 项 | 内容 |
| --- | --- |
| 状态 | **已实施**（方案 A；nanzi skill + picc 解析/展示已改，定向测试通过） |
| 日期 | 2026-12-07 |
| 范围 | 赛力斯 POC 结论卡 `reasons`（关注点）结构化 + picc 检查卡展示；**不上**差旅式全量固定目录 |
| 原型 | [`prototypes/2026-12-07-seres-attention-checklist.html`](../../../prototypes/2026-12-07-seres-attention-checklist.html) |
| 相关 | 赛力斯 `seres-poc` skill / `output-contract.md`；picc `seres_event_card.py`、`SeresPocDemo.vue` |

## 1. 目标与非目标

### 目标

1. 审批人在「关注点」区看到**差旅同款检查卡**：短标题 + 说明 + 通过/提示/未通过（本方案默认只出异常/提示）。
2. Agent **返回内容**可稳定驱动该 UI：`reasons` 从整句字符串改为结构化对象。
3. 保持 POC 扫读顺序：**AI 摘要（主）→ 关注点 → 建议说明（短）**。
4. 兼容历史事件：旧卡 `reasons: string[]` 仍能展示，不炸解析。

### 非目标

- 不做差旅式**全量固定检查目录**（方案 B）与规则脚本引擎。
- 不恢复 Agent 输出顶层 `checks[]`（避免与差旅契约混淆）。
- 不在本规格内解决「样例库未命中 / `SKILLS_DIR` 双目录」运行时问题（另案；否则再好看也是失败态文案）。

## 2. 已定决策

| 决策 | 选择 |
| --- | --- |
| 方案 | **A**：摘要/建议说明不变；关注点结构化 + 检查卡 UI |
| 真相源字段 | 仍用 **`reasons[]`**，不引入顶层 `checks[]` |
| 关注点范围 | **仅异常/提示**（`warn` / `fail`）；禁止「已通过」口吻；无关注点则 `[]` |
| `result` 枚举 | `warn` \| `fail`（可选兼容读入 `unverified`；**写出口径不写 `pass`**） |
| `engine` | 可选：`rule` \| `llm`；缺省由 picc 标 `nanzi_event` |
| 展示文案 | 关注点徽标与差旅对齐：**提示** / **未通过**（内部仍可用需留意/需处理映射，对外优先差旅词） |

## 3. 结论卡输出约定（skill 侧）

### 3.1 字段（变更点）

| 字段 | 变更 |
| --- | --- |
| `ai_summary` | **不变**（Markdown 列表，标签规范同现约） |
| `suggested_comment` | **不变**（2～4 句纯文本「怎么做」） |
| `decision` / `risk` / `confidence` / `headline` / `suggested_action` / `source` | **不变** |
| `reasons[]` | **改**：对象数组，见下 |
| 顶层 `checks[]` | **仍禁止** Agent 输出 |

### 3.2 `reasons[]` 元素

```json
{
  "title": "密级为秘密",
  "result": "fail",
  "note": "请示正文密级=秘密，摘要未展开正文；人工须在 OA 原单核对请批事项。",
  "engine": "llm"
}
```

| 键 | 必填 | 说明 |
| --- | --- | --- |
| `title` | 是 | 短标题，宜 ≤20 字，供检查卡主行 |
| `result` | 是 | `warn` \| `fail` |
| `note` | 是 | 一两句依据/要人做什么；不要重复整段摘要 |
| `engine` | 否 | `rule` \| `llm` |

约束：

- 无关注点 → `reasons: []`。
- 禁止把摘要标签行（单据/组织/费用…）整段塞进 `note`。
- 禁止「已通过 / 检查通过」类 title/note。
- 未命中样例时：保持现有「转人工」结论；`reasons` 可 1 条结构化关注点（标题如「样例库未收录」，`result=fail`）。

### 3.3 兼容读入（picc / 测试夹具）

解析时允许：

1. **新**：`{ title, result, note, engine? }`
2. **旧**：纯字符串 → `title=整句`，`note=""`，`result` 由现有 `_attention_result(tone, action)` 推断
3. **半旧**：`{ text }` 或 `{ title }` 缺 `note`/`result` → 补默认

写出口径（skill + 契约测试）只认形态 1。

## 4. picc 映射与 UI

### 4.1 `seres_event_card.outcome_summary_to_review`

对每条 reason：

| review.checks 字段 | 来源 |
| --- | --- |
| `id` | `attention_{index}` 或稳定 slug（可选） |
| `title` | `reason.title`（旧串则整句） |
| `detail` / note | `reason.note` |
| `result` | `reason.result`（合法则用；否则走现有 tone/action 推断） |
| `engine` | `reason.engine` 或 `nanzi_event` |
| `kind` | `attention` |
| `source_field` | `reasons` |

`review.reasons` 可继续提供**纯文本列表**（`title` 或 `title：note`）给依赖字符串的旧路径；UI 以 `checks` 为准。

### 4.2 `SeresPocDemo` 关注点块

- 仍只渲染 `warn` / `fail` / `unverified`（与现逻辑一致）。
- 检查卡：`title` → 主行；`note` → 次行；`result` → **提示/未通过**；可选展示 `engine`（规则/模型）。
- 两列 grid、色条与差旅 `CaseView` checklist 对齐（现有 class 已接近，补齐 title/note 拆分与徽标文案）。
- Chip：继续「关注点 N 项」；**不**引入「检查 N 项」（那是方案 B）。

### 4.3 摘要 / 建议说明

不改信息架构；`seresPocSummary` Markdown 摘要保持。

## 5. 仓库改动清单

### nanzi-ai-agent-platform

- `app/services/ai/skill_seeds/seres-poc/SKILL.md` — 关注点改为结构化 `reasons`
- `app/services/ai/skill_seeds/seres-poc/references/output-contract.md` — 元素 schema + 两流程示例
- 同步运行时技能副本：`data/skills/seres-poc` **与** `~/.agents/skills/seres-poc`（本机 `SKILLS_DIR` 回退点）
- `tests/ai/test_seres_poc_skill_contract.py` — 断言结构化 reasons、禁止顶层 checks、示例形状
- `tests/CHECKLIST.md` — 登记本变更

### picc

- `server/app/domain/seres_event_card.py` — 结构化 reasons → checks（含旧串兼容）
- 对应 pytest（若已有 event card 测）
- `src/components/workbench/SeresPocDemo.vue` / `seresPocSummary.ts` — title/note 展示与徽标文案
- 前端契约 / vitest（若项目已有 seres 相关测）

## 6. 验收标准

1. 契约测试：skill 文档要求 `reasons` 为对象数组；禁止「整句唯一形态」与顶层 `checks[]`。
2. picc 单元：新 JSON → checks 的 title/detail/result 正确；旧 `string[]` 仍可解析。
3. 实机（样例命中后）：通用请示 + 商务定点各一单，关注点区为两列检查卡，短标题可读、说明不空、徽标为提示/未通过。
4. 扫读顺序仍为摘要 → 关注点 → 建议说明；建议说明仍非第二份摘要。

## 7. 风险与后续

| 风险 | 缓解 |
| --- | --- |
| 模型仍输出整句 `reasons` | 契约示例加硬；picc 兼容层兜底；必要时在 nanzi 侧做一次轻量 normalize（本阶段可不做） |
| 未命中样例时卡片仍「空」 | 另案修 `SKILLS_DIR` / 技能同步；本规格不阻塞结构化改造 |
| 产品后续要「检查 N 项」 | 单开方案 B：固定目录 + 全量 pass/warn/fail |

## 8. 规格自检

- [x] 无 TBD/占位实现步骤冒充已定口径
- [x] 与「禁止顶层 checks[] / 摘要优先」不矛盾
- [x] 旧串 reasons 兼容路径写清
- [x] 范围排除方案 B 与样例命中运维问题
- [x] 双仓库改动面列出

---

**请审阅本文件。** 确认后另写实施计划再改代码。
