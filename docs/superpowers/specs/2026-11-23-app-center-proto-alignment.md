# 应用中心：原型对照与落地节奏（短表）

| 项 | 内容 |
| --- | --- |
| 日期 | 2026-11-23 |
| 原型 | `/Users/xieyue/kscc/app-center-proto` |
| 节奏 | **C 短映射 → A 发现面 → B1 管理独立 API+审核壳 → B2 入驻/发布向导** |

---

## 1. 字段对照（原型 ↔ NanZi）

| 原型 | NanZi 现状 | A 阶段怎么用 | B 阶段 |
| --- | --- | --- | --- |
| `id` | `app_id` | 直接等同 | — |
| `name` / `desc` | `name` / `description` / `fullDescription` | 卡片 + 详情 | — |
| `cat` | `category` | 侧栏分类 | 可扩展预置分类树 |
| `dev` | `publisher` | 卡片副文案 | 开发者入驻主体 |
| `url` | `path`（站内）或 `external_url` | 打开：站内 `router.push` / 外链 ticket | 发布向导主字段 |
| `openMode` tab/iframe | 无 | A 默认：站内路由 / 外链新标签 | 新列 + 管理配置 |
| `status` online/pending/offline | `listing_status` + `runtime_enabled` + badge | 产品文案映射展示 | 审核队列专用 pending |
| `visibility` / `sso` | `open_permission` 粗粒度 | 详情只读提示 | 部门/角色可见 + SSO 标记 |
| `rating` / `downloads` | 无 | A 用「常用 / 能力 / 顺序」近似榜 | 可选指标表 |
| 收藏 | `pinned` localStorage | 侧栏「我的收藏」= 常用 | 可上云 |
| 审核队列 | 无独立态 | A 不做 | B1 审核中心 |
| Agent 绑定 / invoke | `bound_agent_id` + `/invoke` | 打开站内壳后沿用 | 管理配置页保留 |

**硬边界**：NanZi 仍是「能力底座上的场景 App」；原型「商店分发」体验叠在发现面，不拆掉 invoke / 门禁 / 审计。

---

## 2. 本轮交付（A）

- 用户发现面：顶栏搜索 + 管理入口、左侧分类/收藏、Hero、主题 chips、精选卡片、三榜近似、详情抽屉产品化
- 不改后端表结构；不引入真实评分/下载量
- 管理 API 独立收口与审核流 → **下一轮 B1**

---

## 3. B1 / B2 落地（已实现）

| 项 | 落地 |
| --- | --- |
| 管理 API | `PATCH /admin/apps/{id}/runtime\|listing\|binding\|meta` 与旧 `/apps/{id}/…` 双挂；`POST /admin/apps/{id}/review`；`GET /admin/stats` |
| 表字段 | V236/V136：`open_mode` / `visibility_mode` / `visibility_scope` / `sso_enabled` / `version_label` |
| 审核 | `draft`=待审核 → approve=`published` / reject=`unpublished` |
| 入驻 | `/dashboard/app-center-onboard`（localStorage 档案） |
| 发布 | `/dashboard/app-center-publish` → `POST /apps/publish`（external + draft） |
| 管理台 | 四栏：概览 / 应用 / 审核 / 成员 |
| 发现面 | 「发布应用」+ 侧栏开发者入口 |
