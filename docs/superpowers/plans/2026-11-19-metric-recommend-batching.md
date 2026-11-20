# 业务指标推荐按表自动分批 Implementation Plan

> **For agentic workers:** 按 Task 顺序实现；每步先写失败测试再改代码。

**Goal:** 在 `recommend_metrics` 内按表自动分批（默认 8），合并去重并推送表批次 SSE 进度。

**Architecture:** 镜像关系推荐的分组循环：解析/接收 `table_names` → 切批 → 每批导出 Schema → `_invoke_json` → 累积排除名与结果 → 仅全失败才抛错。API 透传 `table_names`；前端进度文案跟随 `unit_label`。

**Tech Stack:** FastAPI、Pydantic 2、Python 3.11、Vue 3、pytest。

---

### Task 1: 服务层多分批 + 合并去重（TDD）

**Files:**
- Modify: `app/services/metadata_generator.py`
- Modify: `app/api/portal/endpoints/metadata.py`
- Test: `tests/services/test_smart_metric_recommend.py`

- [x] **Step 1:** 写失败测试：20 表 → 多次 `_invoke_json`；跨批同名去重；部分批失败保留成功结果；≤8 表单次调用。
- [x] **Step 2:** 跑测确认失败。
- [x] **Step 3:** 实现 `max_tables_per_batch=8`、按批导出、排除名增长、进度 `表批次`/`batch_scanning`/`batch_completed`；API 传 `table_names`。
- [x] **Step 4:** 跑测通过。

### Task 2: 前端进度标签

**Files:**
- Modify: `frontend/src/components/metadata/SmartMetricModal.vue`
- Test: `tests/frontend/test_smart_metric_modal_contract.py`

- [x] **Step 1:** 契约断言「表批次」文案与 `unit_label`/`batch_count` 使用。
- [x] **Step 2:** 弹窗进度区改为表批次/剩余表批次（跟随 `progress.unit_label`）。
- [x] **Step 3:** 契约测试通过。

### Task 3: 验证与提交

- [x] 跑相关 pytest。
- [x] 提交清晰 commit。
- [x] 按需重启 `127.0.0.1:8002` uvicorn。
