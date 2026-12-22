"""试跑区是右侧抽屉：入口在表单里，参数和结果在抽屉里操作。"""
import re
from pathlib import Path

TESTER = Path("frontend/src/components/system/ApiToolTester.vue")


def test_tester_opens_a_right_side_drawer():
    source = TESTER.read_text(encoding="utf-8")
    assert 'teleport to="body"' in source
    assert "showDrawer" in source
    assert "打开试跑" in source
    assert "translate-x-full" in source
    assert "max-w-2xl" in source
    assert "关闭试跑抽屉" in source


def test_drawer_keeps_request_details_and_system_param_notice():
    source = TESTER.read_text(encoding="utf-8")
    assert "实际发出的请求（含系统级参数）" in source
    assert "系统级参数：" in source
    assert "平台自动注入，无需填写" in source


def test_missing_credential_is_not_rendered_as_connection_failure():
    """后端已经把缺凭据单独分类，前端不能把它落进「根本没连上」的兜底文案。"""
    source = TESTER.read_text(encoding="utf-8")
    assert "result.error_kind === 'missing_credential'" in source
    assert "缺少请求凭据" in source
    assert "请求头" in source and "系统级参数" in source
    api = Path("frontend/src/api/tool.ts").read_text(encoding="utf-8")
    assert "| 'missing_credential'" in api


def test_every_backend_preview_error_kind_has_a_frontend_branch():
    """后端特判过的每类失败都要有明确解释，不能漏到“连不上”兜底。"""
    backend = Path("app/api/portal/endpoints/tools.py").read_text(encoding="utf-8")
    kinds = set(re.findall(r'error_kind="([a-z_]+)"', backend))
    source = TESTER.read_text(encoding="utf-8")
    missing = sorted(
        kind for kind in kinds if f"result.error_kind === '{kind}'" not in source
    )
    assert not missing, f"这些 error_kind 会落入兜底文案：{missing}"
