"""MCP 服务出站 Header 的「上下文属性」占位符（``{user.xxx}``）。

覆盖四件事：

1. ``apply_header_context_params`` 运行期展开：整值占位符、与固定文本拼接、
   缺值/无用户时**跳过该 Header 而不是发空串或发原文**；
2. 展开后的值**不注册进脱敏池**（用户名/部门码出现在业务输出里是正常现象，
   误注册会把正常结果打成 ``***``）；
3. ``validate_mcp_header_pair`` 的保存期校验：占位符语法、敏感属性拒绝、
   Authorization 头拒绝，但**属性名是否存在不校验**（扩展字段各用户不同）；
4. ``mcp_auth_headers_summary`` 的掩码口径：表达式原样回显，其余字面文本掩码。
"""

from __future__ import annotations

import json

import pytest

from app.services.mcp.mcp_auth_policy import (
    apply_header_context_params,
    build_mcp_headers,
    mcp_auth_headers_summary,
    validate_mcp_header_pair,
)
from app.services.secrets.redact import injected_values, reset_injected

pytestmark = pytest.mark.no_infrastructure


def _server(**overrides):
    values = {
        "auth_headers": json.dumps({}),
        "credential_mode": "static",
        "user_assertion_enabled": False,
        "user_assertion_header": "X-Nanzi-User-Assertion",
        "user_assertion_audience": None,
        "user_assertion_key_id": None,
        "fixed_token_encrypted": None,
        "server_name": "企微通讯录",
    }
    values.update(overrides)
    return type("McpServerStub", (), values)()


def _user_info(**overrides):
    values = {
        "user_id": 7,
        "user_name": "zhangsan",
        "real_name": "张三",
        "email": "zhangsan@nanzi.com",
        "dept_code": "D001",
        "org_path": "/总部/研发中心",
        "role": "admin",
        "extra_data": '{"emp_no":"E1234","password":"drop"}',
    }
    values.update(overrides)
    return values


# ── 运行期展开 ────────────────────────────────────────────────────────────


def test_pure_placeholder_header_is_replaced():
    headers = apply_header_context_params(
        {"X-Tenant": "{user.dept_code}"},
        user_info=_user_info(),
    )

    assert headers == {"X-Tenant": "D001"}


def test_placeholder_mixed_with_text_is_interpolated():
    headers = apply_header_context_params(
        {"nanzi-user": "nanzi:{user.user_id}", "X-Role-Code": "role:{user.role}"},
        user_info=_user_info(),
    )

    assert headers == {"nanzi-user": "nanzi:7", "X-Role-Code": "role:admin"}


def test_non_ascii_expanded_value_is_percent_encoded():
    """``{user.real_name}`` 展开成中文时按 UTF-8 percent-encoding 编码后发送。

    httpx 对 header 值直接做 ASCII 编码，中文会让**建连**抛 UnicodeEncodeError，
    把整条 MCP 调用打挂。中文姓名是我方数据、没有替代属性，所以编码后照常发，
    远端 URL-decode 一次即得原值。
    """
    skipped: list[str] = []
    encoded: list[str] = []

    headers = apply_header_context_params(
        {"X-Real-Name": "{user.real_name}", "X-Tenant": "{user.dept_code}"},
        user_info=_user_info(),
        skipped=skipped,
        encoded=encoded,
    )

    assert headers == {"X-Real-Name": "%E5%BC%A0%E4%B8%89", "X-Tenant": "D001"}
    assert encoded == ["X-Real-Name"]
    assert skipped == []


def test_ascii_separators_are_preserved_when_encoding():
    """只编码非 ASCII 字符：``org_path`` 里的 ``/`` 变成 ``%2F`` 会改掉语义。"""
    headers = apply_header_context_params(
        {"X-Org": "{user.org_path}"},
        user_info=_user_info(),
    )

    assert headers == {"X-Org": "/%E6%80%BB%E9%83%A8/%E7%A0%94%E5%8F%91%E4%B8%AD%E5%BF%83"}


def test_ascii_only_values_are_left_byte_identical():
    """纯 ASCII 的值一个字节都不能动——静态配置和以前保持完全一致。"""
    encoded: list[str] = []

    headers = apply_header_context_params(
        {"X-Env": "prod", "X-Tenant": "{user.dept_code}"},
        user_info=_user_info(),
        encoded=encoded,
    )

    assert headers == {"X-Env": "prod", "X-Tenant": "D001"}
    assert encoded == []


def test_static_non_ascii_header_is_also_encoded():
    """手填的中文头值同样发不出去，不能只管展开出来的值。"""
    encoded: list[str] = []

    headers = apply_header_context_params(
        {"X-Note": "内部使用", "X-Env": "prod"},
        user_info=_user_info(),
        encoded=encoded,
    )

    assert headers["X-Env"] == "prod"
    assert headers["X-Note"].startswith("%E5%86%85%E9%83%A8")
    assert encoded == ["X-Note"]


def test_extra_data_extension_field_is_usable():
    headers = apply_header_context_params(
        {"X-Emp-No": "{user.emp_no}"},
        user_info=_user_info(),
    )

    assert headers == {"X-Emp-No": "E1234"}


def test_missing_attribute_skips_only_that_header_and_reports():
    """缺值不能发空串、也不能把 ``{user.x}`` 原文发出去。"""
    skipped: list[str] = []

    headers = apply_header_context_params(
        {"X-Tenant": "{user.dept_code}", "X-Cost": "{user.cost_center}", "X-Static": "plain"},
        user_info=_user_info(),
        skipped=skipped,
    )

    assert headers == {"X-Tenant": "D001", "X-Static": "plain"}
    assert skipped == ["X-Cost"]


def test_no_user_info_skips_all_context_headers():
    """后台巡检没有操作者身份：依赖用户上下文的头一律跳过，静态头照常发送。"""
    skipped: list[str] = []

    headers = apply_header_context_params(
        {"X-Tenant": "{user.dept_code}", "X-Static": "plain"},
        user_info=None,
        skipped=skipped,
    )

    assert headers == {"X-Static": "plain"}
    assert skipped == ["X-Tenant"]


def test_headers_without_placeholder_are_untouched():
    headers = apply_header_context_params({"X-Static": "plain"}, user_info=_user_info())

    assert headers == {"X-Static": "plain"}


def test_context_value_is_not_registered_for_redaction():
    """用户名/邮箱注入到 Header 后不能进脱敏池，否则正常业务输出会被打成 ``***``。

    刻意用一个「名字像凭据」的头名：静态凭据按头名登记脱敏，但上下文属性值不是秘密。
    """
    reset_injected()
    try:
        headers = apply_header_context_params(
            {"X-Api-Key": "{user.email}"},
            user_info=_user_info(),
        )
        assert headers == {"X-Api-Key": "zhangsan@nanzi.com"}
        assert "zhangsan@nanzi.com" not in injected_values()
    finally:
        reset_injected()


def test_build_mcp_headers_expands_context_and_keeps_assertion_off():
    server = _server(
        auth_headers=json.dumps({"X-Tenant": "{user.dept_code}", "X-Env": "prod"}),
    )

    skipped: list[str] = []
    headers = build_mcp_headers(server, user_info=_user_info(), skipped_context_headers=skipped)

    assert headers == {"X-Tenant": "D001", "X-Env": "prod"}
    assert skipped == []


def test_build_mcp_headers_records_skipped_for_probe_path():
    """巡检路径（无 user_info）靠这个列表给「结果仅供参考」提供依据。"""
    server = _server(auth_headers=json.dumps({"X-Tenant": "{user.dept_code}"}))

    skipped: list[str] = []
    headers = build_mcp_headers(server, user_info=None, skipped_context_headers=skipped)

    assert headers == {}
    assert skipped == ["X-Tenant"]


# ── 保存期校验 ────────────────────────────────────────────────────────────


def test_validate_accepts_expression_with_known_and_unknown_attributes():
    """属性名是否存在**不**在保存期校验：扩展字段因用户而异，留给运行时判定。"""
    assert validate_mcp_header_pair("X-Tenant", "{user.dept_code}")[1] == "{user.dept_code}"
    assert validate_mcp_header_pair("X-Cost", "cc:{user.cost_center}")[1] == "cc:{user.cost_center}"


def test_validate_rejects_malformed_placeholder():
    with pytest.raises(ValueError, match="上下文属性占位符"):
        validate_mcp_header_pair("X-Tenant", "{user.}")

    with pytest.raises(ValueError, match="上下文属性占位符"):
        validate_mcp_header_pair("X-Tenant", "{user.dept-code}")


def test_validate_rejects_sensitive_attribute():
    with pytest.raises(ValueError, match="敏感"):
        validate_mcp_header_pair("X-Tenant", "{user.password}")


def test_validate_rejects_context_placeholder_on_authorization():
    """Authorization 由 Bearer Token / 凭据绑定统一管理，不允许再走上下文属性。"""
    with pytest.raises(ValueError, match="Authorization"):
        validate_mcp_header_pair("Authorization", "Bearer {user.user_name}")


def test_validate_still_rejects_control_characters_and_reserved_headers():
    with pytest.raises(ValueError, match="控制字符"):
        validate_mcp_header_pair("X-Tenant", "{user.dept_code}\r\nX-Evil: 1")

    with pytest.raises(ValueError, match="保留协议头"):
        validate_mcp_header_pair("Content-Length", "{user.id}")


# ── 列表回显 ──────────────────────────────────────────────────────────────


def test_summary_keeps_expression_visible_but_masks_literal_text():
    server = _server(
        auth_headers=json.dumps(
            {"X-Tenant": "{user.dept_code}", "X-Signed": "sk-live-{user.user_id}"}
        )
    )

    _, masked = mcp_auth_headers_summary(server)

    # 表达式原样保留（不是秘密，且编辑态要能回显）；字面文本一律掩码
    assert masked["X-Tenant"] == "{user.dept_code}"
    assert masked["X-Signed"].endswith("{user.user_id}")
    assert "sk-live" not in masked["X-Signed"]


def test_summary_masks_plain_headers_as_before():
    server = _server(auth_headers=json.dumps({"X-Env": "prod"}))

    _, masked = mcp_auth_headers_summary(server)

    assert masked == {"X-Env": "********"}


# ── 依赖上下文的 Header 名（探测路径用） ──────────────────────────────────


def test_context_header_names_accepts_server_object_and_encrypted_string():
    from app.services.mcp.mcp_auth_policy import mcp_context_header_names
    from app.services.mcp.mcp_auth_policy import encrypt_mcp_auth_headers

    server = _server(
        auth_headers=json.dumps({"X-Tenant": "{user.dept_code}", "X-Env": "prod"})
    )
    assert mcp_context_header_names(server) == ["X-Tenant"]

    # 后台巡检拿的是快照里的密文字符串，不是对象
    encrypted = encrypt_mcp_auth_headers({"X-Org": "nanzi:{user.id}", "X-Env": "prod"})
    assert mcp_context_header_names(encrypted) == ["X-Org"]


def test_context_header_names_tolerates_corrupt_config():
    from app.services.mcp.mcp_auth_policy import mcp_context_header_names

    assert mcp_context_header_names("{broken json") == []
    assert mcp_context_header_names(None) == []


# ── 混合值：静态密钥段要脱敏，表达式段不能进池 ────────────────────────────


def test_mixed_value_registers_only_the_literal_secret_segment():
    """`X-Api-Key: sk-live-{user.id}` 真正外发的是 `sk-live-7`。

    登记原文（`sk-live-{user.id}`）等于登记一条永远不会出现的字符串，
    真正裸奔的 `sk-live-7` 反而不在池里；而整条都不登记，纯表达式里的
    用户名/邮箱又会被打成 ``***``。只登记剥掉占位符后的静态段才是对的。
    """
    from app.services.mcp.mcp_auth_policy import resolve_mcp_auth_headers

    reset_injected()
    try:
        server = _server(auth_headers=json.dumps({"X-Api-Key": "sk-live-{user.id}"}))
        resolve_mcp_auth_headers(server)
        pool = injected_values()
        assert "sk-live-" in pool
        assert "sk-live-{user.id}" not in pool
        assert "{user.id}" not in pool
    finally:
        reset_injected()


def test_pure_expression_header_registers_nothing():
    from app.services.mcp.mcp_auth_policy import resolve_mcp_auth_headers

    reset_injected()
    try:
        server = _server(
            auth_headers=json.dumps(
                {
                    "X-Token": "{user.email}",
                    "X-Api-Key": "{user.dept_code}",
                    "X-Auth-Token": "{user.user_name}",
                    "X-Secret-User": "{user.real_name}",
                }
            )
        )
        headers = resolve_mcp_auth_headers(server)
        apply_header_context_params(headers, user_info=_user_info())
        # 既不能登记展开值，也不能把长度 >= 8 的属性名（dept_code / user_name / real_name）登记进池
        assert injected_values() == ()
    finally:
        reset_injected()


def test_separator_or_scheme_only_context_headers_do_not_redact_user_attributes():
    """仅含分隔符或纯认证方案词（如 Bearer {user.email}）的凭据头不能把用户邮箱/用户名打码。"""
    from app.services.mcp.mcp_auth_policy import resolve_mcp_auth_headers
    from app.services.secrets.redact import redact_text

    reset_injected()
    try:
        server = _server(
            auth_headers=json.dumps(
                {
                    "X-Auth-User": "{user.dept_code}-{user.user_name}",
                    "X-Auth-Token": "Bearer {user.email}",
                    "X-Api-Key": "nanzi {user.email}",
                }
            )
        )
        headers = resolve_mcp_auth_headers(server)
        apply_header_context_params(headers, user_info=_user_info())
        pool = injected_values()
        # 裸邮箱和纯属性拼接绝不能进脱敏池
        assert "zhangsan@nanzi.com" not in pool
        assert "D001-zhangsan" not in pool
        assert "Bearer zhangsan@nanzi.com" not in pool
        # 正常业务文本里的邮箱与部门-用户名保持原样
        sample = "操作人 zhangsan@nanzi.com，部门账号 D001-zhangsan"
        assert redact_text(sample) == sample
    finally:
        reset_injected()


def test_short_literal_prefix_is_not_registered():
    """`nanzi:` 这种拼接前缀太短，登记了会把正常业务输出打成星号。"""
    from app.services.mcp.mcp_auth_policy import resolve_mcp_auth_headers

    reset_injected()
    try:
        server = _server(auth_headers=json.dumps({"X-Auth-Token": "nanzi:{user.id}"}))
        resolve_mcp_auth_headers(server)
        assert "nanzi:" not in injected_values()
    finally:
        reset_injected()


def test_very_short_static_prefix_combined_with_user_attr_is_redacted_after_expansion():
    """`sk-{user.email}` 的静态前缀只有 2 个有效字符，也不能漏掉展开后的完整凭据。"""
    from app.services.mcp.mcp_auth_policy import resolve_mcp_auth_headers
    from app.services.secrets.redact import redact_text

    reset_injected()
    try:
        server = _server(auth_headers=json.dumps({"X-Api-Key": "sk-{user.email}"}))
        headers = resolve_mcp_auth_headers(server)
        apply_header_context_params(headers, user_info=_user_info())

        masked = redact_text("err sk-zhangsan@nanzi.com")
        assert masked == "err ***"
    finally:
        reset_injected()


def test_single_char_static_prefix_is_not_registered_as_full_credential():
    """单字符前缀（x-）不应把整段展开值登记进脱敏池，避免误伤业务文本。"""
    from app.services.mcp.mcp_auth_policy import resolve_mcp_auth_headers
    from app.services.secrets.redact import redact_text

    reset_injected()
    try:
        server = _server(auth_headers=json.dumps({"X-Api-Key": "x-{user.email}"}))
        headers = resolve_mcp_auth_headers(server)
        apply_header_context_params(headers, user_info=_user_info())

        sample = "x-zhangsan@nanzi.com"
        assert redact_text(sample) == sample
    finally:
        reset_injected()


def test_multiple_single_char_static_tokens_are_not_summed_into_full_credential():
    """多个单字符静态段合计超过 2 也不应把展开值整体登记，避免误伤业务文本。"""
    from app.services.mcp.mcp_auth_policy import resolve_mcp_auth_headers
    from app.services.secrets.redact import redact_text

    reset_injected()
    try:
        server = _server(
            auth_headers=json.dumps(
                {
                    "X-Api-Key": "a{user.id}b{user.email}",
                    "X-Auth-Token": "v{user.id}r",
                    "X-Client-Key": "id-{user.id}",
                }
            )
        )
        headers = resolve_mcp_auth_headers(server)
        apply_header_context_params(headers, user_info=_user_info())

        for sample in ("a7bzhangsan@nanzi.com", "v7r", "id-7"):
            assert redact_text(sample) == sample
    finally:
        reset_injected()


def test_mixed_value_with_middle_or_multiple_placeholders_redacts_secret():
    """占位符位于中间或有多个占位符时，必须按段注册真实密钥，禁止拼出不存在的假串。"""
    from app.services.mcp.mcp_auth_policy import resolve_mcp_auth_headers
    from app.services.secrets.redact import redact_text

    reset_injected()
    try:
        server = _server(
            auth_headers=json.dumps(
                {
                    "X-Api-Key": "app-{user.id}-sk_live_9876543210",
                    "X-Auth-Token": "{user.dept_code}:{user.id}:sk_prod_abcdef1234",
                }
            )
        )
        headers = resolve_mcp_auth_headers(server)
        pool = injected_values()
        # 绝不能出现拼接后的假字符串
        assert "app--sk_live_9876543210" not in pool
        assert "::sk_prod_abcdef1234" not in pool
        # 真实密钥段均已登记
        assert "sk_live_9876543210" in pool
        assert "sk_prod_abcdef1234" in pool

        expanded = apply_header_context_params(headers, user_info=_user_info())
        assert expanded["X-Api-Key"] == "app-7-sk_live_9876543210"
        assert expanded["X-Auth-Token"] == "D001:7:sk_prod_abcdef1234"

        # 远端无论是完整回显还是拆出裸密钥回显，密钥都必须被隐藏
        for echoed in (
            "echo: app-7-sk_live_9876543210",
            "echo: sk_live_9876543210",
            "echo: D001:7:sk_prod_abcdef1234",
            "echo: sk_prod_abcdef1234",
        ):
            masked = redact_text(echoed)
            assert "sk_live_9876543210" not in masked
            assert "sk_prod_abcdef1234" not in masked
    finally:
        reset_injected()


def test_mixed_value_with_bearer_scheme_redacts_both_full_and_bare_secret():
    """带 Bearer/Token 方案前缀的组合凭据，完整值与裸密钥回显均应脱敏。"""
    from app.services.mcp.mcp_auth_policy import resolve_mcp_auth_headers
    from app.services.secrets.redact import redact_text

    reset_injected()
    try:
        server = _server(
            auth_headers=json.dumps(
                {
                    "X-Auth-Token": "Bearer {user.id}:sk_live_abcdef1234",
                    "X-Api-Key": "Token sk_secret_98765432:{user.id}",
                }
            )
        )
        headers = resolve_mcp_auth_headers(server)
        apply_header_context_params(headers, user_info=_user_info())

        for echoed in (
            "Bearer 7:sk_live_abcdef1234",
            "7:sk_live_abcdef1234",
            "sk_live_abcdef1234",
            "Token sk_secret_98765432:7",
            "sk_secret_98765432",
        ):
            masked = redact_text(echoed)
            assert "sk_live_abcdef1234" not in masked
            assert "sk_secret_98765432" not in masked
    finally:
        reset_injected()


def test_secret_split_into_short_segments_is_redacted_after_expansion():
    """密钥被占位符拆成两段（每段 < 8 位）时，展开后的完整值也必须进入脱敏池并完全打码。"""
    from app.services.mcp.mcp_auth_policy import resolve_mcp_auth_headers
    from app.services.secrets.redact import redact_text

    reset_injected()
    try:
        server = _server(
            auth_headers=json.dumps({"X-Api-Key": "sk1234-{user.id}-567890"})
        )
        headers = resolve_mcp_auth_headers(server)
        expanded = apply_header_context_params(headers, user_info=_user_info())
        assert expanded["X-Api-Key"] == "sk1234-7-567890"
        assert "sk1234-7-567890" in injected_values()
        assert redact_text("received sk1234-7-567890") == "received ***"
    finally:
        reset_injected()


def test_short_secret_combined_with_long_user_attr_is_fully_masked():
    """短密钥 + 长用户属性（如邮箱）组合后总长 > 12，也不能在首尾露出 4 位密钥明文。"""
    from contextvars import copy_context

    from app.services.mcp.mcp_auth_policy import resolve_mcp_auth_headers
    from app.services.secrets.redact import collect_injected_from_context, redact_text

    reset_injected()
    try:
        server = _server(
            auth_headers=json.dumps(
                {
                    "X-Api-Key": "{user.email}:1234",
                    "X-Auth-Token": "{user.email}:abc12345",
                    "X-App-Key": "sk-live-{user.email}",
                }
            )
        )
        # 同时验证子 Context 回收不会丢失 full_mask 标记
        child_ctx = copy_context()

        def _expand_in_child():
            headers = resolve_mcp_auth_headers(server)
            apply_header_context_params(headers, user_info=_user_info())

        child_ctx.run(_expand_in_child)
        collect_injected_from_context(child_ctx)

        masked_pin = redact_text("err zhangsan@nanzi.com:1234")
        assert masked_pin == "err ***"
        assert "1234" not in masked_pin

        masked_eight = redact_text("err zhangsan@nanzi.com:abc12345")
        assert masked_eight == "err ***"
        assert "2345" not in masked_eight

        masked_prefix = redact_text("err sk-live-zhangsan@nanzi.com")
        assert masked_prefix == "err ***"
        assert "sk-l" not in masked_prefix
    finally:
        reset_injected()


def test_extended_credential_header_names_are_recognized_and_redacted():
    """X-Access-Key / X-App-Key / X-Client-Key / X-Private-Key 应视为凭据头并脱敏。"""
    from app.services.mcp.mcp_auth_policy import (
        looks_like_credential_header,
        resolve_mcp_auth_headers,
    )
    from app.services.secrets.redact import redact_text

    for name in ("X-Access-Key", "X-App-Key", "X-Client-Key", "X-Private-Key"):
        assert looks_like_credential_header(name), name

    reset_injected()
    try:
        server = _server(
            auth_headers=json.dumps({"X-Access-Key": "ak_live_12345678-{user.id}"})
        )
        headers = resolve_mcp_auth_headers(server)
        apply_header_context_params(headers, user_info=_user_info())
        masked = redact_text("echo ak_live_12345678-7 and ak_live_12345678")
        assert "ak_live_12345678" not in masked
    finally:
        reset_injected()


def test_curl_snippet_does_not_pollute_redaction_pool():
    """curl 片段是只读预览，不应把未实际发送的组合值写入脱敏池。"""
    from app.services.mcp.curl_snippet import build_mcp_curl_snippet

    reset_injected()
    try:
        server = _server(
            sse_url="https://mcp.example.com/mcp",
            auth_headers=json.dumps({"X-Api-Key": "sk_live_readonly12-{user.id}"}),
        )
        snippet = build_mcp_curl_snippet(server, "ping", {}, user_info=_user_info())
        assert "sk_live_readonly12" not in snippet["curl"]
        assert injected_values() == ()
    finally:
        reset_injected()


def test_verify_draft_headers_register_mixed_credential_for_redaction():
    """编辑态/新建态测试连接的草稿凭据头也要登记进脱敏池，防止失败日志泄露密钥。"""
    from app.api.portal.endpoints.mcp import McpVerifyRequest, _build_verify_auth_headers
    from app.services.secrets.redact import redact_text

    reset_injected()
    try:
        req = McpVerifyRequest(
            sse_url="https://mcp.example.com/mcp",
            auth_headers=json.dumps({"X-Api-Key": "app-{user.id}-sk_draft_98765432"}),
        )
        headers = _build_verify_auth_headers(None, req)
        apply_header_context_params(headers, user_info=_user_info())
        masked = redact_text("upstream error: app-7-sk_draft_98765432")
        assert "sk_draft_98765432" not in masked
    finally:
        reset_injected()


# ── 半截 / 带空格的占位符 ────────────────────────────────────────────────


def test_validate_rejects_spaced_placeholder():
    """`{ user.id }` 意图明确是占位符，不能当普通文本存下去。"""
    with pytest.raises(ValueError, match="上下文属性占位符"):
        validate_mcp_header_pair("X-Tenant", "{ user.id }")

    with pytest.raises(ValueError, match="上下文属性占位符"):
        validate_mcp_header_pair("X-Tenant", "{USER.id}")


def test_runtime_never_sends_residual_placeholder():
    """运行期兜底：半截写法既不展开也不外发原文。"""
    skipped: list[str] = []

    headers = apply_header_context_params(
        {
            "X-Spaced": "{ user.id }",
            "X-Half": "nanzi:{user.id}-{user.",
            "X-Ok": "{user.dept_code}",
        },
        user_info=_user_info(),
        skipped=skipped,
    )

    assert headers == {"X-Ok": "D001"}
    assert skipped == ["X-Spaced", "X-Half"]


def test_lenient_read_path_does_not_check_context_syntax():
    """宽松读路径（存量配置）不能被新校验整条丢弃。

    新规则只该管「新写入」。历史配置里如果出现了 `{user.name}` 这类非本平台语法的
    值（某些网关自己的模板），读取时判非法并丢头 = 把一个能用的服务改成 401。
    """
    # 真·半截写法（`{user.` 后面什么都没了）
    legacy = "{user."
    # 新写入会被拦
    with pytest.raises(ValueError, match="上下文属性占位符"):
        validate_mcp_header_pair("X-Legacy", legacy)
    # 但宽松读路径必须原样放行，不能让存量服务因为新规则掉头
    assert validate_mcp_header_pair("X-Legacy", legacy, check_context=False)[1] == legacy


# ── 字面量不能被误判成「写了一半的占位符」 ──────────────────────────────


@pytest.mark.parametrize(
    "literal",
    ["{username}", "{user_name}", "{user-id}", "{users.name}", "x-{username}-y"],
)
def test_gateway_template_literals_are_not_treated_as_half_placeholders(literal):
    """``{username}`` 这类是某些网关自己的模板语法，属于合法字面量。

    早期实现「残留里含 ``{user`` 就算残片」，把它们全部判成非法：保存期直接拒绝，
    而且**存量配置**在运行期会被整条跳过——远端 401，日志只说「写法不完整」，
    排查时根本想不到是自己写的模板被平台当成坏配置丢掉了。
    """
    encoded: list[str] = []
    skipped: list[str] = []

    # 保存期放行
    assert validate_mcp_header_pair("X-Tpl", literal)[1] == literal

    # 运行期原样发送
    headers = apply_header_context_params(
        {"X-Tpl": literal}, user_info=_user_info(), skipped=skipped, encoded=encoded
    )
    assert headers == {"X-Tpl": literal}
    assert skipped == []


@pytest.mark.parametrize(
    "half_written",
    ["{ user.id }", "{user.}", "{USER.id}", "nanzi:{user.id}-{user."],
)
def test_half_written_placeholders_are_still_rejected(half_written):
    """真·半截写法仍然要拦：不能因为放宽字面量就把它们放过去。"""
    with pytest.raises(ValueError, match="上下文属性占位符"):
        validate_mcp_header_pair("X-Tpl", half_written)


def test_sharing_still_works_with_legacy_dirty_placeholder():
    """分享是「搬运」，不该被写入期的语法规则拦成 500。

    存量配置里真留了半截写法时，分享方和被分享方的行为要一致（运行期都跳过并告警）；
    直接抛 ValueError 会让用户连「把这套配置导出去看看」都做不到。
    """
    from app.services.mcp.mcp_auth_policy import (
        _parse_auth_headers,
        _stored_auth_headers,
        without_credential_headers,
    )

    server = _server(auth_headers=json.dumps({"X-Tpl": "{user.", "X-Env": "prod"}))
    exported = without_credential_headers(server)

    assert _parse_auth_headers(_stored_auth_headers(exported), strict=False) == {
        "X-Tpl": "{user.",
        "X-Env": "prod",
    }


def test_saving_still_rejects_half_written_placeholder():
    """搬运放宽了不代表写入也放宽：保存路径仍要拦下真·半截写法。"""
    from app.services.mcp.mcp_auth_policy import encrypt_mcp_auth_headers

    with pytest.raises(ValueError, match="上下文属性占位符"):
        encrypt_mcp_auth_headers({"X-Tpl": "{user."})


def test_control_characters_in_attribute_value_skip_the_header():
    """属性值里带换行时只能跳过该头，不能让它进 header。

    h11 对 header 值的 CR/LF 直接抛 LocalProtocolError：那是**建连**失败，
    该用户所有 MCP 工具都调不动，而不是「少一个头」。
    """
    skipped: list[str] = []

    headers = apply_header_context_params(
        {"X-Real-Name": "{user.real_name}", "X-Tenant": "{user.dept_code}"},
        user_info=_user_info(real_name="张三\r\nX-Evil: 1"),
        skipped=skipped,
    )

    assert headers == {"X-Tenant": "D001"}
    assert skipped == ["X-Real-Name"]


def test_bearer_scheme_prefix_does_not_inflate_short_secret_or_leak_tail():
    """`Bearer sk-{user.id}` 不得因 Bearer 凑够 8 位误登记；`Bearer sk-12345678-{user.email}` 静态段应全掩码不露尾 4 位。"""
    from app.services.mcp.mcp_auth_policy import resolve_mcp_auth_headers
    from app.services.secrets.redact import redact_text

    reset_injected()
    try:
        server = _server(
            auth_headers=json.dumps(
                {
                    "Authorization": "Bearer sk-{user.id}",
                    "X-Api-Key": "Bearer sk-1234-{user.email}",
                    "X-Auth-Token": "Bearer sk-12345678-{user.email}",
                }
            )
        )
        headers = resolve_mcp_auth_headers(server)
        pool_before_expand = injected_values()
        # "Bearer sk" 与 "Bearer sk-1234" 不能因方案词凑长度进静态段池
        assert "Bearer sk" not in pool_before_expand
        assert "Bearer sk-1234" not in pool_before_expand
        # 裸主体 >= 8 位的静态段已进池，且必须全掩码（不露 5678）
        masked_long_seg = redact_text("echo Bearer sk-12345678")
        assert "5678" not in masked_long_seg
        assert masked_long_seg == "echo ***"

        apply_header_context_params(headers, user_info=_user_info())
        # 完整展开值均以全掩码脱敏，不露后 4 位
        assert redact_text("err Bearer sk-1234-zhangsan@nanzi.com") == "err ***"
        assert redact_text("err Bearer sk-7") == "err ***"
        # 正常文本中的 "Bearer sk" 不被误伤
        assert redact_text("prefix Bearer sk ok") == "prefix Bearer sk ok"
    finally:
        reset_injected()
