# 应用中心 验收标准文档

| 项 | 内容 |
| --- | --- |
| 状态 | **验收基准（2026-11-22）**；开发交付后逐条核验，全部通过方可上线 |
| 验收人 | 架构师（Claude）；业务测试以此文档为准，不得自行降低标准 |
| 范围 | I1~I7 修复 + Phase 1 功能完整性 + 回归保护 |
| 前置 | 开发须先按 `2026-11-22-app-center-detailed-design.md` 实现；本文是验收，不是设计 |
| 通过标准 | 每条标注 ✅ / ❌ / ⚠️（偏差需说明）；**所有 P0/P1 条目必须 ✅** 方可发版 |

---

## 验收总表（速览）

| 编号 | 类别 | 名称 | 优先级 | 验收方式 |
| --- | --- | --- | --- | --- |
| A1 | 功能 | invoke 超时保护（I1） | P0 | 自动化 + 接口 |
| A2 | 功能 | 多实例门禁一致性（I2） | P0 | 自动化 + 接口 |
| A3 | 功能 | 前后端 status 联动（I3） | P1 | 接口 + UI |
| A4 | 功能 | invoke 审计写入（I4） | P1 | 自动化 + DB |
| A5 | 功能 | enrich 失败降级（I5） | P1 | 自动化 |
| A6 | 技术债 | utcnow 修复（I7） | P2 | 代码审查 |
| A7 | 回归 | 门禁五级逻辑完整性 | P0 | 自动化（已有） |
| A8 | 回归 | 管理操作审计 | P1 | 自动化（已有）|
| A9 | 回归 | 目录接口结构 | P1 | 自动化（已有）|
| A10 | UI | 目录页徽标渲染 | P1 | UI 人工验收 |
| A11 | UI | 费用分析 App 交互 | P0 | UI 人工验收 |
| A12 | 管理台 | 管理台治理操作 | P1 | UI 人工验收 |
| A13 | 安全 | 权限边界 | P1 | 接口测试 |
| A14 | 功能 | 多 Agent 路由（agent_id 参数） | P1 | 自动化 + 接口 |

---

## A1：invoke 超时保护（I1）

**背景**：当前 `invoke_app_channel2` 无超时，ChatBI Agent 执行 10-30 秒时 HTTP 连接挂起，前端白屏无响应。

### A1.1 自动化测试（必须新增）

**测试文件**：`tests/services/app_center/test_invoke_channel2.py`

新增用例 `test_invoke_timeout`：

```python
@pytest.mark.asyncio
async def test_invoke_timeout(monkeypatch):
    """run_app_agent 超时时，invoke 须抛 AppCenterGateError(code=invoke_timeout, http_status=504)。"""
    import asyncio
    reset_registry_for_tests({
        "expense": AppRecord(
            app_id="expense", name="费用分析", path="/dashboard/apps/expense",
            runtime_enabled=True, bound_agent_id="agt_demo",
        )
    })

    async def _slow(**kwargs):
        await asyncio.sleep(999)

    monkeypatch.setattr("app.services.app_center.invoke.run_app_agent", _slow)
    # 把 timeout 调成极小值以免单测耗时
    monkeypatch.setattr(
        "app.services.app_center.invoke.INVOKE_TIMEOUT_SECONDS", 0.05
    )
    with pytest.raises(AppCenterGateError) as ei:
        await invoke_app_channel2(_user(), "expense")
    assert ei.value.code == "invoke_timeout"
    assert ei.value.http_status == 504
```

**验收判定**：
- [ ] `test_invoke_timeout` 存在且通过
- [ ] `invoke.py` 中存在 `asyncio.wait_for` 包装
- [ ] 存在常量/配置项 `INVOKE_TIMEOUT_SECONDS`（默认 25）

### A1.2 接口验收

**条件**：需要能模拟 Agent 慢响应（配置一个 sleep 工具或 mock 环境）

| 验收步骤 | 预期结果 | 实际结果 |
| --- | --- | --- |
| POST `/apps/expense/invoke`，Agent 执行 > 25s | HTTP 504，body `{"detail":{"code":"invoke_timeout","message":"Agent 执行超时，请稍后查询结果"}}` | |
| POST `/apps/expense/invoke`，Agent 正常响应 < 25s | HTTP 200，body 含 `execution_id` | |

### A1.3 配置项验收

| 检查项 | 验收判定 |
| --- | --- |
| `settings.APP_CENTER_INVOKE_TIMEOUT_SECONDS` 存在且默认 25 | [ ] |
| 可通过环境变量覆盖（`APP_CENTER_INVOKE_TIMEOUT_SECONDS=10`） | [ ] |

---

## A2：多实例门禁一致性（I2）

**背景**：`assert_app_callable` 读内存 `_APP_REGISTRY`，管理员 PATCH runtime 写库但不更新所有进程内存，水平扩展时门禁失效。

### A2.1 自动化测试（必须新增）

**测试文件**：`tests/services/app_center/test_runtime_gate.py`

新增用例 `test_db_read_reflects_runtime_change`：

```python
@pytest.mark.asyncio
async def test_db_read_reflects_runtime_change(monkeypatch):
    """assert_app_callable_async 须从 DB 读，不依赖内存缓存。
    模拟：DB 返回 runtime_enabled=False，但内存中是 True。
    """
    # 内存中 expense 是 enabled
    reset_registry_for_tests({
        "expense": AppRecord(
            app_id="expense", name="费用分析", path="/dashboard/apps/expense",
            runtime_enabled=True, bound_agent_id="agt_demo",
        )
    })
    from app.services.app_center import catalog_store

    # DB 返回 disabled（模拟另一实例已写库停用）
    async def _fake_fetch(app_id):
        return {
            "app_id": "expense", "name": "费用分析",
            "path": "/dashboard/apps/expense",
            "runtime_enabled": False,
            "bound_agent_id": "agt_demo",
            "listing_status": "published",
        }

    monkeypatch.setattr(catalog_store, "fetch_row_by_app_id", _fake_fetch)
    from app.services.app_center.catalog import assert_app_callable_async
    from app.services.app_center.runtime import AppCenterGateError

    with pytest.raises(AppCenterGateError) as ei:
        await assert_app_callable_async({"user_id": 7}, "expense")
    assert ei.value.code == "runtime_disabled"
```

**验收判定**：
- [ ] `test_db_read_reflects_runtime_change` 存在且通过
- [ ] `catalog_store.py` 存在 `fetch_row_by_app_id(app_id)` 异步函数
- [ ] `catalog.py` 存在 `get_app_record_from_db(app_id)` 异步函数
- [ ] `assert_app_callable_async` 路径使用 `get_app_record_from_db`（不再依赖 `_APP_REGISTRY`）
- [ ] `_RUNTIME_OVERRIDES` 字典已删除（I6 随 I2 一起清）

### A2.2 代码审查检查点

```
# catalog.py 中必须存在：
async def get_app_record_from_db(app_id: str) -> Optional[AppRecord]: ...

# catalog.py 中不得存在：
_RUNTIME_OVERRIDES: Dict  # 须已删除

# assert_app_callable_async 中必须调用：
rec = await get_app_record_from_db(app_id)  # 或等效形式
# 不得出现：
rec = _APP_REGISTRY.get(app_id)  # 在 async 门禁路径中
```

---

## A3：前后端 status 字段联动（I3）

**背景**：前端 `appCenterCatalog.ts` 中各 App 的 `status` 硬编码，管理员修改 `runtime_enabled` 后前端卡片不更新。

### A3.1 后端接口验收

| 验收步骤 | 预期结果 | 实际结果 |
| --- | --- | --- |
| GET `/api/portal/app-center/apps`，`expense` 已 `runtime_enabled=true`，`bound_agent_id` 非空 | 响应中 `expense` 记录含 `"status_badge": "可用"` | |
| GET `/api/portal/app-center/apps`，`expense` 已 `runtime_enabled=true`，`bound_agent_id` 为 null | 响应中含 `"status_badge": "示意"` | |
| 管理员 PATCH `runtime` 设 `false` 后，GET 目录 | 响应中含 `"status_badge": "停用"` | |
| `listing_status=unpublished` 的 App | GET 响应中**不包含**该 App | |
| `listing_status=draft` 的 App | 用户端 GET 响应中**不包含**；管理端 GET `/admin/apps` 包含 | |

### A3.2 自动化测试（必须新增）

**测试文件**：`tests/services/app_center/test_status_badge.py`（新文件）或并入 `test_invoke_channel2.py`

```python
def test_status_badge_available():
    """bound_agent_id 非空 + runtime_enabled → 可用"""
    rec = AppRecord(app_id="x", name="x", path="/x", runtime_enabled=True, bound_agent_id="agt_1")
    badge = compute_status_badge(rec)
    assert badge == "可用"

def test_status_badge_demo_when_no_agent():
    rec = AppRecord(app_id="x", name="x", path="/x", runtime_enabled=True, bound_agent_id=None)
    badge = compute_status_badge(rec)
    assert badge == "示意"

def test_status_badge_disabled():
    rec = AppRecord(app_id="x", name="x", path="/x", runtime_enabled=False, bound_agent_id="agt_1")
    badge = compute_status_badge(rec)
    assert badge == "停用"
```

**验收判定**：
- [ ] `compute_status_badge`（或等效函数）存在于后端 API 层或 catalog 层
- [ ] GET `/apps` 响应体每条记录含 `status_badge` 字段
- [ ] `status_badge` 计算逻辑覆盖全部 4 种状态

### A3.3 前端代码审查

| 检查项 | 验收判定 |
| --- | --- |
| `AppCenterItem.status` 改为可选 `status?: AppCenterStatus` | [ ] |
| 静态种子中所有 App 的 `status` 改为 `"占位"` 或删除 | [ ] |
| `resolveStatusBadge` 函数存在于 `appCenterCatalog.ts` | [ ] |
| `mapRecordToAppCenterItem` 调用 `resolveStatusBadge`，以服务端值为准 | [ ] |
| `AppCenter.vue` 渲染时用服务端 `status_badge`，不用硬编码值 | [ ] |

### A3.4 前端契约测试更新

现有 `test_catalog_seeds_primary_sample_apps` 断言：
```python
expense_block = catalog.split('id: "expense"', 1)[1].split("},", 1)[0]
assert 'status: "可用"' in expense_block
```

I3 修复后，静态种子 `status` 改为 `"占位"`，该断言须相应更新为：
```python
assert 'status: "占位"' in expense_block or 'status?' in expense_block
```

**验收判定**：
- [ ] 契约测试更新，与新实现一致，且通过

---

## A4：invoke 执行路径审计（I4）

**背景**：`invoke_app_channel2` 被调用时无审计写入，出问题无法追溯。管理端操作均有审计，唯独执行路径没有。

### A4.1 自动化测试（必须新增）

**测试文件**：`tests/services/app_center/test_invoke_channel2.py`

新增两个用例：

```python
@pytest.mark.asyncio
async def test_invoke_success_writes_audit(monkeypatch):
    """invoke 成功时，审计服务须被调用，含 action=invoke、execution_id、status_code=200。"""
    reset_registry_for_tests({
        "expense": AppRecord(app_id="expense", name="费用分析", path="/x",
                             runtime_enabled=True, bound_agent_id="agt_demo")
    })
    async def _fake_run(**kwargs):
        return {"content": "ok", "status": "success", "trace_id": "tr-1",
                "conversation_id": "c1", "agent_id": "agt_demo"}

    audit_calls = []
    async def _fake_audit(**kwargs):
        audit_calls.append(kwargs)

    monkeypatch.setattr("app.services.app_center.invoke.run_app_agent", _fake_run)
    monkeypatch.setattr(
        "app.services.app_center.invoke.AppCenterAuditService.log",
        _fake_audit,
    )
    await invoke_app_channel2(_user(), "expense")
    assert len(audit_calls) == 1
    call = audit_calls[0]
    assert call["action"] == "invoke"
    assert call["status_code"] == 200
    assert "execution_id" in call.get("detail", {})


@pytest.mark.asyncio
async def test_invoke_timeout_writes_audit(monkeypatch):
    """invoke 超时时，审计须记录 status_code=504、error_message=invoke_timeout。"""
    import asyncio
    reset_registry_for_tests({
        "expense": AppRecord(app_id="expense", name="费用分析", path="/x",
                             runtime_enabled=True, bound_agent_id="agt_demo")
    })
    async def _slow(**kwargs):
        await asyncio.sleep(999)

    audit_calls = []
    async def _fake_audit(**kwargs):
        audit_calls.append(kwargs)

    monkeypatch.setattr("app.services.app_center.invoke.run_app_agent", _slow)
    monkeypatch.setattr("app.services.app_center.invoke.INVOKE_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(
        "app.services.app_center.invoke.AppCenterAuditService.log",
        _fake_audit,
    )
    with pytest.raises(AppCenterGateError):
        await invoke_app_channel2(_user(), "expense")
    assert len(audit_calls) == 1
    call = audit_calls[0]
    assert call["status_code"] == 504
    assert call.get("error_message") == "invoke_timeout"
```

**验收判定**：
- [ ] `test_invoke_success_writes_audit` 通过
- [ ] `test_invoke_timeout_writes_audit` 通过
- [ ] `invoke.py` 中所有成功路径（返回前）均调用 `AppCenterAuditService.log`
- [ ] `invoke.py` 中所有失败路径（超时、gate_error、agent_not_ready）均调用审计

### A4.2 数据库验收

执行一次正常 invoke 后，查 `ai_app_catalog_audit_logs`：

```sql
SELECT app_id, action, user_id, status_code, detail, created_at
FROM ai_app_catalog_audit_logs
WHERE action = 'invoke'
ORDER BY created_at DESC
LIMIT 5;
```

| 检查项 | 预期 | 实际 |
| --- | --- | --- |
| `action` 字段 | `invoke` | |
| `status_code` 字段 | 200（成功）/ 504（超时）/ 403（门禁拒绝） | |
| `detail` 字段（JSON） | 含 `execution_id`、`agent_id`、`status` | |
| `user_id` 字段 | 触发用户 ID | |

---

## A5：enrich 失败降级（I5）

**背景**：`enrich_user_app_permissions` 的 `except Exception` 块设 `permissions=[]`，DB 偶发超时会导致所有用户的所有 App 均被 `open_denied`。

### A5.1 自动化测试（必须新增）

**测试文件**：`tests/services/app_center/test_runtime_gate.py`

新增用例：

```python
@pytest.mark.asyncio
async def test_enrich_failure_does_not_block(monkeypatch):
    """权限 DB 查询异常时，用户不应被 open_denied（enrich 失败 = 不拦截）。"""
    from app.services.app_center import runtime as rt

    async def _boom(user_info, app_id):
        raise RuntimeError("DB timeout")

    monkeypatch.setattr(rt, "_fetch_user_permissions_from_db", _boom)

    # 无 permissions 字段的用户（enrich 失败后应保持 None）
    user = {"user_id": 7}
    # 不应抛出 open_denied
    from app.services.app_center.catalog import assert_app_callable
    record = assert_app_callable(user, "expense")
    assert record.app_id == "expense"


def test_enrich_empty_permissions_still_blocks():
    """enrich 返回空列表（用户真无权限）时，仍须 open_denied。"""
    with pytest.raises(AppCenterGateError) as ei:
        assert_app_callable({"user_id": 7, "permissions": []}, "expense")
    assert ei.value.code == "open_denied"
```

**验收判定**：
- [ ] `test_enrich_failure_does_not_block` 通过
- [ ] `test_enrich_empty_permissions_still_blocks` 通过
- [ ] `runtime.py` 的 `except Exception` 块中**不存在** `out["permissions"] = []`
- [ ] `runtime.py` 的 `except Exception` 块中存在 `logger.warning`（或等效日志）
- [ ] 门禁中 `permissions is None` 和 `permissions == []` 分支逻辑不同（前者不拦，后者拦）

### A5.2 逻辑验证（代码审查）

```python
# runtime.py 修复后必须是这样：
except Exception:
    logger.warning("enrich permissions failed, falling back to no-block",
                   exc_info=True)
    # 不设 out["permissions"]，保持 None → 门禁走"不拦"分支
    pass

# 门禁中（catalog.py 或 runtime.py）：
perm_set = user.get("permissions")
if perm_set is None:
    pass  # 不拦截
elif not has_open_perm(perm_set, app_id):
    raise AppCenterGateError(code="open_denied", ...)
```

---

## A6：datetime.utcnow() 技术债（I7）

**背景**：Python 3.12 起 `datetime.utcnow()` 已废弃，项目运行时为 Python 3.11，但应提前修复。

### A6.1 代码审查

```bash
# 以下命令输出必须为空
grep -rn "datetime.utcnow()" app/services/app_center/ app/models/app_catalog*.py
```

**验收判定**：
- [ ] `catalog_store.py` 中不存在 `datetime.utcnow()`
- [ ] `app_catalog.py` 中不存在 `datetime.utcnow()`
- [ ] `app_catalog_audit.py` 中不存在 `datetime.utcnow()`
- [ ] 替换为 `datetime.now(timezone.utc).replace(tzinfo=None)`（保持 naive datetime）

---

## A7：门禁五级逻辑完整性回归

**要求**：I2 修改 `assert_app_callable_async` 路径后，原有同步路径和已有单测不得破坏。

### A7.1 现有测试必须仍然通过

```bash
python -m pytest tests/services/app_center/test_runtime_gate.py -v
```

| 用例 | 预期 |
| --- | --- |
| `test_unknown_app_id_raises_404` | ✅ |
| `test_missing_user_raises_401` | ✅ |
| `test_user_id_zero_treated_as_unauthenticated` | ✅ |
| `test_runtime_disabled_rejects_new_execution` | ✅ |
| `test_enabled_app_passes_for_logged_in_user` | ✅ |
| `test_require_agent_binding_when_unbound` | ✅ |
| `test_require_agent_binding_when_bound` | ✅ |
| `test_env_override_binds_expense_agent` | ✅ |
| `test_set_runtime_enabled_toggles_gate` | ✅ |
| `test_open_permission_required_when_permissions_present` | ✅ |
| `test_user_can_open_app_for_catalog_filter` | ✅ |
| **新增**：`test_db_read_reflects_runtime_change` | ✅ |
| **新增**：`test_enrich_failure_does_not_block` | ✅ |
| **新增**：`test_enrich_empty_permissions_still_blocks` | ✅ |

### A7.2 现有 invoke 测试必须仍然通过

```bash
python -m pytest tests/services/app_center/test_invoke_channel2.py -v
```

| 用例 | 预期 |
| --- | --- |
| `test_invoke_requires_agent_binding` | ✅ |
| `test_invoke_returns_execution_id` | ✅ |
| `test_invoke_rejects_awaiting_status` | ✅ |
| `test_invoke_respects_runtime_disabled` | ✅ |
| **新增**：`test_invoke_timeout` | ✅ |
| **新增**：`test_invoke_success_writes_audit` | ✅ |
| **新增**：`test_invoke_timeout_writes_audit` | ✅ |
| **新增**：`test_invoke_uses_explicit_agent_id` | ✅ |
| **新增**：`test_invoke_falls_back_to_bound_agent_id` | ✅ |
| **新增**：`test_invoke_requires_bound_agent_even_with_explicit_agent_id` | ✅ |

---

## A8：管理操作审计回归

现有功能：`PATCH runtime/listing/binding` 均已接审计，不得因重构破坏。

### A8.1 验收方式（DB 查询）

分别执行三类管理操作后，查询审计表：

| 操作 | action 字段 | detail 须含字段 |
| --- | --- | --- |
| PATCH `.../runtime` | `runtime` | `before`（原状态）、`after`（新状态）|
| PATCH `.../listing` | `listing` | `before`、`after` |
| PATCH `.../binding` | `binding` | `before`（原 agent_id）、`after`（新 agent_id）|

```sql
SELECT action, detail, created_at FROM ai_app_catalog_audit_logs
WHERE app_id = 'expense'
ORDER BY created_at DESC
LIMIT 10;
```

**验收判定**：
- [ ] 三类操作审计记录均存在
- [ ] `detail` JSON 包含 before/after 字段
- [ ] `user_id`、`user_name` 字段有值（不为 null）

---

## A9：目录接口结构回归

现有契约测试 `tests/frontend/test_app_center_contract.py` 全部通过：

```bash
python -m pytest --confcutdir=tests/frontend tests/frontend/test_app_center_contract.py -v
```

**新增验收点**（需在契约测试中更新或新增）：

| 检查项 | 验收判定 |
| --- | --- |
| `test_catalog_seeds_primary_sample_apps`：静态种子 `expense.status` 改为 `"占位"` | [ ] 更新断言并通过 |
| `test_portal_registers_app_center_api`：端点含 `status_badge` 计算逻辑 | [ ] 通过 |
| 新增：GET `/apps` 响应含 `status_badge` 字段 | [ ] 新增接口测试并通过 |

---

## A10：目录页徽标渲染（UI 人工验收）

**测试账号要求**：
- 一个有 `element:app_center:open` 权限的普通用户
- 一个 admin 账号

### A10.1 场景验收表

| 场景 | 操作 | 预期结果 | 实际结果 |
| --- | --- | --- | --- |
| 正常状态 | 访问 `/dashboard/app-center`，`expense` 已绑定 Agent、runtime=true | 卡片显示绿色"可用"徽标 | |
| 无绑定 Agent | 管理台解绑 `expense` 的 Agent，刷新目录 | 卡片显示蓝色"示意"徽标 | |
| 管理员停用 | PATCH `expense` runtime=false，刷新目录 | 卡片显示灰色"停用"徽标，点击无法进入 | |
| 下架 App | PATCH `expense` listing=unpublished，刷新目录 | 卡片从目录中消失 | |
| 接口失败 | 断开后端（或模拟 500），刷新目录 | 显示错误提示文案，卡片展示"占位"徽标（非"可用"） | |
| 搜索功能 | 搜索"费用" | 匹配卡片显示，非匹配卡片隐藏 | |
| 置顶/取消 | 点击图钉按钮，刷新页面 | 重新登录后，置顶状态与用户绑定（不串号） | |

### A10.2 徽标样式验收

| 状态 | 颜色 | 文字 |
| --- | --- | --- |
| 可用 | 绿色（emerald） | "可用" |
| 示意 | 蓝色 | "示意" |
| 停用 | 灰色 | "停用" |
| 占位 | 灰色或无 | "占位" 或不显示 |

**验收判定**：
- [ ] 所有场景通过
- [ ] "停用"状态卡片点击后无跳转（或展示 tooltip）
- [ ] "占位"状态不显示"可用"文字

---

## A11：费用分析 App 交互（UI 人工验收）

**前置配置**：`APP_CENTER_EXPENSE_AGENT_ID` 已配置有效 Agent ID。

### A11.1 完整流程验收

| 步骤 | 操作 | 预期结果 | 实际结果 |
| --- | --- | --- | --- |
| 1 | 访问 `/dashboard/apps/expense`（已登录、有权限） | 页面正常加载，"分析费用"按钮可点击 | |
| 2 | 点击"分析费用"按钮 | 按钮立即禁用（防重复），显示 spinner + "分析中…" | |
| 3 | 等待响应（< 25s） | 展示分析结果文本，显示 `execution_id` | |
| 4 | 结果展示区 | `execution_id` 可见（格式如 `tr-xxx`） | |
| 5 | 点击返回 | 跳回 `/dashboard/app-center` | |
| 6 | 未登录访问路由 | 跳转登录页 | |
| 7 | 管理员停用 App 后访问 | 展示"应用暂停服务，请稍后再试" | |
| 8 | App 未绑定 Agent 时访问 | 展示"功能配置中，请联系管理员" | |

### A11.2 超时场景（需 Agent 配合慢响应）

| 步骤 | 预期结果 | 实际结果 |
| --- | --- | --- |
| 请求触发 > 25s | 展示"分析耗时较长，请稍候重试" | |
| 超时后按钮恢复可用 | 可重新提交 | |

---

## A12：管理台治理操作（UI 人工验收）

**前置**：已有 `menu:app_center_admin` 权限的 admin 账号。

### A12.1 管理台列表页

| 操作 | 预期结果 | 实际结果 |
| --- | --- | --- |
| 访问 `/dashboard/app-center-admin` | 展示所有 App（含 draft/unpublished） | |
| 点击某 App 的"配置"按钮 | 跳转详情配置页 | |
| 列表页无治理操作控件 | 无"停用"/"上架"/"绑定"等操作按钮（操作在详情页） | |

### A12.2 管理台详情页（以 `expense` 为例）

| 操作 | 预期结果 | 实际结果 |
| --- | --- | --- |
| 访问 `/dashboard/app-center-admin/expense` | 展示 App 完整配置 | |
| 切换运行开关（已启用 → 已停用） | 界面实时更新，立即生效（下次 invoke 被拦） | |
| 修改上架状态（published → unpublished） | 保存后目录页消失该 App | |
| 修改绑定 Agent（输入 Agent ID → 保存） | 下次 invoke 使用新 Agent | |
| 解绑 Agent | `bound_agent_id` 清空，invoke 返回 409 `agent_unbound` | |
| 查看操作记录区域 | 显示该 App 的审计日志（runtime/listing/binding/invoke） | |

### A12.3 权限边界验收

| 场景 | 预期 | 实际 |
| --- | --- | --- |
| 无 `menu:app_center_admin` 权限访问管理台 | 403 或跳转无权限页 | |
| 普通用户调用 PATCH runtime 接口 | 403 | |

---

## A13：权限边界安全验收

**测试方式**：curl 或 Postman 直接调接口（绕过前端）。

### A13.1 未登录

| 接口 | 预期 HTTP 状态 | 实际 |
| --- | --- | --- |
| POST `/apps/expense/invoke` | 401 或 302 | |
| POST `/apps/expense/gate` | 401 | |
| GET `/apps` | 401 | |
| PATCH `/apps/expense/runtime` | 401 | |

### A13.2 普通用户（有 `element:app_center:open`，无 `element:app_center:manage`）

| 接口 | 预期 HTTP 状态 | 实际 |
| --- | --- | --- |
| POST `/apps/expense/invoke` | 200（成功调用） | |
| PATCH `/apps/expense/runtime` | 403 | |
| PATCH `/apps/expense/listing` | 403 | |
| PATCH `/apps/expense/binding` | 403 | |
| GET `/admin/apps` | 403 | |
| GET `/admin/audit` | 403 | |

### A13.3 无 App 打开权限的用户（有登录，无 `element:app_center:open`）

| 场景 | 预期 | 实际 |
| --- | --- | --- |
| POST `/apps/expense/invoke` | 403 `open_denied` | |
| POST `/apps/expense/gate` | 403 `open_denied` | |

### A13.4 权限降级（enrich 失败时不能全断）

| 场景 | 预期 | 实际 |
| --- | --- | --- |
| enrich 超时，用户无 permissions 字段 | invoke 正常通过（不被 open_denied） | |
| 用户 permissions=[]（真无权限） | 403 `open_denied`（正确拦截） | |

---

## A14：多 Agent 路由（agent_id 参数）

**背景**：`bound_agent_id` 是门禁锚点（代表 App 有能力绑定声明），不是唯一调用目标。同一 App 下的不同功能模块可以通过请求体 `agent_id` 字段指定不同 Agent，不指定时回退 `bound_agent_id`。

### A14.1 自动化测试（必须新增）

**测试文件**：`tests/services/app_center/test_invoke_channel2.py`

新增三个用例：

```python
@pytest.mark.asyncio
async def test_invoke_uses_explicit_agent_id(monkeypatch):
    """请求指定 agent_id 时，实际调用该 agent，而非 bound_agent_id。"""
    reset_registry_for_tests({
        "expense": AppRecord(
            app_id="expense", name="费用分析", path="/x",
            runtime_enabled=True, bound_agent_id="agt_default",
        )
    })
    called_with = {}

    async def _fake_run(*, agent_id, **kwargs):
        called_with["agent_id"] = agent_id
        return {"content": "ok", "status": "success", "trace_id": "tr-1",
                "conversation_id": "c1", "agent_id": agent_id}

    monkeypatch.setattr("app.services.app_center.invoke.run_app_agent", _fake_run)
    await invoke_app_channel2(_user(), "expense", agent_id="agt_specific")
    assert called_with["agent_id"] == "agt_specific"


@pytest.mark.asyncio
async def test_invoke_falls_back_to_bound_agent_id(monkeypatch):
    """不指定 agent_id 时，回退使用 bound_agent_id。"""
    reset_registry_for_tests({
        "expense": AppRecord(
            app_id="expense", name="费用分析", path="/x",
            runtime_enabled=True, bound_agent_id="agt_default",
        )
    })
    called_with = {}

    async def _fake_run(*, agent_id, **kwargs):
        called_with["agent_id"] = agent_id
        return {"content": "ok", "status": "success", "trace_id": "tr-1",
                "conversation_id": "c1", "agent_id": agent_id}

    monkeypatch.setattr("app.services.app_center.invoke.run_app_agent", _fake_run)
    await invoke_app_channel2(_user(), "expense")  # 不传 agent_id
    assert called_with["agent_id"] == "agt_default"


@pytest.mark.asyncio
async def test_invoke_requires_bound_agent_even_with_explicit_agent_id():
    """即使调用方指定了 agent_id，门禁仍要求 bound_agent_id 非空。
    理由：bound_agent_id 是 App 能力声明锚点，不是调用路由白名单。
    """
    reset_registry_for_tests({
        "unbound_app": AppRecord(
            app_id="unbound_app", name="未绑定应用", path="/x",
            runtime_enabled=True, bound_agent_id=None,  # 无绑定
        )
    })
    with pytest.raises(AppCenterGateError) as ei:
        await invoke_app_channel2(_user(), "unbound_app", agent_id="agt_other")
    assert ei.value.code == "agent_unbound"
    assert ei.value.http_status == 409
```

**验收判定**：
- [ ] `test_invoke_uses_explicit_agent_id` 存在且通过
- [ ] `test_invoke_falls_back_to_bound_agent_id` 存在且通过
- [ ] `test_invoke_requires_bound_agent_even_with_explicit_agent_id` 存在且通过
- [ ] `invoke.py` 中 `resolved_agent_id = (agent_id or "").strip() or str(record.bound_agent_id)` 或等效逻辑存在
- [ ] `invoke_app_channel2` 函数签名含 `agent_id: Optional[str] = None`

### A14.2 接口验收

**前置配置**：`expense` App 已绑定默认 Agent `agt_default`，同时存在另一个已发布 Agent `agt_analysis`。

| 验收步骤 | 预期结果 | 实际结果 |
| --- | --- | --- |
| POST `/apps/expense/invoke`，不传 `agent_id` | 200 成功，响应 `agent_id` 为 `agt_default` | |
| POST `/apps/expense/invoke`，传 `agent_id: "agt_analysis"` | 200 成功，响应 `agent_id` 为 `agt_analysis` | |
| POST `/apps/unbound_app/invoke`，传 `agent_id: "agt_analysis"`（App 无 `bound_agent_id`） | 409 `agent_unbound` | |

### A14.3 API 规格验收

```bash
# AppInvokeRequest 请求体模型必须包含 agent_id 可选字段
grep -n "agent_id" app/api/portal/endpoints/app_center.py
# 预期：AppInvokeRequest 中存在 agent_id: Optional[str] = None
```

**验收判定**：
- [ ] `AppInvokeRequest` 含 `agent_id: Optional[str] = None`
- [ ] 路由处理函数将 `req.agent_id` 传入 `invoke_app_channel2`
- [ ] 审计记录中 `detail.agent_id` 反映实际调用的 agent（不总是 `bound_agent_id`）

---

## 自动化测试执行命令汇总

```bash
# 门禁 + 新增 I2/I5 用例
python -m pytest tests/services/app_center/test_runtime_gate.py -v

# invoke + 新增 I1/I4 用例 + A14 多 Agent 用例
python -m pytest tests/services/app_center/test_invoke_channel2.py -v

# status_badge 新用例（如单独文件）
python -m pytest tests/services/app_center/test_status_badge.py -v

# 前端契约（不加载根 conftest）
python -m pytest --confcutdir=tests/frontend tests/frontend/test_app_center_contract.py -v

# 应用中心全量
python -m pytest tests/services/app_center/ tests/frontend/test_app_center_contract.py -v

# 代码审查：确认 utcnow 已清除
grep -rn "datetime.utcnow()" app/services/app_center/ app/models/app_catalog*.py
# 预期：无输出

# 代码审查：确认 _RUNTIME_OVERRIDES 已删除
grep -rn "_RUNTIME_OVERRIDES" app/services/app_center/
# 预期：无输出

# 代码审查：确认 agent_id 参数已接入 invoke
grep -n "agent_id" app/services/app_center/invoke.py app/api/portal/endpoints/app_center.py
# 预期：invoke.py 中含 agent_id 参数和路由逻辑；app_center.py 中 AppInvokeRequest 含 agent_id
```

---

## 发版前完整检查清单

在合并 PR 之前，以下所有项目必须确认：

### 自动化测试

- [ ] `test_runtime_gate.py` 全部通过（含新增 I2/I5 用例）
- [ ] `test_invoke_channel2.py` 全部通过（含新增 I1/I4 用例 + A14 多 Agent 用例）
- [ ] `test_app_center_contract.py` 全部通过（含更新的 I3 断言）
- [ ] 新增 `test_status_badge.py` 通过（I3 后端）
- [ ] 所有 no_infrastructure 用例无 DB 依赖

### 代码审查

- [ ] `invoke.py` 存在 `asyncio.wait_for` + `INVOKE_TIMEOUT_SECONDS`
- [ ] `invoke.py` 函数签名含 `agent_id: Optional[str] = None`，路由逻辑：指定优先，回退 `bound_agent_id`
- [ ] `catalog.py` 存在 `get_app_record_from_db`，`assert_app_callable_async` 使用它
- [ ] `_RUNTIME_OVERRIDES` 已删除
- [ ] `runtime.py` `except Exception` 不设 `permissions=[]`
- [ ] `app_center.py`（API 层）`_item_dict` 包含 `status_badge` 字段
- [ ] `app_center.py`（API 层）`AppInvokeRequest` 含 `agent_id: Optional[str] = None`，且传入 `invoke_app_channel2`
- [ ] `appCenterCatalog.ts` 静态种子 status 改为 `"占位"`
- [ ] `datetime.utcnow()` 已全部替换

### 接口验收

- [ ] A1.2 invoke 超时接口验收通过
- [ ] A3.1 status_badge 接口验收通过（全部 4 种状态）
- [ ] A4.2 DB 审计记录验收通过
- [ ] A8.1 管理操作审计验收通过
- [ ] A13 权限边界验收通过

### UI 人工验收

- [ ] A10 目录页徽标渲染验收通过
- [ ] A11 费用分析 App 交互验收通过
- [ ] A12 管理台治理操作验收通过

---

## 验收结论

| 类别 | P0 项（共 2） | P1 项（共 8） | P2 项（共 1） |
| --- | --- | --- | --- |
| 通过数 | / 2 | / 8 | / 1 |
| 结论 | | | |

**发版条件**：P0 全部 ✅，P1 全部 ✅，P2 允许带 TODO 合入但须有 issue 跟踪。

> 验收记录由验收人（架构师）逐条填写，不接受自测结论代替。
