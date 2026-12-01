"""MCP 服务台会话令牌不得写入 localStorage（P0 安全）。"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
VIEW = ROOT / "frontend/src/views/McpServiceDesk.vue"
CLEANUP = ROOT / "frontend/src/utils/sessionCleanup.ts"


def test_recent_tokens_persist_in_session_storage_not_local():
    view = VIEW.read_text(encoding="utf-8")
    assert "RECENT_TOKENS_STORAGE_KEY" in view
    assert "sessionStorage.getItem(RECENT_TOKENS_STORAGE_KEY)" in view
    assert "sessionStorage.setItem(RECENT_TOKENS_STORAGE_KEY" in view
    assert "localStorage.getItem(RECENT_TOKENS_STORAGE_KEY)" not in view
    assert "localStorage.setItem(RECENT_TOKENS_STORAGE_KEY" not in view


def test_logout_cleanup_still_purges_mcp_recent_tokens():
    cleanup = CLEANUP.read_text(encoding="utf-8")
    session_block = cleanup.split("USER_SCOPED_SESSION_KEYS", 1)[1].split("USER_SCOPED_SESSION_PREFIXES", 1)[0]
    assert "nanzi_mcp_recent_tokens" in session_block
    assert "USER_SCOPED_LOCAL_KEYS" in cleanup
    local_block = cleanup.split("USER_SCOPED_LOCAL_KEYS", 1)[1].split("USER_SCOPED_LOCAL_PREFIXES", 1)[0]
    assert "nanzi_mcp_recent_tokens" not in local_block