# 事件来源 MD 双向配置 + AI 傻瓜化

| 项 | 内容 |
| --- | --- |
| 状态 | 已确认，待实现 |
| 日期 | 2026-11-30 |
| 范围 | 事件中心：一来源一 MD 导入/导出；库表为运行时真源；AI 整理导入 / 可读导出 / 保留样例映射助手 |

## 1. 目标

管理员可用 **Markdown 配置文件** 与界面双向交换「一个事件来源」的完整配置（验签摘要、映射、路由），并借助 AI：

- 把半成品 / 带自然语言说明的 MD 整理成合规草稿；
- 把库内配置导出成**可读**说明型 MD（给人评审）；
- 继续使用现有「根据样例填写」映射助手。

成功标准：

1. 导出 → 再导入同一环境，关键字段往返一致（除密钥策略差异）；
2. 默认导出**不含**明文密钥；可选本机「含明文」导出（强警告）；
3. 导入先出预览 / draft，人确认后再写入；映射进 `mapping_draft`，不自动发布；
4. Webhook 热路径不调 LLM。

## 2. 非目标

- 不以 MD 文件或 Git 目录为运行时真源（不做文件监视 GitOps）；
- 不支持自定义 `source.ts` 适配器；
- 本迭代不做「多来源单文件打包」（可后续加）。

## 3. 已锁定决策

| 决策 | 选择 |
| --- | --- |
| 交换形态 | UI ↔ MD 双向（B） |
| 真源 | 库表为准（1） |
| AI | 导入整理 + 导出可读 + 保留样例助手（A+B+C） |
| 粒度 | 一来源一文件（A） |
| 密钥 | 默认脱敏；可选本机明文导出（B） |

## 4. MD 格式

文件名建议：`event-source-<source_key>.md`。

结构：

1. YAML frontmatter（机器可读，必填）；
2. Markdown 正文（人读说明；AI 导出可生成，导入时可忽略或作 AI 上下文）。

Frontmatter 最小字段：

```yaml
schema: nanzi.event_source/v1
source_key: demo-oa-approval
name: OA 审批
description: ...
enabled: true
verify:
  header: x-signature
  prefix: "sha256="
  # 默认导出：
  secret: { mode: ref, kind: enc_or_credential, hint: "configured" }
  # 可选明文导出（仅本机勾选）：
  # secret: { mode: plaintext, value: "whsec_..." }
mapping:
  # 与 mapping_draft / mapping_spec 同形；导出优先 published spec，无则 draft
  external_id: "$.data.id"
  type_template: "oa.approval.{$.data.action}"
routes:
  - type_pattern: "oa.approval.*"
    dispatch_mode: direct
    target_agent_id: sys-agent-chat
    priority: 100
    enabled: true
    prompt_template: null
```

正文可含：对接说明、样例 JSON 代码块、注意事项。不作为运行时必填。

## 5. API（门户，需事件管理权限）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/portal/event-sources/{id}/export.md` | Query：`include_secret=0\|1`（默认 0）；`readable=0\|1`（默认 1，AI/模板生成正文） |
| `POST` | `/api/portal/event-sources/import/preview` | Body：`{ markdown, use_ai?: bool }` → 解析后的结构化预览 + warnings（不写库） |
| `POST` | `/api/portal/event-sources/import/apply` | Body：预览同形 payload 或 markdown；upsert 来源与路由；映射写入 **draft**；明文密钥仅当 payload 显式带 `secret.mode=plaintext` |

行为细则：

- Upsert 键：`source_key`。
- 路由对齐键：`(source_key, type_pattern, target_agent_id)`；匹配则更新，否则新建；MD 未列出的既有路由**不自动删除**（只 warning）。
- `include_secret=1` 仅返回一次明文形态；审计日志记「含密钥导出」事件（无密钥内容）。
- `use_ai=true` 时：调用整理助手，输出仍须 schema 校验；失败则退回严格解析错误。

## 6. AI

| 能力 | 时机 | 约束 |
| --- | --- | --- |
| 导入整理 | preview/apply 可选 | 只产出 frontmatter 兼容 JSON/结构；不自动 publish |
| 可读导出 | export `readable=1` | 基于已序列化结构生成中文说明 + 可选样例骨架；无密钥 |
| 样例映射 | 现有 mapping assist | 不变 |

## 7. UI

`EventSourceDetail.vue`（及必要时列表页）：

- **导出 MD**：下载 / 复制；开关「包含明文密钥（仅本机）」默认关；文案警告勿提交 Git。
- **导入 MD**：粘贴或选文件 → 预览 diff（来源字段 + 路由列表）→ 确认应用 → Toast 提示「映射已入草稿，请试投后发布」。

体验原则：系统能判断的不甩给用户；危险操作（含密钥导出、覆盖启用态）二次确认或默认安全。

## 8. 测试

- 纯逻辑 `no_infrastructure`：编解码往返、脱敏、明文开关、路由对齐、非法 MD。
- API：export/import preview/apply（mock AI）。
- 前端契约：详情页存在导出/导入入口与密钥开关文案。
- 更新 `tests/CHECKLIST.md`。

## 9. 风险

- 明文导出误进仓库 → UI 默认关 + 文案 + 审计。
- AI 胡写路径 → 沿用 mapping 路径校验，非法字段拒绝。
- 导入覆盖生产启用源 → apply 可保留 `enabled` 以库内为准或要求预览确认（实现取：预览展示将写入的 `enabled`，默认跟 MD，UI 可勾选「保持当前启用状态」）。
