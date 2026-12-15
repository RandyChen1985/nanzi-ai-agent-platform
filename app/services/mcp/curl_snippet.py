"""把「工具测试台」的一次调用整理成可直接复制执行的 curl 片段。

两个刻意的设计取舍：

* **用户断言只给占位符**。``X-Nanzi-User-Assertion`` 是按调用实时签发的 JWS
  （带 exp/nonce），任何静态值抄出去都会过期；这里能做的只是把位置写清楚。
* **两步而不是一步**。Streamable HTTP 必须先 ``initialize`` 拿到
  ``Mcp-Session-Id``，否则 ``tools/call`` 会被服务端拒绝。片段里把这两步和
  需要替换的值都标出来，比给一条「看着能用、跑起来 400」的命令有用。

真实令牌与私钥永远不出现在返回值里。
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

PLACEHOLDER_TOKEN = "<该 MCP 服务配置的访问令牌>"
PLACEHOLDER_ASSERTION = "<平台实时签发的用户断言 JWS>"
PLACEHOLDER_SESSION = "<第 1 步响应头里的 Mcp-Session-Id>"
PLACEHOLDER_CONFIGURED = "<该 Header 在服务配置里的值>"
DEFAULT_ASSERTION_HEADER = "X-Nanzi-User-Assertion"


def _shell_quote(value: str) -> str:
    """POSIX 单引号转义：' -> '\\''。"""
    return "'" + str(value).replace("'", "'\\''") + "'"


def _configured_header_lines(
    server: Any,
    user_info: Optional[Dict[str, Any]],
) -> tuple[List[str], List[str]]:
    """服务配置里的「其他 Header」——片段里必须看得到，否则用户无从核对。

    三种情况分开处理：

    * **纯上下文值**（``{user.dept_code}``，除占位符外没有别的字面内容）：按传入的
      当前用户展开后写成真实值，所见即所发；
    * **含字面内容的上下文值**（``sk-live-{user.id}``）：一律用占位符。这类值里混着
      真正的密钥，展开等于把 ``sk-live-7`` 渲染到页面上并可一键复制——那正是平台在
      配置页里刻意压成 ``********`` 的东西；
    * **普通固定值**：同样只给占位符。
    """
    from app.services.mcp.mcp_auth_policy import (
        _has_residual_user_placeholder,
        apply_header_context_params,
        mcp_auth_headers_configured,
        mcp_configured_headers,
        mcp_context_header_names,
    )
    from app.services.ai.tools.user_placeholders import USER_PLACEHOLDER_RE

    configured = mcp_configured_headers(server)
    if not configured:
        if mcp_auth_headers_configured(server):
            # 库里确实有东西，但读不出来（密钥轮换/密文损坏）。不说清楚的话，
            # 用户会以为「这个服务压根没配 Header」——正是最初那个困惑。
            return [], [
                "该服务的出站 Header 配置读取失败（可能是加密密钥变更或密文损坏），"
                "片段里不包含这些 Header，请联系管理员。"
            ]
        return [], []

    context_names = {str(name).casefold() for name in mcp_context_header_names(server)}
    encoded_headers: List[str] = []
    rendered = apply_header_context_params(
        configured,
        user_info=user_info,
        server_name=str(getattr(server, "server_name", "") or ""),
        encoded=encoded_headers,
        register_redaction=False,
    )
    lines: List[str] = []
    notes: List[str] = []

    for name, raw_value in configured.items():
        if str(name).strip().casefold() == "authorization":
            # Authorization 由上面的独立开关渲染，别在这里重复
            continue
        text = str(raw_value)
        has_expr = bool(USER_PLACEHOLDER_RE.search(text))
        looks_contextual = has_expr or _has_residual_user_placeholder(text)
        literal = USER_PLACEHOLDER_RE.sub("", text).strip()

        if looks_contextual and rendered.get(name) is not None and literal == "":
            # 纯上下文值：展开后的值不是秘密，直接给真实值
            actual = rendered[name]
            lines.append(f"  -H {_shell_quote(f'{name}: {actual}')} \\")
            notes.append(f"{name} 来自当前登录用户上下文（{text} → {actual}）。")
            if any(str(item).casefold() == str(name).casefold() for item in encoded_headers):
                notes.append(
                    f"{name} 的值含非 ASCII 字符，已按 UTF-8 percent-encoding 编码；"
                    "远端需要对该 Header 做一次 URL-decode 才能得到原文。"
                )
            continue

        if looks_contextual:
            # 含固定内容（可能混着密钥）或写法不完整：不展开、也不回显原文
            if rendered.get(name) is None:
                notes.append(
                    f"{name} 依赖当前用户上下文，但本次未能展开"
                    "（账号缺该属性、值含非 ASCII 字符，或写法不完整），"
                    "实际调用会跳过这个 Header。"
                )
                continue
            lines.append(f"  -H {_shell_quote(f'{name}: {PLACEHOLDER_CONFIGURED}')} \\")
            notes.append(
                f"{name} 的值由「固定内容 + 当前用户上下文」组成，其中固定部分可能是密钥，"
                "片段里不回显；需要完整复现请用下方「运行测试」。"
            )
            continue

        lines.append(f"  -H {_shell_quote(f'{name}: {PLACEHOLDER_CONFIGURED}')} \\")
        notes.append(
            f"{name} 由平台按服务配置注入（页面不回显明文），此处仅示意位置；"
            "需要完整复现请用下方「运行测试」。"
        )

    return lines, notes


def _auth_headers(
    server: Any,
    user_info: Optional[Dict[str, Any]] = None,
) -> tuple[List[str], List[str]]:
    """返回 (curl 头行, 说明) —— 只含占位符与上下文实值，不含真实凭据。"""
    headers: List[str] = []
    notes: List[str] = []

    # credential_mode 的取值是 static / fixed_token_signed_user（见 McpServerWrite）；
    # 旧判断里的 "fixed_token" 从不是合法值，会导致「只有固定 Token、没配 Header」的服务
    # 在片段里完全没有 Authorization 行。
    # 只有「真的会发 Authorization」才画这一行：credential_mode 是空壳配置的话，
    # 片段里给一行假令牌会让用户照着去发，对端直接 401，排查方向全被带偏。
    # 判断收敛在 mcp_auth_policy 里——本模块不碰任何密文字段。
    from app.services.mcp.mcp_auth_policy import mcp_authorization_configured

    if mcp_authorization_configured(server):
        headers.append(f"  -H 'Authorization: Bearer {PLACEHOLDER_TOKEN}' \\")
        notes.append(
            "Authorization 里的令牌请从该 MCP 服务的配置中取（页面不会回显明文）。"
        )

    configured_lines, configured_notes = _configured_header_lines(server, user_info)
    headers.extend(configured_lines)
    notes.extend(configured_notes)

    if bool(getattr(server, "user_assertion_enabled", False)):
        header_name = str(
            getattr(server, "user_assertion_header", None) or DEFAULT_ASSERTION_HEADER
        )
        # Header 名来自用户配置，必须走同一套单引号转义，否则片段会被 shell 截断
        headers.append(f"  -H {_shell_quote(f'{header_name}: {PLACEHOLDER_ASSERTION}')} \\")
        notes.append(
            f"{header_name} 由平台按用户实时签发，值里含 exp 与随机数，"
            "不能用固定串复现；要发真实请求请用下方「运行测试」，它会在服务端完成签名。"
        )

    return headers, notes


def _jsonrpc_body(payload: Dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def build_mcp_curl_snippet(
    server: Any,
    tool_name: str,
    arguments: Optional[Dict[str, Any]] = None,
    user_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """生成测试台用的 curl 片段（含 initialize 与 tools/call 两步）。

    ``user_info`` 用来把 ``{user.xxx}`` 的 Header 展开成当前用户的真实值，
    让用户一眼看出「我配的这个头，实际会发成什么」。
    """
    url = str(getattr(server, "sse_url", "") or "")
    auth_lines, notes = _auth_headers(server, user_info)
    auth_block = ("\n".join(auth_lines) + "\n") if auth_lines else ""

    init_body = _jsonrpc_body(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "nanzi-mcp-tester", "version": "1.0.0"},
            },
        }
    )
    call_body = _jsonrpc_body(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": tool_name,
                "arguments": arguments or {},
            },
        }
    )

    common_headers = "  -H 'Content-Type: application/json' \\\n  -H 'Accept: application/json, text/event-stream' \\\n"

    curl = (
        "# 1) 建立会话：从响应头里取 Mcp-Session-Id\n"
        f"curl -sS -D - -o /dev/null -X POST {_shell_quote(url)} \\\n"
        f"{common_headers}"
        f"{auth_block}"
        f"  --data-raw {_shell_quote(init_body)}\n"
        "\n"
        "# 2) 调用工具：把上一步的 Mcp-Session-Id 填进去\n"
        f"curl -sS -X POST {_shell_quote(url)} \\\n"
        f"{common_headers}"
        f"  -H 'Mcp-Session-Id: {PLACEHOLDER_SESSION}' \\\n"
        f"{auth_block}"
        f"  --data-raw {_shell_quote(call_body)}\n"
    )

    notes = [
        "片段按 Streamable HTTP 生成：先 initialize 拿 Mcp-Session-Id，再 tools/call。"
        "纯 JSON-RPC 网关（如部分聚合平台）可跳过第 1 步。",
        *notes,
    ]

    return {
        "url": url,
        "tool_name": tool_name,
        "requires_session": True,
        "curl": curl,
        "notes": notes,
    }
