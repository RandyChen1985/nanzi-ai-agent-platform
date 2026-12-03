# 差旅报销 · 查结局密钥交付 picc

| 项 | 内容 |
| :--- | :--- |
| 日期 | 2026-12-02 |
| 来源 | `approval-travel-expense-review`（与出差 `approval-travel-review` 分开） |
| 事件类型 | `approval.travel_expense_review` |
| Agent | `sys-agent-travel-expense-review` |
| workflowId | `-801` |
| 启动预审 | `POST {NANZI}/api/portal/apps/approval/trial-runs`（body 用 `items`） |
| 查结局 | `GET {NANZI}/api/v1/events/{event_id}` · `Authorization: Bearer <来源密钥>` |
| picc env 建议 | `SAC_TRAVEL_EXPENSE_REVIEW_SOURCE_BEARER` |

> **明文密钥不入库**：轮换后写到本机 `/tmp/nanzi-travel-expense-bearer.txt` 与 `/tmp/nanzi-travel-expense-picc-handoff.txt`（chmod 600），当面/私密交给 picc。

## 联调 body 样例

```json
{
  "force": true,
  "items": [
    {
      "requestId": "-1332950",
      "flowId": "1333564294337576960",
      "workflowId": "-801",
      "agentId": "sys-agent-travel-expense-review"
    }
  ]
}
```

- `requestId`：Portal 台账 ID（字符串，与取数无关），**只作来源记录**。
- `flowId`：费控取数字符串——请求 ID（10–32 位数字）或 `KSCCL…`，与 Mozi 一致。
- 成功：`202` + `data.runs[].event_id` 为 UUID。
- 查结局轮询至 `runs[0].state` 为 `done` / `failed`；结论在 `summary` JSON。

## nanzi 侧已具备

1. 迁移：MySQL `V252`–`V254` / PG `V152`–`V154`。
2. 命名只读 SQL 工具 `run_named_sql_query` + 包 `kingcloud-travel-expense`；凭据 key `fee-control-mysql-readonly`（或 `FEE_CONTROL_MYSQL_*`）。
3. 来源密钥已轮换；联调 IP 可先 `0.0.0.0` allow。
4. 样例链路本地已通（同 body → UUID → Bearer 出卡）。

## 契约提醒

- 缺 `flowId` 或格式不符（非费控请求 ID / KSCCL 字符串）→ run `failed`，不得空成功。
- 分流只认 `agentId` / `workflowId=-801`；仅有 `flowId` 不算报销（避免误伤出差）。
- 结论卡与出差同构：`decision` / `suggested_action` / `risk` / `headline` / `checks` / `source(request_id, flow_id, workflow_id)`。
- 规则脚本仍在按 Mozi `kingcloud-travel-review` 加深；联调先打通链路，检查深度会迭代，**接口与字段名不变**。
