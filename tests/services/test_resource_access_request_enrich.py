"""审批列表的「资源信息拼装」契约：默认不许碰引擎。

线上现象：打开「用户管理 → 资源访问审核」，弹窗长时间停在「加载中…」。
原因是 ``_enrich`` 无条件调用 ``list_all_datasets_cached()``，为两条展示字段
（文档数、引擎侧是否还在）同步拉一遍 RAGFlow **全量**库清单，单页 20s 超时。
待审批只有 6 条，却要等一次引擎全站扫描。

这里把三条约束钉死：

- 默认（``with_engine=False``）只用本地元数据 + 巡检快照，一次引擎请求都不发；
- 显式 ``with_engine=True`` 时只定向查当前页涉及的库，且只用来「确认存活 + 取文档数」；
- 定向查询失败/不可信时静默降级到快照，绝不把未命中的库标成「已删除」。
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services.ai.ragflow_client import RagFlowClient
from app.services.resource_access_request_service import (
    RESOURCE_TYPE_KNOWLEDGE,
    ResourceAccessRequestService,
)

pytestmark = pytest.mark.no_infrastructure


class _Result:
    def __init__(self, rows):
        self._rows = list(rows)

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)

    def scalar(self):
        return self._rows[0] if self._rows else None


class _DB:
    """按顺序供给查询结果的替身 session（_enrich 的查询顺序是固定的）。"""

    def __init__(self, results=None):
        self.results = list(results or [])
        self.statements = []

    async def execute(self, stmt):
        self.statements.append(stmt)
        return _Result(self.results.pop(0) if self.results else [])


def _request_row(dataset_id: str = "kb-1"):
    return SimpleNamespace(
        id=7,
        resource_type=RESOURCE_TYPE_KNOWLEDGE,
        dataset_id=dataset_id,
        dataset_name="财务制度",
        applicant_user_id=9,
        applicant_user_name="bob",
        reason="做报表要用",
        status="pending",
        reviewer_user_name=None,
        review_comment=None,
        created_at=None,
        reviewed_at=None,
    )


def _kb_row(dataset_id: str = "kb-1", status: str = "active"):
    return SimpleNamespace(
        ragflow_dataset_id=dataset_id,
        status=status,
        visibility="public",
        owner="财务部",
    )


def _snapshot(dataset_id: str = "kb-1", *, missing: bool = False, documents: int = 42):
    return SimpleNamespace(
        dataset_id=dataset_id,
        is_missing=missing,
        documents=documents,
        chunks=documents * 3,
        snapshot_date=SimpleNamespace(isoformat=lambda: "2026-12-08"),
    )


def _service(results):
    db = _DB(results)
    return ResourceAccessRequestService(db), db


# --------------------------------------------------------------------------
# 默认路径：只读本地
# --------------------------------------------------------------------------


async def test_enrich_does_not_touch_engine_by_default():
    """没有 with_engine 就不许发引擎请求——这是这次加载慢的根因。"""
    service, db = _service([[_snapshot()], [_kb_row()]])
    spy = AsyncMock(side_effect=AssertionError("默认路径不该查引擎"))

    with patch.object(RagFlowClient, "lookup_datasets", spy), patch.object(
        RagFlowClient, "list_all_datasets_cached", spy
    ):
        items = await service._enrich([_request_row()])

    assert spy.await_count == 0
    assert len(items) == 1
    # 文档数来自巡检快照，并且带上快照日期，避免被当成实时值
    assert items[0]["doc_count"] == 42
    assert items[0]["doc_stats_at"] == "2026-12-08"
    assert items[0]["resource_enabled"] is True
    assert len(db.statements) == 2  # 快照 + 知识库元数据，没有任何引擎往返


async def test_snapshot_missing_marks_resource_unavailable():
    """巡检说引擎侧已经没了：本地 status 仍是 active，也要标成不可用。"""
    service, _ = _service([[_snapshot(missing=True)], [_kb_row()]])

    items = await service._enrich([_request_row()])

    assert items[0]["resource_exists"] is True
    assert items[0]["resource_enabled"] is False


async def test_missing_snapshot_is_not_treated_as_deleted():
    """没有快照 = 不知道，按「可用」处理；红标必须确定，不能靠猜。"""
    service, _ = _service([[], [_kb_row()]])

    items = await service._enrich([_request_row()])

    assert items[0]["resource_enabled"] is True
    assert items[0]["doc_count"] is None
    assert items[0]["doc_stats_at"] is None


async def test_empty_page_does_not_query_anything():
    """空列表不该发任何查询（积压清空后打开弹窗应当立刻回「没有待审批」）。"""
    service, db = _service([])

    items = await service._enrich([])

    assert items == []
    assert db.statements == []


# --------------------------------------------------------------------------
# with_engine：定向查询 + 失败降级
# --------------------------------------------------------------------------


async def test_with_engine_uses_targeted_lookup_only():
    service, _ = _service([[_snapshot(documents=42)], [_kb_row()]])
    lookup = AsyncMock(
        return_value={"kb-1": {"id": "kb-1", "document_count": 108, "chunk_count": 900}}
    )

    with patch.object(RagFlowClient, "lookup_datasets", lookup):
        items = await service._enrich([_request_row()], with_engine=True)

    lookup.assert_awaited_once()
    # 只问这一页涉及的库，不是全量清单
    assert list(lookup.await_args.args[0]) == ["kb-1"]
    assert items[0]["doc_count"] == 108
    assert items[0]["chunk_count"] == 900


async def test_with_engine_falls_back_to_snapshot_when_lookup_fails():
    service, _ = _service([[_snapshot(documents=42)], [_kb_row()]])

    with patch.object(
        RagFlowClient, "lookup_datasets", AsyncMock(return_value=None)
    ):
        items = await service._enrich([_request_row()], with_engine=True)

    assert items[0]["doc_count"] == 42
    assert items[0]["resource_enabled"] is True


async def test_with_engine_exception_does_not_break_the_list():
    """引擎抖动/配置缺失只该降级，不该让审批列表 500。"""
    service, _ = _service([[_snapshot(documents=42)], [_kb_row()]])

    with patch.object(
        RagFlowClient, "lookup_datasets", AsyncMock(side_effect=RuntimeError("boom"))
    ):
        items = await service._enrich([_request_row()], with_engine=True)

    assert items[0]["doc_count"] == 42
    assert items[0]["resource_enabled"] is True


async def test_lookup_hit_overrides_stale_missing_snapshot():
    """快照说没了、定向查询却查到了：以实时的引擎结果为准。"""
    service, _ = _service([[_snapshot(missing=True)], [_kb_row()]])
    lookup = AsyncMock(return_value={"kb-1": {"id": "kb-1", "document_count": 5}})

    with patch.object(RagFlowClient, "lookup_datasets", lookup):
        items = await service._enrich([_request_row()], with_engine=True)

    assert items[0]["resource_enabled"] is True
    assert items[0]["doc_count"] == 5


# --------------------------------------------------------------------------
# RagFlowClient.lookup_datasets 本身
# --------------------------------------------------------------------------


class _Client(RagFlowClient):
    """绕过配置读取：直接给定 base_url / api_key。"""

    def __init__(self, response):
        super().__init__(config_prefix="knowledge_ragflow", override_url="http://ragflow", override_key="k")
        self._response = response
        self.calls = []

    async def _request(self, method, url, *, action, timeout, **kwargs):  # type: ignore[override]
        self.calls.append({"method": method, "params": kwargs.get("params"), "timeout": timeout})
        if isinstance(self._response, Exception):
            raise self._response
        return self._response


async def test_lookup_returns_only_requested_ids():
    client = _Client(
        {
            "datasets": [
                {"id": "kb-1", "document_count": 3},
                {"id": "kb-other", "document_count": 9},
            ]
        }
    )

    found = await client.lookup_datasets(["kb-1"])

    assert found is not None
    assert list(found) == ["kb-1"]
    # 带 id 过滤，且超时是短的定向超时（不是元数据列表的 20s）
    assert ("id", "kb-1") in client.calls[0]["params"]
    assert client.calls[0]["timeout"] <= 5


async def test_lookup_without_any_match_is_unknown_not_deleted():
    """引擎忽略 id 参数时会返回第一页全部库；一个都没匹配上时必须说「不知道」。"""
    client = _Client({"datasets": [{"id": "kb-a"}, {"id": "kb-b"}]})

    assert await client.lookup_datasets(["kb-1"]) is None


async def test_lookup_network_failure_is_unknown():
    client = _Client(RuntimeError("timeout"))

    assert await client.lookup_datasets(["kb-1"]) is None


async def test_lookup_empty_ids_skips_request():
    client = _Client({"datasets": []})

    assert await client.lookup_datasets([]) == {}
    assert client.calls == []
