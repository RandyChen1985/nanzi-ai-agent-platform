# Event Source MD Config Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 事件中心支持一来源一 MD 的导入/导出（库表真源），并接入 AI 整理导入与可读导出；保留现有样例映射助手。

**Architecture:** 纯函数编解码层 `source_md.py` → 门户 API export/preview/apply → 可选 AI 整理/可读正文 → `EventSourceDetail.vue` 导入导出 UI。Webhook 热路径不碰 MD/AI。

**Tech Stack:** FastAPI + Pydantic 2、既有 `event_ingress` 模型/门户权限、Vue 3 + `eventIngress.ts`、pytest `no_infrastructure` + 前端契约。

## Global Constraints

- Python 3.11 only；中文交流与 UI 文案。
- 库表为真源；MD 只交换；映射导入进 `mapping_draft`，不自动 publish。
- 默认导出脱敏；`include_secret=1` 才明文，须强警告。
- 路由 upsert 键 `(source_key, type_pattern, target_agent_id)`；未列出的路由不删。
- 功能交付必须补测试并更新 `tests/CHECKLIST.md`。
- Spec：`docs/superpowers/specs/2026-11-30-event-source-md-config-design.md`。

---

## File map

| 文件 | 职责 |
| --- | --- |
| `app/services/events/source_md.py` | MD ↔ 结构体编解码、脱敏 |
| `app/services/events/source_md_ai.py` | 导入整理 / 可读正文（可选 LLM，可 mock） |
| `app/schemas/event_ingress.py` | preview/apply 请求应答模型 |
| `app/api/portal/endpoints/event_ingress.py` | export / import preview / apply |
| `frontend/src/api/eventIngress.ts` | 客户端方法 |
| `frontend/src/views/EventSourceDetail.vue` | 导出/导入 UI |
| `tests/services/events/test_source_md.py` | 编解码单测 |
| `tests/api/portal/test_event_source_md.py` | API 测 |
| `tests/frontend/test_event_source_md_contract.py` | UI 契约 |
| `tests/CHECKLIST.md` | 登记 |

---

### Task 1: MD 编解码纯逻辑 + 单测

**Files:**
- Create: `app/services/events/source_md.py`
- Create: `tests/services/events/test_source_md.py`

- [x] 写失败用例：往返、脱敏默认、plaintext 开关、非法 schema、路由列表
- [x] 实现 `dumps_source_md` / `loads_source_md` / `redact_secret`（frontmatter `schema: nanzi.event_source/v1`）
- [x] `pytest tests/services/events/test_source_md.py -q` 全绿
- [x] Commit：随总提交一并推送

### Task 2: 门户 export / preview / apply API + AI 钩子

**Files:**
- Create: `app/services/events/source_md_ai.py`
- Modify: `app/schemas/event_ingress.py`
- Modify: `app/api/portal/endpoints/event_ingress.py`
- Create: `tests/api/portal/test_event_source_md.py`

- [x] 写 API 测（mock AI、mock db 或沿用 portal 测风格）
- [x] 实现 GET export.md、POST import/preview、POST import/apply（draft 映射、路由 upsert）
- [x] AI：`normalize_markdown`（脏稿 LLM）/ `render_readable_body`（模板正文）
- [x] `pytest tests/api/portal/test_event_source_md.py tests/services/events/test_source_md.py tests/services/events/test_source_md_ai.py -q`
- [x] Commit：随总提交一并推送

### Task 3: 前端导入导出 + 契约

**Files:**
- Modify: `frontend/src/api/eventIngress.ts`
- Modify: `frontend/src/views/EventSourceDetail.vue`
- Create: `tests/frontend/test_event_source_md_contract.py`
- Modify: `tests/CHECKLIST.md`

- [x] API 客户端 + 详情页导出（含密钥开关）/ 导入预览确认
- [x] 契约断言入口与警告文案
- [x] `pytest --confcutdir=tests/frontend tests/frontend/test_event_source_md_contract.py -q`
- [x] CHECKLIST 表头下新增一行
- [x] Commit：随总提交一并推送

### Task 4: 汇总验证

- [x] 跑 Task1–3 相关 pytest（16+4）；未跑全量须注明
- [x] ASGI 冒烟：export.md + import/preview 对真实来源 200；vite build 含 UI 文案
