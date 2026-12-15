"""MCP 出站认证策略：兼容静态 Header，并按配置附加用户断言。"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from typing import Any, Mapping

from app.utils.encryption import get_api_key_manager
from app.services.mcp.user_context_assertion import issue_user_assertion

logger = logging.getLogger(__name__)

#: 已经被判定为非法并丢弃过的头名。只用来给日志去重：列表页每刷一次都会解析一遍
#: 全部服务的头，不去重会把同一条配置问题刷成几百行。
_DROPPED_HEADER_WARNED: set[str] = set()

#: 已告警过的「上下文属性 Header 跳过」组合 ``(服务名, 头名, 缺失属性)``。
#: 与 ``_DROPPED_HEADER_WARNED`` 同理：每次 MCP 工具调用都会重建一遍 Header，
#: 不去重的话一个缺值的司服配置能把日志刷爆。
_CONTEXT_HEADER_SKIP_WARNED: set[tuple[str, str, str]] = set()


def _warn_skipped_context_header(server_name: str, header: str, missing: str) -> None:
    key = (server_name, header, missing)
    if key in _CONTEXT_HEADER_SKIP_WARNED:
        return
    _CONTEXT_HEADER_SKIP_WARNED.add(key)
    logger.warning(
        "[MCPAuth] 服务 %s 的出站 Header %s 已跳过：%s",
        server_name or "-",
        header,
        missing,
    )


def _warn_dropped_header(name: str, reason: Exception) -> None:
    """宽松读路径丢弃非法头时留一条线索（只记头名，不记值）。"""
    if name in _DROPPED_HEADER_WARNED:
        return
    _DROPPED_HEADER_WARNED.add(name)
    logger.warning(
        "[MCPAuth] 已丢弃非法请求头 %r（原因：%s）。出站请求会少带这个头，"
        "请在服务配置里改正或删除它。",
        name,
        reason,
    )


DEFAULT_ASSERTION_HEADER = "X-Nanzi-User-Assertion"
MCP_AUTH_HEADERS_PREFIX = "enc:v1:"
_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
# 禁止通过自定义认证头覆盖传输帧控制头，避免请求走私（长度/分块语义被改写）。
#
# 刻意**不**禁 ``Host``：内网 MCP 网关按 vhost 路由时，用 IP 访问 + 自定义 Host 是
# 合法配置；而且这条拦截是本轮新增的，一旦生效，存量里已经配了 Host 的服务会在读取
# 路径被静默丢弃、认证直接失效。禁止它换来的安全收益接近零（目标地址本来就是用户
# 自己填的，改 Host 不扩大可达面），代价却是打断在用配置。
_FORBIDDEN_AUTH_HEADERS = frozenset({"content-length", "transfer-encoding"})


def generate_mcp_private_key_pem() -> str:
    """为一个 MCP 实例生成独立的 Ed25519 PKCS8 PEM 私钥。"""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

    return Ed25519PrivateKey.generate().private_bytes(
        Encoding.PEM,
        PrivateFormat.PKCS8,
        NoEncryption(),
    ).decode("utf-8")


#: 「半截占位符」的形态：``{user.`` / ``{ user.id }`` / ``{USER.id}``。
#: 要求 ``user`` + **点号**——`{username}`、`{user_name}`、`{users.name}` 是某些网关
#: 自己的模板语法，属于合法字面量，误判会把整条 Header 丢掉。
#: 大小写不敏感是刻意的：``{USER.id}`` 几乎不可能是上游模板（模板不会只用大写
#: 拼 user），更可能是"写错了大小写"，报错比静默原样发出去更有帮助。
_RESIDUAL_USER_PLACEHOLDER_RE = re.compile(r"\{\s*user\s*\.", re.IGNORECASE)


def _has_residual_user_placeholder(text: Any) -> bool:
    """剥掉合法占位符后，是否还残留「写了一半」的 ``{user.`` 片段。

    只认 ``{user`` 紧跟点号的写法。早期实现是「残留里含 ``{user`` 就算」，
    结果把 ``{username}`` 这类字面量也判成非法：保存期直接拒绝，存量配置在运行期
    会被整条跳过，远端回 401，而日志只说「写法不完整」——排查起来毫无线索。
    """
    from app.services.ai.tools.user_placeholders import USER_PLACEHOLDER_RE

    residue = USER_PLACEHOLDER_RE.sub("", str(text or ""))
    return bool(_RESIDUAL_USER_PLACEHOLDER_RE.search(residue))


def _check_header_context_placeholders(header_name: str, text_value: str) -> None:
    """校验 Header 值里的 ``{user.xxx}`` 上下文属性占位符。

    刻意**不**校验属性名是否存在：``extra_data`` 扩展字段是每个用户各自一份，
    管理员自己的属性表里没有的键并不代表别人也没有，保存期拦掉会让合理配置配不上。
    属性是否存在留到运行期判定——取不到值就跳过该 Header 并留 WARNING（见
    :func:`apply_header_context_params`）。
    """
    # 门控放宽到 `user`：`{user-name}`、`{USER.id}` 这类写法也要进检查，
    # 否则它们既不算合法占位符又不会被当成残片拦下，会安静地当文本发出去。
    # 真正的判定在 _has_residual_user_placeholder（必须含 `{user` 才算残片），
    # 所以普通值（`X-User: zhangsan`）不会被误伤。
    if "user" not in text_value.lower():
        return
    from app.services.ai.tools.user_placeholders import USER_PLACEHOLDER_RE
    from app.services.ai.user_extra_data import is_sensitive_key

    matches = list(USER_PLACEHOLDER_RE.finditer(text_value))
    if _has_residual_user_placeholder(text_value):
        raise ValueError(
            f"MCP Header {header_name} 的上下文属性占位符写法不合法："
            "只支持 {user.属性名}（属性名由字母、数字、下划线组成，需带右花括号）"
        )
    if not matches:
        return
    if header_name.strip().casefold() == "authorization":
        raise ValueError(
            f"MCP Header {header_name} 不支持上下文属性："
            "Authorization 请通过 Bearer Token 开关或凭据绑定配置"
        )
    sensitive = [match.group(1) for match in matches if is_sensitive_key(match.group(1))]
    if sensitive:
        names = "、".join(f"{{user.{key}}}" for key in dict.fromkeys(sensitive))
        raise ValueError(
            f"MCP Header {header_name} 的上下文属性不能用敏感字段：{names}。"
            "password / token / api_key / secret 这类字段不会作为占位符暴露"
        )


def validate_mcp_header_pair(
    key: str,
    value: str,
    *,
    check_context: bool = True,
) -> tuple[str, str]:
    normalized_key = str(key).strip()
    if not normalized_key:
        return "", ""
    if not _HEADER_NAME_RE.match(normalized_key):
        raise ValueError(f"MCP Header 名称包含非法字符: {normalized_key}")
    if normalized_key.casefold() in _FORBIDDEN_AUTH_HEADERS:
        raise ValueError(f"MCP Header 不允许覆盖保留协议头: {normalized_key}")
    text_value = str(value)
    if any(ch in text_value for ch in ("\r", "\n", "\x00")):
        raise ValueError(f"MCP Header {normalized_key} 的值包含非法控制字符")
    if check_context:
        _check_header_context_placeholders(normalized_key, text_value)
    return normalized_key, text_value


_validate_header_pair = validate_mcp_header_pair


def _set_header_case_insensitive(headers: dict[str, str], key: str, value: str) -> None:
    target = key.casefold()
    for existing in list(headers):
        if str(existing).strip().casefold() == target:
            headers.pop(existing, None)
    headers[key] = value


_CREDENTIAL_EDGE_SEPARATORS = ":-_/|,;="
_AUTH_SCHEME_WORDS = frozenset(
    {"bearer", "basic", "token", "digest", "apikey", "api-key"}
)
# 常见、但长度只有 2 的凭据前缀；其它 2 字符词（如 id- / no-）不按密钥前缀处理。
_SHORT_CREDENTIAL_PREFIXES = frozenset({"sk", "pk", "rk", "ak", "tk"})


def _literal_segments_of_header(text: str) -> list[str]:
    """提取 Header 模板中除 ``{user.xxx}`` 占位符外的静态字面段。

    刻意使用 ``finditer`` 切片而非 ``re.split``：``USER_PLACEHOLDER_RE`` 含捕获组，
    ``re.split`` 会把属性名本身（如 ``dept_code`` / ``user_name``，长度 ≥ 8）
    混进结果列表，误注册进脱敏池会把业务输出里的字段名打成 ``***``。
    """
    from app.services.ai.tools.user_placeholders import USER_PLACEHOLDER_RE

    segments: list[str] = []
    cursor = 0
    for match in USER_PLACEHOLDER_RE.finditer(text):
        segments.append(text[cursor:match.start()])
        cursor = match.end()
    segments.append(text[cursor:])
    return segments


def _has_static_secret_material(text: str) -> bool:
    """判断含占位符的 Header 值里是否混入了实质性的静态密钥内容。

    仅含空白、分隔符（``{user.dept_code}-{user.user_name}``）或纯认证方案词
    （``Bearer {user.email}``）的值不含静态密钥，不应把展开后的用户属性送进脱敏池；
    至少有一个静态 token 长度达到 3，或命中常见短凭据前缀（如 ``sk-``）时才登记完整展开值；
    多个单字符静态段不累计（``x-{user.id}`` / ``a b {user.email}``），避免把正常业务文本整段打成星号。
    """
    meaningful: list[str] = []
    for seg in _literal_segments_of_header(text):
        for token in seg.split():
            cleaned = token.strip(_CREDENTIAL_EDGE_SEPARATORS)
            if not cleaned:
                continue
            if cleaned.casefold() in _AUTH_SCHEME_WORDS:
                continue
            meaningful.append(cleaned)
    return any(
        len(item) >= 3 or item.casefold() in _SHORT_CREDENTIAL_PREFIXES
        for item in meaningful
    )


def _register_expanded_mixed_credential(template_text: str, rendered_text: str) -> None:
    """把「含实质静态密钥 + {user.xxx}」展开后的出站值补充登记进脱敏池。

    不直接复用 ``_register_credential_for_redaction(rendered_text)``：若原始模板
    形如 ``nanzi {user.email}``，对展开值盲目做 ``split(None, 1)`` 会把空格后面的
    裸邮箱 ``zhangsan@nanzi.com`` 单独塞进脱敏池，误杀正常业务输出。
    仅当原始模板本身带 ``<scheme> <rest>`` 且 ``<rest>`` 仍含实质静态密钥时，
    才额外登记展开后的裸主体。
    """
    if not _has_static_secret_material(template_text):
        return
    clean_rendered = str(rendered_text or "").strip()
    if not clean_rendered:
        return
    try:
        from app.services.secrets.redact import register_injected
    except Exception:  # noqa: BLE001
        return
    register_injected(clean_rendered, full_mask=True)
    template_parts = str(template_text or "").strip().split(None, 1)
    if len(template_parts) == 2 and _has_static_secret_material(template_parts[1]):
        rendered_parts = clean_rendered.split(None, 1)
        if len(rendered_parts) == 2 and rendered_parts[1].strip():
            register_injected(rendered_parts[1].strip(), full_mask=True)


def _register_credential_for_redaction(value: str) -> None:
    """将解密后的静态 MCP 凭据登记进当前上下文脱敏池，防止远端回显泄露进日志/模型。

    值里可能混着 ``{user.xxx}`` 上下文属性（``X-Api-Key: sk-live-{user.id}`` 或
    ``X-Api-Key: app-{user.id}-sk_live_9876543210``）。真正外发的是**展开后**的值：
    - 登记原文（含 ``{user.id}``）等于登记了一条永远不会出现的字符串；
    - 用 ``sub("", text)`` 把被占位符隔开的前后两段强拼在一起，同样会拼出根本不
      存在的假串（``app--sk_live_9876543210``），导致真实回显里的密钥完全裸奔。

    因此这里通过 ``finditer`` 切片按占位符**逐段提取静态字面量**，对每一段单独判定
    并登记（同时兼容 ``Bearer <token>`` / ``Token <token>`` 方案前缀与拼接分隔符剥离）：
    - 纯表达式切完什么都不剩 → 不登记（用户名/邮箱与属性名本身都不能进脱敏池）；
    - 短前缀（如 ``nanzi:``）→ 不足 8 位不登记，避免把正常业务文本打成 ``***``；
    - 长度达标的静态密钥段 → 逐段登记，配合展开期对混合凭据头完整值的补充登记，
      确保密钥无论整串还是分段回显都能被隐藏。
    """
    text = str(value or "").strip()
    if not text:
        return
    try:
        from app.services.secrets.redact import register_injected
    except Exception:  # noqa: BLE001
        return

    from app.services.ai.tools.user_placeholders import USER_PLACEHOLDER_RE

    def _register_segment(raw_segment: str) -> None:
        seg = raw_segment.strip()
        if not seg:
            return
        parts = seg.split(None, 1)
        has_auth_scheme = (
            len(parts) == 2
            and parts[0].strip(_CREDENTIAL_EDGE_SEPARATORS).casefold() in _AUTH_SCHEME_WORDS
            and bool(parts[1].strip())
        )
        if has_auth_scheme:
            # 带认证方案词（如 "Bearer sk-1234-"）时，必须按裸主体剥离分隔符后的长度判定，
            # 防止 "Bearer " 把短前缀撑过 8/12 位阈值导致误登记或保留后 4 位泄露。
            body = parts[1].strip()
            trimmed_body = body.strip(_CREDENTIAL_EDGE_SEPARATORS)
            if len(trimmed_body) < 8:
                return
            register_injected(trimmed_body, full_mask=True)
            trimmed_full = seg.strip(_CREDENTIAL_EDGE_SEPARATORS)
            if len(trimmed_full) >= 8:
                register_injected(trimmed_full, full_mask=True)
            return

        candidates = [seg]
        if len(parts) == 2 and parts[1].strip():
            candidates.append(parts[1].strip())
        for candidate in candidates:
            trimmed = candidate.strip(_CREDENTIAL_EDGE_SEPARATORS)
            if len(trimmed) >= 8:
                register_injected(trimmed, full_mask=True)
            elif len(candidate) >= 8:
                register_injected(candidate, full_mask=True)

    if USER_PLACEHOLDER_RE.search(text):
        for segment in _literal_segments_of_header(text):
            _register_segment(segment)
        return

    register_injected(text)
    # 兼容 "Bearer <token>" / "Basic <cred>" / "Token <token>"：远端可能只回显裸令牌主体
    parts = text.split(None, 1)
    if len(parts) == 2 and parts[1].strip():
        register_injected(parts[1].strip())


def _parse_auth_headers(
    raw: Any,
    *,
    strict: bool = True,
    dropped: list[str] | None = None,
    check_context: bool = True,
) -> dict[str, str]:
    """解析认证头。``dropped`` 非空时收集被宽松路径丢弃的头名，供调用方判断状态。"""
    if not raw:
        return {}
    value = raw
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("MCP auth_headers must be a JSON object") from exc
    if not isinstance(value, Mapping):
        raise ValueError("MCP auth_headers must be a JSON object")
    parsed: dict[str, str] = {}
    for key, item in value.items():
        if strict:
            clean_key, clean_val = validate_mcp_header_pair(
                str(key), str(item), check_context=check_context
            )
        else:
            try:
                # 宽松读路径**不**校验上下文属性写法：那是新写入的规则，让历史配置
                # 因为一条新校验在读取时被整条丢弃，等于把「能用的服务」改成 401。
                clean_key, clean_val = validate_mcp_header_pair(
                    str(key), str(item), check_context=False
                )
            except ValueError as exc:
                # 历史存量脏数据读取路径跳过非法头（不外发、也不让列表/探测整页 500）。
                # 但静默跳过会让「出站少一个认证头 → 远端 401」无从排查，
                # 所以至少要留下一条能定位到具体头名的告警。
                _warn_dropped_header(str(key), exc)
                if dropped is not None:
                    dropped.append(str(key))
                continue
        if not clean_key:
            continue
        _set_header_case_insensitive(parsed, clean_key, clean_val)
    return parsed


def encrypt_mcp_auth_headers(raw: Any, *, check_context: bool = True) -> str:
    """加密保存 MCP 静态认证头，兼容接口传入的 JSON 字符串或映射。

    ``check_context=False`` 用于**搬运**场景（分享导出、分享接受）：那里的职责是把
    既有配置原样搬过去，不该因为一条「写入期」的语法规则让整个分享 500。存量里
    真要是留了半截占位符，搬运后行为与分享方一致（运行期跳过并告警）。
    """
    headers = _parse_auth_headers(raw, strict=True, check_context=check_context)
    payload = json.dumps(headers, ensure_ascii=False, separators=(",", ":"))
    encrypted = get_api_key_manager().encrypt_api_key(payload)
    return f"{MCP_AUTH_HEADERS_PREFIX}{encrypted}"


def _stored_auth_headers(raw: Any) -> Any:
    if isinstance(raw, str) and raw.startswith(MCP_AUTH_HEADERS_PREFIX):
        encrypted = raw[len(MCP_AUTH_HEADERS_PREFIX):]
        return get_api_key_manager().decrypt_api_key(encrypted)
    return raw


def mcp_auth_headers_configured(server: Any) -> bool:
    """只返回认证配置状态，不向 API 响应暴露认证头内容。"""
    try:
        dropped: list[str] = []
        parsed = _parse_auth_headers(
            _stored_auth_headers(getattr(server, "auth_headers", None)),
            strict=False,
            dropped=dropped,
        )
        # 全部被当成非法头丢弃时也算「已配置」：库里确实有东西，只是这条脏数据
        # 需要人工修。返回 False 会让界面显示「没有配置其他 Header」，
        # 用户照着界面重新填一遍就把原来的配置覆盖掉了。
        return bool(parsed) or bool(dropped)
    except (TypeError, ValueError):
        # 历史脏值仍视为已配置，避免 UI 误导用户覆盖未知凭据。
        raw = getattr(server, "auth_headers", None)
        return bool(str(raw or "").strip() not in {"", "{}", "null"})


def resolve_mcp_auth_headers(server: Any) -> dict[str, str]:
    """解析固定 MCP 凭证，优先使用新加密字段并兼容旧 auth_headers。"""
    headers = _parse_auth_headers(
        _stored_auth_headers(getattr(server, "auth_headers", None)),
        strict=False,
    )
    encrypted_token = getattr(server, "fixed_token_encrypted", None)
    if encrypted_token:
        token = get_api_key_manager().decrypt_api_key(encrypted_token)
        _set_header_case_insensitive(headers, "Authorization", f"Bearer {token}")
        _register_credential_for_redaction(token)
    for key, val in headers.items():
        if looks_like_credential_header(key):
            _register_credential_for_redaction(val)
    return headers


def mcp_configured_headers(server: Any) -> dict[str, str]:
    """服务配置里「其他 Header」的原始值（已解密、未做上下文展开）。

    给 curl 示例、诊断这类**只读**场景用：不像 :func:`resolve_mcp_auth_headers`
    那样叠加固定 Token / 断言头，也不会把疑似凭据登记进脱敏池。
    """
    try:
        return _parse_auth_headers(
            _stored_auth_headers(getattr(server, "auth_headers", None)),
            strict=False,
        )
    except (TypeError, ValueError) as exc:
        # 解密失败（密钥轮换/密文损坏）在这里很常见，静默返回空会让调用方
        # 以为「这个服务没配任何 Header」——正好复现用户「我配的头没发」的困惑。
        logger.warning(
            "[MCPAuth] 服务 %s 的出站 Header 配置读取失败：%s",
            getattr(server, "server_name", None) or getattr(server, "id", "-"),
            exc,
        )
        return {}


def mcp_authorization_configured(server: Any) -> bool:
    """该服务会不会真的发出 ``Authorization``。

    固定 Token（加密存储）或配置里显式写了该头都算。curl 片段据此决定要不要渲染
    那行 ``Bearer <占位>``：给一个没有令牌的服务画一行假 Authorization，用户照着
    去发会直接被对端 401，排查方向全被带偏。
    """
    if getattr(server, "fixed_token_encrypted", None):
        return True
    return any(
        str(key).strip().casefold() == "authorization" and str(value).strip()
        for key, value in mcp_configured_headers(server).items()
    )


def mcp_context_header_names(source: Any) -> list[str]:
    """列出服务里依赖用户上下文属性（``{user.xxx}``）的 Header 名。

    ``source`` 可以是 :class:`McpServer` 实例，也可以是加密后的
    ``auth_headers`` 原始字符串（后台巡检拿的是快照字典）。只解析头名与写法，
    不解密外的任何副作用（不注册脱敏），供探测路径判断「本次请求会缺哪些头」。
    """
    try:
        raw = source if isinstance(source, str) else getattr(source, "auth_headers", None)
        headers = _parse_auth_headers(_stored_auth_headers(raw), strict=False)
    except (TypeError, ValueError):
        return []
    from app.services.ai.tools.user_placeholders import USER_PLACEHOLDER_RE

    return [
        key for key, value in headers.items() if USER_PLACEHOLDER_RE.search(str(value))
    ]


def context_headers_fingerprint(server: Any, headers: Mapping[str, Any]) -> str | None:
    """出站 Header 里「来自用户上下文」那部分值的短指纹；没有这类头时返回 ``None``。

    为什么要指纹：SSE / streamable HTTP 的 Header 在建连那一刻就冻结了，而
    ``get_session`` 命中缓存时**直接忽略新传入的 headers**。配了
    ``X-Tenant: {user.dept_code}`` 的服务如果沿用服务级 session key，第一个用户的
    部门/邮箱会被后面所有人用着（回收只在空闲 300 秒后触发，调用不断就没有上限）。

    用「展开后的值」而不是用户 ID 做指纹：属性变了（换部门、改邮箱）指纹自动变，
    旧连接自然被空闲回收；两人都没取到值（都跳过这些头）时指纹相同、共享连接也安全。
    """
    names = mcp_context_header_names(server)
    if not names:
        return None
    lowered = {str(key).casefold(): str(value) for key, value in (headers or {}).items()}
    items = sorted((str(name).casefold(), lowered.get(str(name).casefold(), "")) for name in names)
    payload = json.dumps(items, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _has_header_control_chars(text: Any) -> bool:
    """值里是否含换行 / NUL——这类字符会让 h11 在建连时抛 LocalProtocolError。

    保存期 ``validate_mcp_header_pair`` 已经拦了手填值，但**展开出来**的值拦不住：
    用户资料里的 ``real_name`` 可能是从别处粘贴来的多行文本。不挡的话不是「跳过这个头」
    而是整条 MCP 调用建连失败，该用户的所有工具都用不了。
    """
    return any(ch in str(text or "") for ch in ("\r", "\n", "\x00"))


def header_value_is_sendable(text: Any) -> bool:
    """Header 值能不能真的发出去：HTTP 头只能承载 ASCII。

    httpx 对 header 值直接做 ``encode("ascii")``，``X-Real-Name: 张三`` 会在**建连时**
    抛 ``UnicodeEncodeError``，整条 MCP 调用直接失败（而不是少一个头）。中文姓名、
    ``/总部/研发中心`` 这类企业微信风格的 ``org_path`` 都会中招，所以展开后必须挡一道。
    """
    try:
        str(text).encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


def encode_header_value(text: Any) -> str:
    """把 Header 值里的非 ASCII 字符按 UTF-8 + percent-encoding 编码。

    httpx 对 header 值直接做 ``encode("ascii")``，``X-Real-Name: 张三`` 会在**建连时**
    抛 ``UnicodeEncodeError``，整条 MCP 调用直接失败。中文姓名、企业微信风格的
    ``org_path`` 都只有一个值，没法"换个属性"绕开，所以只能编码后再发。

    只编码非 ASCII 字符、**保留 ASCII 原样**：整串 urlencode 会把
    ``/总部/研发中心`` 里的 ``/`` 变成 ``%2F``，远端解码后语义就变了；按字符编码
    则得到 ``/%E6%80%BB%E9%83%A8/...``，对端 URL-decode 一次即得原值。

    ⚠️ 远端必须知道这个约定（对收到的该 Header 做一次 URL-decode），否则看到的是
    带百分号的串。文档里已注明。
    """
    value = str(text or "")
    if not value:
        return value
    if header_value_is_sendable(value):
        return value
    encoded: list[str] = []
    for char in value:
        if ord(char) < 0x80:
            encoded.append(char)
        else:
            encoded.extend(f"%{byte:02X}" for byte in char.encode("utf-8"))
    return "".join(encoded)


def _header_placeholder_text(value: Any) -> str:
    """Header 值只能是字符串：整值占位符取到数字/布尔时也要落成文本。"""
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def apply_header_context_params(
    headers: Mapping[str, Any],
    *,
    user_info: Mapping[str, Any] | None = None,
    server_name: str = "",
    skipped: list[str] | None = None,
    encoded: list[str] | None = None,
    allow_context_fallback: bool = True,
    register_redaction: bool = True,
) -> dict[str, str]:
    """把 Header 值里的 ``{user.xxx}`` 按当前用户上下文展开。

    设计要点（与 MCP 工具参数的「上下文属性」注入同源，但容错口径相反）：

    - 支持与固定文本拼接（``nanzi:{user.id}``、``Bearer {user.email}``）；
    - **取不到值就跳过整个 Header**，既不发空串，也绝不把 ``{user.x}`` 原文外发。
      Header 是连接级配置，常见的是 ``X-Tenant`` 这类可选业务头，为此让整个服务
      不可用并不合理；跳过的事实通过 ``skipped`` 与 WARNING 日志暴露出来，
      探测路径据此标注「结果仅供参考」；
    - 展开出来的值**不注册进脱敏池**：用户名、邮箱、部门码出现在远端正常业务输出里
      是常态，误注册会把正常结果打成 ``***``。

    ``skipped`` 由调用方传入列表收集被跳过的 Header 名（顺序与配置一致）。
    ``encoded`` 收集「因为含非 ASCII 字符而做过 percent-encoding」的 Header 名，
    调用方（如 curl 片段）据此提醒使用者「远端需要 decode 一次」。
    """
    if not headers:
        return {}

    from app.services.ai.tools.user_placeholders import (
        USER_PLACEHOLDER_RE,
        UserPlaceholderError,
        effective_user_variables,
        replace_user_placeholders,
        resolve_user_variables,
    )

    variables: dict[str, Any] | None = None
    resolved: dict[str, str] = {}
    for raw_key, raw_value in headers.items():
        key = str(raw_key)
        text = _header_placeholder_text(raw_value)
        if not USER_PLACEHOLDER_RE.search(text):
            if _has_residual_user_placeholder(text):
                # 写了一半的占位符（``{user.``、``{ user.id }``）：不发原文
                if skipped is not None:
                    skipped.append(key)
                _warn_skipped_context_header(server_name, key, "写法不完整")
                continue
            if _has_header_control_chars(text):
                if skipped is not None:
                    skipped.append(key)
                _warn_skipped_context_header(server_name, key, "值含换行等控制字符")
                continue
            if not header_value_is_sendable(text):
                # 手填的中文头值：编码后再发，和展开值同一口径
                text = encode_header_value(text)
                if encoded is not None:
                    encoded.append(key)
            resolved[key] = text
            continue
        if variables is None:
            # ``allow_context_fallback=False``：调用方拿不到明确的 user_info，
            # 又不打算按用户分池（如共享会话的兜底建连）。这时绝不能偷偷用
            # "当前上下文里那个人"的变量——那会把他的头冻进公共连接发给所有人。
            variables = (
                effective_user_variables(user_info)
                if allow_context_fallback
                else resolve_user_variables(user_info)
            )
        try:
            rendered = replace_user_placeholders(text, variables)
        except UserPlaceholderError as exc:
            missing = (
                "、".join(f"{{user.{name}}}" for name in exc.placeholders)
                + " 当前取不到值（无操作者身份，或该用户未配置对应字段）"
            )
            if skipped is not None:
                skipped.append(key)
            _warn_skipped_context_header(server_name, key, missing)
            continue
        rendered_text = _header_placeholder_text(rendered)
        if _has_header_control_chars(rendered_text):
            # 属性值里带换行：不能让它进 header（h11 会抛协议错误，整条调用挂掉）
            if skipped is not None:
                skipped.append(key)
            _warn_skipped_context_header(
                server_name, key, "展开后的值含换行等控制字符"
            )
            continue
        if not header_value_is_sendable(rendered_text):
            # {user.real_name} 展开出来通常是中文：HTTP 头承载不了，编码后再发。
            # 不跳过——中文姓名是我方数据，没有"换个属性"的替代方案。
            rendered_text = encode_header_value(rendered_text)
            if encoded is not None:
                encoded.append(key)
            logger.debug(
                "[MCPAuth] 服务 %s 的出站 Header %s 含非 ASCII 字符，已按 UTF-8 "
                "percent-encoding 编码（远端需 decode）。",
                server_name or "-",
                key,
            )
        if _has_residual_user_placeholder(rendered_text):
            # 展开后仍有残余片段（如 ``nanzi:{user.id}-{user.``）：宁可少一个头，也不发半截模板
            if skipped is not None:
                skipped.append(key)
            _warn_skipped_context_header(server_name, key, "写法不完整")
            continue
        if register_redaction and looks_like_credential_header(key):
            # 纯上下文属性（如 ``{user.email}``）、纯分隔符拼接或纯 ``Bearer {user.email}``
            # 不注册脱敏；只有真正混入静态密钥的凭据头，才在展开后补充登记完整出站值，
            # 堵住密钥被占位符拆成多段（每段不足 8 位）或整串回显时漏脱敏的问题。
            _register_expanded_mixed_credential(text, rendered_text)
        resolved[key] = rendered_text
    return resolved


# 认证头关键字：命中即视为「凭据」，分享时选择「不携带凭证」必须一并剔除。
# 只按名字判断是有意为之——值已经加密，按内容猜更不可靠。
_CREDENTIAL_HEADER_HINTS = (
    "authorization",
    "api-key",
    "api_key",
    "apikey",
    "access-key",
    "app-key",
    "client-key",
    "private-key",
    "token",
    "secret",
    "password",
    "passwd",
    "cookie",
    "signature",
    "credential",
    "auth",
)


def looks_like_credential_header(name: Any) -> bool:
    """判断一个请求头名是否属于凭据（``X-Api-Key``、``X-Auth-Token`` 等）。

    ``Accept`` / ``Content-Type`` / ``X-Tenant-Id`` 这类协议头不会被命中，因此
    「不携带凭证」的分享仍然能被接收方正常连上，只是需要自己补凭据。
    """
    normalized = str(name or "").strip().casefold().replace("_", "-")
    return any(hint in normalized for hint in _CREDENTIAL_HEADER_HINTS)


def without_credential_headers(server: Any) -> str:
    """返回**剔除全部疑似凭据头后重新加密**的 auth_headers。

    分享 MCP 时若用户选择「不携带凭证」，只剥 ``Authorization`` 是不够的：
    很多网关用 ``X-Api-Key`` / ``X-Auth-Token`` 认证，这些头会原样泄露给对方，
    变成「以为没带、其实带了」。固定 Token（``fixed_token_encrypted``）与断言私钥
    由调用方另行置空，本函数只处理 ``auth_headers``。历史脏值解析失败时返回空配置，
    宁可让对方重新填，也不把未知内容原样带出去。
    """
    try:
        headers = _parse_auth_headers(
            _stored_auth_headers(getattr(server, "auth_headers", None)),
            strict=False,
        )
    except (TypeError, ValueError):
        return encrypt_mcp_auth_headers({})
    cleaned = {
        str(key): str(value)
        for key, value in headers.items()
        if not looks_like_credential_header(key)
    }
    return encrypt_mcp_auth_headers(cleaned, check_context=False)


def without_authorization_headers(server: Any) -> str:
    """兼容旧名；行为已升级为剔除所有疑似凭据头。"""
    return without_credential_headers(server)


def strip_credential_headers_from_encrypted(raw: Any) -> str:
    """对「已加密的 auth_headers 字符串」再剔除凭据头并重新加密。

    分享接受时若接收方改了服务地址，快照里的凭据不能跟过去；这里复用与
    ``without_credential_headers`` 相同的判定，但入参是 config 里的密文字符串。
    """
    try:
        headers = _parse_auth_headers(_stored_auth_headers(raw), strict=False)
    except Exception:  # noqa: BLE001 - 损坏/旧格式凭据按“无凭据”处理，不能阻断接受分享
        headers = {}
    cleaned = {
        str(key): str(value)
        for key, value in headers.items()
        if not looks_like_credential_header(key)
    }
    return encrypt_mcp_auth_headers(cleaned, check_context=False)


def mask_header_value_for_display(value: Any) -> str:
    """列表回显用的 Header 值：保留 ``{user.xxx}`` 表达式，其余字面文本掩码。

    上下文表达式本身不是秘密，且编辑态需要回显才能让人看到「这个头是自动注入的」；
    但同一个值里可能混着真正的密钥（``sk-live-{user.id}``），所以只放行占位符本身，
    其余一律压成 ``********``。
    """
    from app.services.ai.tools.user_placeholders import USER_PLACEHOLDER_RE

    text = _header_placeholder_text(value)
    if not text.strip():
        return "********"
    if not USER_PLACEHOLDER_RE.search(text):
        return "********"

    parts: list[str] = []
    cursor = 0
    for match in USER_PLACEHOLDER_RE.finditer(text):
        if text[cursor:match.start()].strip():
            parts.append("********")
        parts.append(match.group(0))
        cursor = match.end()
    if text[cursor:].strip():
        parts.append("********")
    return "".join(parts) or "********"


def mcp_auth_headers_summary(server: Any) -> tuple[bool, dict[str, str]]:
    """返回 Authorization 状态与脱敏后的其他 Header，不返回任何凭证原文。"""
    try:
        headers = resolve_mcp_auth_headers(server)
    except (TypeError, ValueError):
        return False, {}

    authorization_configured = any(
        str(key).strip().casefold() == "authorization" and str(value).strip()
        for key, value in headers.items()
    )
    masked_headers = {
        str(key): mask_header_value_for_display(value)
        for key, value in headers.items()
        if str(key).strip().casefold() != "authorization"
    }
    return authorization_configured, masked_headers


def load_mcp_private_key(server: Any) -> Any:
    encrypted_key = str(
        getattr(server, "user_assertion_private_key_encrypted", "") or ""
    ).strip()
    if not encrypted_key:
        return None
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    raw_key = get_api_key_manager().decrypt_api_key(encrypted_key)
    return load_pem_private_key(raw_key.encode("utf-8"), password=None)


def build_mcp_user_assertion_headers(
    server: Any,
    *,
    user_info: Mapping[str, Any] | None = None,
    agent_info: Mapping[str, Any] | None = None,
    request_id: str | None = None,
    private_key: Any = None,
    issuer: str | None = None,
    assertion_header: str | None = None,
    audience: str | None = None,
) -> dict[str, str]:
    """只构造用户身份断言 Header；未开启开关时返回空字典。

    签名私钥与 key_id 只能来自已保存的 MCP 配置，Header 名、audience、issuer
    允许调用方覆盖，用于编辑态在保存前预览探测结果。
    """
    if not bool(getattr(server, "user_assertion_enabled", False)):
        return {}

    effective_audience = str(
        audience or getattr(server, "user_assertion_audience", "") or ""
    ).strip()
    key_id = str(getattr(server, "user_assertion_key_id", "") or "").strip()
    effective_header = str(
        assertion_header
        or getattr(server, "user_assertion_header", None)
        or DEFAULT_ASSERTION_HEADER
    ).strip()
    effective_issuer = str(
        issuer or getattr(server, "user_assertion_issuer", None) or "nanzi-platform"
    )
    private_key = private_key or load_mcp_private_key(server)
    if not private_key:
        raise ValueError("MCP UserContext private key is required")
    if not effective_audience:
        raise ValueError("MCP UserContext audience is required")
    if not key_id:
        raise ValueError("MCP UserContext key ID is required")
    if not effective_header or effective_header.lower() == "authorization":
        raise ValueError("MCP UserContext header cannot be Authorization")

    effective_request_id = str(request_id or uuid.uuid4())
    assertion = issue_user_assertion(
        user_info=user_info or {},
        agent_info=agent_info or {},
        audience=effective_audience,
        request_id=effective_request_id,
        private_key=private_key,
        key_id=key_id,
        issuer=effective_issuer,
    )
    return {effective_header: assertion, "X-Request-ID": effective_request_id}


def build_mcp_headers(
    server: Any,
    *,
    user_info: Mapping[str, Any] | None = None,
    agent_info: Mapping[str, Any] | None = None,
    request_id: str | None = None,
    private_key: Any = None,
    issuer: str | None = None,
    skipped_context_headers: list[str] | None = None,
) -> dict[str, str]:
    """根据 MCP Server 配置构造一次出站请求 Header。

    User Assertion 只在显式开启时生成，默认行为完全保留旧的静态 auth_headers。
    Header 值里的 ``{user.xxx}`` 在静态头解析之后展开；取不到值的 Header 会被跳过，
    传了 ``skipped_context_headers`` 时由调用方收集这些名字（探测路径据此标注
    「结果依赖用户上下文」）。
    """
    headers = resolve_mcp_auth_headers(server)
    headers = apply_header_context_params(
        headers,
        user_info=user_info,
        server_name=str(getattr(server, "server_name", "") or ""),
        skipped=skipped_context_headers,
    )
    # UserContext 透传独立于 MCP 自身认证方式。MCP 可以没有
    # Authorization Bearer Token，但只要开启该开关，仍应发送用户断言。
    assertion_headers = build_mcp_user_assertion_headers(
        server,
        user_info=user_info,
        agent_info=agent_info,
        request_id=request_id,
        private_key=private_key,
        issuer=issuer,
    )
    for key, val in assertion_headers.items():
        _set_header_case_insensitive(headers, key, val)
    return headers
