# 差旅预审：每待办只触发一次（工程化能力侧）

## 目标

同一张待办（`requestId`）只入队、只跑一轮差旅审核 Agent；打开案卷 / 试跑默认复用结论。显式「重新预审」才 `force` 重跑。

## 归属

- **工程化能力侧（nanzi）**：幂等键、复用/重跑语义。
- **picc**：调用 API；默认不 force；去掉进页自动 force。

## 规则

1. 入站幂等键：`travel-review:{requestId}`（不再带 `run_id`）。
2. 兼容旧键 `travel-review:{requestId}:{runId}`：无 force 时优先复用已有事件（含结论）。
3. `force=false`：已有排队/派发中 → 返回同一 `event_id`；已有结论 → run 直接 `succeeded` + `review_content`。
4. `force=true`：清空结局并重新入队。
5. picc 打开案卷静默 `force=false`；按钮「重新预审」才 `force=true`；试跑默认 `force=false`。
