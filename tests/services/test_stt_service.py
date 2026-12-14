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
    session.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=row)))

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


def _build_audio_test_app() -> FastAPI:
    app = FastAPI()
    app.include_router(audio_router, prefix="/api/v1/audio")

    async def _fake_db():
        yield MagicMock()

    app.dependency_overrides[get_db_session] = _fake_db
    app.dependency_overrides[require_api_key] = lambda: {"user_id": "u-1", "username": "alice"}
    return app


@pytest.mark.asyncio
async def test_transcribe_audio_bytes_distinguishes_error_semantics():
    # 1. Azure 缺少 API Key -> 400 配置错误
    with pytest.raises(STTConfigError, match="API Key"):
        await transcribe_audio_bytes(
            provider="azure",
            model_id="whisper-prod",
            api_key="",
            api_base_url="https://demo.openai.azure.com",
            audio_bytes=b"RIFF....WAVE",
        )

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

        # 触发限流应返回 429
        with patch("app.api.v1.endpoints.audio.hit_rate_limit", new=AsyncMock(return_value=True)):
            resp_429 = await client.post(
                "/api/v1/audio/transcribe",
                files={"file": ("voice.webm", b"fake-audio-data", "audio/webm")},
            )
            assert resp_429.status_code == 429
