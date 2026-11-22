"""事件中心：任务调度台同款 5 步流程指引横幅契约。"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure


def _source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_event_center_flow_guide_banner_contract():
    banner = _source("frontend/src/components/events/EventCenterFlowGuideBanner.vue")
    view = _source("frontend/src/views/EventSources.vue")

    # 1. 5 步流程定义
    assert "登记事件来源" in banner
    assert "映射与路由" in banner
    assert "试投验证" in banner
    assert "入站观测" in banner
    assert "失败重放" in banner
    assert "不再提示" in banner
    assert "新建来源" in banner
    assert "入站事件" in banner

    # 2. 主视图接线与持久化
    assert "EventCenterFlowGuideBanner" in view
    assert "nanzi_event_flow_guide_dismissed" in view
    assert "showEventFlowGuide" in view
    assert "restoreEventFlowGuide" in view
    assert "显示指引" in view
    assert "handleEventBannerAction" in view

    # 3. Tab 对齐任务调度台蓝色下划线（非 emerald）
    assert "border-blue-600 text-blue-600" in view
    assert "border-emerald-500" not in view
