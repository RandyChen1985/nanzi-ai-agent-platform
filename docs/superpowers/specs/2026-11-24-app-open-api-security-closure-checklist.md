# 应用开放接口 · 存量收口清单

> 政策见 [`2026-11-24-app-open-api-security-design.md`](./2026-11-24-app-open-api-security-design.md) §7。

| 路径 | 现状 | 迁入包 | 关闭 / 例外 | 负责人 |
| --- | --- | --- | --- | --- |
| `POST/GET .../app-center/apps/{id}/gate\|invoke\|…` | 未配开放安全 → `open_security_required`；已配验能力包 | `app.*` 六包子集 | 旧门禁旁路已关 | 平台 |
| `POST .../apps/{id}/events/dry-run` | 须 `event.publish` + 开放安全 | `event.publish` | **已挂网关**；试跑不落库。V1 HMAC 入站仍属来源密钥例外（待迁） | 平台 |
| `POST .../apps/{id}/notify/test` | 须 `notify.test` + **用户会话** | `notify.test` | **已挂网关**；纯 App 机器凭证 → `notify_test_session_required` | 平台 |
| `POST /api/v1/events/in/{source_key}` | 仅来源 HMAC，不验 App 能力包 | `event.publish`（目标） | **例外未收口**：对外 Webhook 存量依赖；后续要求带 `X-App-*` 或绑定来源→App | 待指派 |
| 仅用户 API Key 调 V1 全能接口 | 人权限模型，非 App 开放包 | 按能力拆包 | 未收口；文档禁止「只贴 token」作 App 集成指引 | 待指派 |
