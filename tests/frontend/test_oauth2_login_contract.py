"""OAuth2 登录前端契约（系统配置 / 登录页 / 登录日志 / 账号来源）。"""

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
LOGIN = ROOT / "frontend/src/views/Login.vue"
PANEL = ROOT / "frontend/src/components/system/LoginOptionsPanel.vue"
SYSTEM = ROOT / "frontend/src/views/SystemConfig.vue"
SCHEMA = ROOT / "frontend/src/constants/configSchema.ts"
LOG_PANEL = ROOT / "frontend/src/components/LoginLogPanel.vue"
USERS = ROOT / "frontend/src/views/Users.vue"

OAUTH2_KEYS = [
    "oauth2_enabled", "oauth2_authorization_endpoint", "oauth2_token_endpoint",
    "oauth2_userinfo_endpoint", "oauth2_client_id", "oauth2_client_secret",
    "oauth2_scopes", "oauth2_identity_claim", "oauth2_login_claim",
    "oauth2_name_claim", "oauth2_email_claim", "oauth2_email_verified_claim",
    "oauth2_auto_provision",
    "oauth2_default_business_roles", "oauth2_initial_status",
]


def _src(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_login_page_has_oauth2_tab_after_ldap_and_gated_by_public_config():
    src = _src(LOGIN)
    assert "{ id: 'ldap', name: 'LDAP 登录' }" in src
    assert "{ id: 'oauth2', name: 'OAuth2 登录' }" in src
    assert src.index("{ id: 'ldap'") < src.index("{ id: 'oauth2'") < src.index("{ id: 'sso'")
    assert "const oauth2LoginAvailable = ref(false)" in src
    assert "(t.id !== 'oauth2' || oauth2LoginAvailable.value)" in src
    assert "oauth2_login_available" in src


def test_login_page_starts_authorization_by_full_page_navigation():
    src = _src(LOGIN)
    assert "/api/portal/auth/oauth2/login" in src
    assert "window.location.assign" in src
    submit = src[src.index("const handleLogin = async"):]
    assert "activeTab.value === 'oauth2'" in submit


def test_login_page_handles_success_2fa_and_error_callbacks():
    src = _src(LOGIN)
    assert "route.query.oauth2" in src or "oauth2=1" in src or "oauth2_error" in src
    for marker in ("oauth2_2fa", "/api/portal/auth/oauth2/2fa-context", "oauth2_error"):
        assert marker in src
    assert "twoFactorToken.value = ''" in src


def test_oauth2_callback_renders_handoff_state_on_first_frame():
    src = _src(LOGIN)
    assert re.search(
        r"const oauth2Completing = ref\(\s*"
        r"route\.query\.oauth2 === '1'\s*\|\|\s*"
        r"route\.query\.oauth2_2fa === '1'\s*\)",
        src,
    )
    assert "data-oauth2-handoff" in src
    assert 'aria-live="polite"' in src


def test_login_page_maps_oauth2_error_codes_to_chinese_messages():
    src = _src(LOGIN)
    assert "OAUTH2_ERROR_MESSAGES" in src
    for code in (
        "oauth2_cancelled", "oauth2_invalid_state", "oauth2_not_configured",
        "oauth2_provider_error", "oauth2_token_exchange_failed",
        "oauth2_userinfo_failed", "oauth2_invalid_identity",
        "oauth2_email_not_verified", "oauth2_account_conflict", "protected_account",
        "not_provisioned", "account_disabled", "pending_review",
    ):
        assert f"{code}:" in src, f"登录页缺少错误码文案：{code}"
    assert "已取消" in src


def test_login_panel_renders_oauth2_between_ldap_and_miniprogram():
    src = _src(PANEL)
    template = src.split("<!-- ══ 注册与密码策略 ══ -->", 1)[0]
    assert "item('ldap_enabled')" in template
    assert "item('oauth2_enabled')" in template
    assert "item('miniprogram_enabled')" in template
    assert template.index("item('ldap_enabled')") < template.index("item('oauth2_enabled')") < template.index("item('miniprogram_enabled')")
    assert "item('oauth2_callback_url')" not in src


def test_login_panel_declares_every_oauth2_key_label_and_required():
    src = _src(PANEL)
    for key in OAUTH2_KEYS:
        assert key in src, f"登录面板未处理 {key}"
    assert "V249 / db-prod-pg V147" in src
    assert "OAuth2 登录" in src
    assert "oauth2CallbackUrl" in src
    assert "oauth2AutoProvisionOn" in src
    assert "RolePicker" in src
    # 15 个 OAuth2 键都必须在面板里真正以 item('...') 渲染，才能通过白名单校验
    for key in OAUTH2_KEYS:
        assert f"item('{key}')" in src, f"面板未实际渲染 {key}"


def test_oauth2_auto_provision_fields_are_conditionally_shown():
    src = _src(PANEL)
    assert "v-if=\"oauth2AutoProvisionOn\"" in src
    assert "oauth2_default_business_roles" in src
    assert "oauth2_initial_status" in src
    assert "'oauth2_client_secret'" in src
    assert "onSecretFocus" in src
    assert "onSecretBlur" in src


def test_config_schema_registers_oauth2_keys_and_gates():
    src = _src(SCHEMA)
    login_block = src[src.index("  'login': ["):src.index("  'agent_context': [")]
    assert "'oauth2_enabled'" in login_block
    assert login_block.index("'ldap_enabled'") < login_block.index("'oauth2_enabled'") < login_block.index("'miniprogram_enabled'")
    assert "gate: ['oauth2_enabled', 'true']" in login_block
    for key in OAUTH2_KEYS:
        assert f"'{key}'" in login_block, f"schema 登录分区缺少 {key}"
    assert "OAuth2 自动建号" in login_block


def test_config_page_whitelists_oauth2_keys_and_passes_callback_url():
    src = _src(SYSTEM)
    block = src[src.index("const LOGIN_PARAM_PAGE_KEYS"):]
    block = block[: block.index("])")]
    for key in OAUTH2_KEYS:
        assert f"'{key}'" in block, f"LOGIN_PARAM_PAGE_KEYS 缺少 {key}"
    assert "OAUTH2_CONDITIONAL_KEYS" in src
    assert "OAUTH2_AUTO_PROVISION_KEYS" in src
    assert "oauth2LoginOnInConfig" in src
    assert "oauth2AutoProvisionOnInConfig" in src
    assert "oauth2CallbackUrl" in src
    assert ':oauth2-callback-url="oauth2CallbackUrl"' in src
    assert "configs/oauth2/meta" in src


def test_login_log_panel_knows_oauth2_method_and_failure_reasons():
    src = _src(LOG_PANEL)
    assert '<option value="oauth2">' in src
    assert "oauth2:" in src
    for reason in (
        "oauth2_cancelled", "oauth2_invalid_state", "oauth2_not_configured",
        "oauth2_invalid_request", "oauth2_provider_error",
        "oauth2_token_exchange_failed", "oauth2_userinfo_failed",
        "oauth2_invalid_identity", "oauth2_temporarily_unavailable",
        "oauth2_provision_failed",
    ):
        assert f'value: "{reason}"' in src, f"登录日志缺少原因 {reason}"


def test_users_page_has_oauth2_source_badge():
    src = _src(USERS)
    assert "auth_source === 'oauth2'" in src
    assert "OAuth2" in src


def test_login_panel_has_oauth2_test_login_button():
    src = _src(PANEL)
    assert "用当前配置测试登录" in src
    assert "test-oauth2" in src
    assert "oauth2CanTest" in src
    assert "roleLoadError" in src


def test_config_page_uses_backend_callback_url_and_skips_hidden_oauth2_commands():
    src = _src(SYSTEM)
    assert "configs/oauth2/meta" in src
    assert "window.location.origin" not in src
    assert "if (isLoginHidden) continue" in src
    assert "getVisibleItems(configGroups.value[cat] || [], cat, cat !== 'login')" in src
    assert '@test-oauth2="handleOAuth2TestLogin"' in src


def test_oauth2_test_login_uses_product_confirm_instead_of_window_confirm():
    src = _src(SYSTEM)
    assert "useConfirm" in src
    assert "window.confirm" not in src
    assert "title: '测试 OAuth2 登录'" in src
    assert "const confirmed = await confirm({" in src


def test_login_page_cleans_oauth2_query_and_2fa_state():
    src = _src(LOGIN)
    assert "clearOAuth2RouteQuery" in src
    assert "/api/portal/auth/oauth2/2fa/cancel" in src
    assert "twoFactorBackLabel" in src
    assert "await router.replace({ path: route.path, query })" in src


def test_login_tabs_do_not_wrap_on_mobile():
    src = _src(LOGIN)
    assert "overflow-x-auto" in src
    assert "whitespace-nowrap" in src
    assert "min-w-[3.5rem]" in src
    assert "loginTabLabel" in src
    assert "{{ loginTabLabel(tab) }}" in src


def test_login_log_panel_knows_new_oauth2_account_reasons():
    src = _src(LOG_PANEL)
    for reason in ("oauth2_email_not_verified", "oauth2_account_conflict"):
        assert f'value: "{reason}"' in src


def test_secret_backups_are_isolated_per_key_and_test_button_respects_server_availability():
    panel = _src(PANEL)
    system = _src(SYSTEM)
    assert "const secretBackups = new Map<string, string>()" in panel
    assert "onSecretFocus('oauth2_client_secret', $event)" in panel
    assert "onSecretBlur('oauth2_client_secret', item('oauth2_client_secret'), $event)" in panel
    assert "oauth2LoginAvailable?: boolean | null" in panel
    assert ":oauth2-login-available=\"oauth2LoginAvailableInMeta\"" in system
    assert "创建并绑定后会处于禁用状态" in panel


def test_login_page_clears_previous_session_and_guards_oauth2_button_and_2fa_cancel():
    login = _src(LOGIN)
    assert "clearUserSession()" in login
    assert "(activeTab === 'oauth2' && !oauth2LoginAvailable)" in login
    cancel_block = login[login.index("const cancelTwoFactor = async"):]
    cancel_block = cancel_block[: cancel_block.index("const handleTwoFactorLogin")]
    assert "twoFactorSource.value = 'local'" in cancel_block
    assert "oauth2LoginAvailable.value" in cancel_block
    assert "unrecoverableOAuth2TwoFactor" in login
