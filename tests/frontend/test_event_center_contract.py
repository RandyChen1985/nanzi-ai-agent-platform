"""事件中心前端契约：菜单、路由、关键文案与 ingest URL 展示。

锁定专业模式入口，禁止塞进用户模式五入口；文案强调 AI 简化录入而非运行时翻译。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services import menu_seed

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
ROUTER = ROOT / "frontend/src/router/index.ts"
SOURCES = ROOT / "frontend/src/views/EventSources.vue"
DETAIL = ROOT / "frontend/src/views/EventSourceDetail.vue"
INBOUND = ROOT / "frontend/src/views/InboundEvents.vue"
API = ROOT / "frontend/src/api/eventIngress.ts"
USER_MODE = ROOT / "frontend/src/constants/userModeMenu.ts"
MYSQL_SEED = ROOT / "db-prod" / "V226-add-event-center-menu.sql"
PG_SEED = ROOT / "db-prod-pg" / "V126-add-event-center-menu.sql"


def _read(path: Path) -> str:
    assert path.exists(), f"缺少文件：{path}"
    return path.read_text(encoding="utf-8")


def _node(code: str):
    for node in menu_seed.BUILTIN_MENU_SEED:
        if node.code == code:
            return node
    raise AssertionError(f"seed 缺少节点 {code}")


def test_menu_event_center_page_node():
    node = _node("menu:event_center")
    assert node.node_type == menu_seed.NODE_PAGE
    assert node.label == "事件中心"
    assert node.parent_code == "group:agent_platform"
    assert node.path == "/dashboard/event-sources"
    assert node.permission_code == "menu:event_center"
    assert node.icon == "signal"
    assert "EventSources" in (node.active_route_names or "")
    assert "InboundEvents" in (node.active_route_names or "")


def test_menu_event_center_element_nodes():
    for code in (
        "element:event_source:manage",
        "element:event_route:manage",
        "element:event:read",
    ):
        node = _node(code)
        assert node.node_type == menu_seed.NODE_ELEMENT
        assert node.parent_code == "menu:event_center"


def test_page_paths_whitelisted():
    assert "/dashboard/event-sources" in menu_seed.ALLOWED_PAGE_PATHS
    assert "/dashboard/inbound-events" in menu_seed.ALLOWED_PAGE_PATHS


def test_seed_migrations_contain_event_center_nodes():
    for path in (MYSQL_SEED, PG_SEED):
        sql = _read(path)
        assert "menu:event_center" in sql
        assert "element:event_source:manage" in sql
        assert "element:event_route:manage" in sql
        assert "element:event:read" in sql
        assert "NOT EXISTS" in sql.upper()


def test_router_registers_professional_routes():
    src = _read(ROUTER)
    for path, name, perm in (
        ("event-sources", "EventSources", "menu:event_center"),
        ("event-sources/:id", "EventSourceDetail", "menu:event_center"),
        ("inbound-events", "InboundEvents", "menu:event_center"),
    ):
        assert f"path: '{path}'" in src
        assert f"name: '{name}'" in src
        segment = src.split(f"path: '{path}'", 1)[1].split("},", 1)[0]
        assert perm in segment
        # 专业/管理入口：不得标 userModeAllowed
        assert "userModeAllowed" not in segment


def test_not_in_user_mode_five_entries():
    menu = _read(USER_MODE)
    assert "event-sources" not in menu
    assert "inbound-events" not in menu
    assert "menu:event_center" not in menu
    assert "事件中心" not in menu


def test_detail_has_ip_policy_tab():
    text = _read(DETAIL)
    assert "ip_policy" in text
    assert "IP 策略" in text
    assert "未配置 IP" in text
    assert "0.0.0.0" in text
    assert "如 10.20.0.0/16、10.10.*.* 或 1.2.3.4" in text
    assert "支持单 IP、CIDR" in text
    assert "function validateIpPolicyPattern" in text
    assert "掩码须为 0–32" in text


def test_detail_page_key_copy_and_ingest_url():
    detail = _read(DETAIL)
    assert "AI 填写对照表" in detail or "根据样例" in detail
    assert "试投" in detail
    assert "发布" in detail
    assert "指定智能体执行" in detail
    assert "编排协作（可委派）" in detail
    assert "openEditRoute" in detail
    assert "deleteRoute" in detail
    assert "编辑" in detail
    assert "删除" in detail
    assert "入站地址" in detail or "Ingest URL" in detail or "ingest URL" in detail.lower()
    assert "buildIngestUrl" in detail
    assert "buildOutcomeUrl" in detail
    assert "查结局" in detail
    assert "主动回调" in detail
    assert "智能翻译每条事件" not in detail
    assert "activeTab" in detail
    assert "PLATFORM_MAPPING_FIELDS" in detail


def test_sources_and_inbound_pages_exist_with_actions():
    """事件中心工作台：顶 Tab 合入来源 + 入站；旧 inbound 路由重定向。"""
    sources = _read(SOURCES)
    assert "新建来源" in sources
    assert "事件中心" in sources
    assert "入站事件" in sources
    assert 'tab === \'inbound\'' in sources or 'tab === "inbound"' in sources or "setTab('inbound')" in sources
    assert "eventIngressApi" in sources
    assert "重放" in sources
    assert "failed" in sources
    assert "queued" in sources
    assert "派发结局" in sources
    assert "dispatchOutcomeStatusLabel" in sources
    assert "待介入" in sources
    assert "等待中" not in sources  # 无人值守有错时不再用「等待中」糊弄
    assert "status === 'awaiting'" in sources or 'status === "awaiting"' in sources
    assert "detail.dispatch.summary" in sources
    assert "detail.dispatch.run_id" in sources
    assert "detail.dispatch.attempts" in sources
    assert "detail.dispatch.finished_at" in sources
    assert "detail.dispatch.started_at" in sources
    assert "结束时间" in sources
    assert "耗时" in sources
    assert "formatDispatchDuration" in sources
    # 对齐任务调度台：蓝色下划线 Tab + 5 步流程指引
    assert "border-blue-600 text-blue-600" in sources
    assert "EventCenterFlowGuideBanner" in sources
    assert "显示指引" in sources

    inbound = _read(INBOUND)
    assert "event-sources" in inbound
    assert "tab" in inbound
    assert "正在打开事件中心" in inbound


def test_api_helper_dispatch_labels_and_ingest_builder():
    api = _read(API)
    assert "指定智能体执行" in api
    assert "编排协作（可委派）" in api
    assert "buildIngestUrl" in api
    assert "buildOutcomeUrl" in api
    assert "/api/v1/events/in/" in api
    assert "/api/v1/events/" in api
    assert "/api/portal/event-sources" in api
    assert "/api/portal/event-routes" in api
    assert "/api/portal/inbound-events" in api
    assert "listOutcomeQueries" in api
    assert "OutcomeQueryLog" in api
    assert "outcome_query_count" in api
    assert "/outcome-queries" in api


def test_sources_tab_badge_loads_even_on_inbound_entry():
    """直达 ?tab=inbound 时也要拉来源列表，避免顶 Tab 显示「事件来源 0」。"""
    sources = _read(SOURCES)
    # onMounted 无论当前 Tab 都 loadSources（徽标用 sources.length）
    on_mounted = sources.split("onMounted(", 1)[1].split("})", 1)[0]
    assert "loadSources()" in on_mounted
    assert "sources.length" in sources
    # 徽标不再用「空数组时回落 0」掩盖未加载
    assert "sources.length || enabledCount || 0" not in sources


def test_inbound_detail_outcome_query_timeline():
    """入站详情抽屉展示查结局访问时间线；列表行轻提示查询次数。"""
    sources = _read(SOURCES)
    assert "查结局记录" in sources
    assert "对方还没有用密钥轮询过这条事件的结局" in sources
    assert "已查结局" in sources
    assert "listOutcomeQueries" in sources
    assert "outcome_query_count" in sources
    assert "outcomeQueryResultLabel" in sources


def test_inbound_event_time_treats_utcnow_naive_as_utc():
    """入站「时间」不得把 utcnow naive 当浏览器本地墙钟。

    事件中心写入用 ``datetime.utcnow()``（无时区的 UTC）。若前端
    ``new Date(iso).toLocaleString()``，在东八区会少显示 8 小时。
    须按 UTC 解析后再格式化为平台时区。
    """
    sources = _read(SOURCES)
    assert "formatInPlatformTimezone" in sources
    assert "from '@/utils/platformTimezone'" in sources or 'from "@/utils/platformTimezone"' in sources
    start = sources.index("function formatTime")
    after = sources.find("\nfunction ", start + 1)
    if after < 0:
        after = sources.index("\nwatch(", start)
    fmt = sources[start:after]
    assert "return new Date(value).toLocaleString()" not in fmt
    assert "formatInPlatformTimezone(normalized" in fmt
    assert "}Z`" in fmt or '}Z`' in fmt


def test_inbound_list_shows_recent_activity_not_only_created_at():
    """入站列表主时间用最近活动；与首次不同时补「首次」小字；详情并排两字段。

    同单幂等复用只改 updated_at，若列表只亮 created_at，再请求完全看不出来。
    """
    sources = _read(SOURCES)
    assert ">最近活动<" in sources
    assert "hasDistinctFirstInbound" in sources
    assert "formatTime(row.updated_at || row.created_at)" in sources
    assert "首次 {{ formatTime(row.created_at) }}" in sources
    assert "首次入站" in sources
    assert "formatTime(detail.updated_at || detail.created_at)" in sources
    assert "formatTime(detail.created_at)" in sources
    # 列表主单元格不得只绑 created_at
    list_chunk = sources.split(">最近活动<", 1)[1].split("共 {{ total }}", 1)[0]
    assert "formatTime(row.updated_at || row.created_at)" in list_chunk
    assert "{{ formatTime(row.created_at) }}" not in list_chunk.replace(
        "首次 {{ formatTime(row.created_at) }}", ""
    )


def test_inbound_list_shows_dispatch_duration():
    """入站列表直接显示 Agent 耗时/结束时间，不必点进详情。"""
    sources = _read(SOURCES)
    list_chunk = sources.split(">最近活动<", 1)[1].split("共 {{ total }}", 1)[0]
    assert ">耗时<" in list_chunk
    assert "formatDispatchDuration(row.dispatch)" in list_chunk
    assert "row.dispatch?.finished_at" in list_chunk or "row.dispatch.finished_at" in list_chunk


def test_inbound_replay_hidden_for_queued():
    """排队中禁止重放；仅失败 / 待介入可补队。"""
    sources = _read(SOURCES)
    assert "status === 'failed' || status === 'awaiting'" in sources
    assert "status === 'queued'" not in sources.split("function canReplay", 1)[1].split(
        "function syncTabFromRoute", 1
    )[0]


def test_inbound_status_select_matches_source_key_input_height():
    """入站筛选「状态」select 须与「来源标识」input 同高（38px），对齐任务调度台做法。"""
    sources = _read(SOURCES)
    assert "event-inbound-filter-select" in sources
    assert 'v-model="statusFilter"' in sources
    start = sources.index('v-model="statusFilter"')
    tag = sources[start : sources.index(">", start)]
    assert "event-inbound-filter-select" in tag
    assert "py-2" not in tag
    css_start = sources.index(".event-inbound-filter-select {")
    block = sources[css_start : sources.index("}", css_start)]
    assert "height: 38px;" in block
    assert "appearance: none;" in block
    assert "-webkit-appearance: none;" in block
    assert "padding: 0 2rem 0 0.75rem;" in block


def test_inbound_filter_conditions():
    """入站列表查询条件：关键字/来源标识/事件类型/状态；时间范围筛选已移除（产品决策）。"""
    src = (ROOT / "frontend/src/views/EventSources.vue").read_text(encoding="utf-8")
    api = (ROOT / "frontend/src/api/eventIngress.ts").read_text(encoding="utf-8")
    # 四个查询条件控件
    for label in ("关键字", "来源标识", "事件类型", "状态"):
        assert label in src, label
    assert 'placeholder="外部编号 / 单号 / 摘要"' in src
    # 时间范围筛选已移除，且不得回潮
    for label in ("创建时间起", "创建时间止", "created_from", "created_to"):
        assert label not in src, label
        assert label not in api, label
    # 取数与筛选带参数
    for key in ("q: keyword.value.trim()", "type: typeFilter.value.trim()"):
        assert key in src, key
    # URL query 同步与回填（可分享/刷新保持）
    assert "route.query.q" in src
    # API 类型声明
    for key in ("q?: string", "type?: string"):
        assert key in api, key


def test_inbound_batch_and_lifecycle_actions_present():
    """入站列表交互契约：多选/批量操作栏/停止/触发/删除按钮齐备。"""
    src = (Path(__file__).resolve().parents[2] / "frontend/src/views/EventSources.vue").read_text(
        encoding="utf-8"
    )
    api = (
        Path(__file__).resolve().parents[2] / "frontend/src/api/eventIngress.ts"
    ).read_text(encoding="utf-8")
    # 多选与批量操作栏
    for needle in (
        "selectedIds",
        "toggleSelectAll",
        "batchAction",
        "批量重放",
        "批量触发",
        "批量停止",
        "批量删除",
    ):
        assert needle in src, f"EventSources.vue 缺少：{needle}"
    # 行内/详情按钮与状态门控
    for needle in ("stopEvent", "retriggerEvent", "deleteEvent", "canStop", "canDelete"):
        assert needle in src, f"EventSources.vue 缺少：{needle}"
    # API 层四件套
    for needle in (
        "stopInboundEvent",
        "retriggerInboundEvent",
        "deleteInboundEvent",
        "batchActionInboundEvents",
        "batch-action",
    ):
        assert needle in api, f"eventIngress.ts 缺少：{needle}"
