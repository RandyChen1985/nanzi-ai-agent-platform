"""语音转文字（STT）服务、模型 Schema 与 V1 音频端点单元测试。"""
from __future__ import annotations

import io
import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.v1.endpoints.audio import router as audio_router
from app.core.orm import get_db_session
from app.core.dependencies import require_api_key
from app.schemas.ai_model import AIModelCreate
from app.services.ai.stt_service import (
    MAX_STT_AUDIO_BYTES,
    ResolvedSTTModel,
    STTConfigError,
    STTMisconfiguredError,
    STTUpstreamError,
    STTUpstreamTimeoutError,
    build_silent_wav_bytes,
    build_stt_request_url,
    resolve_default_stt_model,
    transcribe_audio_bytes,
)
from app.utils.model_providers import normalize_audio_transcriptions_endpoint


def test_normalize_audio_transcriptions_endpoint():
    assert (
        normalize_audio_transcriptions_endpoint("https://api.openai.com/v1")
        == "https://api.openai.com/v1/audio/transcriptions"
    )
    assert (
        normalize_audio_transcriptions_endpoint("https://api.siliconflow.cn/v1/")
        == "https://api.siliconflow.cn/v1/audio/transcriptions"
    )
    assert (
        normalize_audio_transcriptions_endpoint("https://asr.example.com")
        == "https://asr.example.com/v1/audio/transcriptions"
    )
    assert (
        normalize_audio_transcriptions_endpoint("https://asr.example.com/v1/audio/transcriptions")
        == "https://asr.example.com/v1/audio/transcriptions"
    )
    assert normalize_audio_transcriptions_endpoint("") == ""


def test_ai_model_schema_accepts_stt_type():
    payload = AIModelCreate(
        name="SenseVoiceSmall",
        model_id="FunAudioLLM/SenseVoiceSmall",
        provider="siliconflow",
        type="stt",
        api_base_url="https://api.siliconflow.cn/v1",
    )
    assert payload.type == "stt"


def test_build_silent_wav_bytes_produces_valid_wav():
    raw = build_silent_wav_bytes(duration_ms=200, sample_rate=16000)
    with wave.open(io.BytesIO(raw), "rb") as wav_file:
        assert wav_file.getnchannels() == 1
        assert wav_file.getsampwidth() == 2
        assert wav_file.getframerate() == 16000
        assert wav_file.getnframes() == 3200


def test_build_stt_request_url_openai_and_azure():
    url, special = build_stt_request_url(
        provider="siliconflow",
        model_id="FunAudioLLM/SenseVoiceSmall",
        api_base_url="https://api.siliconflow.cn/v1",
    )
    assert url == "https://api.siliconflow.cn/v1/audio/transcriptions"
    assert special == {}

    # 留空 api_base_url 时自动回退供应商预设地址
    preset_url, _ = build_stt_request_url(
        provider="siliconflow",
        model_id="FunAudioLLM/SenseVoiceSmall",
        api_base_url=None,
    )
    assert preset_url == "https://api.siliconflow.cn/v1/audio/transcriptions"

    azure_url, azure_special = build_stt_request_url(
        provider="azure",
        model_id="whisper-prod",
        api_base_url="https://demo.openai.azure.com?api-version=2024-10-21",
    )
    assert azure_url == "https://demo.openai.azure.com/openai/deployments/whisper-prod/audio/transcriptions"
    assert azure_special["api-key"] == "__azure__"
    assert azure_special["x-api-version"] == "2024-10-21"


def test_build_stt_request_url_reports_misconfiguration_as_server_error():
    """模型侧没配好属于**服务端**问题，必须 502 而不是 400。

    裸 `ValueError` 会被 `/audio/transcribe` 兜成 400，于是管理员漏填 Base URL
    会显示成「你这次请求有问题」给正在说话的用户。
    """
    # provider 无默认地址且管理员没填 -> 502，文案指向管理员
    with pytest.raises(STTMisconfiguredError) as exc_info:
        build_stt_request_url(provider="other", model_id="whisper-1", api_base_url=None)
    assert exc_info.value.status_code == 502
    assert "API Base URL" in str(exc_info.value)
    assert "管理员" in str(exc_info.value)

    # 地址格式非法 -> 502
    with pytest.raises(STTMisconfiguredError) as exc_info:
        build_stt_request_url(
            provider="other", model_id="whisper-1", api_base_url="ftp://asr.example.com"
        )
    assert exc_info.value.status_code == 502
    assert "HTTP/HTTPS" in str(exc_info.value)

    # Azure 缺 Endpoint -> 502（底层 azure_openai_request_config 抛的是裸 ValueError）
    with pytest.raises(STTMisconfiguredError) as exc_info:
        build_stt_request_url(provider="azure", model_id="whisper-prod", api_base_url="")
    assert exc_info.value.status_code == 502
    assert "Azure" in str(exc_info.value)

    # 畸形 IPv6 等地址会让 urlsplit 抛裸 ValueError；必须同样归为配置错误
    with pytest.raises(STTMisconfiguredError) as exc_info:
        build_stt_request_url(
            provider="other", model_id="whisper-1", api_base_url="http://[::1"
        )
    assert exc_info.value.status_code == 502
    assert "HTTP/HTTPS" in str(exc_info.value)

    # 仍是 ValueError 子类，模型测活链路的中文透出不受影响
    assert issubclass(STTMisconfiguredError, ValueError)


@pytest.mark.asyncio
async def test_transcribe_audio_bytes_success():
    fake_response = httpx.Response(
        status_code=200,
        json={"text": "  华东区 Q3 营收分析  "},
        headers={"content-type": "application/json"},
    )
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(return_value=fake_response)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    with patch("app.services.ai.stt_service.httpx.AsyncClient", return_value=mock_client):
        result = await transcribe_audio_bytes(
            provider="siliconflow",
            model_id="FunAudioLLM/SenseVoiceSmall",
            api_key="sk-test",
            api_base_url="https://api.siliconflow.cn/v1",
            audio_bytes=b"RIFF....WAVE",
            filename="sample.webm",
            content_type="audio/webm;codecs=opus",
        )

    assert result["text"] == "华东区 Q3 营收分析"
    assert result["model_id"] == "FunAudioLLM/SenseVoiceSmall"
    assert isinstance(result["duration_ms"], int)
    call_kwargs = mock_client.post.call_args.kwargs
    assert call_kwargs["headers"]["Authorization"] == "Bearer sk-test"
    assert call_kwargs["data"]["model"] == "FunAudioLLM/SenseVoiceSmall"
    # 转发上游前应剥离 `;codecs=opus`
    assert call_kwargs["files"]["file"][2] == "audio/webm"


@pytest.mark.asyncio
async def test_transcribe_audio_bytes_reports_upstream_audio_seconds():
    """上游按音频时长计费时回 `usage.seconds`，要单独透出。

    注意它与 `duration_ms` 含义不同：后者是本次请求耗时，不能拿来当音频时长，
    否则计费口径与本地测量会混在一起。
    """

    def _client(payload: dict) -> AsyncMock:
        response = httpx.Response(
            status_code=200,
            json=payload,
            headers={"content-type": "application/json"},
        )
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=response)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)
        return mock_client

    with patch(
        "app.services.ai.stt_service.httpx.AsyncClient",
        return_value=_client({"text": "嗯。", "usage": {"type": "duration", "seconds": 12.5}}),
    ):
        result = await transcribe_audio_bytes(
            provider="other",
            model_id="qwen3-asr-1.7b",
            api_key="sk-test",
            api_base_url="https://ds-api.yovole.com/v1",
            audio_bytes=b"RIFF....WAVE",
        )
    assert result["audio_seconds"] == 12.5
    assert isinstance(result["duration_ms"], int)

    # 上游不回 usage 时为 None（不要用本地耗时冒充音频时长）
    with patch(
        "app.services.ai.stt_service.httpx.AsyncClient",
        return_value=_client({"text": "嗯。"}),
    ):
        result_without_usage = await transcribe_audio_bytes(
            provider="other",
            model_id="qwen3-asr-1.7b",
            api_key="sk-test",
            api_base_url="https://ds-api.yovole.com/v1",
            audio_bytes=b"RIFF....WAVE",
        )
    assert result_without_usage["audio_seconds"] is None


def test_v1_audio_endpoints_are_whitelisted_for_authenticated_users():
    from app.core.v1_api_access import is_v1_api_whitelisted

    assert is_v1_api_whitelisted("/api/v1/audio/status") is True
    assert is_v1_api_whitelisted("/api/v1/audio/transcribe") is True
    assert is_v1_api_whitelisted("/api/v1/audio/other") is False


@pytest.mark.asyncio
async def test_resolve_default_stt_model_runs_real_lazy_imports():
    """必须真跑一遍 `resolve_default_stt_model`，不能只 mock 它。

    该函数内部用局部 import 取 `ConfigService` / `AIModel` / `decrypt_model_api_key`。
    曾经这里写成 `from app.utils.model_secret import decrypt_model_api_key`——这个模块
    根本不存在，于是 `GET /api/v1/audio/status` 必然 500，前端 catch 后静默把
    `voiceEnabled` 置 false，聊天输入框的麦克风**永远不出现**；而所有端点级用例都
    mock 掉了这个函数，测试全绿也发现不了。这条用例专门走真实函数体，钉住导入路径。
    """
    row = SimpleNamespace(
        id="m-stt",
        name="qwen3-asr-1.7b",
        model_id="qwen3-asr-1.7b",
        provider="other",
        api_base_url="https://ds-api.yovole.com/v1",
        api_key=None,  # 无密钥即可，避免测试依赖 ENCRYPTION_KEY
    )
    session = MagicMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = [row]
    session.execute = AsyncMock(return_value=result)

    with patch(
        "app.services.config_service.ConfigService.get",
        new=AsyncMock(return_value="qwen3-asr-1.7b"),
    ):
        resolved = await resolve_default_stt_model(session=session)

    assert resolved is not None
    assert resolved.model_id == "qwen3-asr-1.7b"
    assert resolved.provider == "other"
    assert resolved.api_base_url == "https://ds-api.yovole.com/v1"
    assert resolved.api_key is None


@pytest.mark.asyncio
async def test_resolve_default_stt_model_returns_none_without_config():
    """未配置默认语音模型时返回 None（前端据此隐藏麦克风），且不查库。"""
    session = MagicMock()
    session.execute = AsyncMock()

    with patch(
        "app.services.config_service.ConfigService.get",
        new=AsyncMock(return_value=""),
    ):
        assert await resolve_default_stt_model(session=session) is None
    session.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_transcribe_audio_bytes_rejects_empty_and_oversize():
    with pytest.raises(ValueError, match="为空"):
        await transcribe_audio_bytes(
            provider="openai",
            model_id="whisper-1",
            api_key="sk-test",
            api_base_url="https://api.openai.com/v1",
            audio_bytes=b"",
        )

    with pytest.raises(ValueError, match="25MB"):
        await transcribe_audio_bytes(
            provider="openai",
            model_id="whisper-1",
            api_key="sk-test",
            api_base_url="https://api.openai.com/v1",
            audio_bytes=b"x" * (MAX_STT_AUDIO_BYTES + 1),
        )


def _build_audio_test_app(*, role: str = "user") -> FastAPI:
    app = FastAPI()
    app.include_router(audio_router, prefix="/api/v1/audio")

    async def _fake_db():
        yield MagicMock()

    app.dependency_overrides[get_db_session] = _fake_db
    app.dependency_overrides[require_api_key] = lambda: {
        "user_id": "u-1",
        "username": "alice",
        "role": role,
    }
    return app


@pytest.mark.asyncio
async def test_transcribe_audio_bytes_distinguishes_error_semantics():
    # 1. Azure 缺少 API Key -> 模型侧配置问题，502 而不是用户请求 400
    with pytest.raises(STTMisconfiguredError, match="API Key") as azure_exc:
        await transcribe_audio_bytes(
            provider="azure",
            model_id="whisper-prod",
            api_key="",
            api_base_url="https://demo.openai.azure.com",
            audio_bytes=b"RIFF....WAVE",
        )
    assert azure_exc.value.status_code == 502

    # 2. 上游超时 -> 504
    mock_timeout_client = AsyncMock()
    mock_timeout_client.post = AsyncMock(side_effect=httpx.ReadTimeout("timeout"))
    mock_timeout_client.__aenter__ = AsyncMock(return_value=mock_timeout_client)
    mock_timeout_client.__aexit__ = AsyncMock(return_value=None)
    with patch("app.services.ai.stt_service.httpx.AsyncClient", return_value=mock_timeout_client):
        with pytest.raises(STTUpstreamTimeoutError) as exc_info:
            await transcribe_audio_bytes(
                provider="openai",
                model_id="whisper-1",
                api_key="sk-test",
                api_base_url="https://api.openai.com/v1",
                audio_bytes=b"RIFF....WAVE",
            )
        assert exc_info.value.status_code == 504

    # 3. 401 vs 403 错误语义拆分
    for status_code, expected_phrase in (
        (401, "请检查 API Key"),
        (403, "无模型权限、额度受限或被网关拦截"),
    ):
        resp = httpx.Response(
            status_code=status_code,
            text="upstream forbidden detail",
            headers={"content-type": "text/plain"},
        )
        mock_err_client = AsyncMock()
        mock_err_client.post = AsyncMock(return_value=resp)
        mock_err_client.__aenter__ = AsyncMock(return_value=mock_err_client)
        mock_err_client.__aexit__ = AsyncMock(return_value=None)
        with patch("app.services.ai.stt_service.httpx.AsyncClient", return_value=mock_err_client):
            with pytest.raises(STTUpstreamError, match=expected_phrase) as exc_info:
                await transcribe_audio_bytes(
                    provider="openai",
                    model_id="whisper-1",
                    api_key="sk-test",
                    api_base_url="https://api.openai.com/v1",
                    audio_bytes=b"RIFF....WAVE",
                )
            assert exc_info.value.status_code == 502
            assert "upstream forbidden detail" in str(exc_info.value)

    # 3.1 上游模型/接口不存在属于管理员配置问题 -> 502
    not_found_resp = httpx.Response(
        status_code=404,
        text="model not found",
        headers={"content-type": "text/plain"},
    )
    mock_not_found_client = AsyncMock()
    mock_not_found_client.post = AsyncMock(return_value=not_found_resp)
    mock_not_found_client.__aenter__ = AsyncMock(return_value=mock_not_found_client)
    mock_not_found_client.__aexit__ = AsyncMock(return_value=None)
    with patch(
        "app.services.ai.stt_service.httpx.AsyncClient",
        return_value=mock_not_found_client,
    ):
        with pytest.raises(STTMisconfiguredError) as not_found_exc:
            await transcribe_audio_bytes(
                provider="openai",
                model_id="whisper-1",
                api_key="sk-test",
                api_base_url="https://api.openai.com/v1",
                audio_bytes=b"RIFF....WAVE",
            )
    assert not_found_exc.value.status_code == 502
    assert "model not found" in str(not_found_exc.value)

    # 4. 上游回 application/json 头但响应体是纯文本时优雅回退
    bad_json_resp = httpx.Response(
        status_code=200,
        text="纯文本降级结果",
        headers={"content-type": "application/json"},
    )
    mock_bad_json_client = AsyncMock()
    mock_bad_json_client.post = AsyncMock(return_value=bad_json_resp)
    mock_bad_json_client.__aenter__ = AsyncMock(return_value=mock_bad_json_client)
    mock_bad_json_client.__aexit__ = AsyncMock(return_value=None)
    with patch("app.services.ai.stt_service.httpx.AsyncClient", return_value=mock_bad_json_client):
        res = await transcribe_audio_bytes(
            provider="openai",
            model_id="whisper-1",
            api_key="sk-test",
            api_base_url="https://api.openai.com/v1",
            audio_bytes=b"RIFF....WAVE",
        )
        assert res["text"] == "纯文本降级结果"


@pytest.mark.asyncio
async def test_upstream_error_detail_is_redacted_and_public_message_is_generic():
    """供应商错误体里的密钥不能进异常文本，也不能透给普通用户。"""
    secret = "sk-live-9f3a7c1e5b2d"
    err_resp = httpx.Response(
        status_code=401,
        json={"error": {"message": f"Incorrect API key provided: {secret}"}},
        headers={"content-type": "application/json"},
    )
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(return_value=err_resp)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    with patch("app.services.ai.stt_service.httpx.AsyncClient", return_value=mock_client):
        with pytest.raises(STTUpstreamError) as exc_info:
            await transcribe_audio_bytes(
                provider="openai",
                model_id="whisper-1",
                api_key=secret,
                api_base_url="https://api.openai.com/v1",
                audio_bytes=b"RIFF....WAVE",
            )

    admin_message = str(exc_info.value)
    public_message = exc_info.value.public_message
    assert secret not in admin_message
    assert secret not in public_message
    assert "Incorrect API key" not in public_message
    assert "请联系管理员" in public_message


def test_stt_model_config_issue_detects_missing_key_and_keeps_ollama_usable():
    from app.services.ai.stt_service import stt_model_config_issue

    missing_key = ResolvedSTTModel(
        id="m",
        name="Whisper",
        model_id="whisper-1",
        provider="openai",
        api_base_url="https://api.openai.com/v1",
        api_key=None,
    )
    issue = stt_model_config_issue(missing_key)
    assert issue is not None
    assert "API Key" in issue

    local = ResolvedSTTModel(
        id="ollama",
        name="Local Whisper",
        model_id="whisper",
        provider="ollama",
        api_base_url=None,
        api_key=None,
    )
    assert stt_model_config_issue(local) is None


def test_stt_model_config_issue_reports_malformed_url_as_issue():
    from app.services.ai.stt_service import stt_model_config_issue

    model = ResolvedSTTModel(
        id="m",
        name="Broken",
        model_id="whisper-1",
        provider="other",
        api_base_url="http://[::1",
        api_key="sk-test",
    )
    issue = stt_model_config_issue(model)
    assert issue is not None
    assert "HTTP/HTTPS" in issue


@pytest.mark.asyncio
async def test_resolve_default_stt_model_prefers_exact_model_id_over_name_match():
    from app.services.ai.stt_service import resolve_default_stt_model
    from app.services.config_service import ConfigService

    class _Result:
        def __init__(self, models):
            self._models = models

        def scalars(self):
            return self

        def all(self):
            return self._models

        def scalar_one_or_none(self):
            return self._models[0] if self._models else None

    class _Session:
        async def execute(self, stmt):  # noqa: ANN001
            return _Result(
                [
                    SimpleNamespace(
                        id="m-name",
                        name="configured",
                        model_id="wheel",
                        provider="other",
                        api_base_url=None,
                        api_key=None,
                    ),
                    SimpleNamespace(
                        id="m-id",
                        name="Display",
                        model_id="configured",
                        provider="other",
                        api_base_url=None,
                        api_key=None,
                    ),
                ]
            )

    with patch.object(ConfigService, "get", new=AsyncMock(return_value="configured")):
        resolved = await resolve_default_stt_model(session=_Session())

    assert resolved is not None
    assert resolved.id == "m-id"


@pytest.mark.asyncio
async def test_audio_status_and_transcribe_endpoints():
    app = _build_audio_test_app()
    resolved = ResolvedSTTModel(
        id="m-stt",
        name="SenseVoiceSmall",
        model_id="FunAudioLLM/SenseVoiceSmall",
        provider="siliconflow",
        api_base_url="https://api.siliconflow.cn/v1",
        api_key="sk-secret",
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with (
            patch("app.api.v1.endpoints.audio.hit_rate_limit", new=AsyncMock(return_value=False)),
            patch("app.api.v1.endpoints.audio.resolve_default_stt_model", new=AsyncMock(return_value=None)),
            patch("app.api.v1.endpoints.audio.ConfigService.get", new=AsyncMock(return_value="")),
        ):
            resp_off = await client.get("/api/v1/audio/status")
            assert resp_off.status_code == 200
            assert resp_off.json() == {"enabled": False, "model_name": None}

            resp_unconfigured = await client.post(
                "/api/v1/audio/transcribe",
                files={"file": ("voice.webm", b"fake-audio-data", "audio/webm")},
            )
            assert resp_unconfigured.status_code == 400
            assert "默认语音模型" in resp_unconfigured.json()["detail"]

        with (
            patch("app.api.v1.endpoints.audio.hit_rate_limit", new=AsyncMock(return_value=False)),
            patch("app.api.v1.endpoints.audio.resolve_default_stt_model", new=AsyncMock(return_value=resolved)),
            patch(
                "app.api.v1.endpoints.audio.transcribe_audio_bytes",
                new=AsyncMock(return_value={"text": "帮我查上月销售", "model_id": resolved.model_id, "duration_ms": 120}),
            ),
        ):
            resp_on = await client.get("/api/v1/audio/status")
            assert resp_on.status_code == 200
            assert resp_on.json() == {"enabled": True, "model_name": "SenseVoiceSmall"}

            resp_ok = await client.post(
                "/api/v1/audio/transcribe",
                files={"file": ("voice.webm", b"fake-audio-data", "audio/webm")},
            )
            assert resp_ok.status_code == 200
            assert resp_ok.json()["text"] == "帮我查上月销售"

            # 扩展名不对 -> 拒绝
            resp_bad_ext = await client.post(
                "/api/v1/audio/transcribe",
                files={"file": ("evil.exe", b"mz...", "application/octet-stream")},
            )
            assert resp_bad_ext.status_code == 400
            assert "不支持的音频格式" in resp_bad_ext.json()["detail"]

            # 伪装扩展名 + 明确非音频 MIME -> 拒绝
            resp_spoof_mime = await client.post(
                "/api/v1/audio/transcribe",
                files={"file": ("fake.mp3", b"<html>hi</html>", "text/html")},
            )
            assert resp_spoof_mime.status_code == 400
            assert "不支持的音频格式" in resp_spoof_mime.json()["detail"]

        # 上游超时应透出 504 而非 400
        with (
            patch("app.api.v1.endpoints.audio.hit_rate_limit", new=AsyncMock(return_value=False)),
            patch("app.api.v1.endpoints.audio.resolve_default_stt_model", new=AsyncMock(return_value=resolved)),
            patch(
                "app.api.v1.endpoints.audio.transcribe_audio_bytes",
                new=AsyncMock(side_effect=STTUpstreamTimeoutError("语音识别请求超时")),
            ),
        ):
            resp_504 = await client.post(
                "/api/v1/audio/transcribe",
                files={"file": ("voice.webm", b"fake-audio-data", "audio/webm")},
            )
            assert resp_504.status_code == 504

        # 模型侧配置缺失应透出 502（服务端问题），不能显示成用户请求错误
        with (
            patch("app.api.v1.endpoints.audio.hit_rate_limit", new=AsyncMock(return_value=False)),
            patch("app.api.v1.endpoints.audio.resolve_default_stt_model", new=AsyncMock(return_value=resolved)),
            patch(
                "app.api.v1.endpoints.audio.transcribe_audio_bytes",
                new=AsyncMock(side_effect=STTMisconfiguredError("语音模型缺少 API Base URL，请联系管理员补齐")),
            ),
        ):
            resp_502 = await client.post(
                "/api/v1/audio/transcribe",
                files={"file": ("voice.webm", b"fake-audio-data", "audio/webm")},
            )
            assert resp_502.status_code == 502
            assert "管理员" in resp_502.json()["detail"]

        # 上游错误明细只留在日志/管理员文案，透给普通用户的是通用 public_message
        with (
            patch("app.api.v1.endpoints.audio.hit_rate_limit", new=AsyncMock(return_value=False)),
            patch("app.api.v1.endpoints.audio.resolve_default_stt_model", new=AsyncMock(return_value=resolved)),
            patch(
                "app.api.v1.endpoints.audio.transcribe_audio_bytes",
                new=AsyncMock(
                    side_effect=STTUpstreamError(
                        "Incorrect API key provided: sk-secret",
                        public_message="语音模型鉴权失败，请联系管理员检查语音模型配置",
                    )
                ),
            ),
        ):
            resp_upstream = await client.post(
                "/api/v1/audio/transcribe",
                files={"file": ("voice.webm", b"fake-audio-data", "audio/webm")},
            )
            assert resp_upstream.status_code == 502
            detail = resp_upstream.json()["detail"]
            assert "sk-secret" not in detail
            assert "Incorrect API key" not in detail
            assert "管理员" in detail

        # 触发限流应返回 429
        with patch("app.api.v1.endpoints.audio.hit_rate_limit", new=AsyncMock(return_value=True)):
            resp_429 = await client.post(
                "/api/v1/audio/transcribe",
                files={"file": ("voice.webm", b"fake-audio-data", "audio/webm")},
            )
            assert resp_429.status_code == 429


@pytest.mark.asyncio
async def test_audio_status_reports_unavailable_model_config():
    resolved = ResolvedSTTModel(
        id="m-stt",
        name="Whisper",
        model_id="whisper-1",
        provider="openai",
        api_base_url="https://api.openai.com/v1",
        api_key=None,
    )
    # 管理员可以看到具体配置原因，方便排障
    admin_app = _build_audio_test_app(role="admin")
    async with AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://test") as client:
        with patch(
            "app.api.v1.endpoints.audio.resolve_default_stt_model",
            new=AsyncMock(return_value=resolved),
        ):
            response = await client.get("/api/v1/audio/status")
    assert response.status_code == 200
    data = response.json()
    assert data["enabled"] is False
    assert "API Key" in data["reason"]

    # 普通聊天用户只收到 enabled=False，不暴露后台模型配置报错条
    user_app = _build_audio_test_app(role="user")
    async with AsyncClient(transport=ASGITransport(app=user_app), base_url="http://test") as client:
        with patch(
            "app.api.v1.endpoints.audio.resolve_default_stt_model",
            new=AsyncMock(return_value=resolved),
        ):
            user_resp = await client.get("/api/v1/audio/status")
    assert user_resp.status_code == 200
    assert user_resp.json() == {"enabled": False, "model_name": None}


@pytest.mark.asyncio
async def test_audio_status_reports_reason_when_configured_model_missing():
    admin_app = _build_audio_test_app(role="admin")
    async with AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://test") as client:
        with (
            patch(
                "app.api.v1.endpoints.audio.resolve_default_stt_model",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.api.v1.endpoints.audio.ConfigService.get",
                new=AsyncMock(return_value="deleted-model"),
            ),
        ):
            response = await client.get("/api/v1/audio/status")
    assert response.status_code == 200
    data = response.json()
    assert data["enabled"] is False
    assert "未找到或已停用" in data["reason"]

    # 普通用户不会看到管理员配置报错
    user_app = _build_audio_test_app(role="user")
    async with AsyncClient(transport=ASGITransport(app=user_app), base_url="http://test") as client:
        with (
            patch(
                "app.api.v1.endpoints.audio.resolve_default_stt_model",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.api.v1.endpoints.audio.ConfigService.get",
                new=AsyncMock(return_value="deleted-model"),
            ),
        ):
            user_resp = await client.get("/api/v1/audio/status")
    assert user_resp.status_code == 200
    assert user_resp.json() == {"enabled": False, "model_name": None}


@pytest.mark.asyncio
async def test_audio_transcribe_rejects_unavailable_model_config():
    app = _build_audio_test_app()
    resolved = ResolvedSTTModel(
        id="m-stt",
        name="Whisper",
        model_id="whisper-1",
        provider="openai",
        api_base_url="https://api.openai.com/v1",
        api_key=None,
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with (
            patch("app.api.v1.endpoints.audio.hit_rate_limit", new=AsyncMock(return_value=False)),
            patch(
                "app.api.v1.endpoints.audio.resolve_default_stt_model",
                new=AsyncMock(return_value=resolved),
            ),
        ):
            response = await client.post(
                "/api/v1/audio/transcribe",
                files={"file": ("voice.webm", b"fake-audio-data", "audio/webm")},
            )
    assert response.status_code == 502
    assert "API Key" in response.json()["detail"]


@pytest.mark.asyncio
async def test_audio_transcribe_validates_file_before_model_config_issue():
    """配置错误不应掩盖明显的客户端非法上传。"""
    app = _build_audio_test_app()
    resolved = ResolvedSTTModel(
        id="m-stt",
        name="Whisper",
        model_id="whisper-1",
        provider="openai",
        api_base_url="https://api.openai.com/v1",
        api_key=None,
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with (
            patch("app.api.v1.endpoints.audio.hit_rate_limit", new=AsyncMock(return_value=False)),
            patch(
                "app.api.v1.endpoints.audio.resolve_default_stt_model",
                new=AsyncMock(return_value=resolved),
            ),
        ):
            response = await client.post(
                "/api/v1/audio/transcribe",
                files={"file": ("evil.exe", b"mz...", "application/octet-stream")},
            )
    assert response.status_code == 400
    assert "不支持的音频格式" in response.json()["detail"]


@pytest.mark.asyncio
async def test_audio_transcribe_rejects_unconfigured_model_before_reading_body():
    """平台未启用默认语音模型时，应在校验完文件格式后立即拒绝，不必把 25MB 音频读入内存，且不占用 request-scope DB。"""
    import inspect
    from fastapi import HTTPException
    from app.api.v1.endpoints.audio import transcribe_audio

    # 长达 60s 的上游 HTTP 请求期间不能持有 request-scope DB Session
    assert "db" not in inspect.signature(transcribe_audio).parameters

    fake_file = MagicMock()
    fake_file.filename = "voice.webm"
    fake_file.content_type = "audio/webm"
    fake_file.read = AsyncMock(side_effect=AssertionError("不应在模型未配置时读取音频体"))

    with (
        patch("app.api.v1.endpoints.audio.hit_rate_limit", new=AsyncMock(return_value=False)),
        patch("app.api.v1.endpoints.audio.resolve_default_stt_model", new=AsyncMock(return_value=None)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await transcribe_audio(
                file=fake_file,
                language=None,
                prompt=None,
                user_info={"user_id": "u-1", "username": "alice"},
            )
    assert exc_info.value.status_code == 400
    fake_file.read.assert_not_awaited()


@pytest.mark.asyncio
async def test_audio_transcribe_rejects_blank_mime_or_blank_filename_bypass():
    """空 MIME + 无扩展名、空文件名 + octet-stream 不得被默认值绕过格式校验。"""
    from fastapi import HTTPException
    from app.api.v1.endpoints.audio import transcribe_audio

    for raw_name, raw_ct in [("payload", ""), ("", "application/octet-stream")]:
        fake_file = MagicMock()
        fake_file.filename = raw_name
        fake_file.content_type = raw_ct
        fake_file.read = AsyncMock(side_effect=AssertionError("非法格式不应读取音频体"))
        with patch("app.api.v1.endpoints.audio.hit_rate_limit", new=AsyncMock(return_value=False)):
            with pytest.raises(HTTPException) as exc_info:
                await transcribe_audio(
                    file=fake_file,
                    language=None,
                    prompt=None,
                    user_info={"user_id": "u-1", "username": "alice"},
                )
        assert exc_info.value.status_code == 400
        assert "不支持的音频格式" in str(exc_info.value.detail)


@pytest.mark.asyncio
async def test_transcribe_audio_bytes_rejects_3xx_redirect_as_upstream_error():
    """follow_redirects=False 下收到 3xx（如 HTTP→HTTPS 或 SSO 302）必须报错，不能把响应体当成 200 转写结果。"""
    redirect_resp = httpx.Response(
        302,
        headers={"location": "https://sso.internal/login?api_key=sk-secret-redirect"},
        text="<html>Moved</html>",
    )

    class _FakeClient:
        def __init__(self, **kwargs):  # noqa: ANN003
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):  # noqa: ANN001
            return False

        async def post(self, *args, **kwargs):  # noqa: ANN002, ANN003
            return redirect_resp

    with patch("app.services.ai.stt_service.httpx.AsyncClient", _FakeClient):
        with pytest.raises(STTUpstreamError) as exc_info:
            await transcribe_audio_bytes(
                provider="openai",
                model_id="whisper-1",
                api_key="sk-secret-redirect",
                api_base_url="http://gateway.example.com/v1",
                audio_bytes=b"fake-audio",
            )
    assert exc_info.value.status_code == 502
    assert "重定向" in str(exc_info.value)
    assert "sk-secret-redirect" not in str(exc_info.value)
    assert "请联系管理员" in exc_info.value.public_message


def test_azure_stt_endpoint_requires_http_scheme_and_query_endpoint_not_duplicated():
    """Azure 缺协议头的 Endpoint 必须被配置校验拦截；带 query 的完整端点不得重复拼接路径。"""
    from app.services.ai.stt_service import stt_model_config_issue
    from app.utils.model_providers import normalize_audio_transcriptions_endpoint

    azure_missing_scheme = ResolvedSTTModel(
        id="m-az",
        name="Azure Whisper",
        model_id="whisper-prod",
        provider="azure",
        api_base_url="my-res.openai.azure.com",
        api_key="az-key",
    )
    issue = stt_model_config_issue(azure_missing_scheme)
    assert issue is not None
    assert "HTTP/HTTPS" in issue

    normalized = normalize_audio_transcriptions_endpoint(
        "https://gw.example.com/v1/audio/transcriptions?route=whisper"
    )
    assert normalized == "https://gw.example.com/v1/audio/transcriptions?route=whisper"


def test_stt_protocol_auto_resolution_by_provider():
    """协议按供应商静默选择：百炼/火山走聊天补全，其余走标准转写，Kimi 不支持。"""
    from app.services.ai.stt_service import build_stt_target, resolve_stt_protocol

    assert resolve_stt_protocol("dashscope") == "chat_input_audio"
    assert resolve_stt_protocol("volcengine") == "chat_input_audio"
    assert resolve_stt_protocol("volces") == "chat_input_audio"
    assert resolve_stt_protocol("siliconflow") == "transcriptions"
    assert resolve_stt_protocol("zhipu") == "transcriptions"
    assert resolve_stt_protocol("openai") == "transcriptions"
    assert resolve_stt_protocol("kimi") == "unsupported"
    assert resolve_stt_protocol("deepseek") == "unsupported"

    dashscope = build_stt_target(
        provider="dashscope",
        model_id="qwen3-asr-flash",
        api_base_url=None,
    )
    assert dashscope.protocol == "chat_input_audio"
    assert dashscope.url == (
        "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
    )

    volcengine = build_stt_target(
        provider="volcengine",
        model_id="doubao-seed-2-1-lite-260915",
        api_base_url=None,
    )
    assert volcengine.protocol == "chat_input_audio"
    assert volcengine.url == (
        "https://ark.cn-beijing.volces.com/api/v3/chat/completions"
    )


def test_stt_model_config_issue_rejects_kimi_and_accepts_chat_providers():
    from app.services.ai.stt_service import stt_model_config_issue

    kimi = ResolvedSTTModel(
        id="k",
        name="Kimi",
        model_id="kimi-k2",
        provider="kimi",
        api_base_url="https://api.moonshot.cn/v1",
        api_key="sk-test",
    )
    kimi_issue = stt_model_config_issue(kimi)
    assert kimi_issue is not None
    assert "不支持" in kimi_issue

    dashscope = ResolvedSTTModel(
        id="d",
        name="Qwen3-ASR",
        model_id="qwen3-asr-flash",
        provider="dashscope",
        api_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        api_key="sk-test",
    )
    assert stt_model_config_issue(dashscope) is None

    volcengine = ResolvedSTTModel(
        id="v",
        name="Doubao Audio",
        model_id="doubao-seed-2-1-lite-260915",
        provider="volcengine",
        api_base_url="https://ark.cn-beijing.volces.com/api/v3",
        api_key="sk-test",
    )
    assert stt_model_config_issue(volcengine) is None


@pytest.mark.asyncio
async def test_transcribe_audio_bytes_auto_uses_dashscope_chat_input_audio():
    fake_response = httpx.Response(
        status_code=200,
        json={
            "choices": [{"message": {"role": "assistant", "content": "  今天天气不错  "}}],
            "usage": {"seconds": 2.5},
        },
        headers={"content-type": "application/json"},
    )
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(return_value=fake_response)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    with patch("app.services.ai.stt_service.httpx.AsyncClient", return_value=mock_client):
        result = await transcribe_audio_bytes(
            provider="dashscope",
            model_id="qwen3-asr-flash",
            api_key="sk-dash",
            api_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
            audio_bytes=b"RIFF....WAVE",
            filename="sample.wav",
            content_type="audio/wav;codecs=1",
            language="zh",
        )

    assert result["text"] == "今天天气不错"
    assert result["audio_seconds"] == 2.5
    call_args = mock_client.post.call_args
    assert call_args.args[0] == (
        "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
    )
    kwargs = call_args.kwargs
    assert kwargs["headers"]["Authorization"] == "Bearer sk-dash"
    assert "files" not in kwargs and "data" not in kwargs
    payload = kwargs["json"]
    assert payload["model"] == "qwen3-asr-flash"
    assert payload["asr_options"] == {"language": "zh"}
    audio_part = payload["messages"][0]["content"][0]
    assert audio_part["type"] == "input_audio"
    assert audio_part["input_audio"]["data"].startswith("data:audio/wav;base64,")


@pytest.mark.asyncio
async def test_transcribe_audio_bytes_auto_uses_volcengine_input_audio_base64():
    fake_response = httpx.Response(
        status_code=200,
        json={"choices": [{"message": {"role": "assistant", "content": "火山识别结果"}}]},
        headers={"content-type": "application/json"},
    )
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(return_value=fake_response)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    with patch("app.services.ai.stt_service.httpx.AsyncClient", return_value=mock_client):
        result = await transcribe_audio_bytes(
            provider="volcengine",
            model_id="doubao-seed-2-1-lite-260915",
            api_key="sk-volc",
            api_base_url="https://ark.cn-beijing.volces.com/api/v3",
            audio_bytes=b"RIFF....WAVE",
            filename="sample.wav",
            content_type="audio/wav",
        )

    assert result["text"] == "火山识别结果"
    call_args = mock_client.post.call_args
    assert call_args.args[0] == (
        "https://ark.cn-beijing.volces.com/api/v3/chat/completions"
    )
    kwargs = call_args.kwargs
    assert kwargs["headers"]["Authorization"] == "Bearer sk-volc"
    payload = kwargs["json"]
    assert payload["model"] == "doubao-seed-2-1-lite-260915"
    content = payload["messages"][0]["content"]
    assert content[0]["type"] == "input_audio"
    assert content[0]["input_audio"]["format"] == "wav"
    assert content[0]["input_audio"]["data"]
    assert not content[0]["input_audio"]["data"].startswith("data:")
    assert content[1]["type"] == "text"
    assert "识别" in content[1]["text"]


@pytest.mark.asyncio
async def test_test_stt_connection_auto_uses_chat_protocol_for_dashscope():
    from app.services.ai.stt_service import test_stt_connection

    fake_response = httpx.Response(
        status_code=200,
        json={"choices": [{"message": {"role": "assistant", "content": ""}}]},
        headers={"content-type": "application/json"},
    )
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(return_value=fake_response)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    with patch("app.services.ai.stt_service.httpx.AsyncClient", return_value=mock_client):
        result = await test_stt_connection(
            provider="dashscope",
            model_id="qwen3-asr-flash",
            api_key="sk-dash",
            api_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        )

    assert result["status"] == "success"
    assert "语音接口连通" in result["response"]
    kwargs = mock_client.post.call_args.kwargs
    audio_part = kwargs["json"]["messages"][0]["content"][0]
    assert audio_part["input_audio"]["data"].startswith("data:audio/wav;base64,")


@pytest.mark.asyncio
async def test_chat_stt_404_reports_chat_completions_endpoint():
    mock_response = httpx.Response(
        status_code=404,
        json={"error": {"message": "model not found"}},
        headers={"content-type": "application/json"},
    )
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(return_value=mock_response)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    with patch("app.services.ai.stt_service.httpx.AsyncClient", return_value=mock_client):
        with pytest.raises(STTMisconfiguredError) as exc_info:
            await transcribe_audio_bytes(
                provider="dashscope",
                model_id="qwen3-asr-flash",
                api_key="sk-dash",
                api_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
                audio_bytes=b"RIFF....WAVE",
            )

    assert "/chat/completions" in str(exc_info.value)
    assert "/audio/transcriptions" not in str(exc_info.value)


def test_build_stt_chat_completions_url_preserves_query_string():
    from app.services.ai.stt_service import build_stt_chat_completions_url

    assert (
        build_stt_chat_completions_url(
            provider="dashscope",
            api_base_url="https://gw.example.com/compatible-mode/v1?env=prod",
        )
        == "https://gw.example.com/compatible-mode/v1/chat/completions?env=prod"
    )
    assert (
        build_stt_chat_completions_url(
            provider="dashscope",
            api_base_url="https://gw.example.com/compatible-mode/v1/chat/completions?env=prod",
        )
        == "https://gw.example.com/compatible-mode/v1/chat/completions?env=prod"
    )
    assert (
        build_stt_chat_completions_url(
            provider="dashscope",
            api_base_url="https://gw.example.com/compatible-mode/v1?redirect=https://a/",
        )
        == "https://gw.example.com/compatible-mode/v1/chat/completions?redirect=https://a/"
    )


@pytest.mark.asyncio
async def test_chat_stt_rejects_non_json_200_html_response():
    """Chat Completions 返回 200 HTML（如网关/SSO 拦截页）必须报错，不得当作识别成功文本。"""
    fake_html = httpx.Response(
        status_code=200,
        text="<html><body>Login required</body></html>",
        headers={"content-type": "text/html; charset=utf-8"},
    )
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(return_value=fake_html)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    with patch("app.services.ai.stt_service.httpx.AsyncClient", return_value=mock_client):
        with pytest.raises(STTUpstreamError) as exc_info:
            await transcribe_audio_bytes(
                provider="dashscope",
                model_id="qwen3-asr-flash",
                api_key="sk-dash",
                api_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
                audio_bytes=b"RIFF....WAVE",
            )

    assert "无法解析" in str(exc_info.value)


@pytest.mark.asyncio
async def test_chat_stt_normalizes_mime_and_forwards_prompt_and_language():
    """百炼/火山需归一化非 audio/* MIME（如 video/mp4、octet-stream）并透传 prompt/language。"""
    fake_response = httpx.Response(
        status_code=200,
        json={"choices": [{"message": {"role": "assistant", "content": "转写结果"}}]},
        headers={"content-type": "application/json"},
    )
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(return_value=fake_response)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    with patch("app.services.ai.stt_service.httpx.AsyncClient", return_value=mock_client):
        await transcribe_audio_bytes(
            provider="dashscope",
            model_id="qwen3-asr-flash",
            api_key="sk-dash",
            api_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
            audio_bytes=b"ftypisom",
            filename="clip.mp4",
            content_type="application/octet-stream",
            language="zh",
            prompt="专有名词：南子平台",
        )
        dash_payload = mock_client.post.call_args.kwargs["json"]
        assert dash_payload["messages"][0]["role"] == "system"
        assert "南子平台" in dash_payload["messages"][0]["content"][0]["text"]
        assert dash_payload["messages"][1]["content"][0]["input_audio"]["data"].startswith(
            "data:audio/mp4;base64,"
        )

        await transcribe_audio_bytes(
            provider="volcengine",
            model_id="doubao-seed-2-1-lite-260915",
            api_key="sk-volc",
            api_base_url="https://ark.cn-beijing.volces.com/api/v3",
            audio_bytes=b"OggS...",
            filename="clip.oga",
            content_type="application/ogg",
            language="zh",
            prompt="热词：ChatBI",
        )
        volc_payload = mock_client.post.call_args.kwargs["json"]
        volc_content = volc_payload["messages"][0]["content"]
        assert volc_content[0]["input_audio"]["format"] == "ogg"
        assert "空字符串" in volc_content[1]["text"]
        assert "zh" in volc_content[1]["text"]
        assert "ChatBI" in volc_content[1]["text"]


@pytest.mark.asyncio
async def test_dashscope_stt_rejects_audio_over_10mb():
    from app.services.ai.stt_service import DASHSCOPE_MAX_STT_AUDIO_BYTES

    with pytest.raises(STTConfigError) as exc_info:
        await transcribe_audio_bytes(
            provider="dashscope",
            model_id="qwen3-asr-flash",
            api_key="sk-dash",
            api_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
            audio_bytes=b"\x00" * (DASHSCOPE_MAX_STT_AUDIO_BYTES + 1),
        )

    assert "10MB" in str(exc_info.value)
    assert exc_info.value.status_code == 413


@pytest.mark.asyncio
async def test_chat_stt_handles_null_message_content_as_empty_text():
    """Chat Completions 在静音探测或空人声时返回 content=null，应按空文本成功返回而非报错。"""
    fake_response = httpx.Response(
        status_code=200,
        json={"choices": [{"message": {"role": "assistant", "content": None}}]},
        headers={"content-type": "application/json"},
    )
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(return_value=fake_response)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    with patch("app.services.ai.stt_service.httpx.AsyncClient", return_value=mock_client):
        result = await transcribe_audio_bytes(
            provider="dashscope",
            model_id="qwen3-asr-flash",
            api_key="sk-dash",
            api_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
            audio_bytes=b"RIFF....WAVE",
        )

    assert result["text"] == ""


@pytest.mark.asyncio
async def test_stt_upstream_413_preserves_413_status_code():
    fake_413 = httpx.Response(
        status_code=413,
        json={"error": {"message": "Payload too large"}},
        headers={"content-type": "application/json"},
    )
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(return_value=fake_413)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    with patch("app.services.ai.stt_service.httpx.AsyncClient", return_value=mock_client):
        with pytest.raises(STTConfigError) as exc_info:
            await transcribe_audio_bytes(
                provider="openai",
                model_id="whisper-1",
                api_key="sk-test",
                api_base_url="https://api.openai.com/v1",
                audio_bytes=b"RIFF....WAVE",
            )

    assert exc_info.value.status_code == 413


@pytest.mark.asyncio
async def test_stt_strips_whitespace_api_key_before_setting_auth_header():
    """带首尾空白或仅空白的 api_key 不得拼出脏 Authorization 头。"""
    fake_ok = httpx.Response(
        status_code=200,
        json={"text": "ok"},
        headers={"content-type": "application/json"},
    )
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(return_value=fake_ok)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    with patch("app.services.ai.stt_service.httpx.AsyncClient", return_value=mock_client):
        await transcribe_audio_bytes(
            provider="openai",
            model_id="whisper-1",
            api_key="  sk-trimmed \n",
            api_base_url="https://api.openai.com/v1",
            audio_bytes=b"RIFF....WAVE",
        )
        assert mock_client.post.call_args.kwargs["headers"]["Authorization"] == "Bearer sk-trimmed"

        await transcribe_audio_bytes(
            provider="ollama",
            model_id="whisper",
            api_key="   ",
            api_base_url="http://localhost:11434/v1",
            audio_bytes=b"RIFF....WAVE",
        )
        assert "Authorization" not in mock_client.post.call_args.kwargs["headers"]
