# 事件底座整改 + 通道①（ADR §10 / D4）Implementation Plan

> **For agentic workers:** 按任务逐项实现；完成后更新 ADR §8.3 / §10 与 `tests/CHECKLIST.md`。

**Goal:** 清完 ADR §10 已知债，使 §8.2 事件触发路径可验收（验签→执行身份→Agent→结局可查→通知关联）。

**规格：** `docs/superpowers/specs/2026-11-20-app-center-mozi-design.md` §8.2 / §8.3 P0-2 / §10

## Tasks

- [x] 执行身份：来源 `owner_user_id`；拒 `0`
- [x] 终态：error / awaiting_* 不记 dispatched/done
- [x] 入队断点：queued 重复请求可补入队
- [x] 原子领取：同事件并发只跑一次 Agent
- [x] 密钥：停新写 plaintext；`enc:v1:` 落库（V230/V130 加宽）；凭据中心 grants 仍为已知缺口
- [x] 通道①：出站 A 通知指定人并关联同一次 execution（`resource_id=run_id`）
- [x] D5/D6 最小可验收（权限码拍板 + `PATCH .../runtime`）
- [x] 测试绿 + CHECKLIST + ADR 勾选

## 验证

```bash
.venv/bin/python -m pytest tests/services/events/ tests/services/app_center/ -q
```
