# 应用中心 Phase 1 上线核对清单

依据：`docs/superpowers/specs/2026-11-20-app-center-mozi-design.md` §5/§6/§3.6  
计划：`docs/superpowers/plans/2026-11-20-app-center-phase1.md`

## 1. 数据库（成对）

| 环境库型 | 迁移 | 状态 |
| --- | --- | --- |
| PostgreSQL | `db-prod-pg/V133-create-app-catalog.sql` | 本机已导入则勾 |
| PostgreSQL | `db-prod-pg/V134-create-app-catalog-audit-logs.sql` | catalog 变更审计 |
| MySQL | `db-prod/V233-create-app-catalog.sql` | 目标环境按库型导入 |
| MySQL | `db-prod/V234-create-app-catalog-audit-logs.sql` | catalog 变更审计 |

核对：

```sql
SELECT app_id, listing_status, runtime_enabled, bound_agent_id
FROM ai_app_catalog ORDER BY sort_order;
```

## 2. 部署目录 / 静态资源

- [ ] 后端代码含 `app/services/app_center/`、`app/models/app_catalog.py`
- [ ] 前端 `frontend/dist` 已重建（含 `AppCenterAdmin` 上下架/绑定）
- [ ] 服务进程已重启以加载新路由与 ORM

## 3. 权限与绑定

- [ ] 菜单：`menu:app_center_admin`、`element:app_center:manage`、`element:app_center:open`
- [ ] **给需要看目录的角色授予** `element:app_center:open`（或 `…:open:{app_id}`）；未授权用户目录会被过滤为空
- [ ] 管理员可进 `/dashboard/app-center-admin`（admin 不受 open 过滤）；管理 UX 为**列表扫视 + 点「配置」进入单应用配置页**（见 `docs/superpowers/specs/2026-11-20-app-center-feishu-maturity-design.md`）
- [ ] 各上线 App 在管理台绑定已发布 Agent（或保留环境变量覆盖）

## 4. 安全冒烟

- [ ] 下架后：用户目录 `GET /api/portal/app-center/apps` 不再出现该 app
- [ ] 下架后：直链打开仍可能进页面，但属产品选择；**运行停用**才拒绝 `/invoke`
- [ ] 运行停用：`POST .../invoke` → `runtime_disabled`
- [ ] 无 `element:app_center:open*` 的非 admin：门禁 `open_denied`（带 permissions 时）

## 5. 语义提醒

| 操作 | 效果 |
| --- | --- |
| 目录下架 `unpublished` | 停止发现 |
| 运行停用 `runtime_enabled=false` | 拒绝新执行 |

二者必须分开验收，不可互相替代。
