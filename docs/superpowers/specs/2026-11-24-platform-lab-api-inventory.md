# 平台 API 清单（自动扫描装饰器，供 Platform Lab 对照）

> **配套设计**（调用逻辑、矩阵/剧本接线）：[`2026-11-24-platform-lab-design.md`](./2026-11-24-platform-lab-design.md) §11–§14  
> 生成说明：扫描 `app/api/portal/endpoints` 与 `app/api/v1/endpoints` 的 `@router.(get|post|…)`。  
> 前缀来自 `app/api/portal/api.py` / `app/api/v1/api.py`。动态路由参数保留 `{id}` 原样。  
> **鉴权**：Portal 多数需登录会话；V1 安全路由需 API Key；`public_router` 为免登。  
> **应用中心开放调用**（gate / invoke / 目录读 / 外链票 / App 侧事件试跑 / 通知试投）：须该 `app_id` **已完成开放与安全**（能力包 + App Secret；机器调用另需非空 IP 白名单）。会话带 Cookie/用户 Key；机器带 `X-App-Id` + `X-App-Secret`。未配置 → `open_security_required`。管理端 `…/open-security*` 仍仅管理员会话。详见设计文 §11.3 / 开放安全设计。  
> **未计入本表**：`/mcp` Platform MCP Streamable 挂载、OAuth 明细路由、根级杂项；以 `app/main.py` 为准另测。  
> **合计**：Portal **666** + V1 **124** = **790** 条装饰器路由（含 public/viewer；不含 MCP Platform 独立挂载）。


## Portal · `access_requests.py` → `/api/portal/access-requests`（6）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/access-requests/mine` |
| `GET` | `/api/portal/access-requests/pending` |
| `GET` | `/api/portal/access-requests/reviews` |
| `POST` | `/api/portal/access-requests/{request_id}/approve` |
| `POST` | `/api/portal/access-requests/{request_id}/reject` |
| `POST` | `/api/portal/access-requests/{request_id}/cancel` |

## Portal · `agents.py` → `/api/portal/agents`（51）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/agents/shares/received` |
| `POST` | `/api/portal/agents/shares/{share_id}/accept` |
| `POST` | `/api/portal/agents/shares/{share_id}/reject` |
| `GET` | `/api/portal/agents/shares/sent` |
| `GET` | `/api/portal/agents/shares/counts` |
| `POST` | `/api/portal/agents/shares/{share_id}/withdraw` |
| `POST` | `/api/portal/agents/{agent_id}/share` |
| `GET` | `/api/portal/agents/{agent_id}/shares` |
| `GET` | `/api/portal/agents/allowed` |
| `GET` | `/api/portal/agents/assigned` |
| `GET` | `/api/portal/agents/{agent_id}/embed-access` |
| `GET` | `/api/portal/agents/` |
| `GET` | `/api/portal/agents/toolcall-timeout` |
| `GET` | `/api/portal/agents/model-health` |
| `GET` | `/api/portal/agents/name-availability` |
| `POST` | `/api/portal/agents/reorder` |
| `POST` | `/api/portal/agents/` |
| `POST` | `/api/portal/agents/{agent_id}/duplicate` |
| `POST` | `/api/portal/agents/onboarding` |
| `PUT` | `/api/portal/agents/{agent_id}` |
| `PUT` | `/api/portal/agents/{agent_id}/group` |
| `POST` | `/api/portal/agents/avatar/upload` |
| `POST` | `/api/portal/agents/{agent_id}/avatar/upload` |
| `DELETE` | `/api/portal/agents/{agent_id}` |
| `GET` | `/api/portal/agents/shares/candidates` |
| `GET` | `/api/portal/agents/transfer-owner/candidates` |
| `GET` | `/api/portal/agents/{agent_id}/versions` |
| `GET` | `/api/portal/agents/{agent_id}/versions/{version_id}/tool-health` |
| `POST` | `/api/portal/agents/{agent_id}/tool-health` |
| `POST` | `/api/portal/agents/{agent_id}/versions` |
| `PUT` | `/api/portal/agents/{agent_id}/versions/{version_id}` |
| `POST` | `/api/portal/agents/{agent_id}/versions/{version_id}/publish` |
| `GET` | `/api/portal/agents/{agent_id}/delegation-scope` |
| `PUT` | `/api/portal/agents/{agent_id}/delegation-scope` |
| `DELETE` | `/api/portal/agents/{agent_id}/versions/{version_id}` |
| `GET` | `/api/portal/agents/{agent_id}/active-config` |
| `GET` | `/api/portal/agents/{agent_id}/welcome-cards` |
| `GET` | `/api/portal/agents/{agent_id}/executions` |
| `POST` | `/api/portal/agents/{agent_id}/system/requests` |
| `POST` | `/api/portal/agents/{agent_id}/transfer-owner` |
| `POST` | `/api/portal/agents/{agent_id}/system/release-requests` |
| `DELETE` | `/api/portal/agents/{agent_id}/system/requests` |
| `GET` | `/api/portal/agents/system/requests/count` |
| `GET` | `/api/portal/agents/system/requests` |
| `GET` | `/api/portal/agents/system/requests/{request_id}` |
| `POST` | `/api/portal/agents/system/requests/{request_id}/approve` |
| `POST` | `/api/portal/agents/system/requests/{request_id}/reject` |
| `POST` | `/api/portal/agents/{agent_id}/system/publish` |
| `GET` | `/api/portal/agents/{agent_id}/system/unpublish-preview` |
| `POST` | `/api/portal/agents/{agent_id}/system/unpublish` |
| `GET` | `/api/portal/agents/{agent_id}/system/history` |

## Portal · `app_center.py` → `/api/portal/app-center`（30）

| Method | Path | 备注 |
| --- | --- | --- |
| `GET` | `/api/portal/app-center/apps` | 开放调用 · 需包 `app.catalog.read` |
| `GET` | `/api/portal/app-center/apps/{app_id}` | 开放调用 · 需包 `app.catalog.read` |
| `POST` | `/api/portal/app-center/apps/{app_id}/gate` | 开放调用 · 需包 `app.gate` |
| `GET` | `/api/portal/app-center/executions` | 会话/管理面 |
| `GET` | `/api/portal/app-center/apps/{app_id}/executions` | 会话/管理面 |
| `POST` | `/api/portal/app-center/apps/{app_id}/external-ticket` | 开放调用 · 需包 `app.external_ticket` |
| `POST` | `/api/portal/app-center/external-token` | 用 ticket 换短期 token |
| `POST` | `/api/portal/app-center/apps/{app_id}/invoke` | 开放调用 · 需包 `app.invoke` |
| `GET` | `/api/portal/app-center/apps/{app_id}/invoke/{execution_id}` | 开放调用 · 需包 `app.invoke` |
| `POST` | `/api/portal/app-center/apps/{app_id}/events/dry-run` | App 侧事件试跑 · 需包 `event.publish` |
| `POST` | `/api/portal/app-center/apps/{app_id}/notify/test` | 通知试投 · 需包 `notify.test`（未接线时 501/缺口） |
| `GET` | `/api/portal/app-center/admin/apps/{app_id}` | 管理员 |
| `POST` | `/api/portal/app-center/admin/apps` | 管理员 |
| `PATCH` | `/api/portal/app-center/apps/{app_id}/meta` | |
| `PATCH` | `/api/portal/app-center/admin/apps/{app_id}/meta` | |
| `GET` | `/api/portal/app-center/admin/audit/{app_id}` | |
| `GET` | `/api/portal/app-center/admin/apps` | |
| `GET` | `/api/portal/app-center/admin/audit` | |
| `GET` | `/api/portal/app-center/admin/stats` | |
| `POST` | `/api/portal/app-center/admin/apps/{app_id}/review` | |
| `POST` | `/api/portal/app-center/apps/publish` | |
| `PATCH` | `/api/portal/app-center/apps/{app_id}/runtime` | |
| `PATCH` | `/api/portal/app-center/admin/apps/{app_id}/runtime` | |
| `PATCH` | `/api/portal/app-center/apps/{app_id}/listing` | |
| `PATCH` | `/api/portal/app-center/admin/apps/{app_id}/listing` | |
| `PATCH` | `/api/portal/app-center/apps/{app_id}/binding` | |
| `PATCH` | `/api/portal/app-center/admin/apps/{app_id}/binding` | |
| `GET` | `/api/portal/app-center/admin/apps/{app_id}/open-security` | 读能力包 / IP / 是否有 Secret |
| `PUT` | `/api/portal/app-center/admin/apps/{app_id}/open-security` | 写能力包 + IP；不回显明文 Secret |
| `POST` | `/api/portal/app-center/admin/apps/{app_id}/open-security/secret/rotate` | 轮换；明文只在响应出现一次 |

## Portal · `audit.py` → `/api/portal/audit`（6）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/audit/features` |
| `GET` | `/api/portal/audit/logs/export` |
| `GET` | `/api/portal/audit/logs` |
| `GET` | `/api/portal/audit/logs/{log_id}` |
| `GET` | `/api/portal/audit/traces/{trace_id}` |
| `GET` | `/api/portal/audit/traces/{trace_id}/spans` |

## Portal · `auth.py` → `/api/portal/auth`（25）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/auth/register/available` |
| `POST` | `/api/portal/auth/register` |
| `POST` | `/api/portal/auth/sso/login` |
| `POST` | `/api/portal/auth/login` |
| `POST` | `/api/portal/auth/login/2fa` |
| `PUT` | `/api/portal/auth/password` |
| `POST` | `/api/portal/auth/password-reset/request` |
| `POST` | `/api/portal/auth/password-reset/confirm` |
| `GET` | `/api/portal/auth/password-reset/verify` |
| `POST` | `/api/portal/auth/logout` |
| `GET` | `/api/portal/auth/me` |
| `POST` | `/api/portal/auth/me/email-test` |
| `GET` | `/api/portal/auth/me/email-available` |
| `PATCH` | `/api/portal/auth/me/profile` |
| `POST` | `/api/portal/auth/me/avatar` |
| `DELETE` | `/api/portal/auth/me/avatar` |
| `GET` | `/api/portal/auth/2fa/status` |
| `POST` | `/api/portal/auth/2fa/setup` |
| `POST` | `/api/portal/auth/2fa/enable` |
| `POST` | `/api/portal/auth/2fa/disable` |
| `GET` | `/api/portal/auth/permissions` |
| `GET` | `/api/portal/auth/user_apikey` |
| `POST` | `/api/portal/auth/api-key/reset` |
| `GET` | `/api/portal/auth/config/public` |
| `GET` | `/api/portal/auth/branding` |

## Portal · `broadcast.py` → `/api/portal/broadcast`（4）

| Method | Path |
| --- | --- |
| `POST` | `/api/portal/broadcast/preview` |
| `POST` | `/api/portal/broadcast/send` |
| `GET` | `/api/portal/broadcast/records` |
| `GET` | `/api/portal/broadcast/records/{record_id}` |

## Portal · `changelog.py` → `/api/portal/changelog`（4）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/changelog/datasets/{dataset_id}` |
| `GET` | `/api/portal/changelog/stats` |
| `GET` | `/api/portal/changelog/{changelog_id}/diff` |
| `GET` | `/api/portal/changelog/{resource_type}/{resource_id}` |

## Portal · `chat.py` → `/api/portal/chat`（1）

| Method | Path |
| --- | --- |
| `POST` | `/api/portal/chat/intent` |

## Portal · `chat_feedback.py` → `/api/portal/chat`（1）

| Method | Path |
| --- | --- |
| `POST` | `/api/portal/chat/feedback` |

## Portal · `chat_shares.py` → `/api/portal/chat-shares`（1）

| Method | Path |
| --- | --- |
| `POST` | `/api/portal/chat-shares/{share_id}/revoke` |

## Portal · `chatbi_briefs.py` → `/api/portal/chatbi-briefs`（0）

| Method | Path |
| --- | --- |

## Portal · `chatbi_export.py` → `/api/portal/chatbi-export`（1）

| Method | Path |
| --- | --- |
| `POST` | `/api/portal/chatbi-export/result` |

## Portal · `chatbi_monitors.py` → `/api/portal/chatbi-monitors`（0）

| Method | Path |
| --- | --- |

## Portal · `dashboard.py` → `/api/portal/dashboard`（11）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/dashboard/admin-stats` |
| `GET` | `/api/portal/dashboard/user-stats` |
| `GET` | `/api/portal/dashboard/api-trends` |
| `GET` | `/api/portal/dashboard/api-trends-24h` |
| `GET` | `/api/portal/dashboard/recent-activities` |
| `GET` | `/api/portal/dashboard/online-users` |
| `GET` | `/api/portal/dashboard/agent-stats` |
| `GET` | `/api/portal/dashboard/token-stats/trends` |
| `GET` | `/api/portal/dashboard/token-stats/records` |
| `GET` | `/api/portal/dashboard/token-stats/agents` |
| `GET` | `/api/portal/dashboard/token-stats/users` |

## Portal · `data_portal.py` → `/api/portal/data-portal`（1）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/data-portal/home` |

## Portal · `departments.py` → `/api/portal/departments`（10）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/departments/tree` |
| `GET` | `/api/portal/departments/options` |
| `GET` | `/api/portal/departments/code-available` |
| `PUT` | `/api/portal/departments/{dept_ref}` |
| `DELETE` | `/api/portal/departments/{dept_ref}` |
| `POST` | `/api/portal/departments/reorder` |
| `GET` | `/api/portal/departments/{dept_ref}/members` |
| `POST` | `/api/portal/departments/{dept_ref}/members` |
| `POST` | `/api/portal/departments/{dept_ref}/members/remove` |
| `POST` | `/api/portal/departments/{dept_ref}/members/primary` |

## Portal · `event_ingress.py` → `/api/portal`（18）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/event-sources` |
| `POST` | `/api/portal/event-sources` |
| `GET` | `/api/portal/event-sources/{source_id}` |
| `PATCH` | `/api/portal/event-sources/{source_id}` |
| `DELETE` | `/api/portal/event-sources/{source_id}` |
| `POST` | `/api/portal/event-sources/{source_id}/secret/rotate` |
| `PUT` | `/api/portal/event-sources/{source_id}/mapping/draft` |
| `POST` | `/api/portal/event-sources/{source_id}/mapping/publish` |
| `POST` | `/api/portal/event-sources/{source_id}/mapping/assist` |
| `POST` | `/api/portal/event-sources/{source_id}/dry-run` |
| `GET` | `/api/portal/event-routes` |
| `POST` | `/api/portal/event-routes` |
| `GET` | `/api/portal/event-routes/{route_id}` |
| `PATCH` | `/api/portal/event-routes/{route_id}` |
| `DELETE` | `/api/portal/event-routes/{route_id}` |
| `GET` | `/api/portal/inbound-events` |
| `GET` | `/api/portal/inbound-events/{event_id}` |
| `POST` | `/api/portal/inbound-events/{event_id}/replay` |

## Portal · `examples.py` → `/api/portal/examples`（8）

| Method | Path |
| --- | --- |
| `POST` | `/api/portal/examples/{id}/enhance` |
| `PUT` | `/api/portal/examples/{id}` |
| `DELETE` | `/api/portal/examples/{id}` |
| `POST` | `/api/portal/examples/sync-all` |
| `POST` | `/api/portal/examples/audit` |
| `POST` | `/api/portal/examples/batch` |
| `POST` | `/api/portal/examples/sync/{example_id}` |
| `POST` | `/api/portal/examples/search-test` |

## Portal · `file_shares.py` → `/api/portal/file-shares`（1）

| Method | Path |
| --- | --- |
| `POST` | `/api/portal/file-shares/{share_id}/revoke` |

## Portal · `health.py` → `/api/portal/health`（1）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/health/health` |

## Portal · `inbox.py` → `/api/portal/inbox`（5）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/inbox/unread-count` |
| `POST` | `/api/portal/inbox/{notification_id}/read` |
| `POST` | `/api/portal/inbox/read-all` |
| `DELETE` | `/api/portal/inbox/read` |
| `DELETE` | `/api/portal/inbox/{notification_id}` |

## Portal · `instances.py` → `/api/portal/system/instances`（2）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/system/instances/{host}/series` |
| `PUT` | `/api/portal/system/instances/{host}/alias` |

## Portal · `keys.py` → `/api/portal/keys`（1）

| Method | Path |
| --- | --- |
| `POST` | `/api/portal/keys/` |

## Portal · `langfuse.py` → `/api/portal/system/langfuse`（3）

| Method | Path |
| --- | --- |
| `POST` | `/api/portal/system/langfuse/test` |
| `POST` | `/api/portal/system/langfuse/selfcheck` |
| `GET` | `/api/portal/system/langfuse/selfcheck/{trace_id}` |

## Portal · `management.py` → `/api/portal/management`（37）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/management/sso-users` |
| `POST` | `/api/portal/management/sso-sync` |
| `GET` | `/api/portal/management/third-party-sync/config` |
| `PUT` | `/api/portal/management/third-party-sync/config` |
| `GET` | `/api/portal/management/third-party-sync/datasources` |
| `GET` | `/api/portal/management/third-party-sync/tables` |
| `GET` | `/api/portal/management/third-party-sync/columns` |
| `POST` | `/api/portal/management/third-party-sync/preview` |
| `GET` | `/api/portal/management/third-party-sync/preview` |
| `POST` | `/api/portal/management/third-party-sync/run` |
| `GET` | `/api/portal/management/users/pending-count` |
| `GET` | `/api/portal/management/users/{user_id}/permissions` |
| `PUT` | `/api/portal/management/users/{user_id}/permissions` |
| `GET` | `/api/portal/management/users` |
| `GET` | `/api/portal/management/wechat-bindings` |
| `GET` | `/api/portal/management/wechat-bindings/{binding_id}/identity` |
| `POST` | `/api/portal/management/users` |
| `PUT` | `/api/portal/management/users/{user_id}` |
| `PUT` | `/api/portal/management/users/{user_id}/departments` |
| `PATCH` | `/api/portal/management/users/{user_id}/status` |
| `POST` | `/api/portal/management/users/{user_id}/notify-review-mail` |
| `PATCH` | `/api/portal/management/users/batch-status` |
| `GET` | `/api/portal/management/api-key/{user_id}` |
| `DELETE` | `/api/portal/management/users/{user_id}` |
| `POST` | `/api/portal/management/users/{user_id}/reset-key` |
| `POST` | `/api/portal/management/users/{user_id}/set-password` |
| `POST` | `/api/portal/management/users/batch-set-password` |
| `GET` | `/api/portal/management/users/mail-service-status` |
| `POST` | `/api/portal/management/users/batch-reset-password` |
| `POST` | `/api/portal/management/users/{user_id}/disable-2fa` |
| `GET` | `/api/portal/management/resources/available` |
| `GET` | `/api/portal/management/agents/{agent_id}/restrictable-resources` |
| `GET` | `/api/portal/management/users/{user_id}/agent-restrictions/{agent_id}` |
| `PUT` | `/api/portal/management/users/{user_id}/agent-restrictions/{agent_id}` |
| `GET` | `/api/portal/management/roles/{role_id}/agent-restrictions/{agent_id}` |
| `PUT` | `/api/portal/management/roles/{role_id}/agent-restrictions/{agent_id}` |
| `GET` | `/api/portal/management/agent-restrictions/counts` |

## Portal · `mcp.py` → `/api/portal/mcp`（26）

| Method | Path |
| --- | --- |
| `POST` | `/api/portal/mcp/verify` |
| `GET` | `/api/portal/mcp/servers` |
| `POST` | `/api/portal/mcp/servers/echo-test` |
| `PUT` | `/api/portal/mcp/servers/{server_id}/group` |
| `POST` | `/api/portal/mcp/servers` |
| `PUT` | `/api/portal/mcp/servers/{server_id}` |
| `DELETE` | `/api/portal/mcp/servers/{server_id}` |
| `DELETE` | `/api/portal/mcp/servers/{server_id}/stale-tools` |
| `POST` | `/api/portal/mcp/servers/{server_id}/sync` |
| `GET` | `/api/portal/mcp/servers/{server_id}/usage` |
| `GET` | `/api/portal/mcp/servers/{server_id}/tools` |
| `POST` | `/api/portal/mcp/tools/{tool_id}/execute` |
| `GET` | `/api/portal/mcp/tools/{tool_id}/curl` |
| `PUT` | `/api/portal/mcp/tools/{tool_id}/credential-params` |
| `PUT` | `/api/portal/mcp/tools/{tool_id}/publish` |
| `GET` | `/api/portal/mcp/servers/{server_id}/outbound-logs` |
| `GET` | `/api/portal/mcp/outbound-summary/mine` |
| `GET` | `/api/portal/mcp/outbound-logs` |
| `GET` | `/api/portal/mcp/share-targets` |
| `POST` | `/api/portal/mcp/servers/{server_id}/shares` |
| `GET` | `/api/portal/mcp/shares/summary` |
| `GET` | `/api/portal/mcp/shares/sent` |
| `GET` | `/api/portal/mcp/shares/received` |
| `POST` | `/api/portal/mcp/shares/received/{share_id}/accept` |
| `POST` | `/api/portal/mcp/shares/received/{share_id}/reject` |
| `DELETE` | `/api/portal/mcp/shares/sent/{share_id}` |

## Portal · `mcp_service.py` → `/api/portal/mcp-service`（26）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/mcp-service/overview` |
| `GET` | `/api/portal/mcp-service/config` |
| `GET` | `/api/portal/mcp-service/audit/summary` |
| `GET` | `/api/portal/mcp-service/clients/{client_id}/usage` |
| `GET` | `/api/portal/mcp-service/audit` |
| `GET` | `/api/portal/mcp-service/audit/export` |
| `GET` | `/api/portal/mcp-service/audit/security` |
| `GET` | `/api/portal/mcp-service/audit/trend` |
| `GET` | `/api/portal/mcp-service/audit/security/alerts` |
| `PATCH` | `/api/portal/mcp-service/config` |
| `GET` | `/api/portal/mcp-service/clients` |
| `GET` | `/api/portal/mcp-service/clients/{client_id}/resource-options` |
| `GET` | `/api/portal/mcp-service/clients/{client_id}/tokens` |
| `DELETE` | `/api/portal/mcp-service/clients/{client_id}/tokens/{token_id}` |
| `POST` | `/api/portal/mcp-service/clients/{client_id}/tokens/delete` |
| `POST` | `/api/portal/mcp-service/clients/{client_id}/tokens/{token_id}/revoke` |
| `POST` | `/api/portal/mcp-service/clients/{client_id}/tokens/revoke-all` |
| `GET` | `/api/portal/mcp-service/grants` |
| `POST` | `/api/portal/mcp-service/grants/{grant_id}/revoke` |
| `POST` | `/api/portal/mcp-service/clients` |
| `PATCH` | `/api/portal/mcp-service/clients/{client_id}` |
| `DELETE` | `/api/portal/mcp-service/clients/{client_id}` |
| `POST` | `/api/portal/mcp-service/clients/{client_id}/secret` |
| `POST` | `/api/portal/mcp-service/clients/{client_id}/user-access-token` |
| `GET` | `/api/portal/mcp-service/methods` |
| `POST` | `/api/portal/mcp-service/playground/test` |

## Portal · `memory.py` → `/api/portal/memory`（31）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/memory/redis-vector-test` |
| `GET` | `/api/portal/memory/configs` |
| `PUT` | `/api/portal/memory/configs` |
| `POST` | `/api/portal/memory/test-embedding` |
| `GET` | `/api/portal/memory/index/status` |
| `POST` | `/api/portal/memory/index/rebuild` |
| `GET` | `/api/portal/memory/index/rebuild/{task_id}/events` |
| `POST` | `/api/portal/memory/vectors/rebuild` |
| `GET` | `/api/portal/memory/vectors/rebuild/{task_id}/events` |
| `GET` | `/api/portal/memory/summaries` |
| `GET` | `/api/portal/memory/daily-summaries` |
| `GET` | `/api/portal/memory/daily-summaries/{target_user_id}/{day}` |
| `POST` | `/api/portal/memory/daily-summaries/{target_user_id}/{day}/rebuild` |
| `DELETE` | `/api/portal/memory/daily-summaries/{target_user_id}/{day}` |
| `GET` | `/api/portal/memory/summaries/{target_user_id}/{conversation_id}` |
| `DELETE` | `/api/portal/memory/summaries/{target_user_id}/{conversation_id}` |
| `DELETE` | `/api/portal/memory/users/{target_user_id}` |
| `POST` | `/api/portal/memory/search-test` |
| `GET` | `/api/portal/memory/my/summaries` |
| `GET` | `/api/portal/memory/my/summaries/{conversation_id}` |
| `DELETE` | `/api/portal/memory/my/summaries/{conversation_id}` |
| `DELETE` | `/api/portal/memory/my/session-memory` |
| `GET` | `/api/portal/memory/my/ltm` |
| `PUT` | `/api/portal/memory/my/ltm` |
| `DELETE` | `/api/portal/memory/my/ltm/{key}` |
| `GET` | `/api/portal/memory/my/daily-summaries` |
| `GET` | `/api/portal/memory/my/daily-summaries/{day}` |
| `DELETE` | `/api/portal/memory/my/daily-summaries/{day}` |
| `POST` | `/api/portal/memory/my/daily-summaries/{day}/rebuild` |
| `POST` | `/api/portal/memory/consolidate` |
| `POST` | `/api/portal/memory/my/consolidate` |

## Portal · `menus.py` → `/api/portal/menus`（7）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/menus/nav` |
| `GET` | `/api/portal/menus/tree` |
| `GET` | `/api/portal/menus/catalog` |
| `PUT` | `/api/portal/menus/{node_id}` |
| `DELETE` | `/api/portal/menus/{node_id}` |
| `POST` | `/api/portal/menus/reorder` |
| `POST` | `/api/portal/menus/reset` |

## Portal · `metadata.py` → `/api/portal/metadata`（74）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/metadata/ragflow/health` |
| `GET` | `/api/portal/metadata/datasets` |
| `GET` | `/api/portal/metadata/dataset-permission-overview` |
| `GET` | `/api/portal/metadata/datasets/permission-summary` |
| `GET` | `/api/portal/metadata/datasets/accessible` |
| `POST` | `/api/portal/metadata/datasets` |
| `GET` | `/api/portal/metadata/datasets/check-unique` |
| `POST` | `/api/portal/metadata/datasets/{source_id}/clone` |
| `GET` | `/api/portal/metadata/datasets/drift-summary` |
| `GET` | `/api/portal/metadata/datasets/{dataset_id}` |
| `GET` | `/api/portal/metadata/datasets/{dataset_id}/permissions` |
| `GET` | `/api/portal/metadata/datasets/{dataset_id}/permissions/simulate` |
| `GET` | `/api/portal/metadata/candidates` |
| `POST` | `/api/portal/metadata/datasets/{dataset_id}/permissions` |
| `DELETE` | `/api/portal/metadata/datasets/{dataset_id}/permissions` |
| `PUT` | `/api/portal/metadata/datasets/{dataset_id}` |
| `DELETE` | `/api/portal/metadata/datasets/{dataset_id}` |
| `POST` | `/api/portal/metadata/datasets/batch-delete` |
| `GET` | `/api/portal/metadata/datasets/{dataset_id}/yaml` |
| `POST` | `/api/portal/metadata/datasets/{dataset_id}/rag/sync` |
| `GET` | `/api/portal/metadata/datasets/{dataset_id}/rag/sync/{task_id}/events` |
| `GET` | `/api/portal/metadata/drift-alerts` |
| `GET` | `/api/portal/metadata/datasets/{dataset_id}/drift-alerts` |
| `POST` | `/api/portal/metadata/drift-alerts/{alert_id}/resolve` |
| `POST` | `/api/portal/metadata/drift-alerts/{alert_id}/analyze-new-column` |
| `POST` | `/api/portal/metadata/drift-alerts/{alert_id}/analyze-update-comment` |
| `POST` | `/api/portal/metadata/datasets/{dataset_id}/recommend-column-semantic` |
| `POST` | `/api/portal/metadata/drift-alerts/batch-resolve` |
| `POST` | `/api/portal/metadata/datasets/{dataset_id}/drift-alerts/batch-resolve` |
| `POST` | `/api/portal/metadata/inspect-all` |
| `POST` | `/api/portal/metadata/datasets/{dataset_id}/inspect-schema` |
| `GET` | `/api/portal/metadata/inspect/{task_id}/events` |
| `GET` | `/api/portal/metadata/datasets/{dataset_id}/inspect/{task_id}/events` |
| `GET` | `/api/portal/metadata/cron-inspection` |
| `POST` | `/api/portal/metadata/cron-inspection` |
| `POST` | `/api/portal/metadata/cron-inspection/run` |
| `POST` | `/api/portal/metadata/datasets/{dataset_id}/metrics` |
| `PUT` | `/api/portal/metadata/metrics/{metric_id}` |
| `DELETE` | `/api/portal/metadata/metrics/{metric_id}` |
| `POST` | `/api/portal/metadata/metrics/batch-delete` |
| `GET` | `/api/portal/metadata/datasets/{dataset_id}/metrics` |
| `POST` | `/api/portal/metadata/datasets/{dataset_id}/relationships` |
| `PUT` | `/api/portal/metadata/relationships/{rel_id}` |
| `DELETE` | `/api/portal/metadata/relationships/{rel_id}` |
| `POST` | `/api/portal/metadata/relationships/batch-delete` |
| `GET` | `/api/portal/metadata/datasets/{dataset_id}/relationships` |
| `GET` | `/api/portal/metadata/all-tables` |
| `POST` | `/api/portal/metadata/datasets/{dataset_id}/tables` |
| `DELETE` | `/api/portal/metadata/datasets/{dataset_id}/tables/{table_name}` |
| `POST` | `/api/portal/metadata/datasets/{dataset_id}/tables/batch-delete` |
| `POST` | `/api/portal/metadata/datasets/{dataset_id}/metrics/recommend` |
| `POST` | `/api/portal/metadata/datasets/{dataset_id}/metrics/recommend/stream` |
| `POST` | `/api/portal/metadata/datasets/{dataset_id}/relationships/recommend` |
| `POST` | `/api/portal/metadata/datasets/{dataset_id}/relationships/recommend/stream` |
| `POST` | `/api/portal/metadata/datasets/{dataset_id}/enhance-metadata` |
| `GET` | `/api/portal/metadata/ai-analysis-config` |
| `POST` | `/api/portal/metadata/tables/import` |
| `POST` | `/api/portal/metadata/db/test-connection` |
| `POST` | `/api/portal/metadata/db/tables` |
| `POST` | `/api/portal/metadata/db/ddl` |
| `GET` | `/api/portal/metadata/db/connection-configs` |
| `POST` | `/api/portal/metadata/db/connection-configs` |
| `PUT` | `/api/portal/metadata/db/connection-configs/{config_id}` |
| `DELETE` | `/api/portal/metadata/db/connection-configs/{config_id}` |
| `POST` | `/api/portal/metadata/db/connection-configs/{config_id}/preview` |
| `POST` | `/api/portal/metadata/db/connection-configs/{config_id}/profile` |
| `POST` | `/api/portal/metadata/db/connection-configs/{config_id}/profile/cancel` |
| `GET` | `/api/portal/metadata/db/connection-configs/{config_id}/profile-task` |
| `GET` | `/api/portal/metadata/db/connection-configs/{config_id}/table-profiles/stats` |
| `GET` | `/api/portal/metadata/db/connection-configs/{config_id}/table-profiles` |
| `GET` | `/api/portal/metadata/db/connection-configs/{config_id}/table-profiles/related` |
| `GET` | `/api/portal/metadata/db/connection-configs/{config_id}/table-profiles/{table_name}` |
| `POST` | `/api/portal/metadata/db/connection-configs/{config_id}/import-preview-from-profiles` |
| `PUT` | `/api/portal/metadata/db/connection-configs/{config_id}/table-profiles/ignore` |

## Portal · `models.py` → `/api/portal/models`（6）

| Method | Path |
| --- | --- |
| `POST` | `/api/portal/models/discover` |
| `PUT` | `/api/portal/models/{model_id}` |
| `GET` | `/api/portal/models/{model_id}/references` |
| `DELETE` | `/api/portal/models/{model_id}` |
| `POST` | `/api/portal/models/{model_id}/test` |
| `POST` | `/api/portal/models/test-config` |

## Portal · `notifications.py` → `/api/portal/notifications`（6）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/notifications/config` |
| `GET` | `/api/portal/notifications/readiness` |
| `PUT` | `/api/portal/notifications/config` |
| `POST` | `/api/portal/notifications/test` |
| `GET` | `/api/portal/notifications/channels` |
| `PUT` | `/api/portal/notifications/channels` |

## Portal · `personal_skills.py` → `/api/portal/skills/personal`（26）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/skills/personal/share-targets` |
| `GET` | `/api/portal/skills/personal/shares/summary` |
| `GET` | `/api/portal/skills/personal/shares/sent` |
| `DELETE` | `/api/portal/skills/personal/shares/sent/{share_id}` |
| `GET` | `/api/portal/skills/personal/shares/received` |
| `POST` | `/api/portal/skills/personal/shares/received/{share_id}/accept` |
| `POST` | `/api/portal/skills/personal/shares/received/{share_id}/reject` |
| `POST` | `/api/portal/skills/personal/{skill_id}/shares` |
| `GET` | `/api/portal/skills/personal/{skill_id}` |
| `PUT` | `/api/portal/skills/personal/{skill_id}/group` |
| `PUT` | `/api/portal/skills/personal/{skill_id}/rename` |
| `GET` | `/api/portal/skills/personal/{skill_id}/export` |
| `GET` | `/api/portal/skills/personal/{skill_id}/download` |
| `GET` | `/api/portal/skills/personal/{skill_id}/preview` |
| `GET` | `/api/portal/skills/personal/{skill_id}/files` |
| `PUT` | `/api/portal/skills/personal/{skill_id}/files` |
| `POST` | `/api/portal/skills/personal/{skill_id}/files` |
| `POST` | `/api/portal/skills/personal/{skill_id}/upload` |
| `POST` | `/api/portal/skills/personal/{skill_id}/upload-archive` |
| `DELETE` | `/api/portal/skills/personal/{skill_id}/files` |
| `DELETE` | `/api/portal/skills/personal/{skill_id}` |
| `POST` | `/api/portal/skills/personal/{skill_id}/publication-requests` |
| `POST` | `/api/portal/skills/personal/{skill_id}/publication-requests/withdraw` |
| `GET` | `/api/portal/skills/personal/{skill_id}/publication-status` |
| `POST` | `/api/portal/skills/personal/import` |
| `PUT` | `/api/portal/skills/personal/{skill_id}/toggle` |

## Portal · `portal_prefs.py` → `/api/portal/portal-prefs`（10）

| Method | Path |
| --- | --- |
| `PUT` | `/api/portal/portal-prefs/pinned-conversations` |
| `PUT` | `/api/portal/portal-prefs/embed-tour` |
| `PUT` | `/api/portal/portal-prefs/history-sidebar` |
| `PUT` | `/api/portal/portal-prefs/left-sidebar` |
| `PUT` | `/api/portal/portal-prefs/routing` |
| `PUT` | `/api/portal/portal-prefs/ui-mode` |
| `PUT` | `/api/portal/portal-prefs/markdown-theme` |
| `PUT` | `/api/portal/portal-prefs/ignored-update-version` |
| `PUT` | `/api/portal/portal-prefs/agent-avatar` |
| `POST` | `/api/portal/portal-prefs/agent-avatar/upload` |

## Portal · `prompts.py` → `/api/portal/prompts`（8）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/prompts/` |
| `GET` | `/api/portal/prompts/detail` |
| `POST` | `/api/portal/prompts/test` |
| `POST` | `/api/portal/prompts/save` |
| `POST` | `/api/portal/prompts/optimize` |
| `POST` | `/api/portal/prompts/optimize/agent-editor` |
| `POST` | `/api/portal/prompts/optimize/task-instruction` |
| `GET` | `/api/portal/prompts/history` |

## Portal · `quota.py` → `/api/portal/quota`（10）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/quota/me` |
| `GET` | `/api/portal/quota/system` |
| `PUT` | `/api/portal/quota/system` |
| `DELETE` | `/api/portal/quota/system` |
| `GET` | `/api/portal/quota/users/{user_id}` |
| `PUT` | `/api/portal/quota/users/{user_id}` |
| `DELETE` | `/api/portal/quota/users/{user_id}` |
| `GET` | `/api/portal/quota/roles/{role_id}` |
| `PUT` | `/api/portal/quota/roles/{role_id}` |
| `DELETE` | `/api/portal/quota/roles/{role_id}` |

## Portal · `ragflow.py` → `/api/portal/ragflow`（57）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/ragflow/config` |
| `GET` | `/api/portal/ragflow/agents` |
| `GET` | `/api/portal/ragflow/datasets` |
| `GET` | `/api/portal/ragflow/datasets/discover` |
| `POST` | `/api/portal/ragflow/datasets/{dataset_id}/access-requests` |
| `GET` | `/api/portal/ragflow/access-requests/mine` |
| `GET` | `/api/portal/ragflow/access-requests/pending` |
| `GET` | `/api/portal/ragflow/access-requests/reviews` |
| `POST` | `/api/portal/ragflow/access-requests/{request_id}/approve` |
| `POST` | `/api/portal/ragflow/access-requests/{request_id}/reject` |
| `POST` | `/api/portal/ragflow/access-requests/{request_id}/cancel` |
| `POST` | `/api/portal/ragflow/health/scan` |
| `GET` | `/api/portal/ragflow/health` |
| `GET` | `/api/portal/ragflow/retrieval-stats` |
| `GET` | `/api/portal/ragflow/datasets/quota/me` |
| `POST` | `/api/portal/ragflow/datasets/{dataset_id}/visit` |
| `GET` | `/api/portal/ragflow/datasets/recent` |
| `POST` | `/api/portal/ragflow/datasets/{dataset_id}/favorite` |
| `DELETE` | `/api/portal/ragflow/datasets/{dataset_id}/favorite` |
| `GET` | `/api/portal/ragflow/datasets/{dataset_id}/quota` |
| `GET` | `/api/portal/ragflow/datasets/{dataset_id}/agents` |
| `POST` | `/api/portal/ragflow/datasets/sync` |
| `POST` | `/api/portal/ragflow/datasets` |
| `PUT` | `/api/portal/ragflow/datasets/{dataset_id}/metadata` |
| `GET` | `/api/portal/ragflow/datasets/{dataset_id}/edit-policy/candidates` |
| `PUT` | `/api/portal/ragflow/datasets/{dataset_id}/edit-policy` |
| `PUT` | `/api/portal/ragflow/datasets/{dataset_id}/folder-structure` |
| `DELETE` | `/api/portal/ragflow/datasets` |
| `GET` | `/api/portal/ragflow/datasets/{dataset_id}/documents` |
| `POST` | `/api/portal/ragflow/datasets/{dataset_id}/documents/{document_id}/chunks` |
| `PUT` | `/api/portal/ragflow/datasets/{dataset_id}/documents/{document_id}/chunks/{chunk_id}` |
| `DELETE` | `/api/portal/ragflow/datasets/{dataset_id}/documents/{document_id}/chunks/{chunk_id}` |
| `GET` | `/api/portal/ragflow/datasets/{dataset_id}/documents/{document_id}/chunks` |
| `POST` | `/api/portal/ragflow/datasets/{dataset_id}/documents/upload` |
| `POST` | `/api/portal/ragflow/datasets/{dataset_id}/documents/replace` |
| `GET` | `/api/portal/ragflow/datasets/{dataset_id}/images/source-info/{md_filename}` |
| `GET` | `/api/portal/ragflow/datasets/{dataset_id}/images/source/{file_name}` |
| `GET` | `/api/portal/ragflow/knowledge-images/vision-model` |
| `POST` | `/api/portal/ragflow/datasets/{dataset_id}/images/parse` |
| `POST` | `/api/portal/ragflow/datasets/{dataset_id}/images/commit` |
| `DELETE` | `/api/portal/ragflow/datasets/{dataset_id}/documents` |
| `PUT` | `/api/portal/ragflow/datasets/{dataset_id}/documents/{document_id}` |
| `POST` | `/api/portal/ragflow/datasets/{dataset_id}/documents/parse` |
| `POST` | `/api/portal/ragflow/retrieval-test` |
| `GET` | `/api/portal/ragflow/datasets/{dataset_id}/permissions` |
| `GET` | `/api/portal/ragflow/owner-candidates` |
| `POST` | `/api/portal/ragflow/datasets/{dataset_id}/owner` |
| `GET` | `/api/portal/ragflow/metrics/summary` |
| `GET` | `/api/portal/ragflow/datasets/{dataset_id}/documents/{document_id}/file` |
| `GET` | `/api/portal/ragflow/documents/{document_id}/file` |
| `GET` | `/api/portal/ragflow/datasets/{dataset_id}/portal` |
| `GET` | `/api/portal/ragflow/datasets/{dataset_id}/documents/{document_id}/portal` |
| `POST` | `/api/portal/ragflow/datasets/{dataset_id}/ai-analyze` |
| `GET` | `/api/portal/ragflow/datasets/{dataset_id}/audit-logs` |
| `GET` | `/api/portal/ragflow/audit-logs` |
| `POST` | `/api/portal/ragflow/datasets/{dataset_id}/permissions` |
| `DELETE` | `/api/portal/ragflow/datasets/{dataset_id}/permissions` |

## Portal · `resource_square.py` → `/api/portal/resource-square`（4）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/resource-square/knowledge` |
| `GET` | `/api/portal/resource-square/datasets` |
| `GET` | `/api/portal/resource-square/datasets/{dataset_id}` |
| `GET` | `/api/portal/resource-square/knowledge/{dataset_id}` |

## Portal · `roles.py` → `/api/portal/roles`（7）

| Method | Path |
| --- | --- |
| `PUT` | `/api/portal/roles/{role_id}` |
| `DELETE` | `/api/portal/roles/{role_id}` |
| `GET` | `/api/portal/roles/{role_id}/users` |
| `POST` | `/api/portal/roles/{role_id}/users` |
| `POST` | `/api/portal/roles/{role_id}/users/remove` |
| `GET` | `/api/portal/roles/{role_id}/permissions` |
| `PUT` | `/api/portal/roles/{role_id}/permissions` |

## Portal · `saved_reports.py` → `/api/portal/saved-reports`（19）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/saved-reports/source-options` |
| `POST` | `/api/portal/saved-reports/preview-sql` |
| `GET` | `/api/portal/saved-reports/{report_id}` |
| `POST` | `/api/portal/saved-reports/{report_id}/preview` |
| `PUT` | `/api/portal/saved-reports/{report_id}/prefs` |
| `DELETE` | `/api/portal/saved-reports/{report_id}` |
| `PUT` | `/api/portal/saved-reports/{report_id}` |
| `PUT` | `/api/portal/saved-reports/{report_id}/shares` |
| `POST` | `/api/portal/saved-reports/{report_id}/copy` |
| `GET` | `/api/portal/saved-reports/{report_id}/runs` |
| `GET` | `/api/portal/saved-reports/{report_id}/runs/{run_id}` |
| `GET` | `/api/portal/saved-reports/{report_id}/subscription` |
| `PUT` | `/api/portal/saved-reports/{report_id}/subscription` |
| `POST` | `/api/portal/saved-reports/{report_id}/subscription/pause` |
| `POST` | `/api/portal/saved-reports/{report_id}/subscription/resume` |
| `POST` | `/api/portal/saved-reports/{report_id}/subscription/run` |
| `DELETE` | `/api/portal/saved-reports/{report_id}/subscription` |
| `POST` | `/api/portal/saved-reports/{report_id}/analyze` |
| `POST` | `/api/portal/saved-reports/{report_id}/execute` |

## Portal · `scenario_templates.py` → `/api/portal/scenario-templates`（6）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/scenario-templates/instances` |
| `GET` | `/api/portal/scenario-templates/instances/{instance_id}` |
| `GET` | `/api/portal/scenario-templates/{template_id}` |
| `GET` | `/api/portal/scenario-templates/{template_id}/resource-options` |
| `POST` | `/api/portal/scenario-templates/{template_id}/precheck` |
| `POST` | `/api/portal/scenario-templates/{template_id}/install` |

## Portal · `script_tools.py` → `/api/portal/tools`（8）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/tools/script/capabilities` |
| `GET` | `/api/portal/tools/script` |
| `POST` | `/api/portal/tools/script` |
| `PUT` | `/api/portal/tools/script/{tool_id}` |
| `POST` | `/api/portal/tools/script/{tool_id}/reset-to-builtin` |
| `DELETE` | `/api/portal/tools/script/{tool_id}` |
| `POST` | `/api/portal/tools/script/batch-group` |
| `POST` | `/api/portal/tools/script/preview` |

## Portal · `secrets.py` → `/api/portal/secrets`（30）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/secrets/usage` |
| `GET` | `/api/portal/secrets/usage/stats` |
| `GET` | `/api/portal/secrets/audit` |
| `GET` | `/api/portal/secrets/{secret_id}/fields` |
| `GET` | `/api/portal/secrets/picker` |
| `GET` | `/api/portal/secrets/policy` |
| `PATCH` | `/api/portal/secrets/policy` |
| `GET` | `/api/portal/secrets/prefs` |
| `PATCH` | `/api/portal/secrets/prefs` |
| `GET` | `/api/portal/secrets/bindings` |
| `POST` | `/api/portal/secrets/check-binding` |
| `GET` | `/api/portal/secrets/platform-targets` |
| `GET` | `/api/portal/secrets/mcp-targets` |
| `POST` | `/api/portal/secrets/bindings/batch` |
| `POST` | `/api/portal/secrets/bindings` |
| `DELETE` | `/api/portal/secrets/bindings` |
| `POST` | `/api/portal/secrets/admin` |
| `GET` | `/api/portal/secrets/admin` |
| `GET` | `/api/portal/secrets/admin/{secret_id}/structure` |
| `POST` | `/api/portal/secrets/admin/{secret_id}/grants` |
| `DELETE` | `/api/portal/secrets/admin/{secret_id}/grants` |
| `POST` | `/api/portal/secrets/admin/{secret_id}/disable` |
| `POST` | `/api/portal/secrets/admin/{secret_id}/status` |
| `GET` | `/api/portal/secrets/{secret_id}` |
| `PATCH` | `/api/portal/secrets/{secret_id}` |
| `DELETE` | `/api/portal/secrets/{secret_id}` |
| `POST` | `/api/portal/secrets/{secret_id}/rotate` |
| `POST` | `/api/portal/secrets/{secret_id}/status` |
| `GET` | `/api/portal/secrets/{secret_id}/value` |
| `POST` | `/api/portal/secrets/locate-preview` |

## Portal · `skill_gallery.py` → `/api/portal/skills/gallery`（2）

| Method | Path |
| --- | --- |
| `POST` | `/api/portal/skills/gallery/events` |
| `GET` | `/api/portal/skills/gallery/{skill_id}` |

## Portal · `skills.py` → `/api/portal/skills`（24）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/skills/stats` |
| `GET` | `/api/portal/skills/bindings` |
| `GET` | `/api/portal/skills/publication-requests` |
| `GET` | `/api/portal/skills/publication-requests/{version_id}` |
| `GET` | `/api/portal/skills/publication-requests/{version_id}/file` |
| `POST` | `/api/portal/skills/publication-requests/{version_id}/approve` |
| `POST` | `/api/portal/skills/publication-requests/{version_id}/reject` |
| `GET` | `/api/portal/skills/publications` |
| `POST` | `/api/portal/skills/publications/{version_id}/revoke` |
| `GET` | `/api/portal/skills/{skill_id}/preview` |
| `PUT` | `/api/portal/skills/{skill_id}/group` |
| `GET` | `/api/portal/skills/{skill_id}` |
| `GET` | `/api/portal/skills/{skill_id}/files` |
| `GET` | `/api/portal/skills/{skill_id}/export` |
| `GET` | `/api/portal/skills/{skill_id}/download` |
| `PUT` | `/api/portal/skills/{skill_id}/files` |
| `POST` | `/api/portal/skills/{skill_id}/files` |
| `POST` | `/api/portal/skills/{skill_id}/upload` |
| `DELETE` | `/api/portal/skills/{skill_id}/files` |
| `DELETE` | `/api/portal/skills/{skill_id}` |
| `POST` | `/api/portal/skills/{skill_id}/upload-archive` |
| `POST` | `/api/portal/skills/import` |
| `PUT` | `/api/portal/skills/{skill_id}/rename` |
| `PUT` | `/api/portal/skills/{skill_id}/toggle` |

## Portal · `slash_commands.py` → `/api/portal/slash-commands`（5）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/slash-commands/` |
| `POST` | `/api/portal/slash-commands/reorder` |
| `POST` | `/api/portal/slash-commands/` |
| `PUT` | `/api/portal/slash-commands/{cmd_id}` |
| `DELETE` | `/api/portal/slash-commands/{cmd_id}` |

## Portal · `system.py` → `/api/portal/system`（31）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/system/configs/{key}/history` |
| `POST` | `/api/portal/system/test-connection/{component}` |
| `POST` | `/api/portal/system/redis/keys` |
| `POST` | `/api/portal/system/redis/flush` |
| `POST` | `/api/portal/system/redis/delete-keys` |
| `POST` | `/api/portal/system/redis/rebuild-vectors` |
| `GET` | `/api/portal/system/redis/rebuild-vectors/{task_id}/events` |
| `GET` | `/api/portal/system/redis/keys-list` |
| `GET` | `/api/portal/system/redis/key-detail` |
| `DELETE` | `/api/portal/system/redis/key` |
| `GET` | `/api/portal/system/setup-checklist` |
| `PUT` | `/api/portal/system/setup-checklist` |
| `GET` | `/api/portal/system/configs` |
| `PUT` | `/api/portal/system/configs` |
| `POST` | `/api/portal/system/configs/email/test` |
| `POST` | `/api/portal/system/configs/image-models` |
| `POST` | `/api/portal/system/configs/image-generation/test-edit` |
| `POST` | `/api/portal/system/configs/image-generation/test` |
| `GET` | `/api/portal/system/configs/image-generation/status` |
| `GET` | `/api/portal/system/branding` |
| `PUT` | `/api/portal/system/branding` |
| `POST` | `/api/portal/system/branding/icon` |
| `POST` | `/api/portal/system/branding/icon/reset` |
| `GET` | `/api/portal/system/logs/config` |
| `POST` | `/api/portal/system/logs/config` |
| `GET` | `/api/portal/system/logs/partitions` |
| `POST` | `/api/portal/system/logs/cleanup` |
| `GET` | `/api/portal/system/tour` |
| `PUT` | `/api/portal/system/tour` |
| `GET` | `/api/portal/system/update-check` |
| `POST` | `/api/portal/system/update-check` |

## Portal · `tool_bundles.py` → `/api/portal/tools`（3）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/tools/export` |
| `POST` | `/api/portal/tools/import/precheck` |
| `POST` | `/api/portal/tools/import` |

## Portal · `tools.py` → `/api/portal/tools`（6）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/tools/mcp` |
| `GET` | `/api/portal/tools/forbidden-catalog` |
| `PUT` | `/api/portal/tools/{tool_id}` |
| `POST` | `/api/portal/tools/batch-group` |
| `DELETE` | `/api/portal/tools/{tool_id}` |
| `POST` | `/api/portal/tools/preview` |

## Portal · `user_import.py` → `/api/portal/management`（4）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/management/users/import/template` |
| `POST` | `/api/portal/management/users/import/preview` |
| `POST` | `/api/portal/management/users/import/check` |
| `POST` | `/api/portal/management/users/import/confirm` |

## Portal · `web_preview.py` → `/api/portal/web-preview`（1）

| Method | Path |
| --- | --- |
| `POST` | `/api/portal/web-preview/embed-check` |

## Portal · `workbench.py` → `/api/portal/workbench`（1）

| Method | Path |
| --- | --- |
| `GET` | `/api/portal/workbench/home` |

## V1 · `browser.py` → `/api/v1/chat/browser`（14）

| Method | Path |
| --- | --- |
| `GET` | `/api/v1/chat/browser/environment` |
| `POST` | `/api/v1/chat/browser/environment/install/stream` |
| `GET` | `/api/v1/chat/browser/profiles` |
| `DELETE` | `/api/v1/chat/browser/profiles/clear` |
| `POST` | `/api/v1/chat/browser/sessions/open` |
| `GET` | `/api/v1/chat/browser/sessions/active` |
| `GET` | `/api/v1/chat/browser/sessions/{session_id}` |
| `PUT` | `/api/v1/chat/browser/sessions/{session_id}/policy` |
| `POST` | `/api/v1/chat/browser/sessions/{session_id}/detach` |
| `POST` | `/api/v1/chat/browser/sessions/{session_id}/continue` |
| `DELETE` | `/api/v1/chat/browser/sessions/{session_id}` |
| `POST` | `/api/v1/chat/browser/sessions/{session_id}/viewer-token` |
| `GET` | `/api/v1/chat/browser/sessions/{session_id}/snapshot` |
| `GET` | `/api/v1/chat/browser/sessions/{session_id}/screenshot` |

## V1 · `chat.py` → `/api/v1/chat`（46）

| Method | Path |
| --- | --- |
| `GET` | `/api/v1/chat/generated-files/{artifact_id}` |
| `POST` | `/api/v1/chat/generated-files/{artifact_id}/relocate` |
| `GET` | `/api/v1/chat/artifacts` |
| `GET` | `/api/v1/chat/artifacts/counts` |
| `GET` | `/api/v1/chat/reusable-results` |
| `GET` | `/api/v1/chat/greeting` |
| `GET` | `/api/v1/chat/dataset-menu` |
| `POST` | `/api/v1/chat/cancel` |
| `POST` | `/api/v1/chat/dataset-menu/click` |
| `POST` | `/api/v1/chat/dataset-menu/click/clear` |
| `POST` | `/api/v1/chat/dataset-menu/refresh-group-questions` |
| `POST` | `/api/v1/chat/dataset-menu/recommend-table-questions` |
| `GET` | `/api/v1/chat/conversation/{conversation_id}/run-status` |
| `GET` | `/api/v1/chat/active-runs` |
| `GET` | `/api/v1/chat/conversation/{conversation_id}/stream-events` |
| `GET` | `/api/v1/chat/conversation/{conversation_id}` |
| `GET` | `/api/v1/chat/conversation/{conversation_id}/context-usage` |
| `POST` | `/api/v1/chat/conversation/{conversation_id}/finalize` |
| `GET` | `/api/v1/chat/conversation/{conversation_id}/context_compactions` |
| `GET` | `/api/v1/chat/admin/conversation/{conversation_id}/context_compactions` |
| `POST` | `/api/v1/chat/conversation/{conversation_id}/context_compactions/manual` |
| `GET` | `/api/v1/chat/conversation/{conversation_id}/model_calls` |
| `POST` | `/api/v1/chat/completions` |
| `POST` | `/api/v1/chat/permissions/{permission_request_id}/confirm` |
| `GET` | `/api/v1/chat/permissions/grants/{conversation_id}` |
| `DELETE` | `/api/v1/chat/permissions/grants/{conversation_id}/{tool_name}` |
| `POST` | `/api/v1/chat/external-executions/{external_execution_request_id}/resume` |
| `GET` | `/api/v1/chat/home-context` |
| `POST` | `/api/v1/chat/home-recommendations` |
| `GET` | `/api/v1/chat/history` |
| `GET` | `/api/v1/chat/admin/history` |
| `DELETE` | `/api/v1/chat/history/{trace_id}` |
| `POST` | `/api/v1/chat/history/batch-delete` |
| `POST` | `/api/v1/chat/history/truncate` |
| `GET` | `/api/v1/chat/logs/{trace_id}` |
| `GET` | `/api/v1/chat/admin/logs/{trace_id}` |
| `POST` | `/api/v1/chat/agents/{agent_id}/chat` |
| `GET` | `/api/v1/chat/export/data/{trace_id}` |
| `POST` | `/api/v1/chat/upload` |
| `GET` | `/api/v1/chat/active` |
| `POST` | `/api/v1/chat/active` |
| `GET` | `/api/v1/chat/conversation/{conversation_id}/ownership` |
| `GET` | `/api/v1/chat/conversation/{conversation_id}/resource-scope` |
| `PUT` | `/api/v1/chat/conversation/{conversation_id}/resource-scope` |
| `GET` | `/api/v1/chat/conversation/{conversation_id}/routing` |
| `PUT` | `/api/v1/chat/conversation/{conversation_id}/routing` |

## V1 · `chatbi.py` → `/api/v1/chatbi`（2）

| Method | Path |
| --- | --- |
| `POST` | `/api/v1/chatbi/sql/execute` |
| `POST` | `/api/v1/chatbi/sql/checkauth` |

## V1 · `code_execution.py` → `/api/v1/chat/code-executions`（2）

| Method | Path |
| --- | --- |
| `POST` | `/api/v1/chat/code-executions/stream` |
| `POST` | `/api/v1/chat/code-executions/{execution_id}/stop` |

## V1 · `embed.py` → `/api/v1/embed`（3）

| Method | Path |
| --- | --- |
| `POST` | `/api/v1/embed/tickets` |
| `POST` | `/api/v1/embed/miniprogram/session` |
| `POST` | `/api/v1/embed/tickets/exchange` |

## V1 · `event_ingest.py` → `/api/v1/events`（2）

| Method | Path |
| --- | --- |
| `POST` | `/api/v1/events/in/{source_key}` |
| `GET` | `/api/v1/events/{event_id}` |

## V1 · `file_share.py` → `/api/v1/share/file`（5）

| Method | Path |
| --- | --- |
| `GET` | `/api/v1/share/file/{share_id}` |
| `POST` | `/api/v1/share/file/{share_id}/unlock` |
| `GET` | `/api/v1/share/file/{share_id}/raw` |
| `GET` | `/api/v1/share/file/{share_id}/text` |
| `GET` | `/api/v1/share/file/{share_id}/download` |

## V1 · `fs.py` → `/api/v1/chat/fs`（18）

| Method | Path |
| --- | --- |
| `GET` | `/api/v1/chat/fs/list` |
| `GET` | `/api/v1/chat/fs/preview` |
| `GET` | `/api/v1/chat/fs/download` |
| `PUT` | `/api/v1/chat/fs/write` |
| `POST` | `/api/v1/chat/fs/create-entry` |
| `POST` | `/api/v1/chat/fs/rename-entry` |
| `POST` | `/api/v1/chat/fs/delete-entry` |
| `POST` | `/api/v1/chat/fs/restore-entry` |
| `POST` | `/api/v1/chat/fs/purge-entry` |
| `POST` | `/api/v1/chat/fs/empty-trash` |
| `POST` | `/api/v1/chat/fs/copy-to-workspace` |
| `POST` | `/api/v1/chat/fs/upload` |
| `POST` | `/api/v1/chat/fs/extract` |
| `GET` | `/api/v1/chat/fs/search` |
| `GET` | `/api/v1/chat/fs/recent-files` |
| `PUT` | `/api/v1/chat/fs/recent-files` |
| `GET` | `/api/v1/chat/fs/browser-prefs` |
| `PUT` | `/api/v1/chat/fs/browser-prefs` |

## V1 · `sandbox.py` → `/api/v1`（15）

| Method | Path |
| --- | --- |
| `GET` | `/api/v1/admin/sandbox/docker/prebuild-status` |
| `POST` | `/api/v1/admin/sandbox/docker/prebuild` |
| `POST` | `/api/v1/admin/sandbox/docker/prebuild/stream` |
| `POST` | `/api/v1/sandbox/docker/workspace/ensure` |
| `POST` | `/api/v1/sandbox/docker/workspace/stop` |
| `POST` | `/api/v1/sandbox/docker/workspace/restart` |
| `POST` | `/api/v1/sandbox/docker/workspace/exec` |
| `GET` | `/api/v1/sandbox/docker/workspace/status` |
| `POST` | `/api/v1/sandbox/k8s/workspace/ensure` |
| `POST` | `/api/v1/sandbox/k8s/workspace/stop` |
| `POST` | `/api/v1/sandbox/k8s/workspace/restart` |
| `GET` | `/api/v1/sandbox/k8s/workspace/status` |
| `POST` | `/api/v1/sandbox/k8s/workspace/exec` |
| `POST` | `/api/v1/admin/sandbox/{policy}/test-connection` |
| `POST` | `/api/v1/admin/sandbox/k8s/check-rbac` |

## V1 · `schema.py` → `/api/v1`（1）

| Method | Path |
| --- | --- |
| `POST` | `/api/v1/schema` |

## V1 · `share.py` → `/api/v1/share`（3）

| Method | Path |
| --- | --- |
| `GET` | `/api/v1/share/{share_id}` |
| `POST` | `/api/v1/share/{share_id}/unlock` |
| `GET` | `/api/v1/share/{share_id}/content` |

## V1 · `tasks.py` → `/api/v1/tasks`（12）

| Method | Path |
| --- | --- |
| `POST` | `/api/v1/tasks/` |
| `GET` | `/api/v1/tasks/` |
| `GET` | `/api/v1/tasks/report-subscriptions` |
| `PATCH` | `/api/v1/tasks/report-subscriptions/{subscription_id}/status` |
| `POST` | `/api/v1/tasks/report-subscriptions/{subscription_id}/run` |
| `DELETE` | `/api/v1/tasks/report-subscriptions/{subscription_id}` |
| `GET` | `/api/v1/tasks/execution-history` |
| `GET` | `/api/v1/tasks/{task_id}` |
| `PATCH` | `/api/v1/tasks/{task_id}` |
| `DELETE` | `/api/v1/tasks/{task_id}` |
| `POST` | `/api/v1/tasks/{task_id}/run` |
| `GET` | `/api/v1/tasks/{task_id}/logs` |

## V1 · `users.py` → `/api/v1/users`（1）

| Method | Path |
| --- | --- |
| `GET` | `/api/v1/users/profile` |

