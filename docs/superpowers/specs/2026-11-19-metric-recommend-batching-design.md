# 业务指标推荐 · 按表自动分批设计

| 项 | 内容 |
| --- | --- |
| 状态 | 已确认（Approach A），进入实现 |
| 日期 | 2026-11-19 |
| 范围 | `MetadataGeneratorService.recommend_metrics` + metrics recommend API/SSE + SmartMetricModal 进度文案 |
| 对标 | `recommend_relationships` 候选组分批与 SSE 进度 |
| 非范围 | 关系推荐逻辑；指标入库；前端表选择 UX |

## 1. 目标

表数量较多时，指标推荐不再把全量 Schema 一次性塞进单次 LLM 调用，而是在服务层按表自动分批，合并去重后返回，并按批次推送 SSE 进度。

## 2. 方案（Approach A）

- 服务层自动分批，默认 `max_tables_per_batch=8`（对齐关系推荐 `max_tables_per_group=12` 的量级，偏 YAML 体积时取 8）。
- 表数 ≤ 批次上限：保持单次 `_invoke_json`（行为与今日一致）。
- 表数 > 批次上限：切分 `table_names`，每批通过 `MetadataService.export_dataset_yaml(conn, dataset_id, table_names=batch)` 导出 Schema 后调用模型。
- API/SSE 将 `table_names` 传给服务；服务也可从 `schema_context` 解析表名作为回退。
- 批次间累积排除名：DB 已有 + Redis 近期 + 先前批次已接受的 `name`/`display_name`。
- 合并结果按 `name`/`display_name` 去重；某批返回空 `metrics=[]`（含 `{}` 补齐）则继续；仅当**全部批次**调用失败才硬失败。

## 3. SSE 进度

- `unit_label="表批次"`
- `total_units=batch_count`
- 阶段：`batch_scanning` / `batch_completed`（失败可记 `batch_failed`，全部失败再抛错）
- 附带 `batch_count`、`result_count`、`completed_units`、`remaining_units`
- SmartMetricModal 仅走 stream：进度标签改为展示「表批次」

## 4. 验收

1. 20 张表触发多次 `_invoke_json`，结果合并去重。
2. ≤8 张表仍单次调用。
3. 部分批次失败仍返回已成功批次结果；全失败才 500。
4. 前端进度显示「表批次」而非固定「阶段」。

## 5. 旁注：Schema drift「批量收录新增字段」分批

同源思路、独立路径：`MetadataDriftService._prepare_add_column_ai_metadata` 对无物理注释字段按 `ADD_COLUMN_AI_BATCH_SIZE`（默认 28）分波、`ADD_COLUMN_AI_CONCURRENCY`（默认 10）波内并发；`(data_source, table)` 缓存 `get_columns`。前端对 `add_column` 按 `DRIFT_BATCH_RESOLVE_CHUNK_SIZE`（25）串行分块 HTTP 并进度 toast（dataset/global 同路径、强制 `alert_ids`）；`batchResolve*DriftAlerts` `timeout: 0`；Vite 代理 `timeout/proxyTimeout: 0`。不走 SSE，一次点击仍同步聚合计数。生产若走 FastAPI 静态托管，改完须重建 `frontend/dist` 并硬刷新。
