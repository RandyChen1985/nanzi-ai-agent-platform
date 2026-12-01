"""概览 / 运营分析页的区间参数契约。

## 背景

三个页面的时间筛选统一换成日历面板后，后端不能只改 Token 统计那一组接口：

- 概览：`/admin-stats`、`/user-stats`、`/agent-stats`
- 运营分析：`/ragflow/metrics/summary`（本就支持日期）、`/ragflow/retrieval-stats`（只吃 days）

`retrieval-stats` 用的是「最近 N 天」滚动窗口，如果不跟着区间走，选了 9 月 1~15 日
时「检索质量」卡还会显示最近 7 天的数据，与页面顶部写的区间直接打架。

## 断言方式

库里本来就有历史数据，所以不用「区间内必须恰好 N 条」来断言，而是**插一条再查增量**：
先取基线，插入后必须 +1；插入到区间外时，查询结果必须不变。
"""
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import delete

from app.core.orm import AsyncSessionLocal
from app.models.audit import AccessLog, AgentExecutionHistory, AgentExecutionTrace
from app.models.knowledge import KnowledgeRetrievalLog

ROOT = Path(__file__).resolve().parents[3]
DASHBOARD = ROOT / "app/api/portal/endpoints/dashboard.py"
RAGFLOW = ROOT / "app/api/portal/endpoints/ragflow.py"
RETRIEVAL_SERVICE = ROOT / "app/services/knowledge_retrieval_log_service.py"

ENDPOINT_PREFIX = "/test-overview-range"
TRACE_PREFIX = "trace-test-overview-range-"
QUERY_PREFIX = "test-overview-range-"


def _day(offset: int) -> str:
    return (datetime.now() + timedelta(days=offset)).strftime("%Y-%m-%d")


async def _cleanup() -> None:
    async with AsyncSessionLocal() as session:
        await session.execute(delete(AccessLog).where(AccessLog.endpoint.like(f"{ENDPOINT_PREFIX}%")))
        await session.execute(
            delete(AgentExecutionTrace).where(AgentExecutionTrace.trace_id.like(f"{TRACE_PREFIX}%"))
        )
        await session.execute(
            delete(AgentExecutionHistory).where(AgentExecutionHistory.trace_id.like(f"{TRACE_PREFIX}%"))
        )
        await session.execute(
            delete(KnowledgeRetrievalLog).where(KnowledgeRetrievalLog.query.like(f"{QUERY_PREFIX}%"))
        )
        await session.commit()


async def _add_access_log(user_name: str, when: datetime) -> None:
    async with AsyncSessionLocal() as session:
        session.add(
            AccessLog(
                trace_id=f"{TRACE_PREFIX}access",
                user_name=user_name,
                endpoint=f"{ENDPOINT_PREFIX}/ping",
                method="GET",
                status_code=200,
                process_time_ms=10.0,
                created_at=when,
            )
        )
        await session.commit()


async def _add_retrieval_log(when: datetime) -> None:
    async with AsyncSessionLocal() as session:
        session.add(
            KnowledgeRetrievalLog(
                query=f"{QUERY_PREFIX}{when.isoformat()}",
                hit_count=0,
                latency_ms=120,
                source="agent",
                created_at=when,
            )
        )
        await session.commit()


# --------------------------------------------------------------------------- #
# 源码契约
# --------------------------------------------------------------------------- #


def test_overview_endpoints_share_the_window_resolver():
    """概览三个接口必须用同一个窗口解析，不然又是三套口径。"""
    source = DASHBOARD.read_text(encoding="utf-8")

    assert "def _resolve_stats_window(" in source
    for func in ("get_admin_stats", "get_user_stats", "get_agent_stats"):
        body = source[source.index(f"async def {func}(") :]
        body = body[: body.index("\n@router.get(")]
        assert "_resolve_stats_window(period, start_date, end_date)" in body, f"{func} 未走统一窗口"


def test_retrieval_stats_accepts_explicit_range():
    """「最近 N 天」的滚动窗口无法表达任意区间，必须支持显式日期。"""
    api_source = RAGFLOW.read_text(encoding="utf-8")
    service_source = RETRIEVAL_SERVICE.read_text(encoding="utf-8")

    assert "start_date: Optional[str] = None" in api_source
    assert "KnowledgeRetrievalLogService.stats(" in api_source
    assert "start_date: Optional[str] = None" in service_source
    assert "KnowledgeRetrievalLog.created_at <= until" in service_source


# --------------------------------------------------------------------------- #
# 概览接口
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_admin_stats_counts_only_the_selected_range(client: AsyncClient, admin_api_key: str):
    await _cleanup()
    headers = {"X-API-Key": admin_api_key}
    url = "/api/portal/dashboard/admin-stats"
    try:
        yesterday = datetime.now() - timedelta(days=1)
        base = await client.get(url, params={"start_date": _day(-1), "end_date": _day(-1)}, headers=headers)
        assert base.status_code == 200, base.text
        baseline = base.json()["api_calls"]["total"]

        await _add_access_log("test_user", yesterday)
        await _add_access_log("test_user", datetime.now() - timedelta(days=40))

        after = await client.get(url, params={"start_date": _day(-1), "end_date": _day(-1)}, headers=headers)
        assert after.status_code == 200, after.text
        assert after.json()["api_calls"]["total"] == baseline + 1, "只能算进昨天那条"

        old = await client.get(url, params={"start_date": _day(-41), "end_date": _day(-39)}, headers=headers)
        assert old.status_code == 200, old.text
        assert old.json()["api_calls"]["total"] >= 1, "40 天前那条应落在旧区间"
    finally:
        await _cleanup()


@pytest.mark.asyncio
async def test_user_stats_counts_only_the_selected_range(client: AsyncClient, valid_api_key: str):
    await _cleanup()
    headers = {"X-API-Key": valid_api_key}
    url = "/api/portal/dashboard/user-stats"
    try:
        base = await client.get(url, params={"start_date": _day(-1), "end_date": _day(-1)}, headers=headers)
        assert base.status_code == 200, base.text
        baseline = base.json()["api_calls"]["total"]

        await _add_access_log("test_user", datetime.now() - timedelta(days=1))
        await _add_access_log("test_user", datetime.now() - timedelta(days=40))

        after = await client.get(url, params={"start_date": _day(-1), "end_date": _day(-1)}, headers=headers)
        assert after.status_code == 200, after.text
        assert after.json()["api_calls"]["total"] == baseline + 1
    finally:
        await _cleanup()


@pytest.mark.asyncio
async def test_agent_stats_counts_only_the_selected_range(client: AsyncClient, admin_api_key: str):
    await _cleanup()
    headers = {"X-API-Key": admin_api_key}
    url = "/api/portal/dashboard/agent-stats"
    try:
        base = await client.get(url, params={"start_date": _day(-1), "end_date": _day(-1)}, headers=headers)
        assert base.status_code == 200, base.text
        baseline = base.json()["health_stats"]["total_tool_calls"]

        async with AsyncSessionLocal() as session:
            for offset, tag in ((1, "in"), (40, "out")):
                trace_id = f"{TRACE_PREFIX}{tag}"
                when = datetime.now() - timedelta(days=offset)
                session.add_all(
                    [
                        AgentExecutionTrace(
                            trace_id=trace_id, step_number=1, event_type="tool_call",
                            tool_name="test_tool", status="success", execution_time_ms=100.0, created_at=when,
                        ),
                        AgentExecutionTrace(
                            trace_id=trace_id, step_number=2, event_type="tool_result",
                            tool_name="test_tool", status="success", execution_time_ms=100.0, created_at=when,
                        ),
                        AgentExecutionHistory(
                            agent_id="agent-overview-range", trace_id=trace_id, username="test_user",
                            prompt_tokens=1, completion_tokens=1, total_tokens=2,
                            status="success", created_at=when,
                        ),
                    ]
                )
            await session.commit()

        after = await client.get(url, params={"start_date": _day(-1), "end_date": _day(-1)}, headers=headers)
        assert after.status_code == 200, after.text
        assert after.json()["health_stats"]["total_tool_calls"] == baseline + 1, "区间外那组不应被计入"
    finally:
        await _cleanup()


# --------------------------------------------------------------------------- #
# 运营分析：检索质量
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_retrieval_stats_counts_only_the_selected_range(client: AsyncClient, admin_api_key: str):
    await _cleanup()
    headers = {"X-API-Key": admin_api_key}
    url = "/api/portal/ragflow/retrieval-stats"
    try:
        base = await client.get(url, params={"start_date": _day(-1), "end_date": _day(-1)}, headers=headers)
        if base.status_code == 403:
            pytest.skip("当前测试账号不是知识库管理员")
        assert base.status_code == 200, base.text
        baseline = base.json()["data"]["total_queries"]

        await _add_retrieval_log(datetime.now() - timedelta(days=1))
        await _add_retrieval_log(datetime.now() - timedelta(days=40))

        after = await client.get(url, params={"start_date": _day(-1), "end_date": _day(-1)}, headers=headers)
        assert after.status_code == 200, after.text
        payload = after.json()["data"]
        assert payload["total_queries"] == baseline + 1
        assert payload["days"] == 1, "返回的天数要跟区间一致，页面标题直接用它"
    finally:
        await _cleanup()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "params",
    [
        {"start_date": _day(-1)},
        {"end_date": _day(-1)},
        {"start_date": _day(-1), "end_date": _day(-3)},
        {"start_date": _day(-400), "end_date": _day(0)},
        {"start_date": "2026/11/01", "end_date": _day(0)},
    ],
)
async def test_invalid_range_is_rejected(client: AsyncClient, admin_api_key: str, params: dict):
    headers = {"X-API-Key": admin_api_key}
    for url in (
        "/api/portal/dashboard/admin-stats",
        "/api/portal/dashboard/user-stats",
        "/api/portal/dashboard/agent-stats",
    ):
        response = await client.get(url, params=params, headers=headers)
        assert response.status_code == 400, f"{url} 应拒绝非法区间：{params} -> {response.status_code}"


# --------------------------------------------------------------------------- #
# 「最近失败」与失败工具聚合
#
# 用户反馈：「今天都没有使用过，这里还是今日失败」。根因是这两个读数脱了区间：
# `recent_errors` 只按 status 取全表最近 5 条、不看 start_date/end_date；前端又
# 只渲染时分，于是昨天的失败看起来就是今天下午刚发生的。下面两条把「区间内」
# 这件事钉死。
# --------------------------------------------------------------------------- #


async def _add_error_tool_trace(trace_id: str, tool_name: str, when: datetime) -> None:
    async with AsyncSessionLocal() as session:
        session.add(
            AgentExecutionTrace(
                trace_id=trace_id,
                step_number=1,
                event_type="tool_call",
                tool_name=tool_name,
                status="error",
                error_message="boom",
                execution_time_ms=10.0,
                created_at=when,
            )
        )
        await session.commit()


@pytest.mark.asyncio
async def test_agent_stats_recent_errors_stay_inside_the_selected_range(
    client: AsyncClient, admin_api_key: str
):
    """选「今日」时不能出现昨天的失败。"""
    await _cleanup()
    headers = {"X-API-Key": admin_api_key}
    url = "/api/portal/dashboard/agent-stats"
    today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    in_range_at = today_start + timedelta(minutes=1)
    out_of_range_at = today_start - timedelta(minutes=1)

    try:
        await _add_error_tool_trace(f"{TRACE_PREFIX}today-err", "test_tool_in_range", in_range_at)
        await _add_error_tool_trace(f"{TRACE_PREFIX}old-err", "test_tool_out_of_range", out_of_range_at)

        response = await client.get(
            url, params={"start_date": _day(0), "end_date": _day(0)}, headers=headers
        )
        assert response.status_code == 200, response.text
        payload = response.json()

        tools = [item["tool"] for item in payload["recent_errors"]]
        assert "test_tool_in_range" in tools, "区间内的失败应当出现"
        assert "test_tool_out_of_range" not in tools, "区间外的失败不该混进今日视图"

        # 不论库里还有什么历史数据，返回的每一条都必须落在所选区间内
        for item in payload["recent_errors"]:
            assert item["time"], item
            assert datetime.fromisoformat(item["time"]).date() == today_start.date(), item

        assert payload["error_stats"]["failed_calls"] >= 1
        assert all(
            entry["name"] != "test_tool_out_of_range"
            for entry in payload["error_stats"]["tools"]
        ), "失败工具聚合也必须按区间收窄"
    finally:
        await _cleanup()


@pytest.mark.asyncio
async def test_agent_stats_error_stats_counts_only_tool_calls(
    client: AsyncClient, admin_api_key: str
):
    """失败次数与工具名同源：都来自区间内的 tool_call 失败，供告警条一次性使用。"""
    await _cleanup()
    headers = {"X-API-Key": admin_api_key}
    url = "/api/portal/dashboard/agent-stats"
    when = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(minutes=2)

    try:
        async with AsyncSessionLocal() as session:
            session.add_all(
                [
                    AgentExecutionTrace(
                        trace_id=f"{TRACE_PREFIX}stats-a",
                        step_number=1,
                        event_type="tool_call",
                        tool_name="Bash",
                        status="error",
                        execution_time_ms=10.0,
                        created_at=when,
                    ),
                    AgentExecutionTrace(
                        trace_id=f"{TRACE_PREFIX}stats-b",
                        step_number=2,
                        event_type="tool_call",
                        tool_name="Bash",
                        status="error",
                        execution_time_ms=10.0,
                        created_at=when + timedelta(seconds=1),
                    ),
                    # 模型调用失败不该被算成「工具执行失败」
                    AgentExecutionTrace(
                        trace_id=f"{TRACE_PREFIX}stats-c",
                        step_number=3,
                        event_type="model_call",
                        tool_name="agentscope_model_call",
                        status="error",
                        execution_time_ms=10.0,
                        created_at=when + timedelta(seconds=2),
                    ),
                ]
            )
            await session.commit()

        payload = (
            await client.get(
                url, params={"start_date": _day(0), "end_date": _day(0)}, headers=headers
            )
        ).json()

        bash = next(
            (entry for entry in payload["error_stats"]["tools"] if entry["name"] == "Bash"), None
        )
        assert bash is not None, payload["error_stats"]
        assert bash["count"] >= 2
        assert all(
            entry["name"] != "agentscope_model_call"
            for entry in payload["error_stats"]["tools"]
        ), "模型调用失败不是工具失败"
    finally:
        await _cleanup()


@pytest.mark.asyncio
async def test_user_stats_error_count_ignores_redirects(client: AsyncClient, valid_api_key: str):
    """304/302 不是失败：失败数必须是 HTTP ≥ 400 的请求数。

    前端原来用 `total - success` 反推，2xx 之外全算失败，页面刷新产生的 304
    会让「今日 1 次调用失败」凭空出现——用户明明没有调用过任何接口。
    """
    await _cleanup()
    headers = {"X-API-Key": valid_api_key}
    url = "/api/portal/dashboard/user-stats"
    when = datetime.now()

    try:
        base = await client.get(
            url, params={"start_date": _day(0), "end_date": _day(0)}, headers=headers
        )
        assert base.status_code == 200, base.text
        baseline = base.json()["api_calls"]["errors"]

        async with AsyncSessionLocal() as session:
            session.add_all(
                [
                    AccessLog(
                        trace_id=f"{TRACE_PREFIX}redirect",
                        user_name="test_user",
                        endpoint=f"{ENDPOINT_PREFIX}/redirect",
                        method="GET",
                        status_code=304,
                        process_time_ms=1.0,
                        created_at=when,
                    ),
                    AccessLog(
                        trace_id=f"{TRACE_PREFIX}boom",
                        user_name="test_user",
                        endpoint=f"{ENDPOINT_PREFIX}/boom",
                        method="GET",
                        status_code=500,
                        process_time_ms=1.0,
                        created_at=when,
                    ),
                ]
            )
            await session.commit()

        after = await client.get(
            url, params={"start_date": _day(0), "end_date": _day(0)}, headers=headers
        )
        assert after.status_code == 200, after.text
        payload = after.json()

        assert payload["api_calls"]["errors"] == baseline + 1, "只有 500 算失败，304 不算"

        # api_failures 只取前几名，共享库里更热的失败接口会把我这两条挤出去，
        # 所以聚合口径用一个干净的账号单独验（排名不再是干扰项）。
        from app.api.portal.endpoints.dashboard import _load_api_failure_endpoints

        isolated_user = f"range-fail-{uuid4().hex[:8]}"
        async with AsyncSessionLocal() as session:
            session.add_all(
                [
                    AccessLog(
                        trace_id=f"{TRACE_PREFIX}agg-redirect",
                        user_name=isolated_user,
                        endpoint=f"{ENDPOINT_PREFIX}/agg-redirect",
                        method="GET",
                        status_code=304,
                        process_time_ms=1.0,
                        created_at=when,
                    ),
                    AccessLog(
                        trace_id=f"{TRACE_PREFIX}agg-boom",
                        user_name=isolated_user,
                        endpoint=f"{ENDPOINT_PREFIX}/agg-boom",
                        method="GET",
                        status_code=502,
                        process_time_ms=1.0,
                        created_at=when,
                    ),
                    AccessLog(
                        trace_id=f"{TRACE_PREFIX}agg-bad",
                        user_name=isolated_user,
                        endpoint=f"{ENDPOINT_PREFIX}/agg-bad",
                        method="GET",
                        status_code=400,
                        process_time_ms=1.0,
                        created_at=when,
                    ),
                ]
            )
            await session.commit()

        async with AsyncSessionLocal() as session:
            failures = await _load_api_failure_endpoints(
                session,
                range_start=datetime.now().replace(hour=0, minute=0, second=0, microsecond=0),
                range_end=datetime.now().replace(
                    hour=23, minute=59, second=59, microsecond=999999
                ),
                user_name=isolated_user,
                limit=10,
            )
        names = [item["endpoint"] for item in failures]
        assert set(names) == {
            f"{ENDPOINT_PREFIX}/agg-bad",
            f"{ENDPOINT_PREFIX}/agg-boom",
        }
        assert f"{ENDPOINT_PREFIX}/agg-redirect" not in names, "304 不是失败"
    finally:
        await _cleanup()
