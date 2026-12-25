"""语音转文字（STT / Speech-to-Text）模型解析与协议自适应转写代理服务。

对外统一入口不变，按供应商静默选择上游协议：
- 大多数供应商：OpenAI 兼容 `/audio/transcriptions`（multipart 上传）
- dashscope（Qwen3-ASR）/ volcengine（方舟音频理解）：Chat Completions + `input_audio`
"""
from __future__ import annotations

import base64
import io
import logging
import time
import wave
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import urlsplit, urlunsplit

import httpx
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.utils.model_providers import (
    azure_openai_request_config,
    normalize_audio_transcriptions_endpoint,
    resolve_model_api_base_url,
)

logger = logging.getLogger(__name__)

STT_CONFIG_KEY = "stt_model_name"
STT_MODEL_TYPES = frozenset({"stt"})
# 本地/自定义无鉴权网关允许不填 API Key；其它已知云供应商需要 Key。
STT_KEY_OPTIONAL_PROVIDERS = frozenset({"ollama", "other"})
# 走聊天补全（Chat Completions + input_audio）的供应商，无需用户手动选择协议。
STT_CHAT_COMPLETION_PROVIDERS = frozenset({"dashscope", "volcengine", "volces"})
# 已知不提供标准语音识别能力的供应商：前端提示并拦截，后端也不发无效请求。
STT_UNSUPPORTED_PROVIDERS = frozenset({"kimi", "deepseek"})
STT_PROTOCOL_TRANSCRIPTIONS = "transcriptions"
STT_PROTOCOL_CHAT_INPUT_AUDIO = "chat_input_audio"

# 单次语音上传限制：25MB（与 OpenAI Whisper 兼容接口上限一致）；
# 阿里云百炼 Qwen3-ASR-Flash 内联 Base64 单次音频官方上限为 10MB。
MAX_STT_AUDIO_BYTES = 25 * 1024 * 1024
DASHSCOPE_MAX_STT_AUDIO_BYTES = 10 * 1024 * 1024

ALLOWED_AUDIO_EXTENSIONS = frozenset({
    ".webm",
    ".wav",
    ".mp3",
    ".m4a",
    ".mp4",
    ".ogg",
    ".oga",
    ".opus",
    ".flac",
    ".mpeg",
    ".mpga",
})


class STTError(ValueError):
    """语音转文字领域异常基类（继承 ValueError，兼容模型测活统一中文透出）。"""

    status_code: int = 400

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        public_message: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code
        #: 可以安全返回给普通终端用户的文案；message 保留给管理员/日志排查。
        self.public_message = public_message or message


class STTConfigError(STTError):
    """配置缺失、参数不合法或客户端音频无效（400）。"""

    status_code = 400


class STTUpstreamTimeoutError(STTError):
    """上游语音识别服务超时（504）。"""

    status_code = 504


class STTUpstreamError(STTError):
    """上游语音识别服务不可达、鉴权拒绝、5xx 或响应异常（502）。"""

    status_code = 502


class STTMisconfiguredError(STTError):
    """模型侧配置缺失或非法（缺 Base URL、地址格式错误、Azure 缺 Endpoint）。

    属于**服务端**问题：端点返回 502 而不是 400，避免把「管理员没配好」显示成
    「你这次请求有问题」。文案同时说明缺什么与找谁处理，管理员在模型测活页也读得懂。
    """

    status_code = 502


@dataclass(frozen=True)
class ResolvedSTTModel:
    """解析后的默认语音模型运行时凭据快照。"""

    id: str
    name: str
    model_id: str
    provider: str
    api_base_url: Optional[str]
    api_key: Optional[str]
    # 模型 API Key 来自凭据引用且解析失败时的原因；非空时 stt_model_config_issue 直接报它。
    credential_error: Optional[str] = None
    # 按当前用户/凭据解析后的自定义 HTTP 请求头；不影响 api_key 的显式 auth 头。
    custom_headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class STTRequestTarget:
    """一次语音识别请求的协议与目标地址（由供应商静默决定）。"""

    protocol: str
    url: str
    headers: dict[str, str]
    provider: str


def resolve_stt_protocol(provider: Optional[str]) -> str:
    """按供应商返回应自动使用的语音识别协议；前端提示与此口径保持一致。"""
    key = str(provider or "").strip().lower()
    if key in STT_UNSUPPORTED_PROVIDERS:
        return "unsupported"
    if key in STT_CHAT_COMPLETION_PROVIDERS:
        return STT_PROTOCOL_CHAT_INPUT_AUDIO
    return STT_PROTOCOL_TRANSCRIPTIONS


async def resolve_default_stt_model(
    session: Optional[AsyncSession] = None,
    *,
    user_info: Optional[dict] = None,
    resolve_secrets: bool = True,
) -> Optional[ResolvedSTTModel]:
    """读取系统默认语音模型配置（stt_model_name），校验其在模型注册表中存在且已启用。"""
    from app.models.ai_model import AIModel
    from app.services.config_service import ConfigService
    from app.services.ai.model_credential_resolver import (
        ModelCredentialError,
        resolve_model_api_key,
    )

    configured_name = str(
        await ConfigService.get(STT_CONFIG_KEY, "") or ""
    ).strip()
    if not configured_name:
        return None

    async def _query(db: AsyncSession) -> Optional[AIModel]:
        stmt = (
            select(AIModel)
            .where(
                AIModel.is_active.is_(True),
                AIModel.type.in_(STT_MODEL_TYPES),
                or_(
                    AIModel.name == configured_name,
                    AIModel.model_id == configured_name,
                ),
            )
            .order_by(AIModel.model_id)
        )
        models = (await db.execute(stmt)).scalars().all()
        for model in models:
            if str(model.model_id or "") == configured_name:
                return model
        for model in models:
            if str(model.name or "") == configured_name:
                return model
        return models[0] if models else None

    if session is not None:
        model = await _query(session)
    else:
        from app.core.orm import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            model = await _query(db)

    if model is None:
        return None

    api_key = None
    credential_error = None
    effective_base_url = resolve_model_api_base_url(model.provider, model.api_base_url)
    custom_headers: dict[str, str] = {}
    if resolve_secrets:
        try:
            api_key = await resolve_model_api_key(
                model,
                session=session,
                target_url=effective_base_url or None,
                expose_credential_name=False,
            )
        except ModelCredentialError as exc:
            # 不在这里抛：语音状态/转写接口需要把「凭据不可用」当作配置问题提示给管理员，
            # 而不是让 /audio/status 直接 500、前端静默隐藏麦克风。
            credential_error = str(exc)

        try:
            from app.services.ai.model_custom_headers import resolve_model_custom_headers

            custom_headers = await resolve_model_custom_headers(
                getattr(model, "custom_headers", None),
                target_url=effective_base_url or None,
                model_ref=str(model.model_id or ""),
                session=session,
                user_info=user_info,
            )
        except (ModelCredentialError, ValueError) as exc:
            if credential_error is None:
                credential_error = str(exc)
    else:
        # 仅健康探测（如 GET /audio/status）：不解密凭据、不写 sys_secret_usage_logs。
        from app.models.secret import UserSecret
        from app.services.ai.model_credential_resolver import (
            _read_allow_external_host,
            model_credential_issue,
        )
        from app.services.ai.model_custom_headers import decrypt_model_custom_headers
        from app.utils.model_credentials import decrypt_model_api_key

        allow_external = await _read_allow_external_host()

        async def _check_secret_issue(cid: str) -> Optional[str]:
            if session is not None:
                secret_row = await session.get(UserSecret, cid)
            else:
                from app.core.orm import AsyncSessionLocal

                async with AsyncSessionLocal() as check_db:
                    secret_row = await check_db.get(UserSecret, cid)
            return model_credential_issue(
                secret_row,
                target_url=effective_base_url or None,
                allow_external_host=allow_external,
                check_host=True,
            )

        api_key_cred_id = str(getattr(model, "api_key_credential_id", "") or "").strip()
        if api_key_cred_id:
            issue = await _check_secret_issue(api_key_cred_id)
            if issue:
                credential_error = f"模型引用的系统凭据不可用（{issue}），请联系管理员在模型管理检查"
            else:
                api_key = "__credential_configured__"
        else:
            try:
                api_key = decrypt_model_api_key(getattr(model, "api_key", None))
            except ModelCredentialError as exc:
                credential_error = str(exc)

        if credential_error is None:
            try:
                header_entries = decrypt_model_custom_headers(
                    getattr(model, "custom_headers", None)
                )
            except ValueError as exc:
                credential_error = str(exc)
            else:
                for entry in header_entries:
                    cid = str(entry.get("credential_id") or "").strip()
                    if not cid:
                        continue
                    issue = await _check_secret_issue(cid)
                    if issue:
                        credential_error = (
                            f"模型引用的系统凭据不可用（{issue}），请联系管理员在模型管理检查"
                        )
                        break

    return ResolvedSTTModel(
        id=str(model.id),
        name=str(model.name),
        model_id=str(model.model_id),
        provider=str(model.provider or "other"),
        api_base_url=effective_base_url,
        api_key=api_key or None,
        credential_error=credential_error,
        custom_headers=custom_headers,
    )


async def is_voice_input_enabled(
    session: Optional[AsyncSession] = None,
) -> bool:
    """系统是否已配置并启用有效的默认语音识别模型。"""
    model = await resolve_default_stt_model(session=session, resolve_secrets=False)
    return model is not None and stt_model_config_issue(model) is None


def build_silent_wav_bytes(
    *,
    duration_ms: int = 300,
    sample_rate: int = 16000,
) -> bytes:
    """生成极小的单声道 16-bit PCM 静音 WAV，用于模型管理中的连接测试。"""
    num_frames = max(1, int(sample_rate * duration_ms / 1000))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(b"\x00\x00" * num_frames)
    return buf.getvalue()


def build_stt_request_url(
    *,
    provider: Optional[str],
    model_id: str,
    api_base_url: Optional[str],
) -> tuple[str, dict[str, str]]:
    """根据供应商类型构造 /audio/transcriptions 请求地址与特殊请求头标记。"""
    normalized_provider = str(provider or "").strip().lower()
    if normalized_provider == "azure":
        try:
            deployment_url, api_version = azure_openai_request_config(
                api_base_url, model_id
            )
            parsed = urlsplit(deployment_url)
        except ValueError as exc:
            # 该函数文档里就写明「Azure 需要填写资源 Endpoint」；这里换成服务端口径，
            # 否则会以 400「请填写…」回给正在聊天框里说话的用户。
            raise STTMisconfiguredError(
                f"语音模型的 Azure Endpoint 未配置或不可用，请联系管理员在模型管理中补齐：{exc}"
            ) from exc
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise STTMisconfiguredError(
                "语音模型的 Azure Endpoint 不是有效的 HTTP/HTTPS 地址，请联系管理员修正"
            )
        return f"{deployment_url.rstrip('/')}/audio/transcriptions", {
            "api-key": "__azure__",
            "x-api-version": api_version,
        }

    base_url = (resolve_model_api_base_url(provider, api_base_url) or "").strip()
    if not base_url:
        raise STTMisconfiguredError(
            f"语音模型缺少 API Base URL（供应商 {provider or '未指定'} 无默认地址），"
            "请联系管理员在模型管理中补齐"
        )
    try:
        parsed = urlsplit(base_url)
    except ValueError as exc:
        raise STTMisconfiguredError(
            "语音模型的 API Base URL 不是有效的 HTTP/HTTPS 地址，请联系管理员修正"
        ) from exc
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise STTMisconfiguredError(
            "语音模型的 API Base URL 不是有效的 HTTP/HTTPS 地址，请联系管理员修正"
        )

    return normalize_audio_transcriptions_endpoint(base_url), {}


def build_stt_chat_completions_url(
    *,
    provider: Optional[str],
    api_base_url: Optional[str],
) -> str:
    """构造聊天补全（Chat Completions）请求地址：复用 Base URL，补 `/chat/completions`。"""
    base_url = (resolve_model_api_base_url(provider, api_base_url) or "").strip()
    if not base_url:
        raise STTMisconfiguredError(
            f"语音模型缺少 API Base URL（供应商 {provider or '未指定'} 无默认地址），"
            "请联系管理员在模型管理中补齐"
        )
    try:
        parsed = urlsplit(base_url)
    except ValueError as exc:
        raise STTMisconfiguredError(
            "语音模型的 API Base URL 不是有效的 HTTP/HTTPS 地址，请联系管理员修正"
        ) from exc
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise STTMisconfiguredError(
            "语音模型的 API Base URL 不是有效的 HTTP/HTTPS 地址，请联系管理员修正"
        )
    path = parsed.path.rstrip("/")
    if not path.endswith("/chat/completions"):
        path = f"{path}/chat/completions"
    return urlunsplit((parsed.scheme, parsed.netloc, path, parsed.query, ""))


def build_stt_target(
    *,
    provider: Optional[str],
    model_id: str,
    api_base_url: Optional[str],
) -> STTRequestTarget:
    """按供应商静默解析本次语音识别应走的协议与目标地址。"""
    protocol = resolve_stt_protocol(provider)
    provider_key = str(provider or "").strip().lower()
    if protocol == "unsupported":
        raise STTMisconfiguredError(
            f"语音模型供应商 {provider or '未指定'} 当前暂不支持语音识别（STT / ASR），"
            "请联系管理员在模型管理中更换供应商"
        )
    if protocol == STT_PROTOCOL_CHAT_INPUT_AUDIO:
        return STTRequestTarget(
            protocol=protocol,
            url=build_stt_chat_completions_url(provider=provider, api_base_url=api_base_url),
            headers={},
            provider=provider_key,
        )
    url, special_headers = build_stt_request_url(
        provider=provider,
        model_id=model_id,
        api_base_url=api_base_url,
    )
    return STTRequestTarget(
        protocol=protocol,
        url=url,
        headers=special_headers,
        provider=provider_key,
    )


def stt_model_config_issue(model: ResolvedSTTModel) -> Optional[str]:
    """返回模型当前不可调用的配置原因；可调用时返回 None（不发起网络请求）。"""
    try:
        build_stt_target(
            provider=model.provider,
            model_id=model.model_id,
            api_base_url=model.api_base_url,
        )
    except STTMisconfiguredError as exc:
        return str(exc)

    if getattr(model, "credential_error", None):
        return f"语音模型引用的凭据不可用：{model.credential_error}"

    provider = str(model.provider or "").strip().lower()
    if provider not in STT_KEY_OPTIONAL_PROVIDERS and not (model.api_key or "").strip():
        return "语音模型未配置 API Key，请联系管理员在模型管理中补齐"
    return None


def _extract_error_detail(response: httpx.Response) -> str:
    """尽量从上游错误响应中提取可读文案。"""
    try:
        payload = response.json()
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
            if payload.get("message"):
                return str(payload["message"])
            if payload.get("detail"):
                return str(payload["detail"])
    except Exception:
        pass
    text = (response.text or "").strip()
    return text[:200] if text else f"HTTP {response.status_code}"


def _sanitize_error_detail(
    detail: str,
    api_key: Optional[str],
    extra_secrets: Optional[list[str]] = None,
) -> str:
    """供应商错误体可能回显我方 API Key 或自定义头令牌，进日志/管理员文案前先脱敏。"""
    text = str(detail or "")
    candidates = [api_key, *(extra_secrets or ())]
    for raw in candidates:
        key = (raw or "").strip()
        if len(key) >= 4:
            text = text.replace(key, "***")
    try:
        from app.utils.provider_diagnostics import redact_secrets

        text = redact_secrets(text)
    except Exception:  # noqa: BLE001
        pass
    return text


def _extract_audio_seconds(payload: Any) -> Optional[float]:
    """从响应里取上游计费用的音频时长（秒）。

    多数 OpenAI 兼容网关按音频时长计费并回显 `usage: {type: "duration", seconds: N}`；
    没有这个字段就返回 None，不要拿本地请求耗时顶上——两者含义完全不同。
    """
    if not isinstance(payload, dict):
        return None
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return None
    raw = usage.get("seconds", usage.get("duration"))
    try:
        seconds = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return seconds if seconds >= 0 else None


_AUDIO_FORMAT_BY_EXT = {
    "wav": "wav",
    "mp3": "mp3",
    "mpeg": "mp3",
    "mpga": "mp3",
    "ogg": "ogg",
    "oga": "ogg",
    "opus": "opus",
    "m4a": "m4a",
    "mp4": "m4a",
    "aac": "aac",
    "flac": "flac",
    "webm": "webm",
    "pcm": "pcm",
}

_AUDIO_FORMAT_BY_MIME = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/ogg": "ogg",
    "application/ogg": "ogg",
    "audio/opus": "opus",
    "audio/mp4": "m4a",
    "video/mp4": "m4a",
    "audio/m4a": "m4a",
    "audio/x-m4a": "m4a",
    "audio/aac": "aac",
    "audio/flac": "flac",
    "audio/x-flac": "flac",
    "audio/webm": "webm",
    "video/webm": "webm",
    "audio/pcm": "pcm",
    "audio/x-pcm": "pcm",
}

_AUDIO_MIME_BY_FORMAT = {
    "wav": "audio/wav",
    "mp3": "audio/mpeg",
    "ogg": "audio/ogg",
    "opus": "audio/opus",
    "m4a": "audio/mp4",
    "aac": "audio/aac",
    "flac": "audio/flac",
    "webm": "audio/webm",
    "pcm": "audio/pcm",
}


def _audio_format_from_upload(filename: str, clean_content_type: str) -> str:
    """从文件名 / MIME 推断归一化音频格式（供火山 format 与百炼 Data URI 复用）。"""
    ext = ""
    name = str(filename or "").strip().lower()
    if "." in name:
        ext = name.rsplit(".", 1)[-1]
    if ext in _AUDIO_FORMAT_BY_EXT:
        return _AUDIO_FORMAT_BY_EXT[ext]
    return _AUDIO_FORMAT_BY_MIME.get(clean_content_type, "wav")


def _audio_mime_from_upload(filename: str, clean_content_type: str) -> str:
    """将上传 MIME 规范为标准 `audio/*`，避免把 `application/octet-stream` / `video/*` 拼进 Data URI。"""
    fmt = _audio_format_from_upload(filename, clean_content_type)
    return _AUDIO_MIME_BY_FORMAT.get(fmt, "audio/wav")


def _build_chat_stt_payload(
    *,
    provider_key: str,
    model_id: str,
    audio_bytes: bytes,
    clean_content_type: str,
    filename: str,
    language: Optional[str],
    prompt: Optional[str] = None,
) -> dict[str, Any]:
    """构造 Chat Completions + input_audio 请求体（按供应商自动适配字段）。"""
    encoded_audio = base64.b64encode(audio_bytes).decode("ascii")
    clean_language = language.strip() if language and language.strip() else None
    clean_prompt = prompt.strip() if prompt and prompt.strip() else None

    if provider_key in {"volcengine", "volces"}:
        # 火山方舟 Chat API：input_audio.data 直接放 Base64（不带 data: 前缀），
        # 另用 format 指定音频格式；严格约束只返回纯转写文本，静音时返回空串。
        audio_format = _audio_format_from_upload(filename, clean_content_type)
        instruction_parts = [
            "请准确识别并将这段音频转写为纯文本。仅输出音频中实际说出的文字内容，不要添加任何前缀、解释或额外说明；如果音频为静音或没有清晰人声，请只输出空字符串。"
        ]
        if clean_language:
            instruction_parts.append(f"优先按语言 {clean_language} 识别。")
        if clean_prompt:
            instruction_parts.append(f"上下文与专有名词参考：{clean_prompt}")
        return {
            "model": model_id,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_audio",
                            "input_audio": {
                                "data": encoded_audio,
                                "format": audio_format,
                            },
                        },
                        {
                            "type": "text",
                            "text": "\n".join(instruction_parts),
                        },
                    ],
                }
            ],
        }

    # 阿里云百炼 Qwen3-ASR-Flash OpenAI 兼容模式：input_audio.data 用标准 audio/* Data URI。
    data_uri_mime = _audio_mime_from_upload(filename, clean_content_type)
    messages: list[dict[str, Any]] = []
    if clean_prompt:
        messages.append(
            {
                "role": "system",
                "content": [{"type": "text", "text": clean_prompt}],
            }
        )
    messages.append(
        {
            "role": "user",
            "content": [
                {
                    "type": "input_audio",
                    "input_audio": {
                        "data": f"data:{data_uri_mime};base64,{encoded_audio}"
                    },
                }
            ],
        }
    )
    payload: dict[str, Any] = {
        "model": model_id,
        "messages": messages,
    }
    if clean_language:
        payload["asr_options"] = {"language": clean_language}
    return payload


def _extract_chat_completion_text(payload: Any) -> Optional[str]:
    """从聊天补全响应中取识别文本：优先 choices[0].message.content，兼容纯 text。"""
    if not isinstance(payload, dict):
        return None
    choices = payload.get("choices")
    if isinstance(choices, list) and choices:
        first = choices[0]
        message = first.get("message") if isinstance(first, dict) else None
        if isinstance(message, dict) and "content" in message:
            content = message.get("content")
            if content is None:
                return ""
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                parts: list[str] = []
                for item in content:
                    if isinstance(item, dict) and isinstance(item.get("text"), str):
                        parts.append(item["text"])
                return "".join(parts)
    fallback = payload.get("text")
    return fallback if isinstance(fallback, str) else None


async def transcribe_audio_bytes(
    *,
    provider: Optional[str],
    model_id: str,
    api_key: Optional[str],
    api_base_url: Optional[str],
    audio_bytes: bytes,
    filename: str = "recording.webm",
    content_type: str = "audio/webm",
    language: Optional[str] = None,
    prompt: Optional[str] = None,
    timeout: float = 60.0,
    custom_headers: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    """调用语音识别接口完成转文字（按供应商自动适配协议，无需调用方选择）。"""
    if not audio_bytes:
        raise STTConfigError("音频内容为空，请重新录制")
    if len(audio_bytes) > MAX_STT_AUDIO_BYTES:
        raise STTConfigError("音频文件超过 25MB 上限，请缩短录制时长", status_code=413)

    target = build_stt_target(
        provider=provider,
        model_id=model_id,
        api_base_url=api_base_url,
    )
    if (
        target.provider == "dashscope"
        and len(audio_bytes) > DASHSCOPE_MAX_STT_AUDIO_BYTES
    ):
        raise STTConfigError(
            "阿里云百炼语音识别单次音频上限为 10MB，请缩短录音时长",
            status_code=413,
        )
    request_url = target.url
    clean_api_key = (api_key or "").strip()
    builtin_headers: dict[str, str] = {}
    if target.headers.get("api-key") == "__azure__":
        if not clean_api_key:
            raise STTMisconfiguredError(
                "Azure OpenAI 语音模型需要填写 API Key，请联系管理员在模型管理中补齐"
            )
        builtin_headers["api-key"] = clean_api_key
        api_version = target.headers["x-api-version"]
        separator = "&" if "?" in request_url else "?"
        request_url = f"{request_url}{separator}api-version={api_version}"
    elif clean_api_key:
        builtin_headers["Authorization"] = f"Bearer {clean_api_key}"

    from app.services.ai.model_custom_headers import merge_headers_preserving_builtin

    headers = merge_headers_preserving_builtin(custom_headers, builtin_headers)
    extra_secret_values = [
        str(val) for val in (custom_headers or {}).values() if len(str(val or "").strip()) >= 6
    ]

    # 剥离 `;codecs=opus` 等参数，避免部分 OpenAI 兼容网关做严格 MIME 匹配时返回 400
    clean_content_type = (
        (content_type or "audio/webm").split(";")[0].strip().lower()
        or "audio/webm"
    )
    request_kwargs: dict[str, Any]
    if target.protocol == STT_PROTOCOL_CHAT_INPUT_AUDIO:
        payload = _build_chat_stt_payload(
            provider_key=target.provider,
            model_id=model_id,
            audio_bytes=audio_bytes,
            clean_content_type=clean_content_type,
            filename=filename or "recording.webm",
            language=language,
            prompt=prompt,
        )
        request_kwargs = {"json": payload}
    else:
        form_data: dict[str, str] = {"model": model_id}
        if language and language.strip():
            form_data["language"] = language.strip()
        if prompt and prompt.strip():
            form_data["prompt"] = prompt.strip()
        files = {
            "file": (
                filename or "recording.webm",
                audio_bytes,
                clean_content_type,
            )
        }
        request_kwargs = {"data": form_data, "files": files}

    started_at = time.perf_counter()
    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            response = await client.post(
                request_url,
                headers=headers,
                **request_kwargs,
            )
    except httpx.TimeoutException as exc:
        raise STTUpstreamTimeoutError(
            "语音识别请求超时，请稍后重试或缩短录音时长"
        ) from exc
    except httpx.RequestError as exc:
        raise STTUpstreamError(
            f"无法连接语音识别服务：{_sanitize_error_detail(str(exc), clean_api_key, extra_secret_values)}",
            public_message="无法连接语音识别服务，请联系管理员检查模型地址或网络",
        ) from exc

    if 300 <= response.status_code < 400:
        location = _sanitize_error_detail(
            (response.headers.get("location") or "").strip(),
            clean_api_key,
            extra_secret_values,
        )
        hint = f" -> {location[:120]}" if location else ""
        raise STTUpstreamError(
            f"语音识别上游返回重定向（HTTP {response.status_code}{hint}），"
            "请检查 API Base URL 是否为最终 HTTPS 地址",
            public_message="语音识别服务地址配置异常，请联系管理员检查语音模型配置",
        )
    if response.status_code < 200:
        raise STTUpstreamError(
            f"语音识别上游返回异常状态码（HTTP {response.status_code}）",
            public_message="语音识别服务暂时不可用，请稍后重试或联系管理员",
        )

    if response.status_code >= 400:
        detail = _sanitize_error_detail(
            _extract_error_detail(response),
            clean_api_key,
            extra_secret_values,
        )
        if response.status_code == 401:
            raise STTUpstreamError(
                f"语音模型鉴权失败（HTTP 401），请检查 API Key：{detail}",
                public_message="语音模型鉴权失败，请联系管理员检查语音模型配置",
            )
        if response.status_code == 403:
            raise STTUpstreamError(
                f"语音模型访问被拒绝（HTTP 403），可能是无模型权限、额度受限或被网关拦截：{detail}",
                public_message="语音模型访问被拒绝，请联系管理员检查模型权限、额度或网关配置",
            )
        if response.status_code == 404:
            endpoint_label = (
                "/chat/completions"
                if target.protocol == STT_PROTOCOL_CHAT_INPUT_AUDIO
                else "/audio/transcriptions"
            )
            raise STTMisconfiguredError(
                f"上游接口不支持 {endpoint_label} 或模型不存在：{detail}",
                public_message="上游语音接口不可用或模型不存在，请联系管理员检查语音模型配置",
            )
        if response.status_code == 413:
            raise STTConfigError(
                "音频文件超出上游服务限制，请缩短录音时长",
                status_code=413,
            )
        if response.status_code >= 500:
            raise STTUpstreamError(
                f"语音识别上游服务异常（HTTP {response.status_code}）：{detail}",
                public_message="语音识别上游服务暂时不可用，请稍后重试或联系管理员",
            )
        raise STTUpstreamError(
            f"语音识别服务返回异常（HTTP {response.status_code}）：{detail}",
            public_message="语音识别服务暂时不可用，请稍后重试或联系管理员",
        )

    text = ""
    audio_seconds: Optional[float] = None
    raw_content_type = (response.headers.get("content-type") or "").lower()
    if target.protocol == STT_PROTOCOL_CHAT_INPUT_AUDIO:
        try:
            payload = response.json()
        except Exception as exc:
            raise STTUpstreamError("供应商返回了无法解析的语音识别响应") from exc
        extracted = _extract_chat_completion_text(payload)
        if extracted is None:
            raise STTUpstreamError("供应商未返回有效的语音识别文本")
        text = extracted
        audio_seconds = _extract_audio_seconds(payload)
    elif "application/json" in raw_content_type:
        try:
            payload = response.json()
        except Exception:
            fallback_text = (response.text or "").strip()
            if not fallback_text:
                raise STTUpstreamError("供应商返回了无法解析的语音识别响应")
            text = fallback_text
        else:
            if isinstance(payload, dict):
                if "text" in payload:
                    text = "" if payload["text"] is None else str(payload["text"])
                else:
                    raise STTUpstreamError("供应商未返回有效的 text 字段")
                audio_seconds = _extract_audio_seconds(payload)
            elif isinstance(payload, str):
                text = payload
            else:
                raise STTUpstreamError("供应商返回了无法解析的语音识别结果")
    else:
        # 兼容部分返回纯文本的 OpenAI 网关
        try:
            payload = response.json()
            if isinstance(payload, dict) and "text" in payload:
                text = "" if payload["text"] is None else str(payload["text"])
                audio_seconds = _extract_audio_seconds(payload)
            else:
                text = response.text or ""
        except Exception:
            text = response.text or ""

    elapsed_ms = int((time.perf_counter() - started_at) * 1000)
    return {
        "text": text.strip(),
        "model_id": model_id,
        "duration_ms": elapsed_ms,  # 本次请求耗时（不是音频时长）
        "audio_seconds": audio_seconds,
    }


async def test_stt_connection(
    *,
    provider: Optional[str],
    model_id: str,
    api_key: Optional[str],
    api_base_url: Optional[str],
    custom_headers: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    """发送 300ms 静音 WAV 探测语音识别模型连通性。"""
    wav_bytes = build_silent_wav_bytes(duration_ms=300)
    result = await transcribe_audio_bytes(
        provider=provider,
        model_id=model_id,
        api_key=api_key,
        api_base_url=api_base_url,
        audio_bytes=wav_bytes,
        filename="ping.wav",
        content_type="audio/wav",
        timeout=15.0,
        custom_headers=custom_headers,
    )
    return {
        "status": "success",
        "message": "连接成功",
        "response": f"语音接口连通（静音探测 {result['duration_ms']}ms）",
    }
