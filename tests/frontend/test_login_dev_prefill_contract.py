"""登录页开发预填契约：吃公开配置的 dev_login_prefill，不把密码写死在前端。"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
LOGIN = ROOT / "frontend/src/views/Login.vue"
AUTH = ROOT / "app/api/portal/endpoints/auth.py"
PREFILL = ROOT / "app/services/dev_login_prefill.py"


def test_backend_exposes_dev_login_prefill_from_local_credentials():
    auth = AUTH.read_text(encoding="utf-8")
    service = PREFILL.read_text(encoding="utf-8")
    assert "load_dev_login_prefill" in auth
    assert '"dev_login_prefill"' in auth or "'dev_login_prefill'" in auth
    assert ".local" in service and "credentials.json" in service
    assert "api_key" in service  # 明确提到且不返回


def test_login_applies_dev_login_prefill_and_prefers_password_tab():
    source = LOGIN.read_text(encoding="utf-8")
    assert "dev_login_prefill" in source
    assert "applyDevLoginPrefill" in source
    assert "devLoginPrefill" in source
    # 有预填时停在本地账号，不被 SSO 默认抢走
    assert "if (devLoginPrefill.value)" in source
    assert "activeTab.value = 'password'" in source
    # 切回本地账号 Tab 会重新套预填
    assert "tab === 'password' && devLoginPrefill.value" in source
