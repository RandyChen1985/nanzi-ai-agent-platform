"""对外品牌改成 Mozi；MIT 声明在 LICENSE，产品界面不重复 NanZi 署名。"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]


def test_visible_defaults_use_mozi_and_mit_stays_in_license_only():
    branding = (ROOT / "frontend/src/constants/branding.ts").read_text(encoding="utf-8")
    service = (ROOT / "app/services/branding_settings_service.py").read_text(encoding="utf-8")
    index = (ROOT / "frontend/index.html").read_text(encoding="utf-8")
    license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    login = (ROOT / "frontend/src/views/Login.vue").read_text(encoding="utf-8")
    account_menu = (ROOT / "frontend/src/components/layout/AccountMenu.vue").read_text(
        encoding="utf-8"
    )
    personal = (ROOT / "frontend/src/views/PersonalCenter.vue").read_text(encoding="utf-8")

    assert "export const DEFAULT_PRODUCT_NAME = 'Mozi·数字员工平台'" in branding
    assert "export const DEFAULT_AGENT_NAME = 'Mozi'" in branding
    assert 'DEFAULT_PRODUCT_NAME = "Mozi·数字员工平台"' in service
    assert "<title>Mozi·数字员工平台</title>" in index
    assert "Copyright (c) 2026 randy chen" in license_text
    assert "Permission is hereby granted" in license_text
    mit_line = "基于 NanZi（MIT）· Copyright Randy Chen"
    assert mit_line not in login
    assert mit_line not in account_menu
    assert mit_line not in personal
    assert "TLS · HttpOnly Session" in login
    assert "Mozi·数字员工平台" in login
    assert "MOZI_LOGIN_MARK = '/favicon.png'" in login
    assert "data-mozi-login-layout" in login
    assert "data-mozi-login-side-panel" in login
    assert "data-mozi-login-overlay" not in login
    assert "Teleport" not in login
    assert "classic-panel-root" not in login
    assert "PORTAL ACCESS" not in login
    classic = (ROOT / "frontend/src/components/login/ClassicLoginStage.vue").read_text(
        encoding="utf-8"
    )
    assert "data-mozi-login-hero" in classic
    assert "data-mozi-login-mark" in classic


def test_partner_docs_say_mozi_while_wire_names_stay():
    guide = (ROOT / "frontend/src/utils/eventIntegrationGuide.ts").read_text(encoding="utf-8")
    scripts = (ROOT / "frontend/src/utils/eventIntegrationScripts.ts").read_text(encoding="utf-8")
    registry = (ROOT / "frontend/src/components/system/McpServerRegistry.vue").read_text(encoding="utf-8")
    prompt = (ROOT / "architech/prompts/system_agents/generl/general_chat_v2.md").read_text(encoding="utf-8")

    assert "# Mozi 事件中心 · 对接手册" in guide
    assert "NanZi 事件中心" not in guide
    assert "# Mozi 事件中心 · 对接自检脚本" in scripts
    assert "X-Nanzi-User-Assertion" in registry
    assert "/.well-known/nanzi/mcp/" in registry
    assert "南孜" not in prompt
    assert "Mozi·数字员工平台" in prompt


def test_default_static_icons_still_serve_mozi_mark_paths():
    index = (ROOT / "frontend/index.html").read_text(encoding="utf-8")
    manifest = (ROOT / "frontend/public/manifest.json").read_text(encoding="utf-8")
    favicon_svg = (ROOT / "frontend/public/favicon.svg").read_text(encoding="utf-8")

    assert 'href="/favicon.svg"' not in index
    assert 'href="/favicon.png"' in index
    assert 'href="/apple-touch-icon.png"' in index
    assert '"src": "/favicon.png"' in manifest
    assert '"src": "/apple-touch-icon.png"' in manifest
    assert "Mozi Mark" in favicon_svg
    assert "Mozi M Favicon" not in favicon_svg
    assert (ROOT / "docs/brand/mozi-mark.png").is_file()
    assert (ROOT / "docs/brand/mozi-mark-favicon-512.png").is_file()


def test_main_chat_tab_title_uses_product_name_only():
    dashboard = (ROOT / "frontend/src/views/Dashboard.vue").read_text(encoding="utf-8")
    branding_ts = (ROOT / "frontend/src/composables/useBranding.ts").read_text(encoding="utf-8")
    router = (ROOT / "frontend/src/router/index.ts").read_text(encoding="utf-8")

    assert "export const DEFAULT_PRODUCT_NAME = 'Mozi·数字员工平台'" in (
        ROOT / "frontend/src/constants/branding.ts"
    ).read_text(encoding="utf-8")
    assert "Mozi · 数字员工平台" not in dashboard
    assert "Mozi · 数字员工平台" not in branding_ts
    # 页内面包屑仍可叫「智能助手」，但 tab 标题不拼这段前缀
    assert "title: '智能助手'" in router
    assert "isChatRoute.value" in dashboard
    assert "documentPageTitle" in dashboard
    assert "if (isChatRoute.value) return undefined" in dashboard
    assert "applyDocumentTitle(documentPageTitle.value)" in dashboard
    assert "`${pageTitle} - ${name}`" in branding_ts
