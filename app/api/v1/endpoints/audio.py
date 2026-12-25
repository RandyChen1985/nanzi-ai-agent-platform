"""V1 语音转文字（STT）能力探测与转写代理端点。"""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_api_key
from app.core.orm import get_db_session
from app.core.rate_limit import hit_rate_limit
from app.services.config_service import ConfigService
from app.services.ai.stt_service import (
    ALLOWED_AUDIO_EXTENSIONS,
    MAX_STT_AUDIO_BYTES,
    STT_CONFIG_KEY,
    STTError,
    resolve_default_stt_model,
    stt_model_config_issue,
    transcribe_audio_bytes,
)

logger = logging.getLogger(__name__)

router = APIRouter()

STT_TRANSCRIBE_RATE_LIMIT_PER_MINUTE = 20

_AUDIO_CONTAINER_MIMES = frozenset({
    "video/webm",
    "video/mp4",
    "application/ogg",
})


def _is_supported_audio_upload(filename: str, content_type: str) -> bool:
    """校验音频扩展名与 MIME：拒绝带明确非音频 MIME 的伪装文件；
    通用 application/octet-stream 或空 MIME 仅当扩展名在白名单时放行。
    """
    ext = os.path.splitext((filename or "").strip().lower())[1]
    ext_ok = bool(ext and ext in ALLOWED_AUDIO_EXTENSIONS)

    normalized_ct = (content_type or "").split(";")[0].strip().lower()
    mime_is_audio = (
        normalized_ct.startswith("audio/")
        or normalized_ct in _AUDIO_CONTAINER_MIMES
    )
    mime_is_generic = normalized_ct in ("", "application/octet-stream")

    if mime_is_audio:
        return ext_ok or not ext
    if mime_is_generic:
        return ext_ok
    return False


@router.get("/status")
async def get_audio_stt_status(
    db: AsyncSession = Depends(get_db_session),
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """返回当前平台是否已启用默认语音转文字模型（供聊天输入框控制麦克风显隐）。"""
    is_admin = str(user_info.get("role") or "").strip().lower() == "admin"
    resolved = await resolve_default_stt_model(
        session=db,
        user_info=user_info,
        resolve_secrets=False,
    )
    if resolved is None:
        if is_admin:
            configured_name = str(await ConfigService.get(STT_CONFIG_KEY, "") or "").strip()
            if configured_name:
                return {
                    "enabled": False,
                    "model_name": None,
                    "reason": "默认语音模型未找到或已停用，请检查模型管理配置",
                }
        return {"enabled": False, "model_name": None}
    issue = stt_model_config_issue(resolved)
    if issue:
        if is_admin:
            return {"enabled": False, "model_name": resolved.name, "reason": issue}
        return {"enabled": False, "model_name": None}
    return {"enabled": True, "model_name": resolved.name}


@router.post("/transcribe")
async def transcribe_audio(
    file: UploadFile = File(...),
    language: Optional[str] = Form(default=None),
    prompt: Optional[str] = Form(default=None),
    user_info: Dict[str, Any] = Depends(require_api_key),
):
    """使用系统默认语音模型将上传音频转写为文字。"""
    user_key = str(
        user_info.get("user_id")
        or user_info.get("user_name")
        or user_info.get("username")
        or "anonymous"
    )
    if await hit_rate_limit(
        f"stt:transcribe:{user_key}", STT_TRANSCRIBE_RATE_LIMIT_PER_MINUTE
    ):
        raise HTTPException(
            status_code=429,
            detail="语音转文字请求过于频繁，请稍后再试",
        )

    raw_filename = (file.filename or "").strip()
    raw_content_type = (file.content_type or "").strip()
    if not _is_supported_audio_upload(raw_filename, raw_content_type):
        display_name = raw_filename or "未命名文件"
        raise HTTPException(
            status_code=400,
            detail=f"不支持的音频格式（{display_name}），请使用 webm / wav / mp3 / m4a / ogg 等常见音频格式",
        )
    filename = raw_filename or "recording.webm"
    content_type = raw_content_type or "audio/webm"

    # 先做零成本的文件格式校验（明显的非法上传不应被配置错误掩盖），
    # 再校验模型配置，避免平台未启用语音或配置不可用时先把最大 25MB 音频读入内存；
    # 同时不注入 request-scope db，避免长达 60s 的上游 HTTP 请求期间持续占用数据库连接与事务。
    resolved = await resolve_default_stt_model(user_info=user_info)
    if resolved is None:
        raise HTTPException(
            status_code=400,
            detail="系统尚未配置或未启用默认语音模型，请联系管理员在系统设置中配置",
        )
    issue = stt_model_config_issue(resolved)
    if issue:
        raise HTTPException(status_code=502, detail=issue)

    # 限制读取上限（多读 1 字节用于精准判定超限）
    audio_bytes = await file.read(MAX_STT_AUDIO_BYTES + 1)
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="录制的音频为空，请重试")
    if len(audio_bytes) > MAX_STT_AUDIO_BYTES:
        raise HTTPException(
            status_code=413,
            detail="音频文件超过 25MB 上限，请缩短录制时长",
        )

    try:
        result = await transcribe_audio_bytes(
            provider=resolved.provider,
            model_id=resolved.model_id,
            api_key=resolved.api_key,
            api_base_url=resolved.api_base_url,
            audio_bytes=audio_bytes,
            filename=filename,
            content_type=content_type,
            language=language,
            prompt=prompt,
            custom_headers=resolved.custom_headers,
        )
    except STTError as exc:
        logger.warning(
            "[audio.transcribe] failed user=%s model=%s status=%d reason=%s",
            user_key,
            resolved.model_id,
            exc.status_code,
            exc,
        )
        raise HTTPException(status_code=exc.status_code, detail=exc.public_message) from exc
    except ValueError as exc:
        logger.warning(
            "[audio.transcribe] invalid user=%s model=%s reason=%s",
            user_key,
            resolved.model_id,
            exc,
        )
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception(
            "[audio.transcribe] unexpected error user=%s model=%s",
            user_info.get("user_id") or user_info.get("username"),
            resolved.model_id,
        )
        raise HTTPException(
            status_code=502,
            detail="语音识别服务暂时不可用，请稍后重试",
        ) from exc

    logger.info(
        "[audio.transcribe] ok user=%s model=%s bytes=%d chars=%d "
        "audio_seconds=%s elapsed_ms=%d",
        user_info.get("user_id") or user_info.get("username"),
        resolved.model_id,
        len(audio_bytes),
        len(result.get("text") or ""),
        result.get("audio_seconds"),
        result.get("duration_ms", 0),
    )
    return result
