import json
import os
import re
import time
from typing import Any, Dict, Optional

from app.services.config_service import ConfigService

# 提示词中使用的平台品牌名：未启用品牌个性化时的兜底文案。
# 注意与前端展示用的 DEFAULT_PRODUCT_NAME 区分——后者用于侧栏/登录页 logo 文案。
DEFAULT_PLATFORM_BRAND_NAME = "Mozi·数字员工平台"

# 提示词品牌名缓存：提示词拼装链路是同步的，无法 await 配置读取，
# 因此这里维护进程内缓存，由异步侧刷新（启动预热 / 配置更新 / 前端拉取品牌时顺带刷新）。
_PROMPT_BRAND_NAME_TTL_SECONDS = 60.0

DEFAULT_PRODUCT_NAME = "Mozi·数字员工平台"
DEFAULT_LOGIN_SUBTITLE = "Your Intelligent Agent Platform"
DEFAULT_ICON_URL = "/favicon.png"

# 品牌图标上传目录（与 main.py 里 `/branding` 静态挂载同源）。
BRANDING_UPLOAD_DIR = "data/branding"

# Apple touch icon 单独一份文件。
#
# iOS「添加到主屏幕」只认 index.html 里硬编码的 `/apple-touch-icon.png`，不会跟随
# `link[rel="icon"]` 的运行时改写；而它又要求满版不透明（iOS 自己套圆角、垫黑底，
# 透明四角在桌面上就是黑边）。所以品牌自定义图标上传时，由前端在浏览器里合成为
# 180×180 满版 PNG 一起提交，落盘成这个文件，再由后端的固定路径路由按品牌开关分流。
APPLE_TOUCH_ICON_FILENAME = "icon-apple-touch.png"
DEFAULT_AGENT_NAME = "Mozi"
# 出厂品牌名：读取时映射到当前默认，已改过的自定义名不动，也不回写库。
_LEGACY_DEFAULT_AGENT_NAMES = frozenset({
    "南孜智能助手",
    "南孜 · 智能助手",
    "NanZi · AI",
})
_LEGACY_PRODUCT_NAMES = frozenset({
    "NanZi AI Agent",
    "NanZi智能体平台",
    "NanZi · 智能体平台",
    "NanZi Platform",
})


def _normalize_default_agent_name(value: Optional[str]) -> str:
    name = (value or "").strip()
    if not name or name in _LEGACY_DEFAULT_AGENT_NAMES:
        return DEFAULT_AGENT_NAME
    return name


def _normalize_product_name(value: Optional[str]) -> str:
    name = (value or "").strip()
    if not name or name in _LEGACY_PRODUCT_NAMES:
        return DEFAULT_PRODUCT_NAME
    return name


#: iPhone 桌面图标（apple touch icon）的合成参数，存成单个 JSON 配置键。
#:
#: 放在 ``branding`` 分类下有两个原因：① 不污染「参数配置」页的分类列表
#: （``ConfigService.get_all_configs_grouped`` 会跳过 ``branding`` / ``internal``）；
#: ② 与品牌其它字段同源，保存品牌设置时一起写，不会出现「图变了参数没变」。
APPLE_TOUCH_PARAMS_KEY = "branding.apple_touch_icon"

APPLE_TOUCH_ICON_MIN_SCALE = 0.5
APPLE_TOUCH_ICON_MAX_SCALE = 1.0
#: 背景模式：品牌渐变 / 纯白 / 纯黑 / 原图铺满 / 自定义颜色
APPLE_TOUCH_BACKGROUND_MODES = ("gradient", "white", "black", "cover", "custom")
DEFAULT_APPLE_TOUCH_PARAMS: Dict[str, Any] = {
    "scale": 0.72,
    "background": "gradient",
    "color1": "#4c4ce6",
    "color2": "#4464ee",
    "gradient": True,
}

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _coerce_scale(value: Any) -> float:
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return DEFAULT_APPLE_TOUCH_PARAMS["scale"]
    if number != number:  # NaN
        return DEFAULT_APPLE_TOUCH_PARAMS["scale"]
    return round(min(APPLE_TOUCH_ICON_MAX_SCALE, max(APPLE_TOUCH_ICON_MIN_SCALE, number)), 2)


def _coerce_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return default


def _coerce_color(value: Any, default: str) -> str:
    text = str(value or "").strip()
    return text.lower() if _HEX_COLOR_RE.match(text) else default


def normalize_apple_touch_params(raw: Any) -> Dict[str, Any]:
    """把任意来源（前端表单 / 库里旧 JSON / 缺省）收敛成合法参数。

    非法字段逐项回退默认值而不是整组丢弃：管理员调好的缩放不该因为颜色写错就一起没了。
    """
    if not isinstance(raw, dict):
        return dict(DEFAULT_APPLE_TOUCH_PARAMS)
    background = str(raw.get("background") or "").strip().lower()
    if background not in APPLE_TOUCH_BACKGROUND_MODES:
        background = DEFAULT_APPLE_TOUCH_PARAMS["background"]
    return {
        "scale": _coerce_scale(raw.get("scale", DEFAULT_APPLE_TOUCH_PARAMS["scale"])),
        "background": background,
        "color1": _coerce_color(raw.get("color1"), DEFAULT_APPLE_TOUCH_PARAMS["color1"]),
        "color2": _coerce_color(raw.get("color2"), DEFAULT_APPLE_TOUCH_PARAMS["color2"]),
        "gradient": _coerce_bool(raw.get("gradient"), DEFAULT_APPLE_TOUCH_PARAMS["gradient"]),
    }


def parse_apple_touch_params(value: Any) -> Dict[str, Any]:
    """解析库里的 JSON 字符串；空值、坏 JSON、非对象一律回退默认参数。"""
    if isinstance(value, dict):
        return normalize_apple_touch_params(value)
    text = str(value or "").strip()
    if not text:
        return dict(DEFAULT_APPLE_TOUCH_PARAMS)
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return dict(DEFAULT_APPLE_TOUCH_PARAMS)
    return normalize_apple_touch_params(parsed)


def serialize_apple_touch_params(params: Any) -> str:
    """归一化后序列化：库里永远只存这一种形状，前端不必猜兼容分支。"""
    return json.dumps(normalize_apple_touch_params(params), ensure_ascii=False, sort_keys=True)


class BrandingSettingsService:
    CONFIG_ENABLED = "branding.enabled"
    CONFIG_PRODUCT_NAME = "branding.product_name"
    CONFIG_LOGIN_SUBTITLE = "branding.login_subtitle"
    CONFIG_ICON_URL = "branding.icon_url"
    CONFIG_HIDE_LOGIN_SSO = "branding.hide_login_sso"
    CONFIG_HIDE_VERSION_LINK = "branding.hide_version_link"
    CONFIG_CONTACT_MARKDOWN = "branding.contact_markdown"
    CONFIG_COPYRIGHT_TEXT = "branding.copyright_text"
    CONFIG_DEFAULT_AGENT_NAME = "branding.default_agent_name"
    CONFIG_APPLE_TOUCH_PARAMS = APPLE_TOUCH_PARAMS_KEY

    # 进程内提示词品牌名缓存（同步读取路径用）
    _prompt_brand_name: Optional[str] = None
    _prompt_brand_name_cached_at: float = 0.0
    # 单协程内正在刷新标志，避免缓存过期的瞬间被并发请求重复打穿配置读取
    _prompt_brand_name_refreshing: bool = False

    @classmethod
    def _store_prompt_brand_name(cls, raw: Dict[str, Any]) -> str:
        """把原始品牌设置折算成提示词品牌名并写入缓存。"""
        if raw.get("enabled"):
            name = (raw.get("product_name") or "").strip() or DEFAULT_PLATFORM_BRAND_NAME
        else:
            name = DEFAULT_PLATFORM_BRAND_NAME
        cls._prompt_brand_name = name
        cls._prompt_brand_name_cached_at = time.monotonic()
        return name

    @classmethod
    async def refresh_prompt_brand_name(cls) -> str:
        """异步刷新提示词品牌名缓存，返回最新品牌名。"""
        try:
            raw = await cls.get_raw_settings()
        except Exception:
            # 配置读取失败时保留旧值，仅重置时间戳避免高频重试
            cls._prompt_brand_name_cached_at = time.monotonic()
            return cls._prompt_brand_name or DEFAULT_PLATFORM_BRAND_NAME
        return cls._store_prompt_brand_name(raw)

    @classmethod
    async def refresh_prompt_brand_name_if_stale(cls) -> str:
        """缓存过期时刷新提示词品牌名，未过期直接返回缓存值。

        供异步请求入口调用（路由分诊），避免在同步提示词拼装路径里创建后台任务。
        """
        if (
            cls._prompt_brand_name is not None
            and (time.monotonic() - cls._prompt_brand_name_cached_at) < _PROMPT_BRAND_NAME_TTL_SECONDS
        ):
            return cls._prompt_brand_name
        if cls._prompt_brand_name_refreshing:
            # 已有协程在刷新：本次直接返回旧值，避免并发重复读取配置
            return cls._prompt_brand_name or DEFAULT_PLATFORM_BRAND_NAME
        cls._prompt_brand_name_refreshing = True
        try:
            return await cls.refresh_prompt_brand_name()
        finally:
            cls._prompt_brand_name_refreshing = False

    @classmethod
    def get_prompt_brand_name(cls) -> str:
        """同步读取提示词品牌名缓存（纯读、无副作用）。

        启用品牌个性化时返回 ``branding.product_name``，否则返回
        :data:`DEFAULT_PLATFORM_BRAND_NAME`。缓存由启动预热、保存品牌配置、
        前端拉取品牌信息以及 :meth:`refresh_prompt_brand_name_if_stale` 刷新。
        """
        return cls._prompt_brand_name or DEFAULT_PLATFORM_BRAND_NAME

    @staticmethod
    async def _get_bool(key: str, default: bool = False) -> bool:
        val = await ConfigService.get(key)
        if val is None:
            return default
        return str(val).strip().lower() == "true"

    @classmethod
    async def get_raw_settings(cls) -> Dict[str, Any]:
        return {
            "enabled": await cls._get_bool(cls.CONFIG_ENABLED, False),
            "product_name": _normalize_product_name(
                await ConfigService.get(cls.CONFIG_PRODUCT_NAME, DEFAULT_PRODUCT_NAME)
            ),
            "login_subtitle": (await ConfigService.get(cls.CONFIG_LOGIN_SUBTITLE, DEFAULT_LOGIN_SUBTITLE) or "").strip()
            or DEFAULT_LOGIN_SUBTITLE,
            "icon_url": (await ConfigService.get(cls.CONFIG_ICON_URL, DEFAULT_ICON_URL) or "").strip()
            or DEFAULT_ICON_URL,
            "hide_login_sso": await cls._get_bool(cls.CONFIG_HIDE_LOGIN_SSO, False),
            "hide_version_link": await cls._get_bool(cls.CONFIG_HIDE_VERSION_LINK, False),
            "contact_markdown": (await ConfigService.get(cls.CONFIG_CONTACT_MARKDOWN, "")) or "",
            "copyright_text": (await ConfigService.get(cls.CONFIG_COPYRIGHT_TEXT, "")) or "",
            "default_agent_name": _normalize_default_agent_name(
                await ConfigService.get(cls.CONFIG_DEFAULT_AGENT_NAME, DEFAULT_AGENT_NAME)
            ),
            "apple_touch_icon_params": parse_apple_touch_params(
                await ConfigService.get(cls.CONFIG_APPLE_TOUCH_PARAMS, "")
            ),
        }

    @classmethod
    async def get_public_branding(cls) -> Dict[str, Any]:
        """前端展示用：未启用个性化时返回默认品牌，开关项均为默认展示行为。"""
        raw = await cls.get_raw_settings()
        # 前端加载品牌信息时顺带刷新提示词品牌名缓存，减少一次配置读取。
        cls._store_prompt_brand_name(raw)
        if not raw["enabled"]:
            return {
                "enabled": False,
                "product_name": DEFAULT_PRODUCT_NAME,
                "login_subtitle": DEFAULT_LOGIN_SUBTITLE,
                "icon_url": DEFAULT_ICON_URL,
                "hide_login_sso": False,
                "hide_version_link": False,
                "contact_markdown": "",
                "copyright_text": "",
                "default_agent_name": DEFAULT_AGENT_NAME,
            }
        return {
            "enabled": True,
            "product_name": raw["product_name"],
            "login_subtitle": raw["login_subtitle"],
            "icon_url": raw["icon_url"],
            "hide_login_sso": raw["hide_login_sso"],
            "hide_version_link": raw["hide_version_link"],
            "contact_markdown": raw["contact_markdown"],
            "copyright_text": raw["copyright_text"],
            "default_agent_name": _normalize_default_agent_name(raw["default_agent_name"]),
        }

    @staticmethod
    def resolve_apple_touch_icon_path(
        *,
        enabled: bool,
        icon_url: str,
        custom_icon_path: str,
        default_icon_path: str,
    ) -> Optional[str]:
        """决定 ``/apple-touch-icon.png`` 该回哪张图；两张都不可用时返回 ``None``。

        只有「品牌已启用 + ``icon_url`` 指向上传文件 + 合成图确实存在」三条同时成立才用自定义图：
        ``icon_url`` 被手填成外链时无法保证满版不透明，宁可回退默认图，也不要把一张透明四角的
        图送到 iOS 桌面上（iOS 会给透明区域垫黑底）。
        """
        uses_uploaded_icon = bool(enabled) and (icon_url or "").strip().startswith("/branding/icon.")
        if uses_uploaded_icon and os.path.isfile(custom_icon_path):
            return custom_icon_path
        return default_icon_path if os.path.isfile(default_icon_path) else None

    @classmethod
    async def reset_icon(cls, changed_by: str = "system") -> Dict[str, Any]:
        """把品牌图标还原为平台默认图标（``DEFAULT_ICON_URL``），返回最新原始配置。

        只重置 ``branding.icon_url`` 一个键，不影响其他品牌字段的编辑状态。
        """
        await ConfigService.set_config(
            cls.CONFIG_ICON_URL,
            DEFAULT_ICON_URL,
            description="Logo / Favicon 地址",
            category="branding",
            changed_by=changed_by,
        )
        # 桌面图标的合成参数跟着回默认：还原图标却留着上一家品牌的配色/比例很怪
        await ConfigService.set_config(
            cls.CONFIG_APPLE_TOUCH_PARAMS,
            serialize_apple_touch_params(DEFAULT_APPLE_TOUCH_PARAMS),
            description="iPhone 桌面图标合成参数（缩放 / 背景）",
            category="branding",
            changed_by=changed_by,
        )
        return await cls.get_raw_settings()

    @classmethod
    async def save_apple_touch_params(
        cls,
        params: Any,
        changed_by: str = "system",
    ) -> Dict[str, Any]:
        """只写 iPhone 桌面图标的合成参数，不触碰品牌其它字段。

        上传图标时如果走 ``update_settings`` 全量写，就得把其余字段原样带回去，
        一旦漏字段就会把品牌名/副标题静默重置；这里只动一个键。
        """
        normalized = normalize_apple_touch_params(params)
        await ConfigService.set_config(
            cls.CONFIG_APPLE_TOUCH_PARAMS,
            serialize_apple_touch_params(normalized),
            description="iPhone 桌面图标合成参数（缩放 / 背景）",
            category="branding",
            changed_by=changed_by,
        )
        return normalized

    @classmethod
    async def update_settings(
        cls,
        *,
        enabled: bool,
        product_name: str,
        login_subtitle: str,
        icon_url: str,
        hide_login_sso: bool,
        hide_version_link: bool,
        contact_markdown: str,
        copyright_text: str,
        default_agent_name: str,
        apple_touch_icon_params: Optional[Dict[str, Any]] = None,
        changed_by: str = "system",
    ) -> None:
        await ConfigService.set_config(
            cls.CONFIG_ENABLED,
            "true" if enabled else "false",
            description="是否启用品牌个性化",
            category="branding",
            changed_by=changed_by,
        )
        await ConfigService.set_config(
            cls.CONFIG_PRODUCT_NAME,
            (product_name or DEFAULT_PRODUCT_NAME).strip(),
            description="产品名称（浏览器标题、侧栏、登录页）",
            category="branding",
            changed_by=changed_by,
        )
        await ConfigService.set_config(
            cls.CONFIG_LOGIN_SUBTITLE,
            (login_subtitle or DEFAULT_LOGIN_SUBTITLE).strip(),
            description="登录页副标题",
            category="branding",
            changed_by=changed_by,
        )
        await ConfigService.set_config(
            cls.CONFIG_ICON_URL,
            (icon_url or DEFAULT_ICON_URL).strip(),
            description="Logo / Favicon 地址",
            category="branding",
            changed_by=changed_by,
        )
        await ConfigService.set_config(
            cls.CONFIG_HIDE_LOGIN_SSO,
            "true" if hide_login_sso else "false",
            description="登录页隐藏 SSO 登录",
            category="branding",
            changed_by=changed_by,
        )
        await ConfigService.set_config(
            cls.CONFIG_HIDE_VERSION_LINK,
            "true" if hide_version_link else "false",
            description="侧栏版本号取消 GitHub 外链",
            category="branding",
            changed_by=changed_by,
        )
        await ConfigService.set_config(
            cls.CONFIG_CONTACT_MARKDOWN,
            contact_markdown or "",
            description="联系信息 Markdown（个人中心 → 关于）",
            category="branding",
            changed_by=changed_by,
        )
        await ConfigService.set_config(
            cls.CONFIG_COPYRIGHT_TEXT,
            copyright_text or "",
            description="登录页底部版权文案",
            category="branding",
            changed_by=changed_by,
        )
        await ConfigService.set_config(
            cls.CONFIG_DEFAULT_AGENT_NAME,
            (default_agent_name or DEFAULT_AGENT_NAME).strip(),
            description="默认智能助手名称",
            category="branding",
            changed_by=changed_by,
        )
        if apple_touch_icon_params is not None:
            await ConfigService.set_config(
                cls.CONFIG_APPLE_TOUCH_PARAMS,
                serialize_apple_touch_params(apple_touch_icon_params),
                description="iPhone 桌面图标合成参数（缩放 / 背景）",
                category="branding",
                changed_by=changed_by,
            )
        # 配置保存后立即刷新提示词品牌名，避免本进程内继续使用旧品牌名。
        await cls.refresh_prompt_brand_name()
