# 事件中心 P0 联调核对

> 对应规格 `docs/superpowers/specs/2026-11-19-enterprise-event-management-design.md` 与计划 Task 10。  
> 不代跑 `./dev.sh`；以下假设服务已由控制台启动、迁移已应用。

## 1. 迁移与开关

| 项 | MySQL | PostgreSQL |
| --- | --- | --- |
| 表：`ai_event_sources` / `ai_inbound_events` / `ai_event_routes` | `db-prod/V221-create-event-ingress.sql` | `db-prod-pg/V121-create-event-ingress.sql` |
| 菜单：`menu:event_center` 及元素权限 | `db-prod/V222-add-event-center-menu.sql` | `db-prod-pg/V122-add-event-center-menu.sql` |

- 异步派发 worker：环境变量 `EVENT_DISPATCH_WORKER` 默认开启；设为 `0` / `false` / `off` 时不启动消费循环（本地/测试常用）。
- **P0 密钥**：来源 `secret_ref` 使用 `plaintext:<secret>`（仅联调/测试；生产应换凭据中心引用，不明文进映射/路由 JSON）。

## 2. curl：错签 401 / 对签入队

将 `SOURCE_KEY`、`SECRET`、`BASE` 换成实际值。验签头默认 `x-signature`，值为 `sha256=` + HMAC-SHA256(hex)。

```bash
BASE=http://127.0.0.1:8000
SOURCE_KEY=your-source-key
SECRET=whsec_demo
BODY='{"data":{"id":"ord-1","kind":"paid","note":"ok"}}'

# 错签 → 401
curl -sS -o /dev/null -w "%{http_code}\n" -X POST "$BASE/api/v1/events/in/$SOURCE_KEY" \
  -H "Content-Type: application/json" \
  -H "x-signature: sha256=deadbeef" \
  -d "$BODY"
# 期望：401

# 对签 → 200，幂等落库并入队（需已发布 mapping_spec + 启用路由）
SIG=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$SECRET" | awk '{print $2}')
curl -sS -w "\n%{http_code}\n" -X POST "$BASE/api/v1/events/in/$SOURCE_KEY" \
  -H "Content-Type: application/json" \
  -H "x-signature: sha256=$SIG" \
  -d "$BODY"
# 期望：HTTP 200，body 含 accepted/queued 类结果；重复同 external_id 不二次入队
```

来源登记时 `secret_ref` 写成 `plaintext:$SECRET`，且 `verify_header` 与 curl 头名一致。

## 3. UI 点击路径

专业模式（需 `menu:event_center`）：

1. 侧栏 **事件中心** → `/dashboard/event-sources`：新建来源（`source_key`、验签头、密钥）。
2. 进入来源详情 `/dashboard/event-sources/:id`：复制 ingest URL；贴样例 → **根据样例填写**（AI 草案）→ 保存草稿 → **试投** → 人工确认后 **发布**。
3. 同页配置路由：`dispatch_mode=direct`（指定 Agent）或 `orchestrated`（编排/可委派）。
4. `/dashboard/inbound-events`：查看入站事件、必要时重放。

## 4. 验收口径（P0）

- 管理员可登记来源；AI 只写 **mapping_draft**，**不自动发布**。
- 试投不入队；发布后 webhook 验签 → 确定性映射 → 幂等落库 → Redis 入队 → worker 异步派发。
- `direct` 拉起配置的 `target_agent_id`；`orchestrated` 走编排落点。热路径不调 LLM。
