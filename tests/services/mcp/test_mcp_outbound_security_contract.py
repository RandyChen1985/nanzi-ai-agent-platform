"""MCP 出站安全接线：URL 策略、禁重定向、错误脱敏、管理操作限流。"""
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[3]
CLIENT = (ROOT / "app/services/ai/tools/mcp_client.py").read_text(encoding="utf-8")
ENDPOINT = (ROOT / "app/api/portal/endpoints/mcp.py").read_text(encoding="utf-8")


def test_sse_and_probe_do_not_follow_redirects():
    assert "follow_redirects=False" in CLIENT
    assert "_create_no_redirect_mcp_http_client" in CLIENT
    assert "httpx_client_factory=_create_no_redirect_mcp_http_client" in CLIENT
    # mcp 2.x 的 sse_client 只接受 httpx2 客户端；返回 httpx.AsyncClient 会 TypeError
    # 并被静默降级成 Direct HTTP。行为级回归见 test_mcp_client_sse_transport.py。
    assert "httpx2.AsyncClient" in CLIENT


def test_verify_error_does_not_echo_raw_exception():
    assert 'detail=f"连接失败: {str(e)}"' not in ENDPOINT
    assert "连接失败：请检查服务地址、网络连通性与认证配置" in ENDPOINT


def test_management_outbound_actions_are_rate_limited():
    assert ENDPOINT.count("enforce_mcp_management_rate_limit(") == 3
    for action in ('"verify"', '"sync"', '"execute"'):
        assert action in ENDPOINT


def test_verify_and_client_use_dns_outbound_guard():
    assert "guard_mcp_outbound_url_after_dns" in ENDPOINT
    assert "guard_mcp_outbound_url_after_dns" in CLIENT


def test_sync_uses_a_server_row_lock_and_force_guard():
    assert "with_for_update()" in CLIENT
    assert "McpSyncGuardError" in CLIENT
    assert "force: bool = Query(False" in ENDPOINT


def test_every_outbound_header_path_expands_context_placeholders():
    """任何出站 Header 路径都必须展开 {user.xxx}，绝不把占位符原文发给远端。

    ``build_mcp_headers`` 只是主路径；``get_session`` 的兜底、工具同步的无签名分支、
    后台巡检分支都直接读 ``resolve_mcp_auth_headers``。少接一处就会出现「远端收到
    字面量 {user.dept_code}」这种只在线上才看得见的事故。
    """
    assert CLIENT.count("apply_header_context_params(") == 3
    # 三处都带上服务名，跳过时的 WARNING 才能定位到具体服务
    assert CLIENT.count('server_name=str(getattr(server, "server_name", "") or "")') == 3
    # 巡检分支显式 user_info=None：没有操作者就别假装能取到属性
    assert """                    base_headers = apply_header_context_params(
                        resolve_mcp_auth_headers(server),
                        user_info=None,""" in CLIENT


def test_transport_actually_sends_configured_headers():
    """自定义 Header 不能只存在于配置里，必须真的进到传输层。

    配置了 ``X-Tenant`` 却看不到它出站时，最容易被误判成「平台没发」；
    这条钉住三条实际发请求的路径都带上了展开后的 Headers。
    """
    # 逐条钉住三个真实发送点，而不是数 `self.auth_headers` 出现次数——
    # 计数断言在删掉任一发送点后仍可能为真（赋值与 keys() 也会被数进去）。
    assert "client.get(self.sse_url, headers=self.auth_headers)" in CLIENT
    assert "_create_no_redirect_mcp_http_client(headers=self.auth_headers)" in CLIENT
    assert CLIENT.count("headers=self.auth_headers") >= 3
