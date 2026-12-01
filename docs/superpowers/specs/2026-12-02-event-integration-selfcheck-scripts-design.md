# 事件对接自检 + 可运行脚本导出

| 项 | 内容 |
| --- | --- |
| 状态 | 已批准；实现计划见 `docs/superpowers/plans/2026-12-02-event-integration-selfcheck-scripts.md` |
| 日期 | 2026-12-02 |
| 拍板 | 方案 **C**：门户一键验通 + 导出可运行脚本（密钥默认占位） |
| 关联 | `2026-11-30-event-center-integration-help-design.md`；`2026-12-01-event-outcome-query-access-log-design.md`；`frontend/src/utils/eventIntegrationGuide.ts` |

---

## 1. 问题

事件中心对外对接路径已经打通（HMAC 入站 + Bearer 查结局 + IP 策略），但对接仍难：

1. 管理员只能靠手册与手工 curl，无法在门户 **一分钟内**确认「签名 / IP / 路由 / 查结局」哪一步坏了。
2. 对接说明是 Markdown，对方仍要自己拼 HMAC 与轮询；失败时猜 401/403/无路由。
3. 现有「试投」只验映射，不走真实入站验签与查结局路径。

---

## 2. 目标 / 非目标

**目标**

- 管理员在来源详情点「一键验通」，就地看到分步结果（通过/失败 + 人话原因）。
- 对接方可下载/复制 **bash 脚本**（可选附同等 Python），改 `SECRET` 后在本机跑通：入站 → 拿 `event_id` → 轮询结局至终态或超时。
- 对接 Markdown 顶部收敛为「三步 + 指向脚本」；长说明后置。
- 自检产生的入站事件可识别（`external_id` 前缀 `nanzi-probe-`），不另造表。

**非目标（本期不做）**

- 主动 webhook / 回调对方 URL。
- 统一鉴权改造（HMAC 与 Bearer 合并为单种凭证）。
- 改 V1 `eventOutcome` 字段语义或对外状态机重命名。
- 自检为等 Agent `done` 而长时间阻塞（验通只保证入站+查结局鉴权与路由可达）。
- 替用户自动改 IP 策略。
- 默认把明文密钥写进导出脚本（须二次确认才可填入）。

---

## 3. 方案选择（已拍板）

| 议题 | 选择 |
| --- | --- |
| 范围 | **C**：门户自检 + 导出脚本 |
| 自检调用路径 | 服务端持密钥签 body，走与生产一致的 ingest / outcome 能力（非仅 dry-run 映射） |
| 自检是否等 Agent | **不等**；查结局 200 且能解析 outcome 即「查结局通」；若 `runs[].state` 仍为 queued 则标注「鉴权 OK，结局待执行」 |
| 脚本形态 | **bash（curl + openssl）为主**；可附同等 Python；密钥默认占位符 |
| 探针事件 | `external_id` 以 `nanzi-probe-` 开头；列表可筛，不新表 |
| UI 入口 | 来源详情对接区主按钮「一键验通」；对接说明旁「复制/下载脚本」 |

---

## 4. 对接自检（Portal）

### 4.1 API

`POST /api/portal/event-sources/{source_id}/integration-probe`（`require_admin`）

请求体（可空对象，可选覆盖）：

```json
{
  "body": { "...": "optional override; default from sample or minimal probe payload" }
}
```

响应 `data` 形状（稳定契约）：

```json
{
  "steps": [
    {
      "id": "prerequisites",
      "ok": true,
      "title": "来源与映射",
      "detail": "已发布映射；密钥已配置"
    },
    {
      "id": "ip_policy",
      "ok": true,
      "title": "IP 策略",
      "detail": "探针客户端 IP 127.0.0.1 已允许"
    },
    {
      "id": "ingest",
      "ok": true,
      "title": "入站验签",
      "detail": "200；event_id=…；external_id=nanzi-probe-…"
    },
    {
      "id": "routing",
      "ok": true,
      "title": "路由命中",
      "detail": "routed=[…]"
    },
    {
      "id": "outcome",
      "ok": true,
      "title": "查结局",
      "detail": "200；state=queued（鉴权 OK，结局待执行）"
    }
  ],
  "ok": false,
  "event_id": "…",
  "probe_external_id": "nanzi-probe-…"
}
```

约定：

- `ok` = 所有 **阻断步** 通过。`outcome` 在鉴权 200 时 `ok=true`，即使 state 仍为 queued。
- `routing`：入站成功但 `routed` 为空 → `ok=false`，人话「无路由：检查 type / 路由启用 / 映射是否已发布」。
- `ip_policy`：用 **本次请求客户端 IP**（门户管理员浏览器经反代后的地址）对照来源策略；未配置或拒绝 → `ok=false`，文案对齐手册（含 `0.0.0.0` 提示）。若 IP 步失败，仍可选择继续尝试入站以便区分「仅 IP」与「签名也挂」，但产品默认：**IP 失败则后续步标为跳过**，避免污染。
- 错误不返回堆栈；401/403 映射为步骤 `detail`。

### 4.2 服务实现要点

- 新模块建议：`app/services/events/integration_probe.py`（编排）；portal endpoint 只做鉴权与序列化。
- 密钥：`get_secret(source.secret_ref)`；HMAC 头名/前缀用来源配置。
- 默认 body：优先来源样例 JSON；否则最小 JSON，且映射后 `external_id` 必须能落到 `nanzi-probe-<uuid>`（必要时在映射前写入样例字段或探针专用覆盖）。
- 入站：复用 `ingest_webhook`（或同等内部入口），传入真实 headers（签名）与 `client_ip`。
- 查结局：在同一请求内用 Bearer=明文密钥调用与 V1 相同的查找 + `build_event_outcome`（可走服务函数，避免 HTTP 自调用）；须走同一 IP 策略检查逻辑。

### 4.3 UI

- `EventSourceDetail` 对接区：「一键验通」→ 步骤条（绿/红）+ 总结果一句人话。
- 加载中可打断感：按钮 loading；完成后就地展示，不模态连环弹窗。

---

## 5. 可运行脚本导出

### 5.1 生成位置

- `frontend/src/utils/eventIntegrationScripts.ts`（或并入 guide 工具模块但 **职责分离**：guide=说明，scripts=可执行）。
- 输入：origin、source_key、verify_header、verify_prefix、可选 sample body。
- 输出：bash 文本；可选 `buildIntegrationPythonScript(...)`。

### 5.2 脚本行为

1. `SECRET` 环境变量或文件头占位（默认 `<SOURCE_SECRET>`）。
2. 构造 BODY（来源样例或 demo JSON，且建议带唯一 id）。
3. raw body HMAC-SHA256 hex + 前缀 → 验签头。
4. `POST /api/v1/events/in/{source_key}` → 解析 `event` / `event_id`。
5. 循环 `GET /api/v1/events/{id}` + `Authorization: Bearer $SECRET`，直到 `runs[0].state` ∈ `done|failed|cancelled|paused` 或超时（默认 120s，可环境变量）。
6. 打印最终 state 与 summary 长度；非 0 退出码表示失败。

### 5.3 手册调整

- `eventIntegrationGuide.ts` 顶部增加「推荐：下载对接脚本」三步摘要；原长 curl 章节保留但标为附录或次级。
- 帮助抽屉 / 导出弹层增加「复制脚本」「下载 `.sh`」。

---

## 6. 测试与验收

**自动化**

- 后端：`tests/services/events/test_integration_probe.py`（`no_infrastructure` 能 mock 的部分 + 必要 API 测）。
- 前端契约：`tests/frontend/test_event_integration_scripts_contract.py`（脚本含 HMAC、Bearer、轮询）；手册三步摘要存在。
- 更新 `tests/CHECKLIST.md`。

**手工验收**

- 签名错 / IP 拒 / 无路由 / 成功 四种自检文案可区分。
- 导出脚本改 SECRET 后，对已 `0.0.0.0` allow 的来源至少「入站 200 + 查结局 200」。

---

## 7. 风险与约束

- 探针会写入真实 `ai_inbound_events`：必须可识别、可清理意识（前缀即可；不做自动删库）。
- 门户 IP 与对接方出口 IP 不同：自检绿不代表对方出口一定通；脚本用于补上「对方本机」验证——产品文案须写清。
- Python 3.11；不引入仅 3.12+ 语法。
