"""品牌个性化：桌面端实时预览与表单分组重构前端契约。

对应原型：`prototypes/2026-12-14-branding-settings-preview.html`。
锁定以下行为：
1. 桌面端采用左右双栏布局，右侧 sticky 展示实时预览；移动端（<lg）隐藏右侧预览，仅展示单栏表单；
2. 表单拆分为「品牌标识 / 登录页定制 / 关于与联系信息」3 个场景分组，版权信息支持多行 textarea，Logo 路径默认折叠；
3. 吸底保存栏显示未保存变更数与放弃更改按钮；
4. 实时预览支持「登录页 / 工作台与标签页 / 关于弹窗 / iPhone 桌面」4 个场景、跟随编辑项高亮、关闭总开关回退默认品牌预览，并复用 renderMarkdown 渲染联系信息。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SYS_CFG = ROOT / "frontend/src/views/SystemConfig.vue"
PREVIEW = ROOT / "frontend/src/components/system/BrandingLivePreview.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_system_config_branding_uses_desktop_split_layout_and_hides_preview_on_mobile():
    src = _read(SYS_CFG)
    assert "import BrandingLivePreview" in src
    assert "w-full lg:grid lg:h-full lg:min-h-0 lg:grid-cols-[minmax(0,1.04fr)_minmax(0,0.96fr)]" in src
    assert '<aside class="hidden lg:flex lg:flex-col lg:h-full lg:min-h-0 lg:overflow-y-auto custom-scrollbar pb-1">' in src
    assert "<BrandingLivePreview" in src
    # POST /branding/icon 仅存文件不落库，不能把未保存的 icon_url 提前写进 brandingSavedSnapshot
    upload_fn = src[src.index("const uploadBrandingIconDirectly ="):]
    upload_fn = upload_fn[: upload_fn.index("const isCustomBrandingIcon =")]
    assert "brandingSavedSnapshot.value.icon_url" not in upload_fn


def test_system_config_branding_groups_fields_and_adds_sticky_save_bar():
    src = _read(SYS_CFG)
    # 3 个分组卡片标题
    assert "品牌标识" in src
    assert "登录页定制" in src
    assert "关于与联系信息" in src
    # 版权信息升级为支持换行的 textarea
    assert 'v-model="brandingConfig.copyright_text"' in src
    assert 'rows="2"' in src
    # Logo 自定义路径折叠开关
    assert "brandingShowCustomIconUrl" in src
    assert "自定义路径" in src
    # 吸底保存栏与未保存变更计数
    assert "brandingDirtyCount" in src
    assert "discardBrandingChanges" in src
    assert "放弃更改" in src


def test_live_preview_supports_four_scenes_focus_sync_and_default_fallback():
    src = _read(PREVIEW)
    assert "DEFAULT_BRANDING" in src
    assert "renderMarkdown" in src
    for label in ("登录页", "工作台与标签页", "关于弹窗", "iPhone 桌面"):
        assert label in src
    assert "跟随编辑项" in src
    assert "总开关已关闭 · 预览默认品牌" in src
    assert "FIELD_TO_TAB" in src
    assert "triggerHighlight" in src
    # 图片加载失败时安全兜底为默认图标，且不使用 Tailwind 3 不存在的 prose-xs
    assert "onIconError" in src
    assert "onIosIconError" in src
    assert "prose-xs" not in src
    assert "forceSwitch?: boolean" in src
