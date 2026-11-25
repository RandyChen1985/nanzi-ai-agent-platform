# 应用开放安全 · 能力包业务预设（管理台 UX）

| 项 | 内容 |
| --- | --- |
| 日期 | 2026-11-24 |
| 状态 | 已确认；随管理详情 UI 落地 |
| 范围 | 仅 `AppCenterAdminDetail`「开放与安全 → 能力包」展示层 |
| 相关 | [`2026-11-24-app-open-api-security-design.md`](./2026-11-24-app-open-api-security-design.md)、[`2026-11-24-platform-lab-design.md`](./2026-11-24-platform-lab-design.md) |

---

## 1. 问题

管理台一次平铺六个能力包 + 技术 code，运营扫视成本高；下游 Lab/集成文档若只列 code、不讲「先开哪些预设」，联调容易卡在 `open_security_required` / 缺包。

## 2. 方案（已选）

**业务预设为主、细项进高级。** 后端仍只存 `capability_packs` 字符串数组，网关映射不变。

### 2.1 预设 ↔ 包

| 预设 id | 人话 | 写入的包 |
| --- | --- | --- |
| `run_agent` | 跑智能体（读目录 · 过门禁 · 调绑定 Agent） | `app.catalog.read` + `app.gate` + `app.invoke` |
| `external_link` | 外链打开 | `app.external_ticket` |
| `publish_event` | 投事件（含试跑） | `event.publish` |
| `notify_test` | 试通知（未接线时灰字提示） | `notify.test` |

### 2.2 交互

- 勾选预设：对该组包做 **并集加入** `selectedPacks`。
- 取消预设：仅移除该预设对应包，不碰其他预设已开的包。
- 预设勾选态：当且仅当该组包 **全部已在** `selectedPacks` 中。
- 高级折叠（默认收起）：六个原包 + 只读 code；与预设双向同步。
- 主界面不默认展示技术码。

### 2.3 不动

IP 白名单、App 凭证轮换、运行启停、Tab 分区、Admin/开放 API、网关 `require_app_caller`、库字段。

## 3. 下游文档

- Platform Lab 设计 / inventory 须写明：开放安全前置、会话 vs `X-App-Id`/`X-App-Secret`、预设与包对照、新增 open-security / dry-run / notify 路由。
- 禁止再写「只贴用户 token 即可调 gate/invoke」。

## 4. 成功标准

1. 管理详情安全页默认看见 ≤4 个人话预设，六包在高级里。
2. 勾「跑智能体」后保存，库内含三包；取消后三包去掉、其他预设不受影响。
3. Lab 文档按预设说明即可完成 `platform-lab` 联调前置。
