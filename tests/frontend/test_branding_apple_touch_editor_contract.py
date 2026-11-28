"""iPhone 桌面图标编辑器（预览 + 可调参数 + 折叠）契约。

需求来源（用户）：桌面图标原本是「全自动合成、看不到、改不了」，只能在 iPhone 上删了重加才知道长什么样。
原型确认后做成：品牌个性化里一块可折叠的「iPhone 桌面图标」，带 180×180 预览、内容占比滑块、
背景五选一（含自定义双色渐变）、「从原图取色」，以及「未生成时用现有原图补生成」。

锁四件事：
1. 参数化合成工具的默认值与后端一致，且 `cover` 走铺满、透明底一律先铺背景（不出黑角）；
2. 组件提供折叠 + 摘要 + 状态徽标，折叠状态记在 localStorage；
3. 配置页接线：上传原图带上当前参数、复位与保存时同步桌面图标状态；
4. 后端提供「只写参数」「只提交合成图」的通道，且旧上传路径不会把参数冲掉。
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
UTIL = (ROOT / "frontend/src/utils/appleTouchIcon.ts").read_text(encoding="utf-8")
COMPONENT = (ROOT / "frontend/src/components/system/BrandingAppleTouchIcon.vue").read_text(encoding="utf-8")
SYSTEM_CONFIG = (ROOT / "frontend/src/views/SystemConfig.vue").read_text(encoding="utf-8")
ENDPOINTS = (ROOT / "app/api/portal/endpoints/system.py").read_text(encoding="utf-8")
SERVICE = (ROOT / "app/services/branding_settings_service.py").read_text(encoding="utf-8")


def test_util_defaults_mirror_backend_and_cover_mode_fills_the_canvas():
    # 前后端默认参数必须一致，否则「没调过参数」的实例会来回抖动
    for ts_snippet, py_snippet in (
        ("scale: 0.72,", '"scale": 0.72,'),
        ("background: 'gradient',", '"background": "gradient",'),
        ("color1: '#4c4ce6',", '"color1": "#4c4ce6",'),
        ("color2: '#4464ee',", '"color2": "#4464ee",'),
        ("gradient: true,", '"gradient": True,'),
    ):
        assert ts_snippet in UTIL, ts_snippet
        assert py_snippet in SERVICE, py_snippet
    # cover / 满版：走 max（铺满），普通模式走 min（内缩）
    assert "normalized.background === 'cover' || metrics.coverage >= APPLE_TOUCH_FULL_BLEED_RATIO" in UTIL
    assert "Math.max(APPLE_TOUCH_ICON_SIZE / naturalWidth, APPLE_TOUCH_ICON_SIZE / naturalHeight)" in UTIL
    assert "Math.min(box / naturalWidth, box / naturalHeight)" in UTIL
    # 背景永远先铺：透明源图的四角透出背景，而不是 iOS 的黑底
    compose_fn = UTIL[UTIL.index("export async function buildAppleTouchIconCanvas("):]
    compose_fn = compose_fn[: compose_fn.index("\n}\n")]
    assert "applyBackground(ctx, APPLE_TOUCH_ICON_SIZE, normalized)" in compose_fn
    # 只在该函数体内比较先后：measureImage 里也有一次 drawImage（采样用），全局比会误判
    assert compose_fn.index("applyBackground(ctx, APPLE_TOUCH_ICON_SIZE, normalized)") < compose_fn.index("ctx.drawImage(")


def test_component_offers_collapse_preview_and_adjustments():
    # 折叠：头部可点、键盘可用、状态记在本机
    assert 'role="button"' in COMPONENT
    assert ':aria-expanded="!collapsed"' in COMPONENT
    assert "@keydown=\"onHeadKeydown\"" in COMPONENT
    assert "nanzi_branding_apple_touch_collapsed" in COMPONENT
    assert 'v-show="!collapsed"' in COMPONENT
    # 预览：合成结果 180、iOS 桌面观感、折叠摘要小图
    assert 'ref="outputCanvas" width="180" height="180"' in COMPONENT
    assert 'ref="homeCanvas" width="180" height="180"' in COMPONENT
    assert 'ref="miniCanvas" width="36" height="36"' in COMPONENT
    # 调整：滑块 + 五选一背景 + 自定义双色 + 取色
    assert 'min="50"' in COMPONENT and 'max="100"' in COMPONENT
    assert "APPLE_TOUCH_BACKGROUND_OPTIONS" in COMPONENT
    assert "pickColorFromIcon" in COMPONENT
    assert 'type="color"' in COMPONENT
    # 未生成时按钮改成「补生成」，并把参数一并提交
    assert "用当前原图生成" in COMPONENT
    assert "form.append('apple_touch_scale'" in COMPONENT
    assert "'/api/portal/system/branding/icon/apple-touch'" in COMPONENT
    # 白底 + 白 logo 的对比度提醒（原型里踩到的坑）
    assert "sourceMetrics.value.brightness > 200" in COMPONENT


def test_system_config_wires_params_into_upload_and_reset():
    assert "import BrandingAppleTouchIcon from '../components/system/BrandingAppleTouchIcon.vue'" in SYSTEM_CONFIG
    assert ':ready-url="brandingConfig.apple_touch_icon_url"' in SYSTEM_CONFIG
    assert 'v-model="brandingConfig.apple_touch_icon_params"' in SYSTEM_CONFIG
    assert '@saved="onAppleTouchIconSaved"' in SYSTEM_CONFIG
    # 上传原图时用当前参数合成，并把参数一起提交（否则每次换图桌面图标都回默认样式）
    assert "buildAppleTouchIconBlob(uploadFile, touchParams)" in SYSTEM_CONFIG
    assert "form.append('apple_touch_background', touchParams.background)" in SYSTEM_CONFIG
    # 上传/还原接口返回的桌面图标状态要写回本地状态
    assert "brandingConfig.value.apple_touch_icon_url = res.data.apple_touch_icon_url ?? null" in SYSTEM_CONFIG
    assert "brandingConfig.value.apple_touch_icon_url = res.data?.apple_touch_icon_url ?? null" in SYSTEM_CONFIG


def test_backend_offers_dedicated_channels_without_clobbering_params():
    # 只写参数：上传图标时不走 update_settings 全量写，避免漏字段把品牌名重置
    assert "async def save_apple_touch_params(" in SERVICE
    assert "BrandingSettingsService.save_apple_touch_params(" in ENDPOINTS
    # 只提交合成图（改参数 / 老数据补生成）
    assert '@router.post("/branding/icon/apple-touch")' in ENDPOINTS
    assert "apple_touch_icon: UploadFile = File(...)" in ENDPOINTS
    # 旧上传路径：没带合成图时不写参数、也不删旧图（瞬时合成失败不该毁掉可用图标）
    upload_fn = ENDPOINTS[ENDPOINTS.index("async def upload_branding_icon("):]
    upload_fn = upload_fn[: upload_fn.index('@router.post("/branding/icon/apple-touch")')]
    assert "if apple_touch_data is not None:" in upload_fn
    assert "os.remove(apple_touch_path)" not in upload_fn
    assert "params = stored.get(\"apple_touch_icon_params\") or {}" in upload_fn
    # 参数只允许由上传通道落库：PUT /branding 不接受该字段
    update_body = ENDPOINTS[ENDPOINTS.index("async def update_branding_settings("):]
    update_body = update_body[: update_body.index("async def upload_branding_icon(")]
    assert "apple_touch_icon_params" not in update_body
    # 管理端读接口要告诉前端「有没有生成过」
    assert 'settings["apple_touch_icon_url"] = _apple_touch_icon_url()' in ENDPOINTS


def test_component_flags_unsaved_adjustments():
    """参数调了但没点「应用」时，预览是新的、桌面上还是旧的——必须显式提示。"""
    assert "const hasPendingChanges = computed(" in COMPONENT
    assert "lastAppliedParams" in COMPONENT
    assert 'title="参数已调整，尚未应用到桌面图标"' in COMPONENT
    # 按钮文案不折行：窄容器下整块换行，而不是把「恢复默认参数」拆成两行
    actions_css = COMPONENT[COMPONENT.index(".actions {"):]
    actions_css = actions_css[: actions_css.index("}")]
    assert "flex-wrap: wrap;" in actions_css
    btn_css = COMPONENT[COMPONENT.index(".btn {"):]
    btn_css = btn_css[: btn_css.index("}")]
    assert "white-space: nowrap;" in btn_css
    pending_css = COMPONENT[COMPONENT.index(".pending-note {"):]
    pending_css = pending_css[: pending_css.index("}")]
    assert "white-space: nowrap;" in pending_css
    assert "lastAppliedParams.value = appliedParams" in COMPONENT


def test_preview_is_composed_once_and_throttled():
    """三个预览 canvas 必须复用同一次合成结果，否则拖滑块时每帧要解码+编码六次。"""
    compose_once = COMPONENT[COMPONENT.index("async function refreshPreview() {"):]
    compose_once = compose_once[: compose_once.index("\n}\n")]
    assert "buildAppleTouchIconCanvas(icon, params.value)" in compose_once
    assert compose_once.count("buildAppleTouchIconCanvas(") == 1
    assert compose_once.count("paintIconToCanvas(") == 3
    # 过期结果直接丢弃：快速拖动时先发后到的旧参数不能覆盖新画面
    assert "if (seq !== previewSeq) return" in compose_once
    # 高频 input 合并到下一帧
    assert "requestAnimationFrame(" in COMPONENT
    assert "() => schedulePreview()" in COMPONENT
    # 亮度只在原图变化时测，不跟着参数重复解码
    assert "measureSourceMetrics(props.iconUrl)" in COMPONENT
    metrics_watch = COMPONENT[COMPONENT.index("watch(\n  () => props.iconUrl,"):]
    metrics_watch = metrics_watch[: metrics_watch.index("},") + 2]
    assert "refreshSourceMetrics" in metrics_watch
    # 卸载后不再让待执行帧去解码
    assert "cancelAnimationFrame(frameHandle)" in COMPONENT


def test_state_sync_after_generate_and_icon_gating():
    """重新生成/上传后用当前参数即已应用；没有自定义品牌图标时不允许拿默认图去合成。"""
    ready_watch = COMPONENT[COMPONENT.index("watch(\n  () => props.readyUrl,"):]
    ready_watch = ready_watch[: ready_watch.index("},") + 2]
    assert "lastAppliedParams.value = { ...props.modelValue }" in ready_watch
    assert ':icon-url="isCustomBrandingIcon ? brandingConfig.icon_url : \'\'"' in SYSTEM_CONFIG
    # 版本串毫秒级：同一秒内两次应用也能换 URL
    assert "int(os.path.getmtime(path) * 1000)" in ENDPOINTS


def test_full_bleed_source_disables_the_scale_slider():
    """源图自带底板时缩放不起作用——滑块要禁用并说明，而不是让人拖了没反应。"""
    assert "APPLE_TOUCH_FULL_BLEED_RATIO" in COMPONENT
    assert "const isFullBleedSource = computed(" in COMPONENT
    assert ':disabled="!canEdit || params.background === \'cover\' || isFullBleedSource"' in COMPONENT
    assert "内容占比对它不起作用" in COMPONENT


def test_put_branding_never_persists_unapplied_params():
    """页面底部「保存品牌配置」不能把编辑器里没点「应用」的参数写库，否则参数与 PNG 脱钩。"""
    from pathlib import Path as _Path

    schema = (_Path(__file__).resolve().parents[2] / "app/schemas/branding.py").read_text(encoding="utf-8")
    # 类体里不能有该字段的声明（docstring 里提到这个词是允许的）
    assert "apple_touch_icon_params:" not in schema
    assert "class BrandingSettingsUpdate(BrandingSettings):" in schema
    assert "刻意**不**接收" in schema
