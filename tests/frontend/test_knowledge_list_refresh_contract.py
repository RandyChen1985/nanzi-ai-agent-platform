"""列表缓存与降级提示契约。

60s 缓存让首屏快，但同步/刷新/断连重试必须能绕过它。引擎连接失败时
不再展示旧缓存工作台；后端即使返回 stale 快照，前端也要进入断连空态。
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "frontend/src/views/KnowledgeBaseManagement.vue"


@pytest.fixture(scope="module")
def page() -> str:
    return PAGE.read_text(encoding="utf-8")


def test_fetch_datasets_accepts_force_flag(page: str) -> None:
    assert "const fetchDatasets = async (force = false)" in page
    assert "refresh: force ? 1 : 0" in page


def test_sync_forces_refresh(page: str) -> None:
    block = page.split("datasets/sync", 1)[1].split("fetchDatasets(", 1)[1]
    assert block.startswith("true")


def test_stale_snapshot_is_treated_as_disconnected(page: str) -> None:
    fetch = page.split("const fetchDatasets = async", 1)[1].split("// 只读部门目录", 1)[0]
    guard = fetch.split("if (response.data?.stale === true)", 1)[1].split("datasets.value = apiData(response)", 1)[0]
    assert "markEngineDisconnected(" in guard
    assert "return" in guard


def test_retry_bypasses_the_60s_list_cache(page: str) -> None:
    retry = page.split("const retryConnection = async", 1)[1].split("const fetchDatasets = async", 1)[0]
    assert "await fetchDatasets(true)" in retry
