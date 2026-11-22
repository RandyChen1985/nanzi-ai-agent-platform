# 应用中心 重设计文档

| 项 | 内容 |
| --- | --- |
| 状态 | **重设计草稿**（2026-11-22）；基于现有代码评估后重写 |
| 目的 | 修正原设计与代码实现之间的差距，明确遗留问题与修改方向 |
| 范围 | 通道②调用模型、内存状态管理、前后端状态对齐、审计、权限降级策略 |
| 前置 | 请先读原设计 `2026-11-20-app-center-mozi-design.md`；本文是对它的修订，不是替代 |

---

## 0. 评估结论：哪些已经可以、哪些必须修

| # | 问题 | 严重度 | 类型 |
| --- | --- | --- | --- |
| I1 | **通道② invoke 是阻塞同步调用，无超时保护** | P0 | 正确性/体验 |
| I2 | **多实例部署下内存状态漂移：一台停用，其他台不知道** | P0 | 正确性 |
| I3 | **前后端 `status` 字段语义不统一：前端写死，不读服务端** | P1 | 正确性 |
| I4 | **invoke 执行路径无审计记录** | P1 | 可追溯性 |
| I5 | **权限 enrich 失败时降级策略过严：清空权限 → 所有 App 对该用户关闭** | P1 | 可用性 |
| I6 | 内存双状态冗余（`_RUNTIME_OVERRIDES` + `_APP_REGISTRY` 均存运行态） | P2 | 代码质量 |
| I7 | `datetime.utcnow()` 在 Python 3.12+ 已废弃 | P2 | 技术债 |

**可以保留不动的部分：**
- 分层结构（catalog / runtime / invoke / catalog_store / audit）✅
- 门禁逻辑（unknown_app / unauthenticated / runtime_disabled / open_denied / agent_unbound）✅
- 双写降级（ai_app_catalog → system_configs）✅
- 管理端 API（PATCH runtime / listing / binding）✅
- 测试覆盖（4 个核心场景均有）✅

---

## 1. I1：通道② invoke 必须异步化

### 现状问题

```python
# invoke.py 当前实现
result = await agent_service.chat_completion(...)   # 单次 await，等 Agent 完整跑完
```

ChatBI 类型 Agent 执行常见 10–30 秒，HTTP 连接在此期间挂起。前端费用分析页点击"分析"按钮后会出现长时间白屏，且无法感知进度。这与工作台 SSE 流式体验完全割裂。

### 修改方向

**方案 A（最小改动，推荐作为过渡）：** 在现有同步调用外加超时 + 降级

```python
# 伪代码示意
async def invoke_app_channel2(...):
    try:
        result = await asyncio.wait_for(
            run_app_agent(...),
            timeout=settings.APP_CENTER_INVOKE_TIMEOUT_SECONDS  # 建议 25s
        )
    except asyncio.TimeoutError:
        raise AppCenterGateError(
            code="invoke_timeout",
            message="Agent 执行超时，请稍后查询结果",
            http_status=504,
        )
```

**方案 B（长期方向）：** invoke 返回 `execution_id`，前端轮询结果

```
POST /invoke → 立即返回 { execution_id, status: "pending" }
GET  /invoke/{execution_id} → 查询结果
```

这与原设计 §3.3「结果查询」字段对齐，且能复用事件底座的 outcome 查询能力。

**本期建议：** 先做方案 A 解除 P0 阻断；方案 B 列入 Phase 1。

### 前端配套改动

前端费用分析页调用 `invoke` 时须增加：
1. 加载状态（spinner + 超时提示）
2. 超时提示文案（504 → "分析耗时较长，请稍候重试"）
3. 不得在等待期间重复提交

---

## 2. I2：多实例内存漂移必须修

### 现状问题

```python
# catalog.py
_APP_REGISTRY: Dict[str, AppRecord] = dict(_DEFAULT_APPS)
_RUNTIME_LOADED = False
```

`_RUNTIME_LOADED = True` 后，该进程实例**永远不再重新拉库**。
管理员在实例 A 执行 `PATCH .../runtime`（写库 + 更新 A 内存），实例 B 仍持有旧内存，`runtime_disabled` 门禁在 B 上**失效**。

水平扩展（多 Worker、K8s 多 Pod）下这是确定性 bug，不是偶发。

### 修改方向

**最小修复：** `get_app_record` / `assert_app_callable` 命中时读数据库而不依赖内存

这样每次 invoke/gate 都走一次 DB 读（单行 SELECT，代价极低），彻底消除漂移。

```python
async def get_app_record_from_db(app_id: str) -> Optional[AppRecord]:
    """每次读库，确保多实例一致；结果不缓存。"""
    from app.services.app_center.catalog_store import fetch_row_by_app_id
    row = await fetch_row_by_app_id(app_id)
    if row is None:
        return None
    rec = row_to_record(row)
    # 仍可叠加 env 绑定覆盖
    override = _env_bound_agent_id(app_id)
    if override:
        return replace(rec, bound_agent_id=override)
    return rec
```

`assert_app_callable_async` 路径改用 `get_app_record_from_db`；内存种子仅作 DB 建表前的降级回退（表存在后即以 DB 为准）。

**如果对 DB 读性能有顾虑：** 改为 Redis 短 TTL 缓存（5–10 秒），或通过 Redis Pub/Sub 失效通知，均优于进程内永久缓存。

---

## 3. I3：前后端 `status` 字段必须打通

### 现状问题

前端 `appCenterCatalog.ts` 中各 App 的 `status`（"可用"/"示意"/"占位"）**硬编码**，与服务端 `listing_status`（`draft`/`published`/`unpublished`）和 `runtime_enabled` 完全脱节。

例：管理员把 `expense` 下架（`listing_status=unpublished`），前端目录卡片仍显示"可用"。

### 映射约定

服务端返回的字段应映射到前端展示态：

| 服务端条件 | 前端展示 status |
| --- | --- |
| `listing_status=published` AND `runtime_enabled=true` AND `bound_agent_id` 非空 | 可用 |
| `listing_status=published` AND `runtime_enabled=true` AND `bound_agent_id` 为空 | 示意 |
| `listing_status=published` AND `runtime_enabled=false` | 停用（新增徽标） |
| `listing_status=unpublished` | 不展示（目录过滤） |
| `listing_status=draft` | 管理员可见，用户不可见 |

### 修改方向

1. `GET /apps` 响应中增加 `status_badge` 字段（由服务端按上表计算），前端用服务端值覆盖静态配置中的 `status`
2. 前端 `AppCenterItem` 的 `status` 字段改为可选（`status?: AppCenterStatus`），以服务端值为准；无服务端值时才回退静态配置
3. `appCenterCatalog.ts` 静态数据中各 App 的 `status` 改为 `"占位"`（最保守值），防止服务端未返回时显示误导性"可用"

---

## 4. I4：invoke 执行路径必须补审计

### 现状问题

`invoke_app_channel2` 被调用时**无审计写入**。用户每次触发 Agent 分析没有留痕，`execution_id` 只在响应体里，库里没有对应记录，出问题无法追溯。

管理端 `PATCH runtime/listing/binding` 均有 audit log，唯独执行路径没有。

### 修改方向

在 `invoke_app_channel2` 返回前调用 `AppCenterAuditService.log`：

```python
await AppCenterAuditService.log(
    app_id=app_id,
    action="invoke",
    user=user or {},
    detail={
        "agent_id": record.bound_agent_id,
        "execution_id": execution_id,
        "status": status,
        "has_prompt": bool(prompt),
    },
    status_code=200,
)
```

失败情况（`AppCenterGateError` / 超时）同样要记录，`status_code` 对应 HTTP 状态码，`error_message` 写异常消息。

此外，`execution_id` 建议落入一张轻量执行记录表（Phase 1），以支持"查历史分析结果"能力。

---

## 5. I5：权限 enrich 失败的降级策略需要调整

### 现状问题

```python
# runtime.py
except Exception:
    out["permissions"] = []   # 失败时权限清空
```

数据库偶发超时 → enrich 异常 → 权限被设为空列表 → 普通用户的所有 App 均被 `open_denied` 拒绝。这是将**基础设施抖动**放大为**业务不可用**，降级方向错误。

### 修改方向

失败时不清空，改为保留 `permissions` 未知态（`None`），门禁中 `perm_set is None` 的分支已经定义为"不拦截"：

```python
except Exception:
    # 不设 []，保持 permissions=None，门禁会走"不拦"分支
    pass   # 或 log warning
```

同时补充：如果当前用户已经是 admin，`enrich_user_app_permissions` 应提前返回，无需走库查询（代码中已有 `_is_admin` 判断，确认已生效即可）。

---

## 6. I6：内存双状态冗余（P2，可与 I2 一起清）

### 现状

`_RUNTIME_OVERRIDES` 和 `_APP_REGISTRY` 中均存有 `runtime_enabled`，`get_app_record` 用前者覆盖后者，造成两份独立来源可能不一致。

### 修改方向

如果按 I2 方案改为每次读库，`_RUNTIME_OVERRIDES` 整个可以删除。如果保留内存缓存，统一只在 `_APP_REGISTRY` 中维护一份，删除 `_RUNTIME_OVERRIDES`，`get_app_record` 直接返回 `_APP_REGISTRY[key]`。

---

## 7. I7：`datetime.utcnow()` 技术债（P2）

`catalog_store.py` 中：

```python
fields["updated_at"] = datetime.utcnow()
```

Python 3.12 起 `utcnow()` 已废弃。改为：

```python
from datetime import datetime, timezone
fields["updated_at"] = datetime.now(timezone.utc).replace(tzinfo=None)
```

（保持 naive datetime 与数据库列类型一致；如果列已改为 timezone-aware 则直接 `datetime.now(timezone.utc)`）

---

## 8. 修改优先级汇总

| 优先级 | 问题 | 文件 | 修改量 |
| --- | --- | --- | --- |
| **P0** | I1：invoke 加超时 25s + 504 错误码 | `invoke.py` | 小 |
| **P0** | I2：gate/invoke 路径改为每次读库 | `catalog.py`, `runtime.py`, `catalog_store.py` | 中 |
| **P1** | I3：服务端返回 status_badge；前端改用服务端值 | `app_center.py`（API）, `appCenterCatalog.ts`, `AppCenter.vue` | 中 |
| **P1** | I4：invoke 路径补 audit log | `invoke.py` | 小 |
| **P1** | I5：enrich 失败不清空权限 | `runtime.py` | 小（一行） |
| **P2** | I6：删除 `_RUNTIME_OVERRIDES` 冗余 | `catalog.py` | 小（随 I2 一起） |
| **P2** | I7：`utcnow()` 改 `datetime.now(UTC)` | `catalog_store.py`, `app_catalog.py` | 小 |

---

## 9. 不变的设计决策

以下来自原设计 `2026-11-20-app-center-mozi-design.md`，经代码评估后**维持不变**：

- **四层职责**：Mozi / 工作台 / 应用中心 / 场景 App 职责分离 ✅
- **目录下架 ≠ 运行停用** 两字段分立 ✅
- **业务事实不进 catalog**；事件/执行记录不替代权威源 ✅
- **用户身份与 App 身份（app_id）区分**；页面组织 ≠ 安全隔离 ✅
- **通道② 验收路径**：登录 → 门禁 → invoke → execution_id 可追溯 ✅
- **后期推后**：外链 SSO、出站 B、按 app_id 配额、商店四件套 ✅

---

## 10. Phase 1 路线图调整（原 §8.3 补充）

在原设计 Phase 1 基础上，补充以下来自代码评估的项目：

| 项 | 说明 |
| --- | --- |
| invoke 异步化（方案 B） | POST 返回 execution_id；GET 查询结果；对接事件 outcome 查询 |
| 执行记录表 | 存 app_id / agent_id / execution_id / user_id / status / created_at；支持"我的历史分析" |
| 多实例缓存策略 | Redis 短 TTL 或 Pub/Sub 失效通知，替代进程内缓存 |
| 新增 App 向导 | 管理台支持新建 App（目前只能通过代码种子或直接写库） |
