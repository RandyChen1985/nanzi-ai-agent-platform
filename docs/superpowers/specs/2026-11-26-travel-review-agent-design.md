# 差旅审核 Agent · 智能审批中心第一应用（方案 C）

| 项 | 内容 |
| --- | --- |
| 状态 | **已定口径**（可实施） |
| 日期 | 2026-11-26 |
| 范围 | 出差申请 `workflowId=63`；测试环境 `oa-test`；第一期不含写回、不含生产 MQ |
| 相关 | [weaver 口径](./2026-11-25-smart-approval-weaver-design.md)、[picc 详设](./2026-11-25-smart-approval-app-detailed-design.md) |

## 1. 目标

把智能审批中心第一条业务链路跑通：

```text
试投/试跑(requestId) → 事件中心入站 → 差旅审核 Agent 异步执行
  → review_content(v0.1) 可轮询 → picc 决策区展示 → 人确认 → Portal submit
```

验收样例：`requestId=2107180`（金山云出差申请）。

## 2. 已定决策

| 决策 | 选择 |
| --- | --- |
| 链路边界 | A：读单 → 审核建议 → 人确认 → 批准/驳回（无改表写回） |
| 异步 | Agent 后台跑；picc 只轮询，不阻塞整页 |
| 感知/触发 | 事件中心试投 + picc「试跑若干 requestId」灌同一入站 |
| 流程范围 | 仅出差申请 `workflowId=63`（报销/exp 后置） |
| 结论形态 | 结构化结论卡 v0.1（非自由文本）+ 建议动作；人不自动提交 |
| picc | 全部 P1–P4（试跑入口、轮询卡、决策区、OIDC 头） |

## 3. 结论卡 v0.1

```json
{
  "decision": "pass|challenge|reject_suggest",
  "suggested_action": "approve|reject|return",
  "risk": "green|yellow|red",
  "confidence": "high|medium|low",
  "headline": "一句话给人看",
  "reasons": [{"code": "…", "text": "…", "severity": "trail|status|field|policy"}],
  "field_checks": [{"field": "…", "value": "…", "result": "ok|warn|info|fail", "note": "…"}],
  "suggested_comment": "建议批注（可作驳回意见草稿）",
  "source": {
    "request_id": "2107180",
    "workflow_id": "63",
    "node_id": "1535",
    "flow_name": "金山云出差申请"
  }
}
```

**主路径**为事件中心派发差旅审核 Agent，从 ``dispatch.summary`` 解析同 schema 的 v0.1 JSON。仅当 ``TRAVEL_REVIEW_RULES_FALLBACK=1`` 时，Agent 无有效输出才回退规则卡（联调兜底）。解析失败且未开 fallback → run ``failed``，不塞自由文本冒充成功。

## 4. 架构

```mermaid
sequenceDiagram
  participant Picc as picc
  participant SA as approval_domain
  participant Ev as event_center
  participant Ag as travel_review_agent
  participant W as oa_test_portal

  Picc->>SA: POST /trial-runs request_ids
  SA->>W: fetch_detail per id
  SA->>Ev: ingest approval.travel_review
  SA-->>Picc: runs pending run_id
  Ev->>Ag: dispatch async
  Ag-->>SA: review_content v0.1
  Picc->>SA: GET review/runs poll
  SA-->>Picc: succeeded + card
  Picc->>SA: POST submit approve_or_reject
  SA->>W: pulsarWorkflowSubmit/Reject
```

### 4.1 nanzi

| 组件 | 职责 |
| --- | --- |
| `travel_review` / `travel_events` | schema 校验、Agent JSON 解析、事件入站；规则卡构建仅 fallback |
| `POST …/trial-runs` | 批量 requestId → 读单 → 入站事件 → 创建 review run |
| `POST/GET …/review/runs` | weaver 模式可用；挂真实 run，不再 501 |
| 事件来源 | `source_key=approval-travel-review`；类型 `approval.travel_review` |
| 路由 | 命中 → `sys-agent-travel-review`（种子 Agent） |
| Agent | 系统提示约束只输出 v0.1 JSON；输入含详情字段与轨迹 |

### 4.2 picc（P1–P4）

| 项 | 改动 |
| --- | --- |
| P1 | 工作台试跑：粘贴 requestId → `POST /trial-runs` |
| P2 | 案卷轮询 `review/runs`，映射 v0.1 |
| P3 | 决策区展示风险/建议/理由/字段核查/建议批注；主按钮人点提交 |
| P4 | 登录页可粘贴个人 OIDC；`Oidc-Authorization` 已有拦截器需可录入 |

## 5. 非目标（本切片）

- 生产 OA / 真 MQ webhook
- 差旅报销 `sysCode=exp`、负号 requestId 详情协议
- browser 改表写回
- 审批 Agent（approve/runs）真跑（可继续 stub）
- 自动 submit

## 6. 配置

- 沿用 `KSYUN_OA_*`（测试环境 URL 对齐 `oa-test`）
- `TRAVEL_REVIEW_AGENT_ID` 默认 `sys-agent-travel-review`
- `TRAVEL_REVIEW_RULES_FALLBACK=1` 时启用规则卡兜底（默认关，Agent 为主）
- 个人 OIDC：请求头或 picc localStorage；`.env` 仅联调兜底

## 7. 测试

- 规则卡：对固定详情 fixture 断言 decision/reasons/field_checks（`no_infrastructure`）
- trial-runs / review runs：mock Portal + mock agent/dispatch
- picc：契约测试跑 API 路径与结论卡字段键（`tests/frontend` 若跨仓则以 picc 自测 / nanzi 文档约定为准）

## 8. 验收

1. 事件中心可对 `2107180` 试投，或 picc 试跑同一单号  
2. 轮询得到 v0.1 卡（含退回意见「不允许去」类理由）  
3. picc 决策区可读；人点驳回/批准走 Portal API  
4. 页面打开不因 Agent 同步阻塞
