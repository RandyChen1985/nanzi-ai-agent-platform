"""Schema drift 批量处置：add_column 前端分块 + axios 无超时上限，避免上千字段单次撞 5min。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
UTIL = "frontend/src/utils/driftBatchResolve.ts"


def _load_util():
    script = f"""
const {{ loadModule }} = require('./tests/frontend/ts_module_loader.cjs');
const api = loadModule({json.dumps(UTIL)});
const ids = Array.from({{ length: 1098 }}, (_, i) => i + 1);
const chunks = api.chunkAlertIds(ids);
const empty = api.chunkAlertIds([]);
const custom = api.chunkAlertIds([1, 2, 3, 4, 5], 2);
const totals = api.aggregateDriftBatchCounts([
  {{ processed_count: 80, failed_count: 1, skipped_count: 0, ai_completed_count: 50, physical_completed_count: 30 }},
  {{ processed_count: 20, failed_count: 0, skipped_count: 2, ai_completed_count: 10, physical_completed_count: 10 }},
]);
const msg = api.formatDriftBatchResolveMessage(totals, 'add_column');
console.log(JSON.stringify({{
  chunkSize: api.DRIFT_BATCH_RESOLVE_CHUNK_SIZE,
  chunkCount: chunks.length,
  firstLen: chunks[0].length,
  lastLen: chunks[chunks.length - 1].length,
  emptyLen: empty.length,
  custom: custom,
  totals,
  msg,
}}));
"""
    proc = subprocess.run(
        ["node", "-e", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_batch_resolve_apis_disable_axios_timeout():
    api = (ROOT / "frontend/src/api/metadata.ts").read_text(encoding="utf-8")

    assert "batchResolveDriftAlerts" in api
    assert "batchResolveAllDriftAlerts" in api
    assert "drift-alerts/batch-resolve" in api
    assert "ADD_COLUMN_BATCH_RESOLVE_CHUNK_SIZE" in api
    assert "driftBatchResolve" in api

    idx = api.index("batchResolveDriftAlerts")
    snippet = api[idx : idx + 900]
    assert "timeout: 0" in snippet
    idx_all = api.index("batchResolveAllDriftAlerts")
    snippet_all = api[idx_all : idx_all + 500]
    assert "timeout: 0" in snippet_all
    assert "timeout: 300000" not in snippet
    assert "timeout: 300000" not in snippet_all


def test_drawer_chunks_add_column_batch_resolve():
    source = (
        ROOT / "frontend/src/components/metadata/MetadataDriftAlertsDrawer.vue"
    ).read_text(encoding="utf-8")
    assert "DRIFT_BATCH_RESOLVE_CHUNK_SIZE" in source
    assert "chunkAlertIds" in source
    assert "aggregateDriftBatchCounts" in source
    assert "formatDriftBatchResolveMessage" in source
    assert "按批次并发调用 AI" in source
    assert "分批处理" in source
    assert "可能需数分钟" in source
    assert "auto_ai: true" in source
    assert "正在智能收录：第" in source
    assert "chunks.length" in source
    assert "alert_ids: chunk" in source
    assert "action === 'add_column'" in source


def test_chunk_alert_ids_helper_splits_1098_into_batches_of_25():
    result = _load_util()
    assert result["chunkSize"] == 25
    assert result["chunkCount"] == 44  # 43 * 25 + 23
    assert result["firstLen"] == 25
    assert result["lastLen"] == 23
    assert result["emptyLen"] == 0
    assert result["custom"] == [[1, 2], [3, 4], [5]]
    assert result["totals"] == {
        "processed_count": 100,
        "failed_count": 1,
        "skipped_count": 2,
        "ai_completed_count": 60,
        "physical_completed_count": 40,
    }
    assert "成功批量录入 100 项字段" in result["msg"]
    assert "60 项由 AI" in result["msg"]
    assert "1 项录入失败" in result["msg"]


def test_vite_proxy_disables_timeout_for_long_api_calls():
    source = (ROOT / "frontend/vite.config.ts").read_text(encoding="utf-8")
    assert "proxyTimeout: 0" in source
    assert "timeout: 0" in source
