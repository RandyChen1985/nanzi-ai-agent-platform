"""团队空间前端 review 修复的契约（第二轮：把审查结论全部落地）。

这一批改动是为了修掉以下**用户可见**的问题，每条都钉一个断言：

高
1. 右键菜单的「历史版本」点了没反应 —— 条目由 `buildWorkspaceActionEntries` 产出，
   但 `runContextMenuAction` 缺分发分支，落到 `default` 分支静默丢弃；
2. 聊天抽屉团队 tab 的行菜单 `closeTeamMenu(); previewItem(teamMenu!.item)` 先关菜单
   再读 `.item`，运行时抛 `Cannot read properties of null`（`!` 编译后不存在）。

中
3. 抽屉团队 tab 在空间列表为空时把用户困在空面板（tab 行随之卸载，无处可回）；
4. 团队 tab 的搜索关键词不随目录 / 空间切换重置 → 新目录直接显示「没有匹配的文件」；
5. 抽屉「我的空间」根列表仍暴露内部名 `team`，点进去是一串 slug；
6. 抽屉里的团队文件没透传 `team_space_id` → 无「历史版本」、分享提示走错文案；
7. 抽屉团队目录的授权入口按 `is_owner` → 平台管理员被挡在外面；
8. 团队条目「移动到…」的目标可以选到空间外 → 选完才 403。

低
9. 树展开失败被伪装成「没有可访问的子目录」且永不重试；加载中重复点击重复请求；
10. 树里团队子目录下钻丢 `ref`，每次先发一次绝对路径请求；
11. 顶部胶囊「团队空间」在子目录里不高亮；
12. 注释 / docstring / 死代码 / 过期文案。

写成源码契约（与既有 tests/frontend 一致）：断言都落在**本轮新增的符号**上，
不依赖缩进与行号，避免格式微调就变红。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VIEW = ROOT / "frontend/src/views/WorkspaceManage.vue"
DRAWER = ROOT / "frontend/src/components/embed/WorkspaceBrowserDrawer.vue"
TREE = ROOT / "frontend/src/components/workspace/TeamSpaceTree.vue"
SAVE_DIALOG = ROOT / "frontend/src/components/embed/WorkspaceDirectorySaveDialog.vue"
API = ROOT / "frontend/src/api/fsTeam.ts"
TEAM_ROOT_UTIL = ROOT / "frontend/src/utils/workspaceTeamRoot.ts"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# 高 1：右键「历史版本」必须有分发分支
# --------------------------------------------------------------------------- #


def test_context_menu_dispatch_handles_file_versions():
    """右键菜单里的「历史版本」必须真的能打开抽屉。

    条目本身由 `buildWorkspaceActionEntries` 产出（团队文件才有），少了这个 case
    点下去会落到 `default`，表现是「点了完全没反应」——没有任何报错，用户只能以为
    功能坏了。
    """
    view = _read(VIEW)
    body = view.split("const runContextMenuAction = (key: ManageRowActionKey) => {", 1)[1]
    body = body.split("\n}\n", 1)[0]

    assert 'case "file-versions":' in body, "右键菜单必须有 file-versions 分支"
    assert "openVersionDrawer(item)" in body, "分支要复用行内 ⋯ 的同一个抽屉打开函数"
    # 同一份 dispatch 里其它分支保持不动，别把已有动作用例挤掉
    assert 'case "preview":' in body and 'case "copy-path":' in body


# --------------------------------------------------------------------------- #
# 高 2：团队行菜单先取值再关闭（去掉模板里的 `teamMenu!.item`）
# --------------------------------------------------------------------------- #


def test_team_row_menu_reads_item_before_closing():
    """先关菜单再读 `teamMenu.item` 会在运行时抛 TypeError。"""
    drawer = _read(DRAWER)
    menu = drawer.split("<!-- ── 团队空间行菜单", 1)[1].split("</Teleport>", 1)[0]

    assert "teamMenu!" not in menu, "模板里不该再出现非空断言 `teamMenu!.item`"
    assert "closeTeamMenu(); previewItem(" not in menu
    assert "closeTeamMenu(); downloadItem(" not in menu
    for handler in (
        "@click=\"onTeamMenuPick('preview')\"",
        "@click=\"onTeamMenuPick('download')\"",
        '@click="onTeamMenuCopy()"',
        '@click="onTeamMenuGrant()"',
    ):
        assert handler in menu, f"菜单项应走取值函数：{handler}"

    # 函数体：先 const 取值、取值失败直接 return，再关菜单
    pick_body = drawer.split(
        "const onTeamMenuPick = (action: 'preview' | 'download') => {", 1
    )[1].split("\n}\n", 1)[0]
    assert "const item = teamMenu.value?.item" in pick_body
    assert pick_body.index("const item = teamMenu.value?.item") < pick_body.index("closeTeamMenu()")
    assert "if (!item) return" in pick_body


# --------------------------------------------------------------------------- #
# 中 3：tab 行消失时不能把用户留在团队面板
# --------------------------------------------------------------------------- #


def test_scope_tab_falls_back_when_space_list_is_empty():
    drawer = _read(DRAWER)
    switch_body = drawer.split("const switchScope = async (tab: 'mine' | 'team') => {", 1)[1]
    switch_body = switch_body.split("\n}\n", 1)[0]

    # 列表为空（含 loadTeamSpaces(true) 失败清空）→ 退回「我的空间」
    assert "if (!teamSpaces.value.length) {" in switch_body
    assert "scopeTab.value = 'mine'" in switch_body
    # 回退必须发生在「直接 return」之前，否则还是留在团队面板
    empty_guard = switch_body.index("if (!teamSpaces.value.length) {")
    assert "return" in switch_body[empty_guard:]

    # 内容区守卫与 tab 行同源：tab 行（showScopeTabs）消失时「我的空间」必须显示
    assert 'v-show="scopeTab === \'mine\' || !showScopeTabs"' in drawer
    assert 'v-show="scopeTab === \'team\' && showScopeTabs"' in drawer


# --------------------------------------------------------------------------- #
# 中 4：团队 tab 的关键词随目录 / 空间切换重置
# --------------------------------------------------------------------------- #


def test_team_keyword_resets_on_navigation():
    drawer = _read(DRAWER)

    load_body = drawer.split("const loadTeamDir = async (target: string) => {", 1)[1]
    load_body = load_body.split("\n}\n", 1)[0]
    assert "teamKeyword.value = ''" in load_body, "进目录/切空间/刷新都要清关键词"
    assert load_body.index("teamKeyword.value = ''") < load_body.index("teamLoading.value = true")

    back_body = drawer.split("const backToSpaceList = () => {", 1)[1].split("\n}\n", 1)[0]
    assert "teamKeyword.value = ''" in back_body, "回到空间列表也要清关键词"


# --------------------------------------------------------------------------- #
# 中 5：抽屉根列表摘掉内部名 `team`，判据与选择器共用
# --------------------------------------------------------------------------- #


def test_drawer_filters_internal_team_root():
    drawer = _read(DRAWER)
    fetch_body = drawer.split("const fetchDirectory = async (pathUrl: string = '', options?", 1)[1]
    fetch_body = fetch_body.split("\n}\n", 1)[0]

    assert "isTeamRootEntry" in fetch_body
    # 只在**虚拟根**过滤：管理员浏览 `data` 根时那条 `team` 是普通目录，
    # 摘掉等于把他排查违规空间数据的唯一入口也藏了。
    assert "data.is_virtual_root" in fetch_body
    assert "listed.filter" in fetch_body
    # 判据抽到公共模块，两处一份口径
    assert 'from \'@/utils/workspaceTeamRoot\'' in drawer
    util = _read(TEAM_ROOT_UTIL)
    assert "export function isTeamRootEntry(" in util
    assert "!item.is_dir" in util and "if (item.ref) return false" in util


# --------------------------------------------------------------------------- #
# 中 6：抽屉里的团队文件要透传 team_space_id
# --------------------------------------------------------------------------- #


def test_drawer_menu_context_passes_team_space_id():
    drawer = _read(DRAWER)
    ctx_body = drawer.split("return buildWorkspaceItemMenuContext({", 1)[1].split("\n  })", 1)[0]
    assert "teamSpaceId: item.team_space_id ?? null" in ctx_body, (
        "少了它，团队文件没有「历史版本」，分享置灰也会退回非团队文案"
    )
    # 抽屉自己的条目类型也要带这个字段（否则透传不到）
    item_type = drawer.split("type WorkspaceItemLike = {", 1)[1].split("\n}", 1)[0]
    assert "team_space_id?: string | null" in item_type


# --------------------------------------------------------------------------- #
# 中 7：授权入口按 can_manage（管理员也要有入口）
# --------------------------------------------------------------------------- #


def test_team_grant_entry_uses_can_manage():
    drawer = _read(DRAWER)
    menu = drawer.split("<!-- ── 团队空间行菜单", 1)[1].split("</Teleport>", 1)[0]

    assert 'activeTeamSpace?.can_manage' in menu
    assert "activeTeamSpace?.is_owner" not in menu, "授权入口不该按 is_owner 收敛"
    assert "授权由空间所有者或平台管理员管理" in menu


# --------------------------------------------------------------------------- #
# 中 8：团队条目的移动目标限定在同一空间
# --------------------------------------------------------------------------- #


def test_team_move_target_is_restricted_to_same_space():
    view = _read(VIEW)

    helper = view.split("const teamMoveRestrictRoot = (items: FsItem[]): string | null => {", 1)[1]
    helper = helper.split("\n}\n", 1)[0]
    assert "item.team_space_id" in helper
    assert "teamSpaces.value.find(" in helper
    assert "teamRootFor(space)" in helper

    ask_move = view.split("const askMove = (item: FsItem) => {", 1)[1].split("\n}\n", 1)[0]
    assert "teamMoveRestrictRoot([item])" in ask_move
    assert "restrictRootPath" in ask_move
    assert "不能移出空间" in ask_move, "要在选择器标题里说清约束"

    # 对话框接受并真的把边界收窄（否则设置器里只会报「不在工作区内」）
    dialog = _read(SAVE_DIALOG)
    assert "restrictRootPath?: string | null" in dialog
    assert "const restrictedRoot = normalizePath(props.restrictRootPath || '')" in dialog
    assert "目录不在当前团队空间内" in dialog
    assert "团队资料只能在" in dialog, "选项范围被收窄时必须给用户一行解释"
    # 页面把限制传下去
    assert ':restrict-root-path="dirActionDialog?.restrictRootPath ?? null"' in view


# --------------------------------------------------------------------------- #
# 低 9：树展开失败可重试 + 加载中不重复请求
# --------------------------------------------------------------------------- #


def test_tree_children_failure_is_retryable_and_deduped():
    tree = _read(TREE)

    toggle = tree.split(
        "async function toggleSpace(space: TeamSpace, options: { byUser?: boolean } = {}) {", 1
    )[1].split("\n}\n", 1)[0]
    assert "if (loadingSpaces[space.id]) return" in toggle, "加载中再点不该重复发请求"
    assert "failedSpaces[space.id] = true" in toggle
    assert "failedSpaces[space.id] = false" in toggle
    # 失败不能写进「已拉到结果」的位置（否则永久停在失败态）
    assert "childrenBySpace[space.id] = []" not in toggle

    assert "async function retrySpaceChildren(" in tree
    assert "加载失败，点击重试" in tree
    assert 'v-else-if="failedSpaces[space.id]"' in tree


# --------------------------------------------------------------------------- #
# 低 10：树里团队子目录下钻优先用 ref
# --------------------------------------------------------------------------- #


def test_tree_navigation_reuses_team_child_ref():
    view = _read(VIEW)

    loader = view.split("async function loadTeamSpaceChildren(space: TeamSpace)", 1)[1]
    loader = loader.split("\n}\n", 1)[0]
    assert "rememberAddresses(children)" in loader, "子目录的 path→ref 要记进全局表"

    assert "const navigateFromTree = (path: string) => navigate(path)" in view, (
        "走 navigate() 才会先查 refByPath；直接 treeAddressFor 只能退化成 path 请求"
    )


# --------------------------------------------------------------------------- #
# 低 11：胶囊「团队空间」在子目录里也要高亮
# --------------------------------------------------------------------------- #


def test_team_quick_nav_badge_highlights_subtree():
    view = _read(VIEW)
    body = view.split("const isActiveRef = (target: string) => {", 1)[1].split("\n  }", 1)[0]
    assert 'target.startsWith("team/")' in body
    assert "ref.startsWith(`${target}/`)" in body


# --------------------------------------------------------------------------- #
# 低 12：注释 / docstring / 死代码 / 过期文案
# --------------------------------------------------------------------------- #


def test_comment_and_dead_code_cleanups():
    api = _read(API)
    # `fetchEffective` 的注释不再挂在 `fetchSpaceOverview` 头上
    assert (
        "/** 某路径的生效权限 + 继承来源链：UI 用它解释「为什么我在这里能编辑 / 只能读」。 */\nexport async function fetchEffective("
        in api
    )

    tree = _read(TREE)
    assert "菜单项按 `is_owner` 收敛" not in tree
    assert "菜单项按 `can_manage` 收敛" in tree
    assert "显示中性的「未知」" not in tree

    view = _read(VIEW)
    ask_delete = view.split("const askDelete = (item: FsItem) => {", 1)[1].split("\n}\n", 1)[0]
    assert "${teamTrashNotice}" not in ask_delete, "恒为空的团队提示片段应已删除"
    assert "const teamTrashNotice" not in ask_delete
    # 团队归属只认 team_space_id（规格 §8）
    assert "Boolean(item.team_space_id)" in ask_delete
    assert "Boolean(item.my_permission)" not in view

    drawer = _read(DRAWER)
    assert "可以在工作空间页上传文件" not in drawer, "第二步已在本屏提供上传/新建，文案要跟着改"


# --------------------------------------------------------------------------- #
# 附加：空间「停用 / 启用」（仅 can_manage 可见）
#
# 停用不是删除：成员侧立刻不可见（列不出 / 搜不到 / 拼路径 403），管理员仍能找回并
# 重新启用。所以入口放在「属性详情」里，且必须按 `can_manage` 收敛——普通成员看到
# 这个按钮只会以为自己能治理空间。
# --------------------------------------------------------------------------- #

INFO_DIALOG = ROOT / "frontend/src/components/workspace/TeamSpaceInfoDialog.vue"


def test_space_status_toggle_is_manager_only():
    dialog = _read(INFO_DIALOG)

    # 开关本身（确认前局部冻结 targetSpaceId 防切换空间错位）
    assert "canManage?: boolean" in dialog
    assert "const targetSpaceId = props.spaceId" in dialog
    assert "updateTeamSpace(targetSpaceId, { status: next })" in dialog
    assert "statusSubmitting" in dialog
    # 按钮只在能管理的人那里出现（后端同样只放行 owner/admin）
    assert 'v-if="canManage"' in dialog
    # 停用前用页面内确认框，且说清「立刻不可见 + 资料保留」
    assert "useConfirm" in dialog
    assert "对所有人立刻不可见" in dialog
    assert "资料会完整保留" in dialog
    # 状态由服务端数据驱动：切换后回读、并通知页面重拉列表
    assert "(e: 'changed'): void" in dialog
    assert "await load()" in dialog

    # 页面把 can_manage 传下去，并在状态变更后重拉空间列表
    view = _read(VIEW)
    assert ':can-manage="infoSpaceTarget.can_manage === true"' in view
    assert '@changed="onSpaceMetaChanged"' in view
    # H14：状态变更后除重拉列表，还要在「当前空间已被停用」时自动退回我的目录，
    # 否则页面会停在 403 僵死态
    hook = view.split("const onSpaceMetaChanged = ", 1)[1].split("\n}", 1)[0]
    assert "loadTeamSpaces()" in hook
    assert "loadEntryRoot('mine'" in hook
    assert "已停用" in hook

    # 类型层：列表项与 PATCH 载荷都带 status
    api = _read(API)
    assert api.count("status?: 0 | 1") >= 2, "TeamSpace 与 UpdateTeamSpacePayload 都要有 status"
