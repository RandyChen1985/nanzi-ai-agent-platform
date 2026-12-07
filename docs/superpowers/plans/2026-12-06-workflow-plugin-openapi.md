# 流程插件 OpenAPI（ecology10）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 按 `docs/superpowers/specs/2026-12-06-workflow-plugin-openapi-design.md` 落地极薄 runtime + 与 Java SDK 同构的 ecology10 插件接口（Auth/Flow/File 本期方法）及 mock HTTP 契约测试。

**Architecture:** `app/plugins/runtime` 只做注册与选活；`ecology10` 内 `AuthService`/`FlowService`/`FileService` + pojo + `HostUtil` 与 Java 同名同路径；httpx 异步，禁止伪造成功。

**Tech Stack:** Python 3.11、httpx、pytest（`no_infrastructure`）、Pydantic v2（字段序列化 key 与 Java 一致）

## Global Constraints

- ecology10 类名/方法名/URL/请求字段与 Java SDK `10.0.2409.01` 一致
- 应用级 `access_token` + 业务调用带 `userid`
- 本期不做审批切流、管理 UI、整包 SDK
- 测试放 `tests/plugins/`，`pytestmark = pytest.mark.no_infrastructure`
- 交付更新 `tests/CHECKLIST.md`

---

## File Structure

```text
app/plugins/
  __init__.py
  runtime/{__init__,registry,errors}.py
  ecology10/
    __init__.py
    plugin.py
    http_transport.py
    util/HostUtil.py
    service/{AuthService,FlowService,FileService}.py
    pojo/...（本期用到的类型）
tests/plugins/
  test_host_util.py
  test_auth_service.py
  test_flow_service.py
  test_file_service.py
  test_runtime_registry.py
```

---

### Task 1: HostUtil + http_transport + AuthService

**Files:**
- Create: `app/plugins/ecology10/util/HostUtil.py`
- Create: `app/plugins/ecology10/http_transport.py`
- Create: `app/plugins/ecology10/pojo/...`（Auth 相关）
- Create: `app/plugins/ecology10/service/AuthService.py`
- Test: `tests/plugins/test_host_util.py`, `test_auth_service.py`

- [ ] 写 HostUtil / getAuthAccessToken / refreshAccessToken 失败用例（mock 断言 URL+form/json）
- [ ] 跑测确认红
- [ ] 最小实现至绿
- [ ] 补 getAuthCode

### Task 2: FlowService 本期 6 方法

**Files:**
- Create: Flow 相关 pojo + `FlowService.py`
- Test: `tests/plugins/test_flow_service.py`

- [ ] 逐方法 TDD：list/count/detail/log/submit/reject
- [ ] 断言 path、Content-Type、body/form 字段名

### Task 3: FileService.downloadFileV2

**Files:**
- Create: File pojo + `FileService.py`
- Test: `tests/plugins/test_file_service.py`

- [ ] TDD：path 含 fileId，form 含 access_token/userid/module

### Task 4: runtime 注册 + CHECKLIST

**Files:**
- Create: `runtime/registry.py`, `ecology10/plugin.py`
- Test: `test_runtime_registry.py`
- Modify: `tests/CHECKLIST.md`
- Modify: spec 状态 → 实现中/已实现

- [ ] register + get_active_plugin 默认 ecology10
- [ ] CHECKLIST 登记 + 跑定向 pytest 汇报
