"""工具测试台的 curl 片段生成。

用户想「复制一条命令去自己调」，但这里有两个真实的约束：

1. **用户断言不能给静态值**：``X-Nanzi-User-Assertion`` 是按调用实时签发的 JWS，
   里面带 exp/nonce，抄一个固定串出来必然过期，只能给占位符 + 说明；
2. **Streamable HTTP 需要会话**：先 ``initialize`` 拿 ``Mcp-Session-Id``，直接
   ``tools/call`` 会被拒。所以片段是两步，而不是「一条命令搞定」。

片段里绝不能出现服务端配置的真实令牌或私钥——这个接口是只读展示用的。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.services.mcp.curl_snippet import build_mcp_curl_snippet

pytestmark = pytest.mark.no_infrastructure

URL = "http://localhost:8001/mcp/echo/3232d8b3-a10c-5354-83f2-ae1189919b0a/mcp"


def _server(**overrides):
    defaults = dict(
        sse_url=URL,
        credential_mode="static",
        auth_headers=json.dumps({"Authorization": "Bearer secret-token-value"}),
        user_assertion_enabled=False,
        user_assertion_header="X-Nanzi-User-Assertion",
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_snippet_contains_two_step_curl_for_streamable_http():
    snippet = build_mcp_curl_snippet(_server(), "echo", {"message": "hi"})

    assert snippet["url"] == URL
    assert snippet["tool_name"] == "echo"
    curl = snippet["curl"]
    assert "initialize" in curl
    assert "tools/call" in curl
    assert 'Mcp-Session-Id' in curl
    # 两步各一个 JSON-RPC body；用 --data-raw 而不是 -d，避免 curl 改写 JSON
    assert curl.count("--data-raw") == 2


def test_snippet_inlines_tool_arguments_as_json():
    snippet = build_mcp_curl_snippet(_server(), "echo_slow", {"steps": 8, "interval_ms": 800})

    payload_line = next(
        line for line in snippet["curl"].splitlines() if "tools/call" in line
    )
    body = json.loads(payload_line.split("--data-raw ", 1)[1].strip("'"))
    assert body["params"]["name"] == "echo_slow"
    assert body["params"]["arguments"] == {"steps": 8, "interval_ms": 800}


def test_snippet_masks_static_token_instead_of_leaking_it():
    snippet = build_mcp_curl_snippet(_server(), "echo")

    assert "secret-token-value" not in snippet["curl"]
    for note in snippet["notes"]:
        assert "secret-token-value" not in note
    assert "Authorization: Bearer <" in snippet["curl"]


def test_snippet_adds_user_assertion_header_only_when_enabled():
    plain = build_mcp_curl_snippet(_server(), "echo")
    signed = build_mcp_curl_snippet(
        _server(user_assertion_enabled=True, user_assertion_header="X-Nanzi-User-Assertion"),
        "echo",
    )

    assert "X-Nanzi-User-Assertion" not in plain["curl"]
    assert "X-Nanzi-User-Assertion: <" in signed["curl"]
    # 断言值必须说明「实时签发」，否则用户会以为能直接抄
    assert any("实时签发" in note for note in signed["notes"])


def test_snippet_handles_server_without_static_auth():
    snippet = build_mcp_curl_snippet(
        _server(credential_mode="none", auth_headers=None),
        "echo",
    )

    assert "Authorization" not in snippet["curl"]
    assert "initialize" in snippet["curl"]


def test_snippet_quotes_tool_name_and_url_safely():
    """URL 或工具名里出现单引号时必须转义，否则复制出去就是坏命令。"""
    snippet = build_mcp_curl_snippet(
        _server(sse_url="http://localhost:8001/mcp/it's"),
        "weird'name",
    )

    assert "'\\''" in snippet["curl"]


# ── 服务配置里的「其他 Header」必须出现在片段里 ──────────────────────────
#
# 片段是用户核对「我配的 Header 到底发不发」的唯一入口。以前只列 Authorization
# 与用户断言，配了 ``X-Tenant: {user.dept_code}`` 的人在片段里一行都看不到，
# 自然怀疑平台压根没发。


def _server_with_headers(headers: dict, **overrides):
    return _server(auth_headers=json.dumps(headers), **overrides)


def test_configured_headers_are_listed_with_context_value_expanded():
    """上下文属性的 Header 直接给出**按当前用户展开后**的值，所见即所发。"""
    server = _server_with_headers(
        {"Authorization": "Bearer secret-token-value", "X-Tenant": "{user.dept_code}"}
    )
    snippet = build_mcp_curl_snippet(
        server, "echo", {}, user_info={"user_id": 1, "dept_code": "D001"}
    )

    assert "-H 'X-Tenant: D001'" in snippet["curl"]
    # 说明里点出它是从哪个表达式来的
    assert any("X-Tenant" in note and "{user.dept_code}" in note for note in snippet["notes"])


def test_plain_configured_header_stays_placeholder():
    """普通 Header 的值可能是密钥：片段里只给占位符，绝不回显配置原文。"""
    server = _server_with_headers({"X-Api-Key": "sk-live-abcdef"})
    snippet = build_mcp_curl_snippet(server, "echo", {})

    assert "sk-live-abcdef" not in snippet["curl"]
    assert "-H 'X-Api-Key: <该 Header 在服务配置里的值>'" in snippet["curl"]


def test_missing_context_value_is_reported_instead_of_silently_dropped():
    """当前账号缺属性值时，片段要说清楚「实际调用会跳过这个头」。"""
    server = _server_with_headers({"X-Tenant": "{user.dept_code}"})
    snippet = build_mcp_curl_snippet(server, "echo", {}, user_info={"user_id": 9})

    assert "X-Tenant:" not in snippet["curl"]
    assert any("X-Tenant" in note and "跳过" in note for note in snippet["notes"])


def test_authorization_header_is_not_duplicated():
    """Authorization 由独立开关渲染，别在「其他 Header」循环里再叠一行。

    片段有两段（initialize + tools/call），每段各带一次认证头。
    """
    server = _server_with_headers(
        {"Authorization": "Bearer secret-token-value", "X-Tenant": "{user.dept_code}"}
    )
    snippet = build_mcp_curl_snippet(server, "echo", {}, user_info={"user_id": 1, "dept_code": "D001"})

    assert snippet["curl"].count("Authorization:") == 2
    # 自定义头同样只在两段各出现一次，没有因为循环被重复渲染
    assert snippet["curl"].count("X-Tenant: D001") == 2


def test_email_and_role_expand_like_runtime_whitelist():
    """展开用的字段集必须和运行期白名单一致：email / role 不能漏。

    之前这里传的是「用户断言用」的窄字段集（缺 email / role），于是配了
    ``X-Mail: {user.email}`` 的人在 curl 里看到的是「当前账号缺少属性值，实际调用
    会跳过这个 Header」——而真实调用（``apply_header_context_params`` 兜底
    ``current_user_info``）是会发出去的。示例和实际不一致，比没有示例更糟。
    """
    from app.api.portal.endpoints.mcp import _header_user_context

    api_user = {
        "user_id": 1,
        "user_name": "zhangsan",
        "real_name": "张三",
        "email": "zhangsan@nanzi.com",
        "dept_code": "D001",
        "org_path": "/总部/研发中心",
        "role": "admin",
        "extra_data": '{"emp_no":"E1234"}',
        "api_key": "sk-must-not-leak",
    }
    ctx = _header_user_context(api_user)
    # 敏感/会话字段不能被带进展开上下文
    assert "api_key" not in ctx

    server = _server_with_headers(
        {"X-Mail": "{user.email}", "X-Role": "{user.role}", "X-Emp": "{user.emp_no}"}
    )
    snippet = build_mcp_curl_snippet(server, "echo", {}, user_info=ctx)

    assert "-H 'X-Mail: zhangsan@nanzi.com'" in snippet["curl"]
    assert "-H 'X-Role: admin'" in snippet["curl"]
    # extra_data 里的扩展字段同样可用
    assert "-H 'X-Emp: E1234'" in snippet["curl"]
    assert "sk-must-not-leak" not in snippet["curl"]


# ── 片段里绝不能出现配置头的密钥字面段 ──────────────────────────────────


def test_mixed_secret_and_placeholder_never_echoes_the_secret():
    """`X-Api-Key: sk-live-{user.id}` 的真实外发值是 `sk-live-7`。

    这个值在配置页里是 `********{user.id}`，片段里直接渲染 `sk-live-7` 等于把密钥
    摆到页面上并可一键复制（进截图、进工单）。含字面段的值一律只给占位符。
    """
    server = _server_with_headers({"X-Api-Key": "sk-live-{user.id}"})
    snippet = build_mcp_curl_snippet(server, "echo", {}, user_info={"user_id": 7})

    assert "sk-live" not in snippet["curl"]
    assert not any("sk-live" in note for note in snippet["notes"])
    assert "-H 'X-Api-Key: <该 Header 在服务配置里的值>'" in snippet["curl"]


def test_configured_header_read_failure_is_reported():
    """密文损坏/密钥变更导致读不出来时，片段要说清楚，而不是假装没配。"""
    server = _server(auth_headers="{broken json")
    snippet = build_mcp_curl_snippet(server, "echo", {})
    # 解析失败 → _parse_auth_headers(strict=False) 逐条跳过，得到空配置；
    # 此时 mcp_auth_headers_configured 仍判为「已配置」，据此给出提示
    assert any("读取失败" in note for note in snippet["notes"])


def test_half_written_placeholder_is_reported_not_rendered_as_value():
    """`{ user.id }` 这类写法平台会整条跳过，片段里不能画成「请填配置值」。"""
    server = _server_with_headers({"X-Tenant": "{ user.id }"})
    snippet = build_mcp_curl_snippet(server, "echo", {}, user_info={"user_id": 1})

    assert "X-Tenant:" not in snippet["curl"]
    assert any("X-Tenant" in note and "跳过" in note for note in snippet["notes"])


def test_service_without_token_does_not_render_a_fake_authorization():
    """没有固定 Token、也没配 Authorization 的服务，不该出现「Bearer <占位>」行。"""
    server = _server(
        credential_mode="fixed_token_signed_user",
        auth_headers=json.dumps({"X-Api-Key": "some-value"}),
    )
    snippet = build_mcp_curl_snippet(server, "echo", {})

    assert "Authorization" not in snippet["curl"]


def test_header_user_context_covers_the_runtime_whitelist():
    """路由层用的上下文必须覆盖 ``resolve_user_variables`` 的白名单字段。"""
    from app.api.portal.endpoints.mcp import _header_user_context
    from app.services.ai.tools.user_placeholders import (
        CORE_USER_VARIABLE_KEYS,
        resolve_user_variables,
    )

    ctx = _header_user_context({
        "user_id": 1, "user_name": "u", "real_name": "n", "email": "e@x.com",
        "dept_code": "D1", "org_path": "/a", "role": "admin", "api_key": "secret",
    })
    # id 是 user_id 的别名，由 resolve_user_variables 补齐
    variables = resolve_user_variables(ctx)
    missing = [key for key in CORE_USER_VARIABLE_KEYS if key not in variables]
    assert not missing, f"这些属性在 curl 示例里会展开不出来：{missing}"
    assert "api_key" not in ctx


def test_non_ascii_header_is_encoded_with_a_decode_hint():
    """中文属性会编码后再发，片段必须告诉对端要 decode 一次。"""
    server = _server_with_headers({"X-Real-Name": "{user.real_name}"})
    snippet = build_mcp_curl_snippet(
        server, "echo", {}, user_info={"user_id": 1, "real_name": "张三"}
    )

    assert "-H 'X-Real-Name: %E5%BC%A0%E4%B8%89'" in snippet["curl"]
    assert any("URL-decode" in note and "X-Real-Name" in note for note in snippet["notes"])
