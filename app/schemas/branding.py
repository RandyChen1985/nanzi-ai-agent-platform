from pydantic import BaseModel

from app.services.branding_settings_service import (
    DEFAULT_ICON_URL,
    DEFAULT_LOGIN_SUBTITLE,
    DEFAULT_PRODUCT_NAME,
    DEFAULT_AGENT_NAME,
)


class BrandingSettings(BaseModel):
    enabled: bool = False
    product_name: str = DEFAULT_PRODUCT_NAME
    login_subtitle: str = DEFAULT_LOGIN_SUBTITLE
    icon_url: str = DEFAULT_ICON_URL
    hide_login_sso: bool = False
    hide_version_link: bool = False
    contact_markdown: str = ""
    copyright_text: str = ""
    default_agent_name: str = DEFAULT_AGENT_NAME


class BrandingSettingsUpdate(BrandingSettings):
    """品牌字段更新。

    刻意**不**接收 ``apple_touch_icon_params``：桌面图标的参数必须和它的合成图同一次写入
    （两个上传通道），否则管理员在编辑器里拖了参数却没点「应用」、顺手点了页面底部的
    「保存品牌配置」，就会出现「库里参数是新的、/apple-touch-icon.png 还是旧图」的静默不一致。
    前端多传这个字段会被 pydantic 忽略，不会报错。
    """


class PublicBrandingResponse(BaseModel):
    enabled: bool = False
    product_name: str
    login_subtitle: str
    icon_url: str
    hide_login_sso: bool = False
    hide_version_link: bool = False
    contact_markdown: str = ""
    copyright_text: str = ""
    default_agent_name: str
