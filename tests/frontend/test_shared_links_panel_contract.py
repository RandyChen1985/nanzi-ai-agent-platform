"""分享面板与侧栏 tab 的接线契约。"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure


def _source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_panel_exposes_copy_revoke_and_stats():
    source = _source("frontend/src/components/SharedLinksPanel.vue")
    assert "复制分享信息" in source and "复制密码" in source
    assert "作废" in source and "确认作废" in source
    assert "view_count" in source and "last_viewed_at" in source
    assert "state" in source  # active/expired/revoked 文案


def test_sidebar_has_two_tabs_and_share_button():
    source = _source("frontend/src/components/ChatHistorySidebar.vue")
    assert "会话历史" in source and "我分享的" in source
    assert 'emit("share-chat", item)' in source
    assert "enableShare" in source
    # 搜索与筛选只在历史 tab 内渲染
    assert 'v-if="activeTab === \'history\'"' in source


def test_sidebar_does_not_fetch_by_itself():
    """侧栏只 emit，请求由宿主注入的 headers 在面板内发起，避免两处各写一套鉴权。"""
    source = _source("frontend/src/components/ChatHistorySidebar.vue")
    assert "axios" not in source


def test_panel_uses_fallback_clipboard_and_reloads_active_tab():
    """复制必须走带 HTTP 降级的 copyToClipboard，刷新按当前 tab 生效，文件分享文案与作废时间要准确。"""
    source = _source("frontend/src/components/SharedLinksPanel.vue")
    assert "copyToClipboard" in source
    assert "navigator.clipboard.writeText" not in source
    assert "kind: item.share_kind === 'directory' ? 'directory' : 'file'" in source
    assert "revoked_at: revokedAt" in source
    assert 'if (view.value === "file")' in source


def test_file_share_dialog_warns_about_content_fingerprint_not_copy():
    """文件分享不复制文件而是校验指纹，弹窗不能误导用户「编辑/删除原文件不影响链接」。"""
    source = _source("frontend/src/components/ShareFileDialog.vue")
    assert "文件内容指纹" in source
    assert "此刻的文件副本" not in source
    assert "kind: item.share_kind === 'directory' ? 'directory' : 'file'" in source
    assert "kind: (result.value.share_kind || props.shareKind) === 'directory' ? 'directory' : 'file'" in source


def test_shared_file_page_uses_reactive_token_and_supports_owner_bypass():
    """rawUrl 必须依赖响应式 accessToken，不能只读非响应式的 sessionStorage；支持本人免密与 410 探测。"""
    source = _source("frontend/src/views/SharedFile.vue")
    assert "const accessToken = ref('')" in source
    assert "sharedFileRawUrl(shareId.value, accessToken.value || undefined)" in source
    assert "meta.value.is_owner" in source
    assert "document.title =" in source


def test_user_mode_sidebar_keeps_share_dialog_open_for_result_state():
    """用户模式侧栏创建分享成功后不得立即 closeShare()，否则二维码、链接和密码连一帧都看不到。"""
    sidebar = _source("frontend/src/components/layout/UserModeSidebar.vue")
    handler = sidebar.split("const handleShareCreated = () => {")[1].split("\n}")[0]
    executable_lines = [
        line for line in handler.splitlines() if not line.strip().startswith("//")
    ]
    assert all("closeShare(" not in line for line in executable_lines)


def test_public_share_pages_install_light_and_noindex_guard():
    """两张公开分享页挂载时必须剥离 html.dark 并注入 robots noindex，卸载时恢复。"""
    guard = _source("frontend/src/utils/sharePageGuard.ts")
    assert "root.classList.remove('dark')" in guard
    assert "noindex, nofollow" in guard
    for view in ("frontend/src/views/SharedConversation.vue", "frontend/src/views/SharedFile.vue"):
        page = _source(view)
        assert "installSharePageGuard()" in page
        assert "cleanupPageGuard?.()" in page


def test_panel_offers_renewal_for_timed_links_only():
    """续期入口在到期文案旁；永久、已作废没有入口，会话与文件两个列表共用同一弹层。"""
    panel = _source("frontend/src/components/SharedLinksPanel.vue")
    assert "续期" in panel
    assert "ShareRenewDialog" in panel
    assert "renewConversationShare" in panel and "renewFileShare" in panel
    assert "item.expires_at" in panel
    assert "revoked" in panel
    dialog = _source("frontend/src/components/ShareRenewDialog.vue")
    assert "延长多久" in dialog and "确认续期" in dialog
    assert "resolveRenewedExpiry" in dialog
    assert "链接地址和访问密码都不变" in dialog


def test_share_api_exposes_renew_owner_endpoints():
    chat_api = _source("frontend/src/api/chatShare.ts")
    file_api = _source("frontend/src/api/fileShare.ts")
    assert "/renew" in chat_api and "renewConversationShare" in chat_api
    assert "/renew" in file_api and "renewFileShare" in file_api
