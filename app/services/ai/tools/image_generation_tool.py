"""generate_image 内置工具：调 OpenAI 兼容图像模型出图，登记成平台产物。

这里刻意只走 ``POST {API 地址}/chat/completions``（非流式），不走
``/images/generations``：实测目标网关的 ``/images/generations`` 在模型名映射上不自洽
——传配置里的 id 报 ``Model mismatch``，传上游自报的名字报 ``No available channel``，
两条都是死路；而 ``/chat/completions`` 同样接受 ``size`` 参数（``宽x高``）、同样返回
base64 图片，并且在 ``content[0].image_url.url`` 上给出 ``data:image/png;base64,...``。

几个必须记住的实测坑（都已在本模块里处理）：

* ``size`` 只认 ``1664x928`` 这种 ``宽x高``；写成星号 ``1328*1328`` 网关**不报错**，
  直接静默回退成默认尺寸——用户拿到构图不对的图却查不到任何错误。所以尺寸必须在
  平台侧按白名单校验，并把可用值回给模型。
* 流式请求只回 usage 与 ``[DONE]``，没有图片，所以 ``stream`` 恒为 ``false``。
* 40MB 级的 base64 图片不落盘就进不了产物体系，因此这里先解到临时文件再发布。
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import re
import time
import urllib.parse
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app.core.context import get_current_agent_context, get_execution_option
from app.services.ai.tools.generated_file_service import (
    register_artifact,
    resolve_delegation_parent_scope,
)
from app.services.ai.tools.tool_compat import tool
from app.services.config_service import (
    ConfigService,
    resolve_effective_sandbox_policy,
)

logger = logging.getLogger(__name__)

SWITCH_KEY = "image_generation_enabled"

#: 单次最多张数的硬上限。配置项自身也限制了范围，这里是最后一道，避免写入侧被绕过。
MAX_IMAGES_HARD_LIMIT = 4

#: 改图时输入图（用户上传的原图 / 上一轮生成的结果）的体积上限。
#: 依赖里没有 Pillow，做不了重编码压缩，只能设一个保守上限并在超限时给出人话提示：
#: base64 后体积约为原始 1.33 倍，10MB 的图会变成 13MB 请求体，实测 6MB 的图能正常往返。
MAX_SOURCE_IMAGE_BYTES = 10 * 1024 * 1024

#: 改图一次最多两张源图，这里是**合计**上限。
#: 单图 10MB × 2 张 → base64 后约 27MB 请求体，而常见网关的请求体上限是 20MB，
#: 拼出去只会换来一句上游原文报错。合计卡在 12MB，留出 base64 与 JSON 的膨胀余量。
MAX_TOTAL_SOURCE_BYTES = 12 * 1024 * 1024

#: 「测试生成 / 测试改图」把整图编码成 data URL 回给设置页预览，这是几 MB 级的响应体。
#: 超过这个体积就不再回图，只回元信息——否则一个没按尺寸出图的上游能把设置页拖死。
MAX_PREVIEW_DATA_URL_BYTES = 8 * 1024 * 1024

#: 「系统设置 → 测试改图」用的内置样图：256×256，米白背景 + 居中朱红圆（1 KB 的 PNG）。
#:
#: 为什么不读用户文件：这是管理员在配置页点的按钮，没有会话、没有工作区身份，
#: 也不该要求他先去上传一张图。构图选「背景 + 一个明确主体」，是因为换背景最容易
#: 肉眼验收——圆还在、背景变了就是改图真的生效了。
TEST_EDIT_SAMPLE_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAQAAAAEACAIAAADTED8xAAAECklEQVR42u3dMXIiMRRFUTZEQhE6"
    "9NpZDBlVXoCdG1Sy1Ujd/52qG8944B2pO/Gcvh53KbaTj0AASABIAEgASABIAEgASABIAEgASABI"
    "AEgASABIAEgASABIAEgASABIAEgASABIAEgASABIAEgASABIAEgASABIAEgASABIAEgASABIAEgA"
    "SABIAEgASABIAEgASABIAEgASABIAAgAn8LKPi5nHwIAZce9VT5MALIWzwMAEaO/fV5hAKDs7n/2"
    "PR4JABxm+pssfsSDLwiA2bufMPp/YPCVAfDe6S/cfb8EXx8AG09/V7vvlOCrBKD+9DEAwPQxAMD0"
    "MQBgfP0Fpt9m4EsHIGL6GADQu/7C028wAMD0g9bvKgDgnjx9V0E6AOtnIBeA9TOQC8D0OxkAYP0M"
    "AOCxx+MQANbPAADWzwAAnvu9DwBg/QwAYP0MAGD9DABg/QwAYP0MAGD9DAAAAAAAWD8DAFg/AwDM"
    "B2CgMw0A4Ph3CQBg/QwA4OHHgxAAjn+XAACOf5cAAI5/lwAAjn+XAACOf5cAAI5/lwAAjn+XAACO"
    "f5cAAI5/lwAAjn+XAAAAAACA9TMAAAAAAOD116swAI5/lwAAAAAAgOcfT0EAOP5dAgAAAAAAAACQ"
    "CcALgNcAAKzfJQCAeQEAgAAAQABkAPAG7D0YAOt3CQBgWAAAIAAAEAAACAAABAAAAgAAAQCAAABA"
    "AAAgAAoAsH4G3AAMWD8AAAAAgAAAQAAAIAAAEAAACAAABAAAAgAAAQCAAPB7geT3AvnNcHL8AyAA"
    "ABAAAAgA/0OMvAH7P8Lk+AdAAAAgALwGKPAF4EgAXAKOfwAAAAAABjz/ZAJwCTj+AQAAgGAADFg/"
    "AAAAAAADXn8zAbgEHP8AuAQc/8EAXAKOfwBcAo7/YAAuAcc/AC4Bx38wAJeA4x8Al4DjPxiAS8Dx"
    "D4BLwPEfDIAB608H4EHIww8ALgHHfzAABqw/HQAD1g8AAAAEA2DA+tMBMGD96QAYsP50AAxYfzoA"
    "Bqw/HQAD1g/AmYHB9QPAgPUDwID1A+B9wHM/AAxYPwAehzz2AMCA9QPAgPUDcHwDaQx+//MzZ5AL"
    "IPkqMH0AQq8CBz8AoQxMH4A/G6jB4Om/y9cNQH0Gpg9AKAPTByCUgekDMIPB3iS8+iF9fQC8l8Fa"
    "CY2fylcGwGwJczC0fwBfEADrGWzrofPv8qUAsF8JDSGDf4KvAIAiGIweAB4sHoAwJD4EACQAJAAk"
    "ACQAJAAkACQAJAAkACQAJAAkACQAJAAkACQAJAAkACQAJAAkACQAJAAkAASAT0EASABIAEgASABI"
    "AEgASABIAEgASABIAEgASABIAEgASABIAEgASABIAEgASABIAEgASABIy/oGdWyCUZ9GNI0AAAAA"
    "SUVORK5CYII="
)

#: 平台产物下载链接里的 artifact_id 与 token，用于把模型手里的 markdown 链接还原成本地文件。
_ARTIFACT_URL_RE = re.compile(r"/generated-files/([0-9a-f]{32})\?[^\s)]*?token=([^&\s)]+)")

#: 原生 OpenAI 图像接口：``/images/generations``，size/n 是正式参数。
API_FORMAT_OPENAI_IMAGES = "openai_images"
#: 聊天接口：图片作为消息内容返回，一次一张、尺寸格式不严。
API_FORMAT_OPENAI_CHAT = "openai_chat"
API_FORMATS = (API_FORMAT_OPENAI_IMAGES, API_FORMAT_OPENAI_CHAT)

#: 改图专用协议：``/images/edits`` 的两种叫法。
#:
#: 生图协议（``image_api_format``）与改图协议（``image_api_format_edit``）是两件事：
#: 前者决定「从零画」打到哪条端点，后者决定「在原图上改」怎么把图交给上游。两条路
#: 都可以有多个互不兼容的实现，所以必须分开配。
#:
#: * ``openai_images_edits``：OpenAI 官方编辑端点，``multipart/form-data`` 上传图片文件；
#: * ``qwen_images_edits``：通义千问（百炼 qwen-image）兼容格式，JSON 的 ``input.messages``。
API_FORMAT_EDIT_OPENAI_IMAGES = "openai_images_edits"
API_FORMAT_EDIT_QWEN_IMAGES = "qwen_images_edits"
#: 改图协议可选值。默认是聊天格式——升级到本版本不改变任何既有行为。
EDIT_API_FORMATS = (
    API_FORMAT_OPENAI_CHAT,
    API_FORMAT_EDIT_OPENAI_IMAGES,
    API_FORMAT_EDIT_QWEN_IMAGES,
)

DEFAULT_CONFIG: dict[str, str] = {
    SWITCH_KEY: "0",
    "image_api_format": API_FORMAT_OPENAI_IMAGES,
    # 改图协议与改图模型：协议默认沿用聊天格式；模型留空表示跟随生图模型。
    "image_api_format_edit": API_FORMAT_OPENAI_CHAT,
    "image_model_edit": "",
    "image_api_base_url": "",
    "image_api_key": "",
    "image_model": "",
    "image_default_size": "1024x1024",
    "image_allowed_sizes": "1024x1024,1328x1328,1664x928,928x1664,1328x1008",
    "image_timeout_seconds": "120",
    "image_max_images_per_call": "1",
    "image_prompt_prefix": "",
}

#: 配置项 → 面向用户的字段名。缺配置时要指名道姓，别让用户对着「生成失败」猜。
_FIELD_LABELS = {
    "image_api_base_url": "图像模型 API 地址",
    "image_api_key": "图像模型 API 密钥",
    "image_model": "图像模型 id",
}

_DEFAULT_TIMEOUT_SECONDS = 120.0
_MIN_TIMEOUT_SECONDS = 10.0

_SIZE_RE = re.compile(r"^\s*(\d{2,5})\s*[xX*×]\s*(\d{2,5})\s*$")

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


#: JPEG 尺寸解析的扫描窗口。SOF 段必然在头部，扫更多只是浪费。
_JPEG_SCAN_WINDOW_BYTES = 64 * 1024

#: 网关会按上游返回 PNG/JPEG/WEBP，不带 mime 时只能自己嗅探——
#: 猜成 PNG 而实际是 JPEG 会让浏览器按错误类型解码，产物预览直接白块。
_MIME_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF8", "image/gif"),
)


def sniff_image_mime(data: bytes, *, strict: bool = False) -> str:
    """按文件头判断图片格式。

    ``strict=False``（默认）认不出时按 PNG 兜底——网关返回的字节流极少数情况会缺
    文件头，兜底能让出图流程继续走，比直接失败好。

    ``strict=True`` 认不出时返回空串。**读用户给的文件必须用这一档**：兜底成 PNG
    等于把任意文件（比如一个 exe 或一份 pdf）当成图片发给模型，既浪费一次计费调用，
    又把不该外发的内容送了出去。
    """
    for signature, mime in _MIME_SIGNATURES:
        if data.startswith(signature):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "" if strict else "image/png"


def normalize_api_format(raw: Any) -> str:
    """把配置值收敛成两种已知格式之一。

    认不出来就回落 ``openai_images``：它是默认值，也是唯一能让尺寸/张数
    真正生效的协议；回落成聊天格式会静默丢掉尺寸参数，更难察觉。
    """
    value = str(raw or "").strip().lower()
    return value if value in API_FORMATS else API_FORMAT_OPENAI_IMAGES


def normalize_edit_api_format(raw: Any) -> str:
    """把改图协议收敛成三档之一。

    与生图相反，这里认不出来回落到**聊天格式**：它是唯一不依赖额外端点/插件的实现
    （图片就放在 messages 里），也是最保守的默认值。回落成 ``/images/edits`` 会让
    一个填错的值直接变成「每次改图都 404」，而管理员根本不知道是自己填错了。
    """
    value = str(raw or "").strip().lower()
    return value if value in EDIT_API_FORMATS else API_FORMAT_OPENAI_CHAT


def _as_bool_flag(raw: Any) -> bool:
    return str(raw or "").strip().lower() in {"1", "true", "yes", "on"}


def _as_int(raw: Any, default: int, *, minimum: int, maximum: int) -> int:
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def _as_float(raw: Any, default: float, *, minimum: float) -> float:
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return max(minimum, value)


def normalize_size(value: str | None) -> str | None:
    """把用户/模型给的尺寸归一成网关认识的 ``宽x高``。

    星号、大写 X、全角 ×、空格都在这里抹平——网关对非 ``宽x高`` 的写法不报错而是
    静默回退，一旦放过就等于让用户拿到一张尺寸不对的图却查不到原因。
    """
    if value is None:
        return None
    match = _SIZE_RE.match(str(value))
    if not match:
        return None
    return f"{int(match.group(1))}x{int(match.group(2))}"


def parse_allowed_sizes(raw: Any) -> list[str]:
    """解析白名单；顺带把历史可能写进去的星号格式纠正过来。"""
    sizes: list[str] = []
    for chunk in str(raw or "").split(","):
        normalized = normalize_size(chunk)
        if normalized and normalized not in sizes:
            sizes.append(normalized)
    return sizes


def _decode_api_key(raw: Any) -> str:
    """读取密钥。

    直接复用模型注册表那套解密口径（``decrypt_model_api_key``）：密文与历史明文
    两种形态都能读。自己再写一遍等价逻辑，等于埋一份会和加密策略分叉的实现。
    """
    from app.utils.model_credentials import (
        ModelCredentialError,
        decrypt_model_api_key,
    )

    try:
        return decrypt_model_api_key(str(raw or "").strip()) or ""
    except ModelCredentialError as exc:
        logger.warning("[generate_image] 图像模型密钥读取失败: %s", exc)
        # 不再断言「ENCRYPTION_KEY 变更过」：本配置在库里是明文存储，那个原因对它
        # 几乎不成立，而密钥恰好以 Z0FB 开头时还会被误判成密文。
        raise ValueError(
            f"图像模型密钥读取失败（{_error_text(exc)}），请到「系统设置 → 图像生成」重新录入"
        ) from exc


async def load_image_generation_config() -> dict[str, Any]:
    """读取并规范化图像生成配置。

    registry 判断「要不要把这个工具下发给模型」也用它，所以这里是唯一的读入口。
    """
    raw = await ConfigService.get_many(DEFAULT_CONFIG)
    timeout_raw = raw.get("image_timeout_seconds")
    max_images = _as_int(
        raw.get("image_max_images_per_call"),
        1,
        minimum=1,
        maximum=MAX_IMAGES_HARD_LIMIT,
    )
    allowed = parse_allowed_sizes(raw.get("image_allowed_sizes"))
    default_size = normalize_size(raw.get("image_default_size")) or (
        allowed[0] if allowed else "1024x1024"
    )
    if allowed and default_size not in allowed:
        default_size = allowed[0]
    return {
        "enabled": _as_bool_flag(raw.get(SWITCH_KEY)),
        "api_format": normalize_api_format(raw.get("image_api_format")),
        "api_base_url": str(raw.get("image_api_base_url") or "").strip().rstrip("/"),
        "api_key": str(raw.get("image_api_key") or "").strip(),
        "model": str(raw.get("image_model") or "").strip(),
        "default_size": default_size,
        "allowed_sizes": allowed,
        "timeout": _as_float(
            timeout_raw, _DEFAULT_TIMEOUT_SECONDS, minimum=_MIN_TIMEOUT_SECONDS
        ),
        "max_images_per_call": max_images,
        "prompt_prefix": str(raw.get("image_prompt_prefix") or "").strip(),
        # 改图协议与改图模型：模型空串表示「跟随生图模型」，由 resolve_edit_model 回退。
        "edit_api_format": normalize_edit_api_format(raw.get("image_api_format_edit")),
        "edit_model": str(raw.get("image_model_edit") or "").strip(),
    }


def resolve_edit_model(config: dict[str, Any]) -> tuple[str, str]:
    """算出改图实际使用的模型，并说明来源：``("Qwen-Image-2.1-Turbo", "follow"|"custom")``。

    「留空即跟随」是这次配置的显式语义：管理员不给改图单独指定模型时，改图应当跟着
    生图模型走，而不是报「模型为空」。把来源一起交出去，是为了让设置页能显示
    「跟随生图模型」还是「已单独指定」——两者在排查「改了模型怎么没生效」时完全不同。
    """
    custom = str(config.get("edit_model") or "").strip()
    if custom:
        return custom, "custom"
    return str(config.get("model") or "").strip(), "follow"


def _chat_completions_url(base_url: str) -> str:
    """拼出 chat/completions 地址。

    允许管理员只填到 ``/v1``；如果已经贴了完整路径也照样能用，避免二次拼接出
    ``/chat/completions/chat/completions``。
    """
    base = base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def _png_dimensions(data: bytes) -> tuple[int | None, int | None]:
    """从 PNG 头部读宽高。"""
    if len(data) < 24 or not data.startswith(_PNG_SIGNATURE):
        return None, None
    try:
        width = int.from_bytes(data[16:20], "big")
        height = int.from_bytes(data[20:24], "big")
    except (ValueError, IndexError):
        return None, None
    if width <= 0 or height <= 0:
        return None, None
    return width, height


def _jpeg_dimensions(data: bytes) -> tuple[int | None, int | None]:
    """无依赖解析 JPEG SOF 段的宽高。"""
    if len(data) < 4 or not data.startswith(b"\xff\xd8"):
        return None, None
    idx = 2
    # SOF 必然在文件头部附近，所以只扫前 64KB：不设窗口时，一个「首两字节像 JPEG、
    # 后面全是 0」的响应会被逐字节扫到底（20MB 实测 0.75s），而这段是同步跑在
    # 事件循环里的，等于一个坏响应卡住整个 worker。
    length = min(len(data), _JPEG_SCAN_WINDOW_BYTES)
    sof_markers = {
        0xC0, 0xC1, 0xC2, 0xC3,
        0xC5, 0xC6, 0xC7,
        0xC9, 0xCA, 0xCB,
        0xCD, 0xCE, 0xCF,
    }
    while idx + 1 < length:
        if data[idx] != 0xFF:
            idx += 1
            continue
        while idx < length and data[idx] == 0xFF:
            idx += 1
        if idx >= length:
            break
        marker = data[idx]
        idx += 1
        if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        if idx + 2 > length:
            break
        seg_len = int.from_bytes(data[idx : idx + 2], "big")
        if seg_len < 2 or idx + seg_len > length:
            break
        if marker in sof_markers and seg_len >= 7:
            height = int.from_bytes(data[idx + 3 : idx + 5], "big")
            width = int.from_bytes(data[idx + 5 : idx + 7], "big")
            if width > 0 and height > 0:
                return width, height
            return None, None
        idx += seg_len
    return None, None


def _webp_dimensions(data: bytes) -> tuple[int | None, int | None]:
    """无依赖解析 WEBP（VP8 / VP8L / VP8X）头部宽高。"""
    if len(data) < 30 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None, None
    chunk = data[12:16]
    if chunk == b"VP8X" and len(data) >= 30:
        width = 1 + int.from_bytes(data[24:27], "little")
        height = 1 + int.from_bytes(data[27:30], "little")
        return (width, height) if width > 0 and height > 0 else (None, None)
    if chunk == b"VP8L" and len(data) >= 25 and data[20] == 0x2F:
        bits = int.from_bytes(data[21:25], "little")
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
        return (width, height) if width > 0 and height > 0 else (None, None)
    if chunk == b"VP8 " and len(data) >= 30 and data[23:26] == b"\x9d\x01\x2a":
        width = int.from_bytes(data[26:28], "little") & 0x3FFF
        height = int.from_bytes(data[28:30], "little") & 0x3FFF
        return (width, height) if width > 0 and height > 0 else (None, None)
    return None, None


def _image_dimensions(data: bytes) -> tuple[int | None, int | None]:
    """从 PNG / JPEG / WEBP 文件头读取宽高，前端据此算占位比例避免跳版。"""
    for parser in (_png_dimensions, _jpeg_dimensions, _webp_dimensions):
        width, height = parser(data)
        if width and height:
            return width, height
    return None, None


def _parse_data_url(url: str) -> tuple[str, bytes] | None:
    """拆 ``data:image/png;base64,...``，返回 (mime, 字节)。"""
    text = str(url or "").strip()
    if not text.startswith("data:"):
        return None
    header, _, payload = text.partition(",")
    if not payload:
        return None
    mime = "image/png"
    if header.startswith("data:") and ";" in header:
        candidate = header[len("data:"):].split(";", 1)[0].strip()
        if candidate:
            mime = candidate
    try:
        return mime, base64.b64decode(payload, validate=False)
    except (binascii.Error, ValueError):
        return None


def _extract_images(payload: dict[str, Any]) -> list[tuple[str, bytes]]:
    """从响应里挖出所有图片。

    正常形态是 ``content`` 为列表、每项 ``{"type": "image_url", "image_url": {"url": ...}}``；
    也兼容 ``content`` 直接是字符串（模型拒答时会给一句自然语言说明）。
    """
    images: list[tuple[str, bytes]] = []
    choices = payload.get("choices") or []
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        message = choice.get("message") or {}
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict):
                continue
            image_url = part.get("image_url")
            url = ""
            if isinstance(image_url, dict):
                url = str(image_url.get("url") or "")
            elif isinstance(image_url, str):
                url = image_url
            parsed = _parse_data_url(url)
            if parsed:
                images.append(parsed)
    return images


def _extract_chat_image_urls(payload: dict[str, Any]) -> list[str]:
    """从聊天响应里提取 http(s) 图片外链（兼容部分网关直接回 URL 而非 data URL）。"""
    urls: list[str] = []
    choices = payload.get("choices") or []
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        content = (choice.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict):
                continue
            image_url = part.get("image_url")
            url = ""
            if isinstance(image_url, dict):
                url = str(image_url.get("url") or "").strip()
            elif isinstance(image_url, str):
                url = image_url.strip()
            if url.startswith(("http://", "https://")):
                urls.append(url)
    return urls


def _response_text(payload: dict[str, Any]) -> str:
    """取模型返回的自然语言部分，用于解释「为什么没给图」。"""
    choices = payload.get("choices") or []
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        content = (choice.get("message") or {}).get("content")
        if isinstance(content, str) and content.strip():
            return content.strip()
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    if part["text"].strip():
                        return part["text"].strip()
    return ""


def _error_text(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__


#: 上游错误体里可能出现凭据：`Bearer xxx`、`api_key: xxx`、`sk-xxx`。
#: 工具**正常返回**的 `{"ok": False, "error": ...}` 不像异常那样有统一脱敏收口，
#: 会原样进模型上下文并随消息落库，所以在源头就抹掉。
_UPSTREAM_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\b(Bearer)\s+[A-Za-z0-9\-._~+/]{6,}=*"), r"\1 ***"),
    (
        re.compile(
            r"(?i)(\"?(?:api[_-]?key|authorization|x-api-key|access[_-]?token|secret)\"?\s*[:=]\s*\"?)"
            r"([A-Za-z0-9\-._~+/]{6,})"
        ),
        r"\1***",
    ),
    (re.compile(r"\bsk-[A-Za-z0-9\-_]{8,}"), "sk-***"),
)


def _redact_upstream_text(text: str) -> str:
    """抹掉上游错误体里的凭据形态。"""
    cleaned = str(text or "")
    for pattern, replacement in _UPSTREAM_SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


class _TransientError(Exception):
    """网络层可重试错误（连接失败、超时），与「服务端明确拒绝」区分开。"""


class _DownloadError(Exception):
    """渠道给的图片地址下载失败。

    必须带原因：这条路径上的失败意味着「图已经生成、钱已经花了，只是没取回来」，
    而上游响应里只有链接、没有文字，若不区分就只能报「模型没有返回图片」——
    把用户和排查者一起引向错误的方向。
    """


#: 上游返回这几类状态码时按「请求已被受理层面拒绝」处理，退避后重试一次。
#: 与 `_RETRYABLE_ERRORS` 的区别：那几类是请求没送出去，这几类是送到了但被顶回来，
#: 两者都不会产生第二张计费图。
_RETRYABLE_UPSTREAM_STATUS: frozenset[int] = frozenset({429, 502, 503, 504})


class ImageUpstreamError(PermissionError):
    """图像服务返回了 ≥400。

    继承 ``PermissionError`` 是为了兼容既有调用方（它们按 PermissionError 捕获），
    真正的收益是**保留 status_code**：鉴权失败、限流、模型不存在、上游 5xx
    原先全都压成同一句「接口返回 500：…」，用户不知道该改配置还是该重试。
    """

    def __init__(self, status_code: int, body: str) -> None:
        self.status_code = int(status_code)
        self.body = _redact_upstream_text(body)
        super().__init__(self._human_message())

    def _human_message(self) -> str:
        detail = self.body[:600]
        if self.status_code in (401, 403):
            return (
                f"图像模型接口鉴权失败（HTTP {self.status_code}）：密钥无效，或这把密钥"
                f"没有该模型的权限。请管理员到「系统设置 → 图像生成」重新填写 API 密钥。"
                f"原文：{detail}"
            )
        if self.status_code == 404:
            return (
                f"图像模型接口找不到该模型或地址（HTTP 404）：请核对模型 id 与 API 地址。"
                f"原文：{detail}"
            )
        if self.status_code == 429:
            return f"图像模型接口限流（HTTP 429）：请稍后再试，或降低同时出图的数量。原文：{detail}"
        if self.status_code >= 500:
            return (
                f"图像服务端错误（HTTP {self.status_code}）：上游暂时不可用，"
                f"可能是模型不支持该操作或服务正在重启。原文：{detail}"
            )
        return f"图像模型接口拒绝了这次请求（HTTP {self.status_code}）。原文：{detail}"


#: 错误体只需前几 KB 就够定位问题；正常响应体则要装得下一张图。
_MAX_ERROR_BODY_BYTES = 8 * 1024


async def _read_bounded(response: httpx.Response, limit: int) -> bytes:
    """流式读取响应体并卡上限。

    主响应路径原先直接 ``client.post(...).json()``，等于对上游「读多少算多少」——
    下载侧（``_MAX_DOWNLOAD_BYTES``）明明设了 64MB 上限并流式累加校验，最主干的
    POST 反而没有任何限制，一个超大响应就能把 worker 内存打满。
    """
    declared = response.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise ValueError(
            f"图像模型接口的响应体过大（{int(declared) / 1048576:.1f} MB，"
            f"上限 {limit // 1048576} MB），已中止读取"
        )
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > limit:
            raise ValueError(
                f"图像模型接口的响应体超过 {limit // 1048576} MB 上限，已中止读取"
            )
        chunks.append(chunk)
    return b"".join(chunks)


async def _request_once(
    *,
    url: str,
    headers: dict[str, str],
    body: dict[str, Any] | None,
    timeout: float,
    files: list[tuple[str, tuple[str, bytes, str]]] | None = None,
    form: dict[str, str] | None = None,
) -> dict[str, Any]:
    """发一次 POST。

    默认发 JSON（生图与聊天协议）；``files`` / ``form`` 非空时改发
    ``multipart/form-data``——OpenAI 官方的 ``/images/edits`` 就只认这个格式，
    把图片当二进制文件上传，而不是塞进 JSON 的 base64 字段。
    """
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        if files or form:
            request = client.stream(
                "POST", url, headers=headers, files=files or [], data=form or {}
            )
        else:
            request = client.stream("POST", url, headers=headers, json=body)
        async with request as response:
            if response.status_code >= 400:
                # 原文回给模型：它看到「401 密钥无效」才能直接告诉用户去改配置，
                # 比工具内部吞掉、只报一句「生成失败」有用得多。分类交给异常类型，
                # 原文只是证据——且要先脱敏，它会随工具返回值进对话记录。
                detail = await _read_bounded(response, _MAX_ERROR_BODY_BYTES)
                raise ImageUpstreamError(
                    response.status_code, detail.decode("utf-8", "replace")
                )
            raw = await _read_bounded(response, _MAX_DOWNLOAD_BYTES)
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise ValueError(
            "图像模型接口返回的不是合法 JSON："
            + raw[:300].decode("utf-8", "replace")
        ) from exc


async def _post_generate(
    *,
    url: str,
    headers: dict[str, str],
    body: dict[str, Any] | None = None,
    timeout: float,
    files: list[tuple[str, tuple[str, bytes, str]]] | None = None,
    form: dict[str, str] | None = None,
) -> dict[str, Any]:
    """发请求，**只在确定不会重复出图时**重试一次。

    出图不可重放：一张图计一次费，重发就是再买一张。所以重试条件必须严格：

    * 连接没建立起来（ConnectError / ConnectTimeout / PoolTimeout）：请求根本没到上游，
      不可能已经出图计费，重试是安全的；
    * 上游以 429 / 502 / 503 / 504 顶回来：请求在受理层就被拒绝，同样没有出图；
    * 读超时（ReadTimeout）：请求早就送达了，上游多半已经在出图甚至已出完，这时重发
      等于用户花了钱买到一张被丢弃的图。写超时同理——请求可能已经发完。所以**不重试**。

    原来只判了第一类；429 与 5xx 一并当成硬失败，用户看到的是一次「上游抖动」导致的
    白跑。另外重试分支里的内层 ``except`` 只捕获 ``_RETRYABLE_ERRORS``，重试时若发生
    读超时，异常会**逃出本函数**变成裸 ``ReadTimeout``，下面那段「不自动重发以免重复
    计费」的说明就丢了——现在任一路径的超时都统一归成 ``_TransientError``。
    """

    async def _attempt() -> dict[str, Any]:
        return await _request_once(
            url=url,
            headers=headers,
            body=body,
            timeout=timeout,
            files=files,
            form=form,
        )

    def _timeout_error(exc: Exception, note: str = "") -> _TransientError:
        # 读/写超时：请求已经送到上游，重发会重复计费，只报错不重试。
        return _TransientError(
            f"等待图像模型响应超时：{_error_text(exc)}。"
            "图片生成通常需要数秒到数十秒，可调大「单次超时」后重试；"
            "这里不再自动重发，以免重复生成计费。" + note
        )

    retry_reason = ""
    try:
        return await _attempt()
    except _RETRYABLE_ERRORS as exc:
        logger.warning("[generate_image] 连接未建立（%s），重试一次", _error_text(exc))
        retry_reason = "连接图像模型服务失败（已重试一次）"
    except ImageUpstreamError as exc:
        if exc.status_code not in _RETRYABLE_UPSTREAM_STATUS:
            raise
        logger.warning(
            "[generate_image] 上游返回 %s（请求未被受理），退避后重试一次",
            exc.status_code,
        )
        retry_reason = f"图像服务繁忙（HTTP {exc.status_code}，已重试一次）"
        await asyncio.sleep(_UPSTREAM_RETRY_BACKOFF_SECONDS)
    except httpx.TimeoutException as exc:
        raise _timeout_error(exc) from exc

    try:
        return await _attempt()
    except _RETRYABLE_ERRORS as retry_exc:
        raise _TransientError(f"{retry_reason}：{_error_text(retry_exc)}") from retry_exc
    except ImageUpstreamError:
        # 重试仍被拒：状态码与分类照原样交出，不要包成「连接失败」。
        raise
    except httpx.TimeoutException as retry_exc:
        raise _timeout_error(retry_exc, f"（本次为{retry_reason}后的重试）") from retry_exc


#: 只包含「请求确定没送达上游」的错误：连接失败/连接超时/连接池等待超时。
#: 读超时与写超时**不在此列**——那时请求已经发出，重发会重复出图计费。
#: 单张图片下载上限。实测原生图像格式 1664x928 约 5.9 MB，留足余量但防止被超大响应打爆内存。
_MAX_DOWNLOAD_BYTES = 64 * 1024 * 1024

#: 被 429/5xx 顶回来后的退避时间。只重试一次，退避是为了躲开瞬时抖动。
_UPSTREAM_RETRY_BACKOFF_SECONDS = 1.5

#: 内网图片外链的取舍：
#:
#: 图片地址来自上游响应体，属于不完全可信的输入。但「私网一律拒绝」会误伤合法部署——
#: 图像网关与对象存储（minio 之类）本来就常在同一内网，外链自然是 10.x/172.16.x/192.168.x。
#: 所以只挡最危险的那几类：回环、链路本地（含云厂商元数据 169.254.169.254）、
#: 未指定地址、组播。真正的 SSRF 危害在于用平台身份去读「本机/元数据」，
#: 而不在于允许内网 CDN。
_BLOCKED_HOST_PREFIXES: tuple[str, ...] = (
    "127.",
    "169.254.",
    "0.",
    "::1",
    "fe80:",
    "ff0",
)

_RETRYABLE_ERRORS: tuple[type[BaseException], ...] = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
)


def _images_generations_url(base_url: str) -> str:
    """拼出原生图像接口地址，容错规则与 ``_chat_completions_url`` 一致。"""
    base = base_url.rstrip("/")
    if base.endswith("/images/generations"):
        return base
    return f"{base}/images/generations"


def _images_edits_url(base_url: str) -> str:
    """拼出图像编辑接口地址（OpenAI multipart 与通义千问格式共用同一条路径）。"""
    base = base_url.rstrip("/")
    if base.endswith("/images/edits"):
        return base
    return f"{base}/images/edits"


def _extract_image_api_payload(payload: dict[str, Any]) -> list[tuple[str, bytes, str]]:
    """解析 ``/images/generations`` 的响应，返回 ``[(mime, 字节, 远程 url)]``。

    正常渠道回 ``data[].b64_json``；也有渠道只给 ``data[].url``，这时把地址带出去
    由调用方再下载——不在这里下载是为了让本函数保持同步、便于单测。
    """
    found: list[tuple[str, bytes, str]] = []
    items = payload.get("data")
    if not isinstance(items, list):
        return found
    for item in items:
        if not isinstance(item, dict):
            continue
        raw_b64 = item.get("b64_json")
        if isinstance(raw_b64, str) and raw_b64.strip():
            try:
                data = base64.b64decode(raw_b64)
            except (ValueError, TypeError):
                continue
            if data:
                found.append((sniff_image_mime(data), data, ""))
            continue
        remote = str(item.get("url") or "").strip()
        if remote.startswith(("http://", "https://")):
            found.append(("", b"", remote))
    return found


def _is_blocked_download_host(url: str) -> bool:
    """外链主机是否属于「不该被平台代发请求」的类别。

    只拦回环 / 链路本地（含 ``169.254.169.254`` 云元数据）/ 未指定 / 组播，
    **私网刻意放行**：内网部署时图像网关与对象存储本来就在 10.x/172.16.x/192.168.x，
    一律拒绝等于让改图在私有化部署里直接不可用。SSRF 真正要防的是「用平台身份
    读本机与元数据」，不是「允许内网 CDN」。
    """
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return True
    if parsed.scheme not in ("http", "https"):
        return True
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return True
    if host in ("localhost", "metadata.google.internal"):
        return True
    return host.startswith(_BLOCKED_HOST_PREFIXES)


async def _download_image_bytes(url: str, timeout: float) -> tuple[str, bytes]:
    """把渠道给的图片地址下回来，成功返回 ``(mime, 字节)``，失败抛 ``_DownloadError``。

    这个地址来自上游响应体，属于**不完全可信**的输入，所以要按不可信处理：

    * 只接受 http/https —— 否则 ``file://`` 之类会被当成「渠道给的图片」读进来；
    * 拒绝回环与链路本地地址 —— 否则一个内网探测地址就能借平台的身份去读元数据；
    * 不跟随重定向 —— 否则一个 302 就能把请求引向任意地址；
    * ``trust_env=False`` —— 与本模块其它请求一致，不读环境代理；
    * 限制大小并流式读取 —— 否则一个超大响应就能把 worker 内存占满；
    * 内容用 strict 嗅探 —— 认不出是图片就丢弃，不能兜底成 PNG 当图发出去。

    **失败必须说明原因**：调用方要区分「上游没出图」与「出了但取不回」——
    后者钱已经花了，报成前者会把用户和排查者一起引向错误方向。
    """
    if _is_blocked_download_host(url):
        raise _DownloadError("图片地址指向本机或云元数据地址，出于安全考虑已拒绝下载")
    try:
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=False, trust_env=False
        ) as client:
            async with client.stream("GET", url) as response:
                if response.status_code != 200:
                    raise _DownloadError(f"图片地址返回 HTTP {response.status_code}")
                declared = response.headers.get("content-length")
                if (
                    declared
                    and declared.isdigit()
                    and int(declared) > _MAX_DOWNLOAD_BYTES
                ):
                    raise _DownloadError(
                        f"图片体积 {declared} 字节，超过 "
                        f"{_MAX_DOWNLOAD_BYTES // 1048576} MB 上限"
                    )
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > _MAX_DOWNLOAD_BYTES:
                        raise _DownloadError(
                            f"下载超过 {_MAX_DOWNLOAD_BYTES // 1048576} MB 上限，已中止"
                        )
                    chunks.append(chunk)
    except _DownloadError:
        raise
    except (httpx.TransportError, httpx.TimeoutException) as exc:
        raise _DownloadError(f"下载图片失败（{_error_text(exc)}）") from exc
    raw = b"".join(chunks)
    if not raw:
        raise _DownloadError("图片地址返回了空内容")
    mime = sniff_image_mime(raw, strict=True)
    if not mime:
        raise _DownloadError("图片地址返回的内容不是可识别的图片格式")
    return mime, raw


def _normalize_upstream_usage(raw: Any) -> dict[str, int] | None:
    """把上游 ``usage`` 归一成 prompt/completion/total 三个整数。

    图像接口有两套写法：OpenAI 的 images 端点根本不返回 usage，而走 chat 协议的网关
    （``choices[].message.content[].image_url`` 那种）会返回 token 用量——图片在这里被
    折算成大量 token，是本次调用成本的主要部分，之前被整个丢掉。

    只认这三个数，别的字段一律不存：这里要的是**能求和的东西**，不是原始报文。
    """
    if not isinstance(raw, dict):
        return None

    def _int(key: str) -> int:
        try:
            return max(int(raw.get(key) or 0), 0)
        except (TypeError, ValueError):
            return 0

    prompt = _int("prompt_tokens") or _int("input_tokens")
    completion = _int("completion_tokens") or _int("output_tokens")
    total = _int("total_tokens") or (prompt + completion)
    if prompt <= 0 and completion <= 0 and total <= 0:
        return None
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
    }


def _sum_upstream_usage(
    acc: dict[str, int] | None, more: Any
) -> dict[str, int] | None:
    """累加多次请求的 upstream usage：一次调用出多张时，每张分别计费。"""
    if not isinstance(more, dict):
        return acc
    if acc is None:
        acc = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        try:
            acc[key] += max(int(more.get(key) or 0), 0)
        except (TypeError, ValueError):
            continue
    return acc


def _build_image_usage(
    *,
    tool: str,
    requested_count: int,
    succeeded_count: int,
    size: str,
    model: str,
    upstream_tokens: dict[str, int] | None,
    elapsed_ms: int,
) -> dict[str, Any]:
    """本次工具调用的计量摘要，写进执行轨迹的 ``meta_info``。

    ``upstream_tokens`` 为 None 是常态（多数图像端点不返回 usage），此时照样记张数与尺寸——
    「生成了几张、多大、多久」本身就是可核对的成本线索，不该因为拿不到 token 就一起丢掉。
    """
    return {
        "tool": tool,
        "requested_count": max(int(requested_count or 0), 0),
        "succeeded_count": max(int(succeeded_count or 0), 0),
        "size": size or "",
        "model": model or "",
        "upstream_tokens": upstream_tokens,
        "elapsed_ms": max(int(elapsed_ms or 0), 0),
    }


async def request_image_once(
    *,
    config: dict[str, Any],
    prompt: str,
    size: str,
    api_key: str,
    source_images: list[tuple[str, bytes]] | None = None,
) -> dict[str, Any]:
    """发一次生成请求，返回 ``{mime, data, model, elapsed_ms}``。

    只负责「调模型 + 取回图片字节」，**不落盘、不发布产物**——「系统设置 → 测试生成」
    要用它做一次真实调用（看完就丢弃），工具侧再用 ``_publish_image`` 把字节登记成产物。
    两条路径共用这一段，才不会出现「测通了但真实调用不通」的错位。

    按 ``config['api_format']`` 分两条协议：原生图像接口（size/n 是正式参数）与
    聊天接口（图片作为消息内容返回）。除了拼请求体和取图位置，其余（超时、
    重试、错误文案）完全共用。

    ``source_images`` 传入 ``[(mime, bytes), ...]`` 时走图生图：把每张图以
    ``image_url`` 按顺序塞进同一条 user 消息，让模型按 ``prompt`` 修改。

    **多图是网关能力，但要收着用**：实测 1～2 张可靠（跨图取色、按指代区分「第一张/
    第二张」都准），3 张开始走样，4 张网关照常 200 却会漏内容且顺序错乱，5 张直接
    500（``At most 4 images are supported by this model``）。所以上限由调用方
    （``edit_image``）卡在 2 张，这里只负责拼装。

    **带原图时协议强制为聊天接口**，不看 ``config['api_format']``。
    ``image_api_format`` 这个配置的语义是「生图用哪个端点」，改图没有这个选择权：
    ``/images/generations`` 不吃图输入（五种传参实测全败）。早先的写法是「格式不对
    就报错让管理员去切」，但默认格式恰恰就是原生图像接口，等于把改图按钮做成了一个
    默认永远点不亮的开关。生图和改图共用同一个地址、密钥、模型，只是路径不同，
    没必要让前者替后者做决定。

    实测：聊天接口的 ``size`` 是**真参数**。把「输出 512x512」写进提示词无效，
    但 body 里带 ``size=512x512`` 会真的返回 512×512，所以尺寸必须结构化传。
    """
    started = time.monotonic()
    timeout = float(config["timeout"])
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    use_chat = (
        bool(source_images)
        or config.get("api_format") == API_FORMAT_OPENAI_CHAT
    )

    if use_chat:
        content: Any = prompt
        if source_images:
            # 顺序即语义：调用方约定「第一张是主图，其余是参考图」，
            # 拼装时保持这个顺序，模型才分得清要改哪张。
            content = [{"type": "text", "text": prompt}]
            for image_mime, image_bytes in source_images:
                content.append(
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{image_mime};base64,"
                            + base64.b64encode(image_bytes).decode("ascii")
                        },
                    }
                )
        body: dict[str, Any] = {
            "model": config["model"],
            "messages": [{"role": "user", "content": content}],
            # 流式只回 usage 与 [DONE]，拿不到图片，必须非流式。
            "stream": False,
        }
        if size:
            body["size"] = size
        url = _chat_completions_url(config["api_base_url"])
    else:
        body = {
            "model": config["model"],
            "prompt": prompt,
            # 一次请求只要一张；张数由工具层循环，避免一次调用悄悄产出多张计费图。
            "n": 1,
            "size": size,
        }
        url = _images_generations_url(config["api_base_url"])

    payload = await _post_generate(url=url, headers=headers, body=body, timeout=timeout)

    mime = ""
    data = b""
    #: 外链下载失败的原因。必须攒起来：这条路径上「图已生成、钱已花」，
    #: 若报成「模型没有返回图片」，用户会去换模型，而真正的问题是网络或 CDN。
    download_errors: list[str] = []
    if use_chat:
        extracted = _extract_images(payload)
        if extracted:
            mime, data = extracted[0]
            if len(extracted) > 1:
                logger.warning(
                    "[generate_image] 上游一次返回了 %d 张图，只取第一张"
                    "（平台按单张计费，多余的会被丢弃）",
                    len(extracted),
                )
        else:
            for remote in _extract_chat_image_urls(payload):
                try:
                    mime, data = await _download_image_bytes(remote, timeout)
                    break
                except _DownloadError as exc:
                    logger.warning("[generate_image] 外链图片下载失败：%s", exc)
                    download_errors.append(str(exc))
    else:
        for candidate_mime, candidate_data, remote in _extract_image_api_payload(payload):
            if remote:
                try:
                    mime, data = await _download_image_bytes(remote, timeout)
                    break
                except _DownloadError as exc:
                    logger.warning("[generate_image] 外链图片下载失败：%s", exc)
                    download_errors.append(str(exc))
                continue
            mime, data = candidate_mime, candidate_data
            break

    if not data:
        if download_errors:
            raise ValueError(
                "图片已经生成，但平台没能把它取回来（"
                + "；".join(download_errors[:2])
                + "）。这次调用已经产生费用；请让管理员确认网关返回的图片地址能从平台服务器访问，"
                "或把网关配置成直接返回 base64。"
            )
        reply = _response_text(payload)
        raise ValueError(
            "图像模型没有返回图片"
            + (f"，它的回复是：{reply[:400]}" if reply else "，也没有给出说明")
        )
    return {
        "mime": mime or "image/png",
        "data": data,
        "model": str(payload.get("model") or "").strip(),
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        # 上游给了 usage 就带出来（多数图像端点不给，给的时候通常是 chat 协议网关折算的
        # 图片 token）；调用方只用来记账，不参与出图逻辑。
        "usage": _normalize_upstream_usage(payload.get("usage")),
    }


#: 改图两档 ``/images/edits`` 协议的请求体差异集中在这里，调用方只看
#: ``request_image_edit`` 一个入口。
_EDIT_EXT_BY_MIME = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}


def _multipart_image_fields(
    source_images: list[tuple[str, bytes]],
) -> list[tuple[str, tuple[str, bytes, str]]]:
    """把主图/参考图摊成 multipart 的文件字段。

    字段名按 OpenAI 的数组语义：单图用 ``image``，多图必须用 ``image[]``——官方文档里
    ``image`` 的类型是「file 或 file 数组」，数组写成 ``image[]`` 重复出现；若多图仍用
    同名的 ``image``，多数实现只会取第一张，第二张被静默丢掉（用户拿到一张没参考到风格
    的图，还以为模型不听话）。顺序即语义：第一张主图，其余只作参考。
    """
    field = "image" if len(source_images) == 1 else "image[]"
    files: list[tuple[str, tuple[str, bytes, str]]] = []
    for index, (mime, data) in enumerate(source_images):
        ext = _EDIT_EXT_BY_MIME.get(mime, "png")
        files.append((field, (f"image{index}.{ext}", data, mime)))
    return files


async def _request_edit_openai_images(
    *,
    config: dict[str, Any],
    prompt: str,
    source_images: list[tuple[str, bytes]],
    api_key: str,
    size: str,
    timeout: float,
) -> dict[str, Any]:
    """OpenAI 官方编辑端点：``multipart/form-data``，图片以文件上传。

    与生图的 JSON 请求是两套完全不同的编码方式，所以单独一个函数而不是给
    ``request_image_once`` 加分支——那边所有逻辑都建立在「body 是 JSON」之上。
    """
    form: dict[str, str] = {
        "model": config["model"],
        "prompt": prompt,
        "n": "1",
        # 刻意不传 response_format：GPT Image 系列（gpt-image-1/1.5/2…）在
        # /images/edits 上不接受这个参数，传了直接 400 Unknown parameter；它们本来就
        # 固定返回 base64。dall-e 系与兼容网关不传也能拿到 b64_json 或 url，
        # 解析侧两种都吃（见 _extract_edit_output）。生图分支同样没有传。
    }
    if size:
        form["size"] = size
    return await _post_generate(
        url=_images_edits_url(config["api_base_url"]),
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=timeout,
        files=_multipart_image_fields(source_images),
        form=form,
    )


async def _request_edit_qwen_images(
    *,
    config: dict[str, Any],
    prompt: str,
    source_images: list[tuple[str, bytes]],
    api_key: str,
    size: str,
    timeout: float,
) -> dict[str, Any]:
    """通义千问（百炼 qwen-image）兼容格式：JSON 的 ``input.messages``。

    与 OpenAI 字段是两套方言：图片放在 ``content[].image``（收 ``data:`` URL），
    指令放在同一数组的 ``{"text": ...}``，输出尺寸写在 ``parameters.size`` 且用
    ``宽*高``（星号，不是 ``x``）。
    """
    content: list[dict[str, Any]] = []
    for mime, data in source_images:
        content.append(
            {"image": f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"}
        )
    content.append({"text": prompt})
    parameters: dict[str, Any] = {
        "n": 1,
        # 这两个是百炼的默认行为开关：关掉水印与提示词扩写，测试与产出才可比。
        "watermark": False,
        "prompt_extend": False,
    }
    if size:
        parameters["size"] = size.replace("x", "*")
    return await _post_generate(
        url=_images_edits_url(config["api_base_url"]),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        body={
            "model": config["model"],
            "input": {"messages": [{"role": "user", "content": content}]},
            "parameters": parameters,
        },
        timeout=timeout,
    )


def _extract_dashscope_image_urls(payload: dict[str, Any]) -> list[str]:
    """直连百炼原生响应时取图：``output.choices[].message.content[].image``。

    走 New-API/One-API 中转时拿到的是 OpenAI 形状（``data[]``），这条用不上；但
    「通义千问格式」这个名字意味着有人会直连百炼，多兼容一种形状比让用户对着
    「图像模型没有返回图片」干瞪眼便宜。
    """
    output = payload.get("output")
    if not isinstance(output, dict):
        return []
    urls: list[str] = []
    for choice in output.get("choices") or []:
        if not isinstance(choice, dict):
            continue
        message = choice.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        for part in content or []:
            image = part.get("image") if isinstance(part, dict) else None
            if isinstance(image, str) and image:
                urls.append(image)
    return urls


async def _extract_edit_output(payload: dict[str, Any], timeout: float) -> tuple[str, bytes]:
    """从 ``/images/edits`` 响应里取第一张图。

    两档 edits 协议共用 ``{"data": [{"b64_json"| "url"}]}`` 的形状，所以解析只有一份；
    外链要下载，失败原因必须攒下来——此时图已经出了、钱已经花了。
    """
    download_errors: list[str] = []
    for candidate_mime, candidate_data, remote in _extract_image_api_payload(payload):
        if remote:
            try:
                return await _download_image_bytes(remote, timeout)
            except _DownloadError as exc:
                logger.warning("[edit_image] 外链图片下载失败：%s", exc)
                download_errors.append(str(exc))
                continue
        return candidate_mime, candidate_data
    # OpenAI 形状没有图时，再试百炼原生形状（直连 DashScope 的返回）
    for remote in _extract_dashscope_image_urls(payload):
        if remote.startswith("data:"):
            parsed = _parse_data_url(remote)
            if parsed:
                return parsed
            continue
        try:
            return await _download_image_bytes(remote, timeout)
        except _DownloadError as exc:
            logger.warning("[edit_image] 百炼返回的外链下载失败：%s", exc)
            download_errors.append(str(exc))
    if download_errors:
        raise ValueError(
            "图片已经生成，但平台没能把它取回来（"
            + "；".join(download_errors[:2])
            + "）。这次调用已经产生费用；请确认网关返回的图片地址能从平台服务器访问，"
            "或把网关配置成直接返回 base64。"
        )
    reply = _response_text(payload)
    raise ValueError(
        "图像模型没有返回图片"
        + (f"，它的回复是：{reply[:400]}" if reply else "，也没有给出说明")
    )


class EditProtocolError(ValueError):
    """改图协议层的错误：文案已经翻译成「该改什么」，上层不要再用关键词二次改写。

    ``preview_image_edit`` 对外层 ``ValueError`` 有一套「看起来像模型不支持改图就换模型」
    的兜底判断（按关键词匹配异常文案）。协议层给出的精准提示（端点不存在、网关没解析
    multipart 的 model、模型无可用渠道）若被那套判断二次包装，用户会被引导去换模型，
    而真正该做的是改协议或改网关配置。用一个专门类型把这两类错误分开。
    """


def _describe_edit_upstream_error(exc: ImageUpstreamError, api_format: str) -> str | None:
    """把 edits 端点的上游错误翻译成「该改什么」的话。

    通用文案（``ImageUpstreamError``）已经区分了 401/404/429/5xx，但改图这条路上有三类
    错误特别容易误导人，值得单独说清：网关没解析出 multipart 的 model（看着像参数没填）、
    上游根本没有 ``/images/edits`` 端点（看着像模型不支持）、模型没有可用渠道。

    **认不出就返回 None**，不要硬翻译成协议问题：``do_request_failed`` / ``unsupported``
    这类是「模型不能吃图输入」，上层 ``preview_image_edit`` 会把它引导到「换一个模型」。
    若这里也包成协议错误，那条引导就永远走不到，用户会一直去翻协议配置。
    """
    text = str(exc)
    lowered = text.lower()
    if api_format == API_FORMAT_EDIT_OPENAI_IMAGES and (
        "未指定模型名称" in text
        or "model name cannot be empty" in lowered
        or "model name not specified" in lowered
    ):
        return (
            f"改图接口没有收到模型名（HTTP {exc.status_code}）：请求已按 OpenAI 原生格式"
            f"以 multipart 上传，但网关似乎没有解析出 model 字段。请升级网关，"
            f"或把「改图协议」改用「OpenAI 聊天格式」。原文：{exc.body[:300]}"
        )
    if "panic detected" in lowered or "new_api_panic" in lowered:
        # 网关适配器在「这个模型不走这条改图协议」时会空指针崩掉（实测见过），
        # 500 原文对用户毫无意义，必须翻译成「换个协议或换模型」。
        return (
            f"网关处理这次改图请求时内部报错（HTTP {exc.status_code}）："
            f"多半是这个模型不支持该改图协议。请换一个能吃图输入的模型、"
            f"或把「改图协议」改用其它档位；反复出现请让网关管理员确认渠道配置。"
            f"原文：{exc.body[:300]}"
        )
    if api_format == API_FORMAT_EDIT_QWEN_IMAGES and (
        "无可用渠道" in text or "no available channel" in lowered
    ):
        return (
            f"该改图模型在当前分组下没有可用渠道（HTTP {exc.status_code}）："
            f"通义千问格式需要网关为这个模型启用对应渠道（任务插件）。"
            f"请让管理员在网关侧配置，或改用其它改图协议。原文：{exc.body[:300]}"
        )
    if exc.status_code == 404:
        return (
            f"该地址没有图像编辑端点（HTTP 404）：请确认 API 地址拼起来是 "
            f"「{{地址}}/images/edits」，且该网关/上游确实实现了这个端点。"
            f"原文：{exc.body[:300]}"
        )
    return None


async def request_image_edit(
    *,
    config: dict[str, Any],
    prompt: str,
    source_images: list[tuple[str, bytes]],
    api_key: str,
    size: str = "",
) -> dict[str, Any]:
    """按 ``config['edit_api_format']`` 发一次改图请求，返回 ``{mime, data, model, ...}``。

    三档协议的分派点：聊天格式复用生图那条「图片塞 messages」的路径，两档
    ``/images/edits`` 分别走 multipart 与通义千问 JSON。调用方（``edit_image`` 工具与
    「测试改图」）只关心结果，不关心用哪条协议。

    ``size`` 留空表示跟随原图比例——这是改图的常规用法；三档协议下都由调用方决定传不传。
    """
    if not source_images:
        raise ValueError("改图必须提供原图")

    fmt = normalize_edit_api_format(config.get("edit_api_format"))
    timeout = float(config["timeout"])
    started = time.monotonic()

    if fmt == API_FORMAT_OPENAI_CHAT:
        result = await request_image_once(
            config={**config, "api_format": API_FORMAT_OPENAI_CHAT},
            prompt=prompt,
            size=size,
            api_key=api_key,
            source_images=source_images,
        )
        return {**result, "api_format": fmt}

    try:
        if fmt == API_FORMAT_EDIT_OPENAI_IMAGES:
            payload = await _request_edit_openai_images(
                config=config,
                prompt=prompt,
                source_images=source_images,
                api_key=api_key,
                size=size,
                timeout=timeout,
            )
        else:
            payload = await _request_edit_qwen_images(
                config=config,
                prompt=prompt,
                source_images=source_images,
                api_key=api_key,
                size=size,
                timeout=timeout,
            )
    except ImageUpstreamError as exc:
        hint = _describe_edit_upstream_error(exc, fmt)
        if hint is None:
            # 非协议特异的报错（模型不能吃图输入、鉴权、限流…）原样抛出，
            # 让 preview_image_edit 按「能力问题 / 连通性问题」去引导。
            raise
        raise EditProtocolError(hint) from exc

    mime, data = await _extract_edit_output(payload, timeout)
    return {
        "mime": mime or "image/png",
        "data": data,
        "model": str(payload.get("model") or "").strip(),
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "usage": _normalize_upstream_usage(payload.get("usage")),
        "api_format": fmt,
    }


async def _publish_image(
    mime: str,
    data: bytes,
    *,
    context: Any,
    index: int,
    requested_size: str,
) -> dict[str, Any]:
    """把图片写进用户工作区并登记成产物，返回给模型/前端看的描述。

    刻意**直接写** ``<工作区>/<user_key>/generated/``，而不是「先落临时文件再复制」：
    产物登记（``register_artifact``）本来就只写一条指向工作区文件的元信息、不复制内容，
    先复制一遍纯属多一次 IO。更要紧的是文件名不带随机前缀——返回值里的 ``path``
    模型能原样复述，下一次改图或沙箱脚本可以直接用它，不必再走一遍 HTTP 下载。
    """
    extension = ".png"
    if "jpeg" in mime or "jpg" in mime:
        extension = ".jpg"
    elif "webp" in mime:
        extension = ".webp"
    elif "gif" in mime:
        # 嗅探表认 GIF，扩展名映射就得跟上，否则一张动图会以 .png 落盘，
        # 浏览器按 PNG 解码直接白块。
        extension = ".gif"

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    filename = f"generated-image-{stamp}-{index + 1}-{uuid.uuid4().hex[:6]}{extension}"

    from app.services.ai.runtime.agentscope.workspace import (
        resolve_workspace_root,
        resolve_workspace_user_key,
    )

    user_name = (getattr(context, "user_dimensions", None) or {}).get("user_name")
    try:
        root = Path(await resolve_workspace_root()).resolve()
        user_key = resolve_workspace_user_key(
            user_id=getattr(context, "user_id", None),
            user_name=user_name,
        )
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"无法定位用户工作区：{_error_text(exc)}") from exc
    if not user_key:
        raise ValueError("无法确认当前用户的工作区，图片不能保存。")

    target_dir = root / user_key / "generated"
    await asyncio.to_thread(target_dir.mkdir, parents=True, exist_ok=True)
    target = target_dir / filename
    # 同一秒、同一 index、同一 6 位随机仍可能撞名（概率极低）；撞了就换后缀，
    # 绝不覆盖用户已有的成品。
    suffix = 1
    while await asyncio.to_thread(target.exists):
        target = target_dir / f"{Path(filename).stem}-{suffix}{extension}"
        suffix += 1

    await asyncio.to_thread(target.write_bytes, data)
    try:
        parent_conversation_id, parent_trace_id, _run_id = resolve_delegation_parent_scope(
            context
        )
        artifact = await register_artifact(
            source_path=target,
            filename=target.name,
            owner_user_id=context.user_id,
            artifact_type="image",
            conversation_id=getattr(context, "conversation_id", None),
            parent_conversation_id=parent_conversation_id,
            parent_trace_id=parent_trace_id,
        )
    except Exception:
        # 登记失败就别在工作区留一个「磁盘上能看到、产物列表里却没有」的孤儿文件
        try:
            await asyncio.to_thread(target.unlink, True)
        except OSError:  # pragma: no cover - 清理失败不影响错误上抛
            logger.warning("[image_generation] 清理未登记图片失败: %s", target)
        raise

    rel_path = f"generated/{target.name}"
    full_path = str(target)
    host_path: str | None = None
    try:
        from app.services.ai.runtime.agentscope.workspace import (
            DOCKER_WORKSPACE_LOGICAL_ROOT,
            SANDBOX_POLICY_DOCKER,
            SANDBOX_POLICY_K8S,
            resolve_sandbox_logical_root,
        )

        policy_values = await ConfigService.get_many(
            {"sandbox_policy": "local"}
        )
        policy = resolve_effective_sandbox_policy(
            policy_values.get("sandbox_policy"), "local"
        )
        if policy in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S):
            logical_root = (
                await resolve_sandbox_logical_root(policy) or DOCKER_WORKSPACE_LOGICAL_ROOT
            )
            full_path = f"{logical_root.rstrip('/')}/{rel_path}"
            host_path = str(target)
        # e2b / ssh 只同步技能副本、不挂载用户工作区：沙箱里本来就没有这个文件，
        # 给逻辑路径是假的「能打开」，所以回宿主绝对路径，并在 hint 里说明。
    except Exception:  # noqa: BLE001 - 策略读不到就按 local 处理，不影响出图
        logger.warning("[image_generation] 读取沙箱策略失败，full_path 按宿主路径返回")

    width, height = _image_dimensions(data)
    parsed_ok = bool(width and height)
    if not parsed_ok:
        # 前端按宽高算占位比例，缺了会跳版。网关若回的是 jpg/webp，PNG 头解析不出来，
        # 就退回请求尺寸——它大概率等于真实尺寸，总比让前端拿到 null 强。
        fallback = _SIZE_RE.match(requested_size or "")
        if fallback:
            width = int(fallback.group(1))
            height = int(fallback.group(2))
    payload: dict[str, Any] = {
        "filename": artifact.filename,
        "mime_type": artifact.mime_type or mime,
        "size": artifact.size or len(data),
        "width": width,
        "height": height,
        # 工作区相对路径：模型可原样复述，也能直接当 edit_image 的 image 参数
        # （_read_source_image 会把相对路径拼到当前用户工作区下）。
        "path": rel_path,
        # 完整路径必须按**当前执行环境**给，否则沙箱里打不开：docker/k8s 把宿主用户
        # 工作区挂到 /workspace，容器内看不到宿主绝对路径；local 策略反过来，Bash 就在
        # 宿主机上。统一走 resolve_sandbox_logical_root，别在这里硬编码 /workspace。
        "full_path": full_path,
        "download_url": artifact.download_url,
    }
    if host_path and host_path != full_path:
        # 沙箱策略下才有两个地址：full_path 是容器里能打开的，host_path 是服务器上的真实位置
        payload["host_path"] = host_path
    if not parsed_ok:
        payload["size_estimated"] = True
    # requested_size 为空表示「没指定尺寸、跟随原图」，这时不存在「要的和给的不一致」。
    if requested_size and width and height and f"{width}x{height}" != requested_size:
        # 网关对不支持的尺寸不会报错，只会静默按默认尺寸出图。记下真实尺寸，
        # 让模型能告诉用户「你要的是 1664x928，实际给的是这张」。
        payload["actual_size"] = f"{width}x{height}"
    return payload


@tool
async def generate_image(
    prompt: str,
    size: str | None = None,
    n: int | None = None,
) -> dict[str, Any]:
    """Generate an image from a text prompt and return ready-to-use download URLs.

    Use this when the user asks you to create/draw/produce a picture, poster, cover,
    illustration, icon or any other visual asset. Do not describe an image as if you
    had produced it — call this tool instead.

    ``prompt`` should be a self-contained visual description in the user's language,
    including subject, composition, colour and style. If the user only says something
    vague like "a poster for the annual meeting", expand it into a concrete scene
    description before calling.

    ``size`` is optional; when omitted the platform default is used. Pick it from the
    allowed list documented in the tool description (they are written as
    ``宽x高``, e.g. ``1664x928``). Never invent a size — an unsupported value is
    rejected by this tool with the list of allowed values.

    ``n`` is how many images to produce in this one call (capped by the platform
    limit shown in the tool description). Pass it only when the user explicitly asks
    for several options of the same picture (e.g. "给我两张挑一张" / "出 2 张不同构图");
    every image is billed separately, so leave it at 1 otherwise.
    """
    started = time.monotonic()

    config = await load_image_generation_config()
    if not config["enabled"]:
        return {
            "ok": False,
            "error": (
                "图像生成功能未开启：请联系管理员在「系统设置 → 图像生成」里打开开关，"
                "并确认当前智能体的工具清单中已勾选 generate_image。"
            ),
        }

    missing = [
        label
        for key, label in _FIELD_LABELS.items()
        if not str(_value_of(config, key) or "").strip()
    ]
    if missing:
        return {
            "ok": False,
            "error": (
                "图像生成配置不完整，缺少：" + "、".join(missing)
                + "。请管理员到「系统设置 → 图像生成」补齐后再试。"
            ),
        }

    try:
        api_key = _decode_api_key(config["api_key"])
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    text = str(prompt or "").strip()
    if not text:
        return {"ok": False, "error": "缺少 prompt：请给出想要生成的画面描述。"}
    # 与「测试生成」同一口径：超长描述只会把请求体再撑大一圈，对出图没有帮助。
    if len(text) > 2000:
        return {
            "ok": False,
            "error": "画面描述过长（上限 2000 字），请精简后重试。",
        }

    allowed_sizes = config["allowed_sizes"]
    target_size = config["default_size"]

    # 用户在输入框「图像参数」里点选的尺寸优先级最高：它是 execution_options 里的结构化参数，
    # 点过就代表明确意图，模型自己挑的值一律让位（否则「勾了 512 却出 1024」就成了玄学）。
    # 不在白名单时忽略并回落默认，而不是报错：用户看不到工具的返回值，报错只会变成一次
    # 莫名其妙的生成失败，且模型多半会拿同一个错值重试。
    preferred_size = normalize_size(get_execution_option("image_size"))
    if preferred_size and (not allowed_sizes or preferred_size in allowed_sizes):
        target_size = preferred_size
        logger.info("[image_generation] 采用用户指定尺寸 %s", preferred_size)
    else:
        if preferred_size:
            logger.warning(
                "[image_generation] 用户指定尺寸 %s 不在白名单 %s，回落默认尺寸 %s",
                preferred_size,
                allowed_sizes,
                target_size,
            )
        requested_size = size.strip() if isinstance(size, str) and size.strip() else ""
        if requested_size:
            normalized = normalize_size(requested_size)
            if normalized is None:
                return {
                    "ok": False,
                    "error": (
                        f"尺寸「{requested_size}」格式不对，必须写成 宽x高（例如 1664x928）。"
                        f"可用尺寸：{'、'.join(allowed_sizes) or '（未配置）'}"
                    ),
                }
            if allowed_sizes and normalized not in allowed_sizes:
                # 把可用值直接告诉模型，否则它只会原样重试同一个错误尺寸。
                return {
                    "ok": False,
                    "error": (
                        f"尺寸「{normalized}」不在允许范围内。可用尺寸："
                        f"{'、'.join(allowed_sizes)}。请从中挑一个最接近用户需求的。"
                    ),
                }
            target_size = normalized

    max_images = int(config["max_images_per_call"])
    requested_n = 1
    if n is not None:
        try:
            requested_n = int(n)
        except (TypeError, ValueError):
            requested_n = 1
    requested_n = max(1, requested_n)
    clamped = requested_n > max_images
    count = min(requested_n, max_images)

    full_prompt = text
    if config["prompt_prefix"]:
        full_prompt = f"{config['prompt_prefix']} {text}"

    # 注意：get_current_agent_context() 是同步的（读 contextvar），不要 await。
    context = get_current_agent_context()
    if context is None or getattr(context, "user_id", None) is None:
        return {"ok": False, "error": "当前会话缺少用户身份，无法保存生成的图片。"}

    images: list[dict[str, Any]] = []
    upstream_model = ""
    # 上游 usage 逐张累加。失败也要记：上游返回了 usage 就说明这次已经计费，
    # 「图没出来但钱花了」恰恰是最该留下痕迹的一种。
    usage_sum: dict[str, int] | None = None

    def _usage_meta() -> dict[str, Any]:
        return _build_image_usage(
            tool="generate_image",
            requested_count=count,
            succeeded_count=len(images),
            size=target_size,
            model=upstream_model or config["model"],
            upstream_tokens=usage_sum,
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )

    def _fail(message: str) -> dict[str, Any]:
        """失败收口：已经出来的图不能因为后面一张失败就一起丢掉。"""
        if not images:
            return {"ok": False, "error": message, "image_usage": _usage_meta()}
        return {
            "ok": True,
            "partial": True,
            "model": upstream_model or config["model"],
            "size": target_size,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
            "images": images,
            "image_usage": _usage_meta(),
            "warning": message,
            "hint": (
                "只成功了一部分：如实告诉用户成品有几张、为什么剩下的没出来，"
                "不要当成全部成功。仍然要用 markdown 图片语法引用已有的 download_url。"
            ),
        }

    for index in range(count):
        try:
            generated = await request_image_once(
                config=config,
                prompt=full_prompt,
                size=target_size,
                api_key=api_key,
            )
        except (_TransientError, PermissionError, ValueError) as exc:
            return _fail(str(exc))
        except Exception as exc:  # noqa: BLE001 - 兜底，避免工具抛栈打断整轮
            logger.exception("[generate_image] 调用图像模型失败")
            return _fail(f"调用图像模型失败：{_error_text(exc)}")

        if not upstream_model:
            upstream_model = str(generated["model"] or "").strip()
        usage_sum = _sum_upstream_usage(usage_sum, generated.get("usage"))

        try:
            images.append(
                await _publish_image(
                    generated["mime"],
                    generated["data"],
                    context=context,
                    index=index,
                    requested_size=target_size,
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("[generate_image] 产物登记失败")
            return _fail(f"图片已生成但保存失败：{_error_text(exc)}")

    result: dict[str, Any] = {
        "ok": True,
        "model": upstream_model or config["model"],
        "size": target_size,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "images": images,
        "image_usage": _usage_meta(),
        "hint": (
            "图片已保存为平台产物。请在最终回答里用 markdown 图片语法引用 download_url "
            "（形如 ![描述](download_url)），不要改写或猜测这个地址。"
            "每张图的 path 是相对**用户工作区根**的路径（generated/ 开头），"
            "不是相对当前会话目录 sessions/<id>/；模型别自己往前面拼目录。"
            "后续要用别的工具或脚本处理这张图，直接传这个 path，不要去拼文件名。"
            "full_path 是当前执行环境里能直接打开的完整路径（local 下是服务器绝对路径，"
            "docker/k8s 下是 /workspace 挂载路径）；host_path 只在两者不同时给出。"
            "只有 local / docker / k8s 会挂载用户工作区，e2b 与 ssh 沙箱内看不到这些文件。"
            "回答末尾为每张图另起一行写「文件：<path>」（用返回值里的 path 原文，"
            "不要写 full_path——那会把服务器内部路径暴露给终端用户），让用户知道文件在哪。"
        ),
    }
    mismatched = [img["actual_size"] for img in images if img.get("actual_size")]
    if mismatched:
        result["size_mismatch"] = True
        result["note"] = (
            f"你请求的尺寸是 {target_size}，但服务端实际返回的是 {'、'.join(mismatched)}。"
            "如实告诉用户实际尺寸，不要声称按原尺寸出图。"
        )
    if clamped:
        result["requested_n_clamped"] = True
        clamp_note = (
            f"单次最多生成 {max_images} 张，已按上限处理（你请求了 {requested_n} 张）。"
        )
        result["note"] = f"{result['note']} {clamp_note}" if result.get("note") else clamp_note
    return result


def _path_within(path: Path, root: Path) -> bool:
    """``path`` 是否位于 ``root`` 之内（两侧都已 resolve，防 ``..`` 穿越）。"""
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _pick_target_size(
    config: dict[str, Any],
    requested: str | None,
    *,
    follow_source_when_unset: bool = False,
) -> tuple[str, str | None]:
    """决定本次出图尺寸，返回 ``(尺寸, 错误文案)``。

    ``follow_source_when_unset`` 只给改图用：返回空串表示**请求体里不带 size**，
    让模型按原图比例出图。这一点很关键——原图是 928×1664 的竖版，若这里回落到
    默认的 1024x1024，用户拿到的就是一张被压成方形的图。

    与 ``generate_image`` 里的判定顺序保持一致：
    用户在输入框「图像参数」点选的尺寸优先级最高（结构化参数代表明确意图），
    其次是模型自己传的值，最后回落默认尺寸。不在白名单时**报错并列出可用值**，
    因为网关对不支持的尺寸不报错、只会静默按默认出图。
    """
    allowed_sizes = config["allowed_sizes"]
    target = config["default_size"]

    preferred = normalize_size(get_execution_option("image_size"))
    if preferred and (not allowed_sizes or preferred in allowed_sizes):
        return preferred, None
    if preferred:
        logger.warning(
            "[image_edit] 用户指定尺寸 %s 不在白名单 %s，回落默认尺寸 %s",
            preferred,
            allowed_sizes,
            target,
        )

    raw = requested.strip() if isinstance(requested, str) and requested.strip() else ""
    if not raw:
        return ("", None) if follow_source_when_unset else (target, None)
    normalized = normalize_size(raw)
    if normalized is None:
        return target, (
            f"尺寸「{raw}」格式不对，必须写成 宽x高（例如 1664x928）。"
            f"可用尺寸：{'、'.join(allowed_sizes) or '（未配置）'}"
        )
    if allowed_sizes and normalized not in allowed_sizes:
        return target, (
            f"尺寸「{normalized}」不在允许范围内。可用尺寸：{'、'.join(allowed_sizes)}。"
            "请从中挑一个最接近用户需求的。"
        )
    return normalized, None


def _looks_like_multiple(value: str) -> bool:
    """粗判「把好几张图塞进了一个只收一张的参数」。

    模型经常写成 ``a.png,b.png`` 或换行分隔，直接当成一个路径去读只会得到
    「找不到文件」，用户还得猜是哪里错了。只查分隔符，不查空格——路径本身
    可能带空格。
    """
    return any(ch in value for ch in ("\n", "\r", ",", "，", "、", ";"))


async def _read_source_image(image: str, *, context: Any) -> tuple[str, bytes]:
    """把图片引用解析成 ``(mime, bytes)``，并做归属、存在性与体积校验。

    两种来源都要支持：

    * 用户上传的附件——消息上下文里给的是工作区绝对路径；
    * 上一轮生成的成品——模型手里只有带 token 的 ``download_url``，
      所以要能从链接反查出产物、再回到本地文件。

    **归属校验不能省**：这些路径最终来自用户输入，直接 ``open()`` 等于开了一个
    读服务器任意文件的口子。范围收紧到「当前用户自己的工作区」。
    """
    raw = str(image or "").strip()
    if not raw:
        raise ValueError(
            "缺少 image：请给出一张要修改的图片——用户上传的附件路径，"
            "或之前生成图片的 download_url（要连 token 一起传）。"
        )

    from app.services.ai.runtime.agentscope.workspace import (
        resolve_workspace_root,
        resolve_workspace_user_key,
    )

    try:
        root = Path(await resolve_workspace_root(ensure_exists=False)).resolve()
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"无法定位用户工作区：{_error_text(exc)}") from exc

    # 用户名必须取 user_dimensions["user_name"]：AgentContext 没有 user_name 属性，
    # 只读属性会得到 None，算出的目录键退化成纯 user_id，与上传目录
    # （{user_name}__{user_id}）对不上——于是用户自己刚上传的图被判成「不在自己工作区」。
    user_name = (getattr(context, "user_dimensions", None) or {}).get(
        "user_name"
    ) or getattr(context, "user_name", None)
    try:
        user_key = resolve_workspace_user_key(
            user_id=getattr(context, "user_id", None),
            user_name=user_name,
        )
    except Exception as exc:  # noqa: BLE001
        # 不能退化成「整个工作区根」：那样其他用户的 uploads/generated 全都可读，
        # 等于把越权读取做成了兜底路径。算不出身份就拒绝，让用户重开会话。
        raise ValueError(
            "无法确认当前用户的工作区，出于安全考虑不能读取这张图片。请重新进入会话后再试。"
        ) from exc
    if not user_key:
        raise ValueError("无法确认当前用户的工作区，出于安全考虑不能读取这张图片。")
    scope = (root / user_key).resolve()

    match = _ARTIFACT_URL_RE.search(raw)
    if match:
        from app.services.ai.tools.generated_file_service import (
            resolve_workspace_artifact,
        )

        artifact = await resolve_workspace_artifact(match.group(1), match.group(2))
        if artifact is None:
            raise ValueError(
                "这张图已失效或不属于当前用户，没法再改它。"
                "请让用户重新上传原图，或重新生成一张。"
            )
        path = Path(artifact.path).resolve()
        if not _path_within(path, scope):
            raise ValueError(
                "这张图已失效或不属于当前用户，没法再改它。"
                "请让用户重新上传原图，或重新生成一张。"
            )
        if not path.is_file():
            raise ValueError("这张图的文件已经不在原位置了，请让用户重新上传或重新生成。")
    else:
        if raw == "/workspace" or raw.startswith("/workspace/"):
            rel = raw[len("/workspace") :].lstrip("/\\")
            candidate = scope / rel
        elif raw == f"/app/data/agent_workspaces/{user_key}" or raw.startswith(
            f"/app/data/agent_workspaces/{user_key}/"
        ):
            rel = raw[len(f"/app/data/agent_workspaces/{user_key}") :].lstrip("/\\")
            candidate = scope / rel
        else:
            candidate = Path(raw).expanduser()
            if not candidate.is_absolute():
                candidate = scope / candidate
        path = candidate.resolve()
        if not _path_within(path, scope):
            raise ValueError(
                "只能修改当前用户自己工作区里的图片（uploads/ 或 generated/）。"
                "如果用户想改的是别处的图片，请让他先上传。"
            )
        if not path.is_file():
            raise ValueError(f"找不到这张图：{path.name}，请让用户重新上传。")

    def _too_large(size: int) -> ValueError:
        return ValueError(
            f"这张图太大（{size / 1048576:.1f} MB），改图上限 "
            f"{MAX_SOURCE_IMAGE_BYTES // 1048576} MB（依赖里没有图像编解码库，"
            "平台无法自动压缩）。请让用户换一张更小的图，或先压缩后重新上传。"
        )

    # 先看大小再读：上传通道允许 20MB，改图上限 10MB——先整读等于把注定要被拒绝的
    # 文件完整读进内存（几个并发就是几百 MB）。读盘也放到线程里，不在事件循环上
    # 做同步 IO；stat 与 read 之间文件被替换时，由读后的二次复查兜底。
    try:
        stat_size = path.stat().st_size
    except OSError as exc:
        raise ValueError(f"读取这张图失败：{_error_text(exc)}") from exc
    if stat_size > MAX_SOURCE_IMAGE_BYTES:
        raise _too_large(stat_size)
    try:
        data = await asyncio.to_thread(path.read_bytes)
    except OSError as exc:
        # PermissionError / EIO / ESTALE 都不是 ValueError，任其逃出会破坏
        # 「工具只返回 dict」的契约，还会被运行时按 denied 记一笔并中断整轮对话。
        raise ValueError(f"读取这张图失败：{_error_text(exc)}") from exc
    if len(data) > MAX_SOURCE_IMAGE_BYTES:
        raise _too_large(len(data))
    mime = sniff_image_mime(data, strict=True)
    if not mime:
        raise ValueError("这个文件不是可识别的图片格式，改图只支持 PNG / JPG / WEBP。")
    return mime, data


@tool
async def edit_image(
    image: str,
    instruction: str,
    reference: str | None = None,
    size: str | None = None,
) -> dict[str, Any]:
    """Modify an existing picture according to an instruction, keeping everything else intact.

    Use this when the user wants to change something **inside** a picture they
    already have——把背景换掉、改画风、加减物件、把草图改成成品，而不是从零画一张新的。
    If the user wants a brand-new picture and only borrows the style or subject of
    an existing one, use generate_image instead.

    ``image`` is the picture to modify: the workspace path of an image the user
    uploaded, or the ``download_url`` of an image produced earlier in this
    conversation (pass the whole URL, including its ``token`` parameter).

    ``instruction`` is what to change, in the user's own language. Say explicitly
    what must stay the same when it matters, e.g.
    "把背景换成浅蓝色，杯子和拉花保持不动"。只说「改得好看点」这类要求没有可执行的结果。

    ``reference`` is an optional second picture that only informs **how** the result
    should look——配色、风格、光影、构图、材质。它本身不会被修改，也不会原样出现在
    结果里。典型用法：把「这张杯子的照片」改成「参考这张插画的配色」。
    只在用户确实给了两张图时才填；用户只给一张就别编一个出来。

    一次最多两张（主图 + 参考图）。这是刻意的限制，不是网关限制：网关虽接受 4 张，
    但实测 3 张开始走样、4 张会静默漏掉内容，2 张才是可靠区间。

    ``size`` is optional——省略时按原图比例出图，这对「只改内容」的诉求通常最合适。
    需要换输出尺寸时再从工具描述列出的尺寸里挑一个。
    """
    started = time.monotonic()

    config = await load_image_generation_config()
    if not config["enabled"]:
        return {
            "ok": False,
            "error": (
                "图像生成功能未开启：请联系管理员在「系统设置 → 图像生成」里打开开关，"
                "并确认当前智能体的工具清单中已勾选 edit_image。"
            ),
        }

    # 改图模型留空时跟随生图模型：把回退后的值写回 config，后面的「缺哪项」检查与
    # 请求体都用同一份口径，避免出现「生图模型配了、改图却报缺模型」的鬼故事。
    edit_model, _ = resolve_edit_model(config)
    config = {**config, "model": edit_model}

    missing = [
        label
        for key, label in _FIELD_LABELS.items()
        if not str(_value_of(config, key) or "").strip()
    ]
    if missing:
        return {
            "ok": False,
            "error": (
                "图像生成配置不完整，缺少：" + "、".join(missing)
                + "。请管理员到「系统设置 → 图像生成」补齐后再试。"
            ),
        }

    try:
        api_key = _decode_api_key(config["api_key"])
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    text = str(instruction or "").strip()
    if not text:
        return {
            "ok": False,
            "error": "缺少 instruction：请说明要把这张图改成什么样。",
        }
    if len(text) > 2000:
        return {
            "ok": False,
            "error": "改图要求过长（上限 2000 字），请精简后重试。",
        }

    # 模型经常把两张图塞进一个只收一张的参数（工具描述里要求过「任一参数都不要放多个
    # 路径」，但不保证照做）。不在这里拦，用户看到的会是「找不到这张图：a.png,b.png」，
    # 只会以为文件丢了。URL 里可能带逗号（签名参数），所以只对路径形态的入参判断。
    image_text = str(image or "").strip()
    if "://" not in image_text and _looks_like_multiple(image_text):
        return {
            "ok": False,
            "error": (
                "image 参数只能放一张图。第一张作为 image 传入，"
                "需要参考另一张时作为 reference 传入，一次最多两张。"
            ),
        }

    # get_current_agent_context() 是同步的（读 contextvar），不要 await。
    context = get_current_agent_context()
    if context is None or getattr(context, "user_id", None) is None:
        return {"ok": False, "error": "当前会话缺少用户身份，无法保存修改后的图片。"}

    try:
        source_mime, source_bytes = await _read_source_image(image, context=context)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    # 参考图是可选的第二张。它的错误要指名道姓，否则用户看到「找不到图片」
    # 会以为是主图丢了，转头去重新上传已经好好的那张。
    sources: list[tuple[str, bytes]] = [(source_mime, source_bytes)]
    reference_text = str(reference or "").strip()
    if reference_text:
        if _looks_like_multiple(reference_text):
            return {
                "ok": False,
                "error": (
                    "参考图只能给一张。把要改的那张作为 image 传入，"
                    "参考的那张作为 reference 传入，一共两张。"
                ),
            }
        try:
            reference_mime, reference_bytes = await _read_source_image(
                reference_text, context=context
            )
        except ValueError as exc:
            return {"ok": False, "error": f"参考图有问题：{exc}"}
        sources.append((reference_mime, reference_bytes))

    total_source_bytes = sum(len(item[1]) for item in sources)
    if total_source_bytes > MAX_TOTAL_SOURCE_BYTES:
        return {
            "ok": False,
            "error": (
                f"主图 + 参考图合计 {total_source_bytes / 1048576:.1f} MB，超过 "
                f"{MAX_TOTAL_SOURCE_BYTES // 1048576} MB 上限。"
                "两张图都会以 base64 塞进同一条请求，体积过大会被网关直接拒绝，"
                "请让用户换小一点的图，或只用一张。"
            ),
        }

    target_size, size_error = _pick_target_size(
        config, size, follow_source_when_unset=True
    )
    if size_error:
        return {"ok": False, "error": size_error}

    # 刻意不加 config['prompt_prefix']：那个前缀是给「从零画」用的风格引导，
    # 叠到改图的指令上会跟「保持主体不变」打架——用户要的是改一处，
    # 不是让整张图被重新描述一遍。改图的指令就是 instruction 本身。
    try:
        generated = await request_image_edit(
            config=config,
            prompt=text,
            size=target_size,
            api_key=api_key,
            source_images=sources,
        )
    except (_TransientError, PermissionError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - 兜底，避免工具抛栈打断整轮
        logger.exception("[edit_image] 调用图像模型失败")
        return {"ok": False, "error": f"调用图像模型失败：{_error_text(exc)}"}

    try:
        published = await _publish_image(
            generated["mime"],
            generated["data"],
            context=context,
            index=0,
            requested_size=target_size,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("[edit_image] 产物登记失败")
        # 已经出图、上游已经计费，只是落盘失败：这笔消耗必须留痕。
        return {
            "ok": False,
            "error": f"图片已生成但保存失败：{_error_text(exc)}",
            "image_usage": _build_image_usage(
                tool="edit_image",
                requested_count=1,
                succeeded_count=0,
                size=target_size or "跟随原图",
                model=str(generated["model"] or "").strip() or config["model"],
                upstream_tokens=generated.get("usage"),
                elapsed_ms=int((time.monotonic() - started) * 1000),
            ),
        }

    actual = published.get("actual_size") or (
        f"{published['width']}x{published['height']}"
        if published.get("width") and published.get("height")
        else ""
    )
    result: dict[str, Any] = {
        "ok": True,
        "model": str(generated["model"] or "").strip() or config["model"],
        # 空 target_size 表示没强制尺寸、按原图比例出图，如实说明而不是留一个空串。
        "size": target_size or actual or "跟随原图",
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "source": {"mime_type": source_mime, "bytes": len(source_bytes)},
        "reference": (
            {"mime_type": sources[1][0], "bytes": len(sources[1][1])}
            if len(sources) > 1
            else None
        ),
        "image": published,
        "image_usage": _build_image_usage(
            tool="edit_image",
            requested_count=1,
            succeeded_count=1,
            size=target_size or actual or "跟随原图",
            model=str(generated["model"] or "").strip() or config["model"],
            upstream_tokens=generated.get("usage"),
            elapsed_ms=int((time.monotonic() - started) * 1000),
        ),
        "note": (
            "这是基于原图修改的结果，原图没有被覆盖。"
            "path 是相对用户工作区根的路径，不是相对 sessions/<id>/。"
            "用 markdown 图片语法引用 download_url，并说明改了什么、什么没变。"
            "若这张还要接着改，把它的 path（工作区相对路径）作为下一次 image 参数传进来，"
            "比 download_url 少一次下载；需要完整路径时用 full_path。"
            "回答末尾另起一行写「文件：<path>」（只写 path，不要写 full_path），"
            "让用户知道文件在哪。"
        ),
    }
    if published.get("actual_size"):
        # 与 generate_image 保持同一形状（bool + 追加到 note）：同一个字段两种类型，
        # 模型每次看到的契约都不一样。
        result["size_mismatch"] = True
        result["note"] = (
            f"{result['note']} 你请求的尺寸是 {target_size}，"
            f"但服务端实际返回的是 {published['actual_size']}。如实告诉用户实际尺寸。"
        )
    return result


def _value_of(config: dict[str, Any], key: str) -> Any:
    """把配置键映射回规范化后的字段名。"""
    return {
        "image_api_base_url": config.get("api_base_url"),
        "image_api_key": config.get("api_key"),
        "image_model": config.get("model"),
    }.get(key, "")


def _apply_preview_overrides(
    config: dict[str, Any],
    *,
    enabled: bool | None = None,
    allowed_sizes: list[str] | None = None,
    prompt_prefix: str | None = None,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """把设置页上「改了但还没保存」的配置叠到库里那份之上，只对这次测试生效。

    不叠的话，测试通过/失败说的都是上一套配置：管理员把超时从 30 改成 120、
    点测试仍然 30 秒断，只会得出「改了没用」的结论。
    """
    merged = dict(config)
    if enabled is not None:
        merged["enabled"] = bool(enabled)
    if allowed_sizes is not None:
        # 白名单可能被贴上 ``1024*1024`` / ``1024X1024``，先归一成后端认的写法，
        # 否则测试会报「尺寸不在允许范围内」，而界面上明明是同一档。
        normalized = [normalize_size(item) for item in allowed_sizes]
        merged["allowed_sizes"] = [item for item in normalized if item]
    if prompt_prefix is not None:
        merged["prompt_prefix"] = str(prompt_prefix).strip()
    if timeout_seconds is not None and float(timeout_seconds) > 0:
        merged["timeout_seconds"] = float(timeout_seconds)
    return merged


async def preview_image_generation(
    *,
    prompt: str,
    size: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    api_format: str | None = None,
    # 「改了还没保存」的覆盖项，见 _apply_preview_overrides。
    enabled: bool | None = None,
    allowed_sizes: list[str] | None = None,
    prompt_prefix: str | None = None,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """「系统设置 → 图像生成 → 测试生成」用的一次性调用：**不落盘、不发布产物**。

    配置字段留空就用库里已保存的值，填了就用传进来的值——管理员改完地址/模型还没保存
    也能先试通。密钥尤其要这样处理：设置页手里是脱敏串（``abc****wxyz``），拿它去调
    只会 401，只能回落到库里的真实值。

    成功时把图片编码成 data URL 直接回给设置页预览；响应体是几 MB 级别的 base64，
    这是一次性验证场景，可以接受（换成产物链接就意味着要落盘，「不落库」就不成立了）。
    """
    text = str(prompt or "").strip()
    if not text:
        raise ValueError("请先填写要生成的画面描述")
    if len(text) > 2000:
        raise ValueError("画面描述过长（上限 2000 字），请精简后重试")

    config = _apply_preview_overrides(
        await load_image_generation_config(),
        enabled=enabled,
        allowed_sizes=allowed_sizes,
        prompt_prefix=prompt_prefix,
        timeout_seconds=timeout_seconds,
    )
    if not config["enabled"]:
        raise ValueError(
            "图像生成总开关未开启，请先打开开关（测试同样走真实调用，需要开关打开）"
        )

    effective_base = str(base_url or "").strip().rstrip("/") or config["api_base_url"]
    if not effective_base:
        raise ValueError("请先填写 API 地址")
    effective_model = str(model or "").strip() or config["model"]
    if not effective_model:
        raise ValueError("请先填写或选择图像模型")

    # 格式也必须能覆盖：管理员刚把协议从聊天改成原生、还没保存就点「测试生成」，
    # 若这里读库里的旧值，测出来的结果是上一个协议的，等于假装测过了。
    raw_format = str(api_format or "").strip()
    effective_format = raw_format if raw_format in API_FORMATS else config["api_format"]

    raw_key = str(api_key or "").strip()
    if raw_key and "****" in raw_key:
        raw_key = ""  # 脱敏串不是密钥
    effective_key = _decode_api_key(raw_key or config["api_key"])
    if not effective_key:
        raise ValueError("请先填写 API 密钥")

    allowed = config["allowed_sizes"]
    target_size = config["default_size"]
    requested = str(size or "").strip()
    if requested:
        normalized = normalize_size(requested)
        if normalized is None:
            raise ValueError(
                f"尺寸「{requested}」格式不对，必须写成 宽x高（例如 1664x928）"
            )
        if allowed and normalized not in allowed:
            raise ValueError(
                f"尺寸「{normalized}」不在允许范围内，可用：{'、'.join(allowed)}"
            )
        target_size = normalized

    full_prompt = f"{config['prompt_prefix']} {text}" if config["prompt_prefix"] else text
    generated = await request_image_once(
        config={
            **config,
            "api_base_url": effective_base,
            "model": effective_model,
            "api_format": effective_format,
        },
        prompt=full_prompt,
        size=target_size,
        api_key=effective_key,
    )

    mime = generated["mime"]
    data = generated["data"]
    # 预览要把整图编码成 data URL 塞进 JSON 响应，几 MB 的 base64 会直接把设置页拖慢；
    # 一个没按尺寸出图的上游更是能回几十 MB。超限就只报错，不把图回给浏览器。
    if len(data) > MAX_PREVIEW_DATA_URL_BYTES:
        raise ValueError(
            f"测试返回的图片过大（{len(data) / 1048576:.1f} MB），超过预览上限 "
            f"{MAX_PREVIEW_DATA_URL_BYTES // 1048576} MB。请检查网关是否忽略了尺寸参数。"
        )
    width, height = _image_dimensions(data)
    return {
        "image": f"data:{mime};base64,{base64.b64encode(data).decode()}",
        "mime_type": mime,
        "width": width,
        "height": height,
        "size": target_size,
        "model": generated["model"] or effective_model,
        # 把实际生效的协议回给设置页：两种协议的出图体积/画质差很多，
        # 排查「为什么这次出来的图不一样」时这是第一个该看的字段。
        "api_format": effective_format,
        "bytes": len(data),
        "elapsed_ms": generated["elapsed_ms"],
    }


async def preview_image_edit(
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    api_format: str | None = None,
    enabled: bool | None = None,
    timeout_seconds: float | None = None,
    fallback_model: str | None = None,
) -> dict[str, Any]:
    """「系统设置 → 图像生成 → 测试改图」用的一次性调用：**不落盘、不发布产物**。

    存在的理由：配置一个「能文生图但不能改图」的模型（例如只有 ``openai`` 端点的
    ``kolors``）是完全合法的，「测试生成」也会通过，但改图会全 500。这一项专门回答
    「这个模型到底能不能吃图输入」，答案是花一次调用换来的，比事后看用户报错便宜。

    用内置样图，指令固定为换背景——改动肉眼可验。错误按「是不是改图能力问题」分成
    两类回给设置页：能力问题要引导去换模型，其余按普通连通性错误处理。

    返回值里 ``api_format`` 是**实际生效**的改图协议，``model_source`` 说明改图模型是
    「跟随生图」还是「单独指定」——设置页靠这两项说清「这次到底按哪套配置跑的」。
    """
    config = _apply_preview_overrides(
        await load_image_generation_config(),
        enabled=enabled,
        timeout_seconds=timeout_seconds,
    )
    if not config["enabled"]:
        raise ValueError(
            "图像生成总开关未开启，请先打开开关（测试同样走真实调用，需要开关打开）"
        )

    effective_base = str(base_url or "").strip().rstrip("/") or config["api_base_url"]
    if not effective_base:
        raise ValueError("请先填写 API 地址")
    # 模型同样支持「界面上改了还没保存就测」，三种入参必须分开处理：
    #   model=None      → 界面没动这一项，按库里配置走（含「跟随」回退）；
    #   model="xxx"     → 界面指定了模型（含从列表选的），用它；
    #   model=""（空串）→ 界面点了「跟随生图」但还没保存，用界面上当前的生图模型回退。
    # 少了第三种就会踩坑：库里原先配了自定义改图模型，界面清空后测试仍用旧模型，
    # 结果徽标还显示「改图指定」，用户会以为自己的清空没生效。
    requested_model = None if model is None else str(model).strip()
    if requested_model:
        effective_model, model_source = requested_model, "custom"
    elif model is not None:
        effective_model = str(fallback_model or "").strip() or config["model"]
        model_source = "follow"
    else:
        effective_model, model_source = resolve_edit_model(config)
    if not effective_model:
        raise ValueError("请先填写或选择图像模型（改图模型留空时会跟随生图模型）")

    # 协议三档都真正生效：测的就是界面上选的那一档。认不出的值忽略（与测试生成同口径），
    # 否则一次手滑就把测试结论换成另一条端点的。
    effective_format = config["edit_api_format"]
    raw_format = str(api_format or "").strip()
    if raw_format in EDIT_API_FORMATS:
        effective_format = raw_format

    raw_key = str(api_key or "").strip()
    if raw_key and "****" in raw_key:
        raw_key = ""  # 脱敏串不是密钥
    effective_key = _decode_api_key(raw_key or config["api_key"])
    if not effective_key:
        raise ValueError("请先填写 API 密钥")

    sample = base64.b64decode(TEST_EDIT_SAMPLE_PNG_B64)
    # 尺寸跟随样图：不传 size 时模型按原图比例出图，正是改图的常规用法。
    target_size = ""
    instruction = "把背景换成浅蓝色，主体保持不变"

    try:
        generated = await request_image_edit(
            config={
                **config,
                "api_base_url": effective_base,
                "model": effective_model,
                "edit_api_format": effective_format,
            },
            prompt=instruction,
            size=target_size,
            api_key=effective_key,
            source_images=[("image/png", sample)],
        )
    except EditProtocolError:
        # 协议层已经翻译过（端点不存在 / 网关没解析 multipart / 无可用渠道），
        # 再进下面的关键词判断只会把它改写成「换个模型」，把排查方向带偏。
        raise
    except (_TransientError, PermissionError, ValueError) as exc:
        message = str(exc)
        lowered = message.lower()
        # 401/403 明确是鉴权/权限问题，不能误判为「模型不支持改图」。
        is_auth_error = any(
            token in lowered for token in ("返回 401", "返回 403", "unauthorized", "invalid api key")
        )
        # 网关在不支持改图的模型（如 kolors）上会回 500 do_request_failed（抛 PermissionError）
        # 或 200 但不含图片（抛 ValueError），两条路都要给出换模型的人话引导。
        if not is_auth_error and any(
            token in lowered
            for token in (
                "no image",
                "没有返回图片",
                "do_request_failed",
                "upstream error",
                "not support",
                "unsupported",
            )
        ):
            raise ValueError(
                f"这个模型看起来不支持改图（{_error_text(exc)}）。"
                "改图需要能接收图片输入的多模态图像模型，请换一个模型再试。"
            ) from exc
        if isinstance(exc, (_TransientError, PermissionError)):
            raise ValueError(f"连接图像服务失败：{exc}") from exc
        raise

    mime = generated["mime"]
    data = generated["data"]
    # 预览要把整图编码成 data URL 塞进 JSON 响应，几 MB 的 base64 会直接把设置页拖慢；
    # 一个没按尺寸出图的上游更是能回几十 MB。超限就只报错，不把图回给浏览器。
    if len(data) > MAX_PREVIEW_DATA_URL_BYTES:
        raise ValueError(
            f"测试返回的图片过大（{len(data) / 1048576:.1f} MB），超过预览上限 "
            f"{MAX_PREVIEW_DATA_URL_BYTES // 1048576} MB。请检查网关是否忽略了尺寸参数。"
        )
    width, height = _image_dimensions(data)
    return {
        "image": f"data:{mime};base64,{base64.b64encode(data).decode()}",
        "mime_type": mime,
        "width": width,
        "height": height,
        "size": f"{width}x{height}" if width and height else "跟随原图",
        "model": generated["model"] or effective_model,
        "api_format": effective_format,
        # 模型来源：follow=跟随生图模型，custom=单独指定。设置页据此显示徽标，
        # 排查「换了改图模型怎么没生效」时这是第一眼要看的东西。
        "model_source": model_source,
        "bytes": len(data),
        "elapsed_ms": generated["elapsed_ms"],
        "instruction": instruction,
        "supports_edit": True,
    }


async def list_image_models(
    *,
    base_url: str | None = None,
    api_key: str | None = None,
) -> dict[str, Any]:
    """拉取 ``GET {API 地址}/models``，供系统设置里的「从列表选择」用。

    由后端代发而不是前端直连：密钥只应留在后端，且浏览器直连第三方网关会被跨域拦下。
    允许传入尚未保存的地址/密钥，这样管理员可以先验证再保存。
    """
    config = await load_image_generation_config()
    target_base = str(base_url or "").strip().rstrip("/") or config["api_base_url"]
    if not target_base:
        raise ValueError("请先填写 API 地址")

    target_key = str(api_key or "").strip()
    if target_key and "****" in target_key:
        target_key = ""  # 脱敏串不是密钥，回落库里解密后的真实密钥
    if not target_key:
        target_key = _decode_api_key(config["api_key"])

    url = f"{target_base}/models"
    headers: dict[str, str] = {}
    if target_key:
        headers["Authorization"] = f"Bearer {target_key}"

    try:
        async with httpx.AsyncClient(timeout=20.0, trust_env=False) as client:
            response = await client.get(url, headers=headers)
    except (httpx.TransportError, httpx.TimeoutException) as exc:
        raise ValueError(f"连接失败：{_error_text(exc)}") from exc

    if response.status_code >= 400:
        raise ImageUpstreamError(response.status_code, response.text[:400])
    try:
        payload = response.json()
    except ValueError as exc:
        raise ValueError("接口返回的不是合法 JSON") from exc

    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise ValueError("接口返回里没有 data 数组")

    models: list[str] = []
    for item in items:
        if isinstance(item, dict):
            model_id = str(item.get("id") or "").strip()
        else:
            model_id = str(item or "").strip()
        if model_id and model_id not in models:
            models.append(model_id)
    models.sort()
    return {"models": models, "endpoint": url, "count": len(models)}
