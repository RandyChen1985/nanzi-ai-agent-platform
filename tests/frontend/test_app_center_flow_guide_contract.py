"""应用中心 / 应用管理：任务调度台同款 5 步流程指引横幅契约。"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure


def _source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_app_center_flow_guide_banner_contract():
    banner = _source("frontend/src/components/apps/AppCenterFlowGuideBanner.vue")
    user_view = _source("frontend/src/views/AppCenter.vue")
    admin_view = _source("frontend/src/views/AppCenterAdmin.vue")

    # 1. 用户侧 5 步
    assert "浏览与发现" in banner
    assert "钉到常用" in banner
    assert "打开应用" in banner
    assert "运行与结果" in banner
    assert "治理入口" in banner

    # 2. 管理侧 5 步（产品文案，禁止 listing/runtime/execution 黑话）
    assert "登记应用" in banner
    assert "上架与可见" in banner
    assert "运行启停" in banner
    assert "绑定能力" in banner
    assert "审计回看" in banner
    assert "不再提示" in banner
    assert "listing" not in banner
    assert "runtime" not in banner
    assert "execution" not in banner

    # 3. 用户工作台接线
    assert "AppCenterFlowGuideBanner" in user_view
    assert "nanzi_app_center_flow_guide_dismissed" in user_view
    assert "showAppFlowGuide" in user_view
    assert "restoreAppFlowGuide" in user_view
    assert "显示指引" in user_view
    assert 'mode="user"' in user_view

    # 4. 管理台接线
    assert "AppCenterFlowGuideBanner" in admin_view
    assert "nanzi_app_admin_flow_guide_dismissed" in admin_view
    assert "showAppAdminFlowGuide" in admin_view
    assert "restoreAppAdminFlowGuide" in admin_view
    assert "显示指引" in admin_view
    assert 'mode="admin"' in admin_view
