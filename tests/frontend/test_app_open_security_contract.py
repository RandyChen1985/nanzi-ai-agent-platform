"""应用管理详情「开放与安全」契约。只读源码，不连库。"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
DETAIL = ROOT / "frontend/src/views/AppCenterAdminDetail.vue"
API = ROOT / "frontend/src/api/appCenter.ts"

M1_PACK_CODES = (
    "app.catalog.read",
    "app.gate",
    "app.invoke",
    "app.external_ticket",
    "event.publish",
    "notify.test",
)


def _read(path: Path) -> str:
    assert path.is_file(), f"缺少文件：{path}"
    return path.read_text(encoding="utf-8")


def test_admin_detail_has_open_security_section():
    text = _read(DETAIL)
    assert "开放与安全" in text
    assert "open-security" in text or "openSecurity" in text
    assert "ip_allowlist" in text or "ipAllowlist" in text
    assert "未完成机器开放" in text
    assert "轮换密钥" in text
    assert "只显示一次" in text
    assert "getOpenSecurity" in text
    assert "putOpenSecurity" in text
    assert "rotateOpenSecret" in text
    for code in M1_PACK_CODES:
        assert code in text


def test_admin_detail_splits_into_info_panels():
    """详情页用 Tab 分区，开放与安全再拆能调什么 / IP / 凭证三块。"""
    text = _read(DETAIL)
    assert "DETAIL_PANELS" in text
    assert "detailPanels" in text
    assert "needsAgentBinding" in text
    assert "activePanel" in text
    assert "基本与上架" in text
    assert "分析能力" in text  # 站内壳仍保留；外链 App 运行时隐藏
    assert "开放与安全" in text
    assert "① 能调什么" in text
    assert "② 来源限制" in text
    assert "③ App 凭证" in text
    assert 'role="tablist"' in text
    assert "aria-label=\"应用配置分区\"" in text
    assert "app_type" in text
    assert "external" in text


def test_admin_detail_capability_presets_hide_codes_by_default():
    """主界面用业务预设；六包细项在高级折叠里。"""
    text = _read(DETAIL)
    assert "CAPABILITY_PRESETS" in text
    assert "跑智能体" in text
    assert "外链打开" in text
    assert "投事件" in text
    assert "试通知" in text
    assert "togglePreset" in text
    assert "高级：按能力包细调" in text
    assert "app.catalog.read" in text
    assert "app.gate" in text
    assert "app.invoke" in text


def test_app_center_api_wires_open_security():
    text = _read(API)
    assert "getOpenSecurity" in text
    assert "putOpenSecurity" in text
    assert "rotateOpenSecret" in text
    assert "/api/portal/app-center/admin/apps/" in text
    assert "/open-security" in text
    assert "/open-security/secret/rotate" in text
    assert "capability_packs" in text
    assert "ip_allowlist" in text


def test_admin_audit_copy_is_human_readable():
    """概览「最近审计」与详情「操作记录」用人话，不直接甩 open_security · app_id。"""
    util = _read(ROOT / "frontend/src/utils/appCenterAuditCopy.ts")
    admin = _read(ROOT / "frontend/src/views/AppCenterAdmin.vue")
    detail = _read(DETAIL)
    assert "formatAppCenterAuditLine" in util
    assert "轮换了「" in util
    assert "更新了「" in util and "开放安全设置" in util
    assert "formatAppCenterAuditLine" in admin
    assert "formatAppCenterAuditLine" in detail
    assert "open_security ·" not in admin
    assert "${map[item.action]" not in admin
