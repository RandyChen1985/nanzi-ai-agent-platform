"""文件分享接线契约：漏接一处就会「点了分享没反应」，或者更糟——菜单里出现了点不开的项。

与 `test_chat_share_wiring_contract.py` 同一套路：只读源码比对关键字，不起浏览器、不连库。
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 菜单：两处入口共用 buildWorkspaceActionEntries，改一处必须两处同时出现
# ---------------------------------------------------------------------------


def test_share_key_is_declared_and_used_in_both_scenes():
    """普通项直接分享；公共项走「复制并分享」。

    公共目录不在分享支持的路径范围内（分享记录按 `(workspace_key, rel_path)` 定位文件），
    原来的 `entry('share', ...)` 会让用户在填完密码、有效期后才吃到「文件不在工作区目录内」。
    两个场景都必须给出分享入口，但公共项多出「先落到本人工作区」这一步。
    """
    source = _read("frontend/src/utils/workspaceActionEntries.ts")
    assert "| 'share'" in source
    assert "| 'copy-and-share'" in source
    # 图标已是语义名（SVG），不再是 emoji 🔗 —— 两个动作的图标名正好与各自 key 同名
    assert source.count("entry('share', '分享文件', 'share')") == 1
    assert source.count("entry('copy-and-share', '复制并分享', 'copy-and-share')") == 1

    # 公共项不能再出现「直接分享」：那正是这次要修掉的失败路径
    public_start = source.index("if (scene === 'public-item') {")
    public_block = source[public_start : source.index("// regular-item：用户自己的文件/目录")]
    assert "entry('share'" not in public_block
    assert "copy-and-share" in public_block


def test_share_sits_right_after_download():
    """位置契约：分享必须紧跟下载，都属于「把这份文件交给别人」。"""
    source = _read("frontend/src/utils/workspaceActionEntries.ts")
    regular = source.index("const fileEntries: WorkspaceActionEntry[] = [")
    block = source[regular : regular + 400]
    assert block.index("entry('download'") < block.index("entry('share'")


def test_trash_scene_has_no_share():
    """回收站里的东西不该能分享出去：路径已经不在原处，分享出去立刻就是死链。"""
    source = _read("frontend/src/utils/workspaceActionEntries.ts")
    trash_start = source.index("if (scene === 'trash-item') {")
    trash_end = source.index("if (scene === 'public-item') {")
    assert "share" not in source[trash_start:trash_end]


def test_directory_now_has_share_entry():
    """目录分享（整站式）已开放：目录 return 块必须有「分享目录」项。"""
    source = _read("frontend/src/utils/workspaceActionEntries.ts")
    start = source.index("if (isDir) {\n    return [\n      entry('open-dir', '打开目录', 'open-dir'),")
    end = source.index("\n    ]\n  }", start)
    block = source[start:end]
    assert "entry('share', '分享目录', 'share')" in block
    assert "shareable" in block


def test_row_actions_emits_share():
    source = _read("frontend/src/components/workspace/WorkspaceRowActions.vue")
    assert '(e: "share", item: RowItem): void' in source
    assert 'case "share":' in source
    assert 'emit("share", props.item)' in source


def test_drawer_dispatches_share():
    source = _read("frontend/src/components/embed/WorkspaceBrowserDrawer.vue")
    assert "case 'share':" in source
    assert "openShareDialog(item)" in source
    assert "<ShareFileDialog" in source


# ---------------------------------------------------------------------------
# 两个宿主都真正挂上了弹窗，并把路径传进去
# ---------------------------------------------------------------------------


def test_workspace_manage_mounts_dialog_and_passes_path():
    source = _read("frontend/src/views/WorkspaceManage.vue")
    assert source.count('@share="openShare"') == 3  # 桌面表格视图 + 移动端双行文件流 + 卡片视图
    assert "ShareFileDialog" in source
    assert ':file-path="shareTarget?.path' in source
    assert "const openShare = async (item: FsItem)" in source


def test_dialog_does_not_recompute_expiry():
    """有效期换算必须复用 shareExpiry 的纯函数，自己算一套就会出现「弹窗写 7 天、列表 6 天」。"""
    source = _read("frontend/src/components/ShareFileDialog.vue")
    assert "from '@/utils/shareExpiry'" in source
    assert "resolveExpiry(" in source
    assert "isExpiryPresetActive(" in source
    # 不允许在组件里手写毫秒换算
    assert "60 * 60 * 1000" not in source
    assert "24 * 60 * 60 * 1000" not in source


def test_dialog_renders_above_workspace_drawer():
    """从「浏览工作空间」抽屉点分享时，弹窗必须压在抽屉之上。

    抽屉自身 z-[125]、内部弹窗 z-[131]、拖拽遮罩 z-[300]；照抄会话分享弹窗的 z-[70]
    会被整块盖住（表现为弹窗只露出左边一截）。

    这里刻意**不对弹窗文件做全文 z 值扫描**：它的注释里写着「抽屉是 125 / 131」这类
    解释性数字，全文匹配会把注释当成真实层级（第一版就是这么判红的）。
    """
    dialog = _read("frontend/src/components/ShareFileDialog.vue")
    assert 'fixed inset-0 z-[1300]' in dialog, "遮罩层必须固定在 z-[1300]"

    drawer_z = {int(v) for v in re.findall(r"z-\[(\d+)\]", _read("frontend/src/components/embed/WorkspaceBrowserDrawer.vue"))}
    assert drawer_z
    # 1300 同时高于抽屉（131）、画布拖拽遮罩（300）与聊天输入浮层（1200），
    # 又低于 toast（9950+），成功提示不会被压在弹窗下面
    assert 1300 > max(drawer_z), f"分享弹窗必须高于工作区抽屉的 {sorted(drawer_z)}"


def test_both_share_dialogs_share_the_same_layer():
    """会话分享与文件分享弹窗必须同层。

    两者都能在「浏览工作空间」抽屉打开时出现（会话分享从侧栏点、文件分享从抽屉里点），
    层级一旦不一致，就会出现「一个盖住抽屉、另一个被抽屉盖住」的错位。
    """
    for rel in (
        "frontend/src/components/ShareConversationDialog.vue",
        "frontend/src/components/ShareFileDialog.vue",
    ):
        source = _read(rel)
        assert 'fixed inset-0 z-[1300]' in source, f"{rel} 的遮罩层必须是 z-[1300]"


def test_dialog_warns_about_content_fingerprint():
    """「原文件被改写/删除后链接失效」必须在点创建之前就看到，不能只写在文档里。

    这条原来断言的是那句常驻黄框原文。后来内容模式两张单选卡把同一件事讲清楚了，
    常驻黄框被删（重复且多占约 76px），失效语义改由**快照卡的说明**承载。

    分工：这里只负责「这条信息还在」；「黄框不许加回来」由
    `test_file_share_viewer_options_contract.test_dialog_dedupes_fingerprint_warning`
    钉住（那边连模板段的正确取法一起管），两处不再重复同一条禁令。
    """
    source = _read("frontend/src/components/ShareFileDialog.vue")
    assert "链接自动失效" in source  # 内容模式卡的说明（script 常量）保留了这个信息
    assert "isSensitiveName" in source


# ---------------------------------------------------------------------------
# 访客链路：路由免登录 + 下载走 HEAD 探测
# ---------------------------------------------------------------------------


def test_shared_file_route_is_public():
    source = _read("frontend/src/router/index.ts")
    assert "path: '/s/:shareId'" in source
    assert "SharedFile.vue" in source
    assert "meta: { public: true, title: '文件分享' }" in source


def test_visitor_client_avoids_global_401_redirect():
    """访客接口必须用独立 axios 实例：默认实例的 401 拦截器会把访客弹去登录页。"""
    source = _read("frontend/src/api/fileShare.ts")
    assert "axios.create(" in source
    assert "withCredentials: true" in source
    assert "/api/v1/share/file/" in source
    assert "/api/portal/file-shares" in source


def test_download_probes_with_head_before_downloading():
    """直接 <a download> 会把 410/401 的 JSON 错误页当文件存下来，必须先 HEAD 探测。"""
    source = _read("frontend/src/views/SharedFile.vue")
    assert "method: 'HEAD'" in source
    assert "probeReadable(" in source
    assert "downloadSharedFileUrl(" in source


# ---------------------------------------------------------------------------
# 落地页按 preview_kind 分流：HTML 能直接看，不是只能下载
# ---------------------------------------------------------------------------


def test_landing_page_renders_html_in_sandboxed_iframe():
    source = _read("frontend/src/views/SharedFile.vue")
    assert 'referrerpolicy="no-referrer"' in source
    assert "sharedFileRawUrl(" in source

    # 断言的是 sandbox **属性值**本身，不是全文：注释里会提到 allow-same-origin
    # （解释为什么不能加），拿全文做否定匹配会把注释也算成违规。
    attrs = re.findall(r'sandbox="([^"]*)"', source)
    assert attrs, "HTML 预览必须带 sandbox 属性"
    for attr in attrs:
        assert "allow-scripts" in attr, "不给 allow-scripts，生成的页面交互全废"
        assert "allow-same-origin" not in attr, (
            "allow-scripts 与 allow-same-origin 并存等于没有沙箱："
            "分享的 HTML 会拿到应用同源，能读浏览者的登录凭证"
        )


def test_landing_page_shows_images_and_svg_via_img_tag():
    """svg 用 <img>：img 里的 svg 脚本不执行，比 iframe 更安全。"""
    source = _read("frontend/src/views/SharedFile.vue")
    assert "kind === 'image' || kind === 'svg'" in source
    assert '<img' in source


def test_landing_page_renders_text_variants():
    source = _read("frontend/src/views/SharedFile.vue")
    assert "fetchFileShareText(" in source
    assert "MessageRenderer" in source          # markdown 复用消息渲染器
    assert "csvRows" in source                  # csv 转表格
    assert "truncated" in source                # 超 2MB 要给明确提示


def test_preview_kind_comes_from_backend():
    """呈现方式只由后端 classify_preview_kind 决定，前端不再维护一套扩展名清单。"""
    source = _read("frontend/src/api/fileShare.ts")
    assert "preview_kind: FilePreviewKind" in source
    assert "FilePreviewKind = 'html' | 'svg' | 'image' | 'pdf' | 'text' | 'download'" in source


def test_panel_separates_view_and_download_counts():
    source = _read("frontend/src/components/SharedLinksPanel.vue")
    assert "item.view_count" in source and "item.download_count" in source


def test_panel_has_file_tab():
    source = _read("frontend/src/components/SharedLinksPanel.vue")
    assert "文件链接" in source
    assert "listFileShares(" in source
    assert "revokeFileShare(" in source


# ---------------------------------------------------------------------------
# 与会话分享页共用外壳：品牌条 / 密码卡 / 失效卡不再各写一套
# ---------------------------------------------------------------------------


def test_landing_page_reuses_shared_share_shell():
    """两页各写一套的直接后果：密码卡文案分叉（「查看会话」vs「打开文件」）。"""
    source = _read("frontend/src/views/SharedFile.vue")
    for component in ("ShareBrandBar", "ShareLockCard", "ShareGoneCard"):
        assert component in source, component

    # 会话页也要用同一批组件，否则「共用」只是把文件又抄了一遍
    conversation = _read("frontend/src/views/SharedConversation.vue")
    assert "<ShareLockCard" in conversation
    assert "<ShareGoneCard" in conversation
    assert "<ShareBrandBar" in conversation


def test_landing_page_shows_expiry_remaining_time():
    """只给「2026-11-30 16:20 失效」等于让访客自己算还剩多久。"""
    source = _read("frontend/src/views/SharedFile.vue")
    assert "formatRemaining(" in source
    assert "share-chip-warn" in source, "48 小时内到期要换醒目样式"
    assert "expirySoon" in source


def test_landing_page_can_copy_link():
    source = _read("frontend/src/views/SharedFile.vue")
    assert "copyLink" in source
    assert "window.location.href" in source


def test_csv_preview_is_capped_before_rendering():
    """整段逐字符解析 + 全量 <tr> 会让 MB 级 CSV 白屏，所以必须先截断。"""
    source = _read("frontend/src/views/SharedFile.vue")
    assert "parseCsvPreview(" in source
    assert "csvTruncated" in source
    assert "只显示前" in source, "截断后必须有可见提示，否则访客以为表格就这么多行"

    util_source = _read("frontend/src/utils/shareFilePreview.ts")
    assert "PREVIEW_MAX_ROWS" in util_source
    assert "export function parseCsvPreview" in util_source


def test_image_preview_can_toggle_actual_size():
    """大图被压进视口后细节全糊，必须能切「原始尺寸」并按需放大。"""
    source = _read("frontend/src/views/SharedFile.vue")
    assert "imageActualSize" in source
    assert "适应宽度" in source and "原始尺寸" in source


def test_html_preview_can_open_in_new_window():
    source = _read("frontend/src/views/SharedFile.vue")
    assert "openInNewWindow" in source
    assert "window.open(" in source
    # noopener：新窗口不能通过 window.opener 反向操纵分享页
    assert "noopener" in source


def test_header_more_menu_is_not_clipped_by_folded_header():
    """顶栏「更多 ⋮」是顶栏**内部**的 absolute top-full 下拉，而顶栏自己带着 overflow-hidden。

    展开态 `max-h-[52px]` 恰好就是按钮行的高度，于是下拉只画出上边缘一条，其余被裁掉
    （用户截图反馈：点 ⋯ 后菜单看不到）。修法是菜单打开期间让顶栏放行溢出并提层，
    其余时间继续裁切——否则折叠/展开的高度过渡会把顶栏内容漏到预览区上。

    这里不整文件搜 `overflow-hidden`：折叠态分支本来就要它，全文匹配等于没写。
    """
    source = _read("frontend/src/views/SharedFile.vue")
    start = source.index('v-else-if="isInlinePreview"')
    end = source.index('<div class="flex h-[52px] items-center', start)
    header = source[start:end]

    assert "overflow-hidden bg-white" not in header, (
        "顶栏根节点不能常驻 overflow-hidden，否则 ⋮ 菜单展开就被 max-h-[52px] 裁掉"
    )
    assert re.search(r"menuOpen\s*\?\s*'[^']*overflow-visible", header), (
        "菜单打开时必须放行溢出（折叠态与过渡期间仍需 overflow-hidden）"
    )
    assert "z-40" in header, "放行溢出后顶栏要提层，才能压住下面的 iframe/滚动预览区"


def test_team_tab_menu_has_share_entry():
    """团队页签走独立 teamMenu：必须有 my_permission 门控的分享文件/目录入口。"""
    source = _read("frontend/src/components/embed/WorkspaceBrowserDrawer.vue")
    assert "const onTeamMenuShare" in source
    assert "canShareTeamItem(teamMenu.item)" in source
    assert "分享目录" in source and "分享文件" in source


def test_chat_canvas_asks_server_for_path_permission_for_any_source_path():
    """不靠路径字符串猜团队（自定义根 / 管理员），一律以服务端 is_team 为准。"""
    source = _read("frontend/src/components/embed/ChatCanvas.vue")
    assert "isTeamWorkspacePath" not in source
    assert "pathPermissionInfo" in source
    assert "const info = await fetchPathPermission(path)" in source
    assert "if (!info) return false" in source


def test_directory_visitor_honors_hide_meta_and_allow_download():
    source = _read("frontend/src/views/SharedFile.vue")
    assert 'v-if="!hideMeta"' in source
    assert "entry.preview_kind !== 'download' || allowDownload" in source


def test_directory_download_uses_dedicated_endpoint_and_server_gate():
    """目录条目下载必须走按 rel_path 的正式端点：服务端执行 allow_download 并计数。"""
    endpoint = _read("app/api/v1/endpoints/file_share.py")
    service = _read("app/services/file_share_service.py")
    shared = _read("frontend/src/views/SharedFile.vue")
    api = _read("frontend/src/api/fileShare.ts")

    assert '/{share_id}/download-file/{rel_path:path}' in endpoint
    assert "await share_service.resolve_directory_download(" in endpoint
    assert "def resolve_directory_download(" in service
    assert "assert_download_allowed(row)" in service
    assert "download_count=FileShare.download_count + 1" in service
    assert "sharedFileDirectoryDownloadUrl" in api
    assert "directoryEntryDownloadUrl(entry.rel_path)" in shared


def test_review_fixes_for_directory_header_probe_and_team_identities():
    shared = _read("frontend/src/views/SharedFile.vue")
    api = _read("frontend/src/api/fileShare.ts")
    panel = _read("frontend/src/components/SharedLinksPanel.vue")
    drawer = _read("frontend/src/components/embed/WorkspaceBrowserDrawer.vue")
    canvas = _read("frontend/src/components/embed/ChatCanvas.vue")

    # 目录分享支持收起顶栏 + HEAD 探测不计数
    assert "收起顶栏" in shared
    assert "probeFileShareDirectory(" in shared
    assert "export async function probeFileShareDirectory(" in api
    # 分享链接侧栏区分团队空间与目录
    assert "item.source_scope === 'team'" in panel
    assert "item.share_kind === 'directory'" in panel
    # 聊天工作区抽屉对管理员未授权团队条目补查权限路径
    assert "fetchPathPermission(item.path)" in drawer
    # 画布区分权限查询失败态并支持重新打开菜单重试
    assert "pathPermissionState" in canvas
    assert "分享权限查询失败" in canvas
