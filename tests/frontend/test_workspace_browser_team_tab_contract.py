"""聊天抽屉「浏览工作空间」接入团队空间的契约（第一步：看得到 + 能浏览）。

背景：抽屉里的快捷入口原来只有「我的目录 / 我的文档 / 本会话目录 / 上传目录」，
全部落在本人工作区根下；团队空间在抽屉里**完全不可达**——用户在对话里想看团队共享的
资料，只能离开对话去工作空间页翻。

设计（用户已确认的方案 A）：
- 顶部加 `我的空间 / 团队空间` 两个 tab，两个根、两套权限模型明确切开；
- 团队 tab 里先看空间列表，进去后是目录浏览；
- **只有一个空间时直达那个空间**，不让人多点一次；
- **没有任何团队空间时整行 tab 不出现**（不给一个点进去是空列表的入口）。

这一层刻意不复用「我的空间」那套列表：它的面包屑根、`canCreateInPath` 的本人工作区
判定、回收站语义全部以 `userWorkspaceRoot` 为前提，硬套会算错；而且团队目录的写权限是
**逐目录**算的（深层可收窄），「能不能上传」必须跟着当前目录走，不能跟着 tab 走。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DRAWER = ROOT / "frontend" / "src" / "components" / "embed" / "WorkspaceBrowserDrawer.vue"


def _src() -> str:
    return DRAWER.read_text(encoding="utf-8")


def test_drawer_has_mine_and_team_tabs():
    src = _src()
    # 两个 tab，用 scopeTab 状态切换
    assert "const scopeTab = ref<'mine' | 'team'>('mine')" in src
    assert "@click=\"switchScope('mine')\"" in src
    assert "@click=\"switchScope('team')\"" in src
    assert ':aria-selected="scopeTab === \'mine\'"' in src
    assert 'role="tablist"' in src
    # tab 上有计数，让用户知道有几个空间
    assert ":title=\"`共 ${teamSpaces.length} 个团队空间`\"" in src
    # 两个内容区按 tab 显隐（v-show 而不是 v-if：保留「我的空间」的滚动位置与勾选）。
    # 守卫与 tab 行**同源**（都带 `showScopeTabs`）：tab 行消失时「我的空间」必须回来，
    # 否则用户会被留在只剩空态的团队面板里（见 test_scope_tab_falls_back_when_space_list_is_empty）。
    assert 'v-show="scopeTab === \'mine\' || !showScopeTabs"' in src
    assert 'v-show="scopeTab === \'team\' && showScopeTabs"' in src


def test_tab_row_hidden_when_no_team_spaces():
    """一个空间都没有时，整行 tab 不渲染。"""
    src = _src()
    assert "const showScopeTabs = computed(() => teamSpaces.value.length > 0)" in src
    marker = src.index('v-if="showScopeTabs"')
    block = src[marker : marker + 200]
    assert 'role="tablist"' in block, "tab 行必须由 showScopeTabs 控制"


def test_team_spaces_are_preloaded_before_the_tab_can_be_seen():
    """防死锁：tab 的可见性依赖空间列表，列表又只在切到团队 tab 时拉 → 永远看不见。

    所以打开抽屉时必须预加载一次（首次真请求，之后命中缓存）。
    """
    src = _src()
    open_branch = src.split("watch(\n  modelValue,", 1)[1].split("else {", 1)[0]
    assert "void loadTeamSpaces()" in open_branch, "打开抽屉时必须预加载团队空间列表"
    # 真正切到团队 tab 时强制刷新，避免空间被收回/删除后仍显示旧 tab
    switch_body = src.split("const switchScope = async (tab: 'mine' | 'team') => {", 1)[1].split(
        "\n}", 1
    )[0]
    assert "await loadTeamSpaces(true)" in switch_body


def test_single_space_lands_directly_inside_it():
    """只有一个空间时直达，不让人多点一次。"""
    src = _src()
    switch_body = src.split("const switchScope = async (tab: 'mine' | 'team') => {", 1)[1].split(
        "\n}", 1
    )[0]
    assert "enabledTeamSpaces.value.length === 1" in switch_body
    assert "openTeamSpace(only)" in switch_body


def test_team_browsing_uses_ref_not_absolute_paths():
    """团队目录用 `ref` 寻址：不把 `/app/data/team/<slug>` 写进请求。

    抽屉虽然不是地址栏持有者，但日志里同样不该出现服务器路径和 slug。
    """
    src = _src()
    load_body = src.split("const loadTeamDir = async (target: string) => {", 1)[1].split(
        "\n}", 1
    )[0]
    # 正常路径走 ref；**绝对路径绝不能塞进 ref**（后端 `_is_ref_safe_segments` 会 400，
    # 表现为「点了进不去」）。契约同时锁这两种形态（review H15）。
    # 只锁表达式本身：实现里把它收进了 `const teamListParams: Record<string, any> = ...`
    # （便于后续追加 show_hidden 等参数），变量名与前缀不参与语义。
    assert "isAbsolutePath ? { path: target } : { ref: target }" in load_body
    assert "target.startsWith('/')" in load_body
    # 以响应里的 current_ref 为准，避免两套地址漂移
    assert "data.current_ref || (isAbsolutePath ? '' : target)" in load_body
    # 空间 id 从 ref 里解析，slug 不参与
    assert r"/^team\/([^/]+)/" in src


def test_team_breadcrumb_starts_with_space_name_not_slug():
    src = _src()
    crumb_body = src.split("const teamBreadcrumbs = computed", 1)[1].split("return crumbs", 1)[0]
    assert "const base = `team/${space.id}`" in crumb_body, "面包屑基址必须是 space_id"
    assert "name: space.name" in crumb_body, "第一段显示空间名，不是 slug"
    # 段名逐级相对路径
    assert "crumbs.push({ name: segment, ref: acc })" in crumb_body


def _team_block() -> str:
    """按缩进精确取出团队 tab 那一段模板。

    不能用 `split` 切到文件末尾：团队块后面还有新建弹窗、上传队列等组件的其它部分，
    会误判成「团队块里也有上传」。
    """
    lines = _src().split("\n")
    start = next(
        i
        for i, l in enumerate(lines)
        if "v-show=\"scopeTab === 'team' && showScopeTabs\"" in l
    )
    indent = len(lines[start]) - len(lines[start].lstrip())
    out = [lines[start]]
    for i in range(start + 1, len(lines)):
        line = lines[i]
        out.append(line)
        if line.strip() == "</div>" and (len(line) - len(line.lstrip())) == indent:
            break
    return "\n".join(out)


def test_readonly_directory_is_marked_and_upload_entry_absent():
    """只读目录要标出来；第一步不做上传，所以团队块里不该出现上传/新建按钮。"""
    src = _src()
    block = _team_block()
    # 只读徽标（当前目录不可写时出现）
    assert 'v-if="teamInSpace && !teamWritable"' in block
    assert "只读" in block
    # 团队块内**不**复用「我的空间」那套上传/新建入口（openUploadPicker / createDialog）
    assert "openUploadPicker" not in block
    assert "createDialog" not in block
    # 空态也不再把人支去别的页面：第二步已经在同一屏加了上传/新建按钮
    assert "可以在工作空间页上传文件" not in block
    assert '用上方「上传」或「新建文件夹」往里放内容' in block
    # 全文件层面仍保留这些能力（只是不在团队块里）
    assert "const openUploadPicker" in src


def test_team_search_does_not_cross_spaces():
    """团队空间内的搜索只在当前目录内过滤，不跨空间（跨空间会把未授权空间的文件名带出来）。"""
    src = _src()
    assert "const teamKeyword = ref('')" in src
    filter_body = src.split("const teamDisplayItems = computed", 1)[1].split("})", 1)[0]
    assert "teamItems.value.filter" in filter_body, "只在当前目录已加载的条目里过滤"
    assert "/fs/search" not in filter_body, "不得为了搜团队空间去调跨目录搜索接口"


def test_team_tab_emits_nothing_new_and_reuses_preview_and_download():
    """浏览能力复用既有实现：预览走 emit('preview')，下载走下载工具，不新造一套。"""
    src = _src()
    open_body = src.split("const teamOpenItem = (", 1)[1].split("\n}", 1)[0]
    assert "canPreviewWorkspaceFile(item.name)" in open_body
    assert "previewItem(item)" in open_body
    # 目录点击优先用 ref 继续走 ACL
    assert "item.ref || item.path" in open_body


# --------------------------------------------------------------------------- #
# 第二步：团队空间内的写操作与行菜单
# --------------------------------------------------------------------------- #


def test_team_upload_and_create_use_parent_ref():
    """上传 / 新建走 `parent_ref`，不走绝对路径。

    写权限是**按当前目录**算的（深层可收窄），所以按钮跟着 `teamWritable` 收起，
    点了才 403 是最差的体验。
    """
    src = _src()
    upload_body = src.split("const onTeamUploadPicked = async (event: Event) => {", 1)[1].split(
        "\n}", 1
    )[0]
    # 优先走 parent_ref，path 形态（teamRef 为空）兜底走 parent_path
    assert "uploadRef ? { parent_ref: uploadRef } : { parent_path: uploadPath }" in upload_body
    assert "FormData()" in upload_body

    create_body = src.split("const submitTeamCreate = async () => {", 1)[1].split("\n}", 1)[0]
    assert "targetRef ? { parent_ref: targetRef } : { parent_path: targetPath }" in create_body

    # 只读时按钮直接禁用并说明原因；上传进行中必须保持**可点**（否则「取消」永远点不到）
    block = _team_block()
    assert ':disabled="!teamWritable && !teamUploading"' in block
    assert ':disabled="!teamWritable"' in block
    assert "当前目录为只读，无法上传" in block
    assert "当前目录为只读，无法新建" in block


def test_team_row_menu_offers_preview_download_copy_and_grant():
    """行菜单四件事：预览 / 下载 / 复制到我的目录 / 授权此目录。"""
    src = _src()
    block = _team_block()
    assert 'aria-haspopup="menu"' in block
    assert '@click.stop="openTeamMenu(item, $event)"' in block

    # 从 Teleport 起切：class（含 fixed 定位）写在 role 之前
    menu = src.split("<!-- ── 团队空间行菜单", 1)[1].split("</Teleport>", 1)[0]
    for label in ("预览", "下载", "复制到我的目录", "授权此目录"):
        assert label in menu, f"团队行菜单缺少「{label}」"
    # 只读成员唯一的出路：复制到我的目录
    assert '@click="onTeamMenuCopy()"' in menu
    # 模板里不能出现 `teamMenu!.item`：先关菜单再读 `.item` 会在运行时抛
    # `Cannot read properties of null`（`!` 只是 TS 断言，编译后不存在）。
    assert "teamMenu!" not in menu
    # 授权入口按后端下发的 `can_manage`（owner 或平台管理员）收敛，不自己判 is_owner
    # 回收站目录不外露授权入口：后端对 `.trash` 一律拒绝，点了只会 400（review H15-①）
    # 目录 / 非回收站这一层由 <template> 收口，按钮本身只判 `can_manage`：
    # 这样「无权限时给一行说明」与「有权限时给按钮」共用同一层前置条件，不会各判一套。
    assert 'v-if="teamMenu.item.is_dir && !isTeamTrashEntry(teamMenu.item)"' in menu
    assert 'v-if="activeTeamSpace?.can_manage"' in menu
    assert "activeTeamSpace?.is_owner" not in menu
    assert "授权由空间所有者或平台管理员管理" in menu
    # 菜单在 body 上、fixed 定位，不被列表 overflow 裁掉
    assert "fixed z-[1200]" in menu
    assert ':style="{ top: `${teamMenu.top}px`, left: `${teamMenu.left}px` }"' in menu


def test_team_row_menu_closes_on_outside_click_and_escape():
    src = _src()
    click_body = src.split("const onDocumentClick = (event: MouseEvent) => {", 1)[1].split(
        "\n}", 1
    )[0]
    assert "closeTeamMenu()" in click_body
    assert "teamMenuRef.value?.contains(target)" in click_body
    esc_body = src.split("if (event.key === 'Escape') {", 1)[1].split("\n  }", 1)[0]
    assert "closeTeamMenu()" in esc_body


def test_grant_drawer_target_is_frozen_when_opened():
    """授权抽屉的目标在打开时冻结（与工作空间页同一套理由）。

    抽屉开着时用户可能后退 / 切空间，「当前空间 + 当前目录」早已不是打开时那一对，
    直接读实时值会把 A 空间的名单写进 B 空间。
    """
    src = _src()
    open_body = src.split("const openTeamGrant = (item: TeamItem) => {", 1)[1].split("\n}", 1)[0]
    assert "teamGrantTarget.value = {" in open_body
    assert "spaceId: space.id" in open_body
    assert "relPath: teamRelPathOf(item)" in open_body
    # 模板侧只认这份快照
    assert ':space-id="teamGrantTarget.spaceId"' in src
    assert ':rel-path="teamGrantTarget.relPath"' in src
    assert 'v-if="teamGrantTarget"' in src


def test_team_rel_path_is_derived_from_ref():
    """授权用的 `rel_path` 从条目 ref 里切，不按绝对路径相减。"""
    src = _src()
    body = src.split("const teamRelPathOf = (item: TeamItem): string => {", 1)[1].split("\n}", 1)[0]
    assert "item.ref" in body
    assert "slice(`team/${spaceId}`.length)" in body
