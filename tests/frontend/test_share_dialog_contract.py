"""弹窗接线契约：有效期选项、密码可改、结果态分开复制、错误不吞。

源码契约测试：只读文件内容比对关键字，不启动浏览器、不连数据库，
因此可以用 no_infrastructure 标记跳过共享环境初始化。
"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure
SOURCE = "frontend/src/components/ShareConversationDialog.vue"
UTIL = "frontend/src/utils/shareExpiry.ts"


def _source() -> str:
    return (ROOT / SOURCE).read_text(encoding="utf-8")


def _read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_uses_shared_expiry_helpers_instead_of_inline_math():
    source = _source()
    assert "resolveExpiry" in source
    assert "describeExpiry" in source
    assert "generateShareSecret" in source


def test_both_access_modes_and_custom_expiry_are_offered():
    source = _source()
    assert "公开链接" in source and "密钥访问" in source
    assert "24 小时" in source and "永久" in source
    assert "自定义" in source


def test_result_state_exposes_link_and_secret_separately():
    source = _source()
    assert "复制链接" in source and "复制密码" in source
    assert "打开预览" in source
    # 一键复制分享信息 + 二维码（只编码链接）
    assert "buildShareCopyText" in source and "复制分享信息" in source
    assert "loadQrCode(created.url)" in source and "generateQRCodeDataUrl(url)" in source


def test_permanent_option_keeps_a_visible_selected_state():
    """「永久」必须点亮自己：走 mode='permanent'，不能靠 preset 字段判断。

    曾经 `isPresetActive` 只认 `expiryMode === 'preset'`，点「永久」后 5 个按钮
    全灰、只有底部文案变成「永久有效」，用户会以为按钮点不动。
    """
    source = _source()
    util = _read(UTIL)
    assert "isExpiryPresetActive" in util
    assert "isExpiryPresetActive(expiryChoice.value, value)" in source
    assert "expiryMode.value === 'preset' && presetValue.value === value" not in source
    # 提交的 expiry 与展示的 expiry 同源，避免「写永久、建出 7 天」
    assert "{ ...expiryChoice.value }" in source
    assert "aria-pressed" in source


def test_props_and_emits_match_plan_contract():
    """props / emit 名称是后续任务接线契约，改名会静默破坏调用方。"""
    source = _source()
    for prop in (
        "visible",
        "conversationId",
        "conversationTitle",
        "turnCount",
        "running",
        "existingActiveCount",
        "authHeaders",
    ):
        assert prop in source, prop
    for event in ("'close'", "'created'", "'revoked'", "'toast'"):
        assert event in source, event


def test_dialog_loads_existing_shares_for_conversation_with_race_guard():
    """方案 A：打开即按 conversation_id 拉取已有分享，并兼容 v-if 挂载（immediate）与切会话防竞态。"""
    source = _source()
    api_source = _read("frontend/src/api/chatShare.ts")
    assert "conversation_id?: string" in api_source
    assert "listConversationShares(" in source
    assert "conversation_id: convId" in source
    assert "loadSeq" in source
    assert "{ immediate: true }" in source
    # 有生效中分享先看列表，无生效中分享直达新建表单
    assert "viewMode.value = activeRows.value.length > 0 ? 'list' : 'create'" in source
    # 拉列表偶发失败时降级进新建表单，绝不阻断创建
    assert "未能读取已有分享记录，仍可直接新建分享" in source


def test_existing_share_list_exposes_reuse_freshness_qr_and_revoke():
    """已有分享列表态支持复制复用、快照落后提示、行内二维码展开、二次确认作废与返回/新建切换。"""
    source = _source()
    embed_source = _read("frontend/src/views/EmbedChat.vue")
    assert "含最新" in source
    assert "落后" in source
    assert "仅链接" in source
    assert "toggleRowQr" in source
    assert "qrFailed" in source
    assert "isSecretUnavailable" in source
    assert "密码不可回显" in source
    assert "reqSeq !== loadSeq" in source
    assert "latestTurnCount" in source
    assert "revokeConversationShare" in source
    assert "确认作废" in source
    assert "+ 新建分享" in source
    assert "返回已有分享" in source
    assert "已过期 / 已作废的历史分享" in source
    assert '@revoked="handleShareRevoked"' in embed_source
