"""文件分享「内容模式 / 纯净访客页 / 已分享标识」的接线契约。

三块改动共同的失效方式是**接线漏一处**，而且都不会报错，只会静默不生效：

- 后端裁掉了字段，前端不按开关判断，就会把「null」渲染成「永久有效」这种**更糟的假信息**；
- 工作空间拿绝对路径去对后端的 `rel_path`，索引永远对不上，行内胶囊一个都不显示；
- 弹窗提交漏了 `content_mode` / `viewer_options`，分享照建成功，但用户的勾选全白点了。

所以这里只读源码做结构断言，不起浏览器、不连库（与 `test_file_share_wiring_contract.py` 同一套路）。
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _root_template(source: str) -> str:
    """取 SFC 的**根** `<template>` 段（去掉注释后的可渲染文本）。

    必须用 `rindex`：组件里第一个 `</template>` 是内层 `<template v-if="viewMode === '…'">`
    的结束（`ShareFileDialog.vue` 里在第 36 行），用 `index` 截出来的只是 loading 骨架那
    一小段，「某段文案不许回来」这类**否定断言**于是永远通过、等于没写。这个坑踩过一次，
    别再改回 `index`。
    """
    start = source.index("<template>")
    end = source.rindex("</template>")
    return re.sub(r"<!--.*?-->", "", source[start:end], flags=re.S)


# ---------------------------------------------------------------------------
# API 层：字段名是前后端唯一契约，改名必须两边一起改
# ---------------------------------------------------------------------------


def test_api_types_expose_content_mode_and_viewer_options():
    source = _read("frontend/src/api/fileShare.ts")
    assert "export type FileShareContentMode = 'snapshot' | 'live'" in source
    assert "export interface FileShareViewerOptions" in source
    for key in (
        "hide_owner",
        "hide_brand",
        "hide_name",
        "hide_meta",
        "hide_expiry",
        "allow_download",
        "header_folded",
    ):
        assert key in source, f"viewer_options 少了 {key}"

    # 创建请求必须能带上这两项，否则弹窗里的勾选发不出去
    assert "content_mode?: FileShareContentMode" in source
    assert "viewer_options?: FileShareViewerOptions" in source

    # 列表里的三个新字段：路径用于回填文件行，source_* 用于「快照已落后」提示
    for field in ("rel_path?: string", "source_changed?: boolean", "source_missing?: boolean"):
        assert field in source, field


def test_api_exposes_content_mode_switch_and_rel_path_filter():
    source = _read("frontend/src/api/fileShare.ts")
    assert "export async function updateFileShareContentMode(" in source
    assert "/content-mode" in source
    # 弹窗打开时只拉这个文件的链接，而不是把全量拉回来再筛
    assert "rel_path?: string" in source


# ---------------------------------------------------------------------------
# 访客页：裁剪必须靠显式开关判断，不能靠字段缺失去猜
# ---------------------------------------------------------------------------


def test_visitor_page_reads_viewer_ui_instead_of_guessing():
    """`hide_expiry` 会把 `expires_at` 置空——若前端不查开关，会把 7 天渲染成「永久有效」。"""
    source = _read("frontend/src/views/SharedFile.vue")
    assert "viewer_ui?.hide_expiry" in source
    assert "viewer_ui?.hide_meta" in source
    assert "viewer_ui?.allow_download" in source
    assert "viewer_ui?.hide_brand" in source
    assert "showExpiryChip" in source
    # 有效期胶囊的出现条件必须同时看开关，不能只看 expires_at 是否为空
    expiry_block = source[source.index("const showExpiryChip") : source.index("const showExpiryChip") + 200]
    assert "hideExpiry" in expiry_block


def test_visitor_page_switches_footer_between_snapshot_and_live():
    source = _read("frontend/src/views/SharedFile.vue")
    assert "content_mode === 'live'" in source
    assert "内容跟随源文件更新" in source
    # 实时模式下失效原因不能再说「文件已被更新」
    assert "源文件已被分享人删除或移出了工作区" in source


def test_visitor_page_hides_download_but_backend_still_gates():
    """前端隐藏按钮只是体验；真正的边界是后端 403，两者都要在。"""
    source = _read("frontend/src/views/SharedFile.vue")
    assert 'v-if="allowDownload"' in source
    assert "仅预览" in source


def test_brand_bar_can_hide_platform_identity():
    source = _read("frontend/src/components/share/ShareBrandBar.vue")
    assert "hideBrand?: boolean" in source
    assert 'v-if="!hideBrand"' in source
    # 默认必须仍然显示：会话分享页与密码卡都需要让访客知道链接来自哪个系统
    assert "hideBrand: false" in source


def test_document_title_follows_hide_brand():
    """只挡住页面、没挡住标签页，等于「隐藏品牌」只做了一半。

    断言要精确到那个 watch 里：`document.title` 在 boot() 里也出现过一次，
    从全文第一个 `document.title` 往后切 800 字会切到 boot 那段，误判成没接。
    """
    source = _read("frontend/src/views/SharedFile.vue")
    assert "noBrand" in source
    watch_start = source.index("brandName.value, hideBrand.value")
    watch_block = source[watch_start : watch_start + 600]
    assert "document.title" in watch_block
    assert "hideBrand" in source[source.index("watch(") :]


# ---------------------------------------------------------------------------
# 工作空间：索引按 rel_path 建，绝不能用绝对路径
# ---------------------------------------------------------------------------


def test_workspace_builds_share_index_by_rel_path():
    source = _read("frontend/src/views/WorkspaceManage.vue")
    assert "listFileShares({ include_revoked: false })" in source
    assert "function relPathOf(" in source
    # 相对路径换算要真的把工作区根切掉，否则键永远对不上
    assert "startsWith(`${root}/`)" in source
    assert "full.slice(root.length + 1)" in source
    # 索引按「来源 + 空间 + 种类 + 相对路径」分组（shareRowKey），否则个人/团队与文件/目录会串
    assert "const key = shareRowKey(row)" in source
    assert "index[key]" in source


def test_shared_index_declared_before_visible_items():
    """`onlyShared` / `shareIndex` 必须声明在 `visibleItems` **之前**。

    `visibleItems` 的 getter 读了这两者（`sharesFor()` 里读 `shareIndex`）。它们原先声明在
    文件后段（5500 行附近），setup 期间只要有人求值一次 `visibleItems`，就会访问未初始化的
    `const` → `Cannot access 'Bt' before initialization`（TDZ）→ 整个工作空间白屏，
    而类型检查、模板编译、契约测试全都会通过（这是个纯运行期顺序问题）。
    """
    source = _read("frontend/src/views/WorkspaceManage.vue")
    vi = source.index("const visibleItems = computed(")
    assert source.index("const onlyShared = ref(false)") < vi, "onlyShared 必须在 visibleItems 之前声明"
    assert source.index("const shareIndex = ref<Record<string, FileShareItem[]>>({})") < vi, (
        "shareIndex 必须在 visibleItems 之前声明（sharesFor 会读它）"
    )
    assert source.index("const teamShareIdentityCacheStamp = computed(") < vi, (
        "teamShareIdentityCacheStamp 必须在 visibleItems 之前声明（teamShareIdentityForItem 会读它）"
    )


def test_workspace_filters_by_shared_and_exposes_chip():
    source = _read("frontend/src/views/WorkspaceManage.vue")
    assert "const onlyShared = ref(false)" in source
    # 过滤必须真的作用在 visibleItems 上，否则勾了没反应；且回收站/虚拟根要排除
    assert "if (onlyShared.value && !inTrash.value && !isVirtualRoot.value)" in source
    # 跨目录清单入口与本目录过滤是两件事，都要在。
    # 按钮文案为了省空间只留「已分享」，完整语义在 title 里——两者都要断言，防止只改文案把语义弄丢。
    assert "openAllSharesDrawer" in source
    assert "<span>已分享</span>" in source
    assert "只看当前目录里已分享的文件" in source


def test_workspace_rows_show_shared_badge():
    source = _read("frontend/src/views/WorkspaceManage.vue")
    # 列表 / 表格 / 卡片三个视图各渲染一次；文案由 `shareChipLabel` 统一产出（带条数与模式）
    assert source.count("{{ shareChipLabel(item) }}") >= 3, "行内「已分享」胶囊必须在各个视图里都渲染"
    assert "function shareChipLabel(" in source
    assert "shareChipTitle(item)" in source
    # 目录与回收站里不该出现（目录不能分享；回收站里的文件路径已不在原处）
    assert "!item.is_dir" in source
    assert "!inTrash" in source


def test_workspace_shared_badge_not_inside_thumbnail_container():
    """卡片视图的胶囊必须在**信息栏**里。

    缩略图容器是 `overflow-hidden` + 图片 `w-full`，胶囊塞进去会被裁掉、或者把图片挤变形。
    第一版就是这么放错的（缩略图里一个、表格目录分支里一个 button 套 button 的死代码）。
    """
    source = _read("frontend/src/views/WorkspaceManage.vue")
    thumb_start = source.index('class="relative flex aspect-[4/3] w-full')
    thumb_end = source.index("</div>", source.index("canSelect(item) || canSelectTrash(item)", thumb_start))
    assert "shareChipLabel" not in source[thumb_start:thumb_end]
    # 表格视图的目录分支里也不该有（`v-if="item.is_dir"` 内嵌的 button 里再放一个按钮是非法 HTML）
    dir_branch_start = source.index('<button\n                  v-if="item.is_dir"')
    dir_branch_end = source.index("</button>", dir_branch_start)
    assert "shareChipLabel" not in source[dir_branch_start:dir_branch_end]


def test_share_filter_skips_trash_and_virtual_root():
    """「只看已分享」在回收站里不能生效。

    回收站条目是 `.trash/...`，索引里永远没有记录；而开关本身在回收站里是隐藏的
    （`v-if="!inTrash"`），过滤一生效用户就看到「回收站空了」，且找不到能关它的入口。
    """
    source = _read("frontend/src/views/WorkspaceManage.vue")
    assert "onlyShared.value && !inTrash.value && !isVirtualRoot.value" in source
    # 空态文案里 `inTrash` 必须排在 `onlyShared` 之前，否则回收站会说「这个目录没有分享过的文件」
    assert source.count('inTrash ? "回收站是空的" : onlyShared ?') == 3


def test_share_drawer_passes_share_id_on_row_actions():
    """抽屉里的「作废 / 改模式」必须带上 `row.share_id`。

    第一版把事件参数丢了（子组件抛的是模式，监听却按 `(id, mode)` 解构），结果
    父组件拿着 `undefined` / `'live'` 去请求，判定 404——**功能完全不可用**，
    而「参数个数不对」这种错误类型检查与 token 级契约都发现不了。
    """
    source = _read("frontend/src/components/workspace/FileShareListDrawer.vue")
    assert "@revoke=\"() => emit('revoke', row.share_id)\"" in source
    assert "@toggle-mode=\"(mode) => emit('toggle-mode', row.share_id, mode)\"" in source
    # 两种形态（分组 / 平铺）都要接：漏一处就让其中一种视图里的按钮失效
    assert source.count("row.share_id, mode") == 2
    assert source.count("emit('revoke', row.share_id)") == 2


def test_pure_page_hides_brand_on_lock_and_gone_cards():
    """纯净页在「需要密码」与「链接失效」两张卡上也不能露出平台品牌。

    密码卡是访客看到的**第一屏**，它带着 logo 与产品名的话，「不暴露平台」已经漏了。
    """
    for rel in (
        "frontend/src/components/share/ShareLockCard.vue",
        "frontend/src/components/share/ShareGoneCard.vue",
    ):
        source = _read(rel)
        assert "hideBrand?: boolean" in source, rel
        assert ':hide-brand="hideBrand"' in source, rel

    page = _read("frontend/src/views/SharedFile.vue")
    assert page.count(':hide-brand="hideBrand"') >= 3  # 密码卡 + 失效卡 + 不可预览品牌条
    # 隐藏有效期时密码卡不能把 7 天说成「永久有效」
    assert ':expiry-label="showExpiryChip ? expiryLeftLabel : \'\'"' in page


def test_visitor_can_hide_floating_chrome_but_always_restore():
    """访客要能把浮动工具栏叉掉，但必须永远回得来。

    分享出去的常常是整页 HTML 报告，左上文件胶囊与右上操作胶囊正好压在报告页头与右上角，
    页脚还占一行。分享人的「顶栏默认收起」只能收起、不能彻底消失，所以给访客自己一个开关。

    但**只做"能隐藏"是危险的**：关掉工具栏就把下载与复制链接的入口藏进了死路，比遮挡更糟。
    因此必须有唤回手柄，且偏好按分享 id 记忆（给 A 报告关掉的，不该影响 B 报告）。
    """
    page = _read("frontend/src/views/SharedFile.vue")
    for flag in ("hideFileChip", "hideActionChip"):
        assert f"const {flag} = ref(false)" in page, flag
        assert f"{flag} = true" in page, f"{flag} 缺少叉掉入口"
    # 任一被隐藏 → 出现唤回手柄；点击恢复全部
    assert 'v-if="chromeAnyHidden"' in page
    assert "function restoreChrome()" in page
    assert "⋯ 工具" in page
    # 偏好按分享记忆
    assert "file_share_chrome:" in page
    # 打印时手柄不该出现（打印是另一种"纯净"场景）
    assert "print:hidden" in page
    # 已移除多余页脚栏，手柄直接贴在最底部
    assert "fixed bottom-3 right-3" in page


def test_visitor_headers_do_not_depend_on_cropped_mime():
    """`/raw` 的 Content-Type 必须由文件本身推出，不能依赖被展示开关裁剪过的 meta。

    `hide_meta` 若把 `mime_type` 清空，端点会回落 `application/octet-stream`，而所有访客
    响应都带 `nosniff` → HTML/PDF 的 iframe 不渲染；「纯净页」恰好是 hide_meta + 不可下载，
    两者叠加访客**完全看不到内容**。
    """
    endpoint = _read("app/api/v1/endpoints/file_share.py")
    assert "_transport_media_type" in endpoint
    # 精确到表达式：函数注释里会引用这个旧写法解释为什么要改，全文否定匹配会把注释也算成违规
    assert 'meta.get("mime_type") or "application/octet-stream"' not in endpoint
    service = _read("app/services/file_share_service.py")
    crop_block = service[service.index('if options["hide_meta"]:'):]
    crop_block = crop_block[:crop_block.index("if options[\"hide_expiry\"]")]
    assert 'mime_type = ""' not in crop_block, "hide_meta 不能清空 mime_type"


def test_workspace_mounts_share_drawer():
    source = _read("frontend/src/views/WorkspaceManage.vue")
    assert "<FileShareListDrawer" in source
    assert ":grouped=" in source
    assert "@toggle-mode=" in source
    assert "@revoke=" in source


def test_share_drawer_is_presentational_only():
    """数据与请求都留在父组件：否则「作废后要不要刷新索引」会散落在两个文件里。"""
    source = _read("frontend/src/components/workspace/FileShareListDrawer.vue")
    assert "listFileShares(" not in source
    assert "revokeFileShare(" not in source
    assert "updateFileShareContentMode(" not in source
    # 按文件分组 + 就地切模式
    assert "rel_path" in source
    assert "改为实时跟随" in source
    assert "切回快照" in source


# ---------------------------------------------------------------------------
# 弹窗：四态 + 提交带新字段
# ---------------------------------------------------------------------------


def test_dialog_is_four_state_and_lists_existing_shares():
    source = _read("frontend/src/components/ShareFileDialog.vue")
    for state in ("'loading'", "'list'", "'create'", "'result'"):
        assert state in source, f"弹窗缺少 {state} 态"
    # 已有链接要先列出来，能复用就不新建（照会话分享的四态骨架）
    assert "listFileShares(" in source
    assert "rel_path" in source


def test_dialog_submits_content_mode_and_viewer_options():
    source = _read("frontend/src/components/ShareFileDialog.vue")
    assert "content_mode:" in source
    assert "viewer_options:" in source
    assert "isSensitiveName" in source  # 敏感文件名的确认提示保留
    # 词表刻意不含 export：太宽会把「准备给别人看的导出报表」也标成敏感，提示常态化后
    # 用户就会无视它，真正该确认的合同/名单反而漏看
    hint = source[source.index("const isSensitiveName") : source.index("const isSensitiveName") + 400]
    assert "export" not in hint
    assert "合同" in hint and "名单" in hint


def test_more_settings_sits_outside_the_scroll_area():
    """「更多设置」必须在滚动区**之外**（常驻在底部操作栏上方）。

    它原先放在滚动区末尾：表单稍长（多一条历史提示或屏幕矮一点）就滚出可视区，
    用户根本不知道下面还有设置——「看不见 = 不存在」。max-h-80vh 只保证「创建分享点得到」，
    管不了可发现性。
    """
    source = _read("frontend/src/components/ShareFileDialog.vue")
    idx = source.index("更多设置</span>")
    before = source[:idx]
    fixed = before.rfind('shrink-0 border-t border-gray-100 px-5 pb-2 pt-2')
    scroll = before.rfind('min-h-0 flex-1 overflow-y-auto px-5 pb-1')
    assert fixed > 0, "「更多设置」应位于固定区容器里"
    assert fixed > scroll, "「更多设置」不能留在滚动区里，否则会被滚出可视区"

    # 与顶部「返回已有分享（N 历史）」重复的那条提示条已删除，别再回来占一行
    assert "该文件曾有" not in _root_template(source)


def test_dialog_keeps_height_guard():
    """内容再高也不能让「创建分享」出屏：80vh + 内部滚动 + 底部固定，缺一条都会复现原问题。"""
    source = _read("frontend/src/components/ShareFileDialog.vue")
    assert "max-h-[80vh]" in source
    assert "overflow-y-auto" in source


def test_dialog_dedupes_fingerprint_warning():
    """常驻黄框与内容模式两卡的说明重复，已被收敛进卡片；不能在重写时又加回去。

    只看**根** `<template>` 段（`_root_template`）：script 的注释里会引用那句原文
    （解释为什么删掉它），拿全文做否定匹配会把解释当成违规。
    """
    source = _read("frontend/src/components/ShareFileDialog.vue")
    rendered = _root_template(source)
    assert "此刻的文件内容指纹" not in rendered, (
        "那条常驻警告条与内容模式卡片的说明重复，且多占约 76px 高度，已删除"
    )
    # 但「链接会失效」这条信息不能一起丢掉——它现在写在内容模式卡的说明里（script 常量）
    assert "链接自动失效" in source


# ---------------------------------------------------------------------------
# 纯净页 = 关下载：对「不能在线预览」的格式必须在弹窗里当场提醒
# ---------------------------------------------------------------------------


def _backend_previewable_exts(name: str) -> set[str]:
    """从后端的 ``IMAGE_EXTENSIONS`` / ``TEXT_EXTENSIONS`` 元组里取出扩展名。"""
    text = _read("app/services/file_share_service.py")
    start = text.index(f'{name}: Tuple[str, ...] = (')
    return set(re.findall(r'"(\.\w+)"', text[start : text.index(")", start)]))


def test_dialog_previewable_ext_list_matches_backend():
    """弹窗判断「能不能在线预览」的扩展名清单必须与后端 `classify_preview_kind()` 对齐。

    两边各写一份清单必然漂移：后端新增一种可预览格式而弹窗没跟上，用户就会看到一条
    「访客拿不到内容」的**误报**警告——警告一多，真正该看的那次也就没人看了。
    """
    source = _read("frontend/src/components/ShareFileDialog.vue")
    start = source.index("INLINE_PREVIEWABLE_EXTS")
    block = source[start : source.index("])", start)]

    for ext in _backend_previewable_exts("IMAGE_EXTENSIONS") | _backend_previewable_exts(
        "TEXT_EXTENSIONS"
    ):
        assert f"'{ext}'" in block, f"后端可预览的 {ext} 没进弹窗清单"
    for ext in (".html", ".htm", ".svg", ".pdf"):
        assert f"'{ext}'" in block
    # 反面：Office / 压缩包这类确实不能内联预览的，别混进来（混进来就永远不提醒了）
    for ext in (".xlsx", ".docx", ".zip"):
        assert f"'{ext}'" not in block


def test_dialog_warns_when_download_off_and_format_cannot_preview():
    """「纯净页」一键就关下载，而 xlsx 报表正是本次的主要分享对象。

    访客页已有「请联系分享人开启下载」的兜底，但那是链接发出去之后才看得到；分享人点
    纯净页时什么都没有提示，会以为只是「页面干净了一点」。所以必须当场提醒，并且给一个
    一步修好的入口。
    """
    source = _read("frontend/src/components/ShareFileDialog.vue")

    condition = source[
        source.index("const downloadBlockedWithoutPreview") :][:600]
    assert "allow_download === false" in condition, "判定没看下载开关"
    assert "INLINE_PREVIEWABLE_EXTS.has" in condition, "判定没看格式能否预览"
    assert "fileNameExt.value" in condition, "没有扩展名时不该提示（无从判断，误报会让人无视警告）"

    rendered = _root_template(source)
    assert 'v-if="downloadBlockedWithoutPreview"' in rendered, "提示没有接到模板上"
    # 位置：在「更多设置」折叠条之前、同一固定区里，收起态也看得见
    assert rendered.index('v-if="downloadBlockedWithoutPreview"') < rendered.index("更多设置</span>")
    assert "访客打开链接拿不到任何内容" in rendered
    assert "开启下载" in rendered, "缺少「一键重新开放下载」的修复入口"


def test_share_drawer_marks_which_group_is_active():
    """分组头必须标出「生效中 / 已失效」，生效的组排前面并默认展开。

    真实反馈：顶部写着「1 条生效中」，下面 6 个分组每行都是「1 条」，第一个展开的
    恰好还是全过期的——数字一模一样，用户根本不知道哪条能用。三件事缺一不可：
    分组头带状态、有生效的组优先、默认展开第一个有生效的组。
    """
    drawer = _read("frontend/src/components/workspace/FileShareListDrawer.vue")
    # 分组带状态计数
    assert "activeCount: number" in drawer
    assert "inactiveCount: number" in drawer
    assert "生效中 {{ group.activeCount }}" in drawer
    assert "已失效 {{ group.inactiveCount }}" in drawer
    # 有生效链接的组排前面，其次按文件名
    assert "if ((a.activeCount > 0) !== (b.activeCount > 0))" in drawer
    # 默认展开第一个还有生效链接的组
    assert "groups.value.find((group) => group.activeCount > 0)" in drawer
    # 顶部计数为 0 时不能写「0 条生效中」
    assert "activeCount ? `${activeCount} 条生效中` : '无生效链接'" in drawer

    # 副标题要报全量文件数：只报生效文件数会出现「1 个文件」下面列 6 组的情形
    page = _read("frontend/src/views/WorkspaceManage.vue")
    assert "allSharedFileCount" in page
    assert "其余已失效" in page
    # 单文件抽屉同理：先报总条数，再报其中几条生效
    assert "均已失效" in page
