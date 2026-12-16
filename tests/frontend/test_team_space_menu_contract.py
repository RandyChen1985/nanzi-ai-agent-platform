"""契约：团队空间行的右键 / ⋯ 菜单（入口从 Hero 按钮搬到左栏）。

背景：管理入口原先放在页面顶部 Hero 上，只有「正停在该空间里」时才出现，用户在别的
目录里根本看不见它。现在统一收到左栏团队空间行：桌面右键、触屏点行末 `⋯`，同一份菜单。
这里锁五件事：

1. 菜单 UI 在 `TeamSpaceTree` 内，动作经 `space-action` 上报；页面只负责弹框与请求；
2. 菜单项矩阵：所有者有「打开 / 授权 / 编辑（改名）/ 删除」，普通成员只有「打开」
   （组件侧由 `space.is_owner === true` 收敛，页面侧再兜一道）；
3. 「编辑」复用页面已有的 `InputModal`，预填当前空间名，确认后 `updateTeamSpace` 并重拉；
4. 「删除」复用已有 `ConfirmModal`，文案必须讲清软删除语义（立即不可见 / 内容保留 /
   平台管理员可找回），且**不写内部磁盘路径**——用户既不需要、也不该看到部署结构；
   删完若正停在该空间里回「我的目录」；
5. API 层有 `deleteTeamSpace`，走 `DELETE /api/v1/chat/fs/team-spaces/{id}`。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TREE = ROOT / "frontend/src/components/workspace/TeamSpaceTree.vue"
VIEW = ROOT / "frontend/src/views/WorkspaceManage.vue"
API = ROOT / "frontend/src/api/fsTeam.ts"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _space_action_body() -> str:
    text = _read(VIEW)
    start = text.index("async function handleSpaceAction")
    return text[start:].split("\n}\n", 1)[0]


def _submit_rename_body() -> str:
    text = _read(VIEW)
    start = text.index("const submitRenameSpace = async")
    return text[start:].split("\n}\n", 1)[0]


def _ask_delete_space_body() -> str:
    text = _read(VIEW)
    start = text.index("const askDeleteSpace = (space: TeamSpace) => {")
    return text[start:].split("\n}\n", 1)[0]


def test_menu_entries_cover_open_grant_rename_delete():
    tree = _read(TREE)
    assert "spaceMenuActionsFor" in tree
    for key in ("'open'", "'grant'", "'rename'", "'delete'"):
        assert key in tree, f"菜单缺少动作 key：{key}"
    for label in ("打开", "授权", "编辑（改名）", "删除"):
        assert label in tree, f"菜单缺少文案：{label}"
    assert 'role="menu"' in tree and 'role="menuitem"' in tree
    # 触屏没有右键：⋯ 移动端常显，md 及以上 hover / 聚焦出现
    assert "md:opacity-0" in tree
    assert "md:group-hover:opacity-100" in tree


def test_menu_is_owner_gated_in_component_and_page():
    tree = _read(TREE)
    view = _read(VIEW)
    action_body = _space_action_body()

    # 组件：管理项只在 can_manage（owner 或平台管理员，后端下发）为真时追加
    assert "if (space.can_manage === true) {" in tree
    # 页面：改名 / 删除各自再兜一道，不只看模板渲染
    assert "const openRenameSpace = (space: TeamSpace) => {\n  if (!space.can_manage) return" in view
    assert "const askDeleteSpace = (space: TeamSpace) => {\n  if (!space.can_manage) return" in view

    # 页面接住四类动作，分别落到「打开 / 授权 / 改名 / 删除」
    assert "await enterTeamSpace(space)" in action_body
    # 「授权」不再先导航进空间：写入目标是打开时冻结的快照（`grantTarget`），
    # 左栏这条入口授权空间根（`relPath = ""`）
    assert 'openGrantDrawerFor(space, "")' in action_body
    assert "openRenameSpace(space)" in action_body
    assert "askDeleteSpace(space)" in action_body


def test_rename_reuses_input_modal_and_calls_update_team_space():
    view = _read(VIEW)
    body = _submit_rename_body()

    # 复用页面已有的 InputModal，确认文案是「编辑团队空间」
    assert 'v-if="renameSpaceTarget"' in view
    assert 'title="编辑团队空间"' in view
    # 预填当前空间名
    assert "renameSpaceName.value = space.name" in view
    # 确认后调 updateTeamSpace(id, { name })，成功刷新列表并 toast
    assert "await updateTeamSpace(target.id, { name })" in body
    assert "await loadTeamSpaces()" in body
    assert "showToast" in body


def test_delete_reuses_confirm_modal_and_spells_out_soft_delete():
    view = _read(VIEW)
    body = _ask_delete_space_body()

    # 复用页面已有的 ConfirmModal（confirmAction.run 里执行）
    assert 'v-if="confirmAction"' in view
    assert 'title: "删除团队空间"' in body
    # 文案三要素：立即不可见 / 内容保留 / 平台管理员可找回；**不暴露内部磁盘路径**
    assert "空间对所有人立即不可见" in body
    assert "内容会被保留" in body
    assert "由平台管理员协助找回" in body
    assert "data/team" not in body
    assert ".deleted" not in body
    # 确认后调 deleteTeamSpace 并刷新列表
    assert "await deleteTeamSpace(space.id)" in body
    assert "await loadTeamSpaces()" in body
    # 正停在该空间里时跳回「我的目录」
    assert "isWithinDirectory(currentPath.value, root)" in body
    assert 'await load("", { preferUserRoot: true })' in body


def test_api_exposes_delete_team_space():
    api = _read(API)
    assert "export async function deleteTeamSpace" in api
    assert "axios.delete" in api
    assert "`/api/v1/chat/fs/team-spaces/${encodeURIComponent(id)}`" in api
    # 返回 `{id, slug, deleted}`：调用方不该再从信封里猜字段
    assert "DeleteTeamSpaceResult" in api
    for field in ("id: string", "slug: string", "deleted: boolean"):
        assert field in api, f"删除结果缺少字段：{field}"


def test_space_menu_has_properties_entry():
    """空间菜单里有「属性详情」，只对能管理该空间的人出现。

    属性面板里有**完整的授权名单**（谁能看到什么），那本身就是管理信息：
    普通成员能看到就等于能看到组织里每个部门/角色被授了什么。
    """
    tree = _read(TREE)
    assert "export type TeamSpaceAction = 'open' | 'grant' | 'properties' | 'rename' | 'delete'" in tree
    assert "entries.push({ key: 'properties', label: '属性详情', icon: 'info' })" in tree

    # 与「授权 / 编辑 / 删除」同一道 can_manage 闸门
    gate_start = tree.index("const entries: SpaceMenuEntry[]")
    gate_block = tree[gate_start:tree.index("return entries", gate_start)]
    assert "if (space.is_owner === true)" in gate_block or "can_manage" in gate_block
    props_index = gate_block.index("'properties'")
    gate_index = max(
        gate_block.find("if (space.is_owner === true)"),
        gate_block.find("can_manage"),
    )
    assert gate_index != -1 and gate_index < props_index, (
        "「属性详情」必须写在 can_manage / is_owner 的守卫块里"
    )

    # 图标已登记，否则菜单项会渲染成问号
    icons = _read(ROOT / "frontend" / "src" / "utils" / "workspaceActionIcons.ts")
    assert "| \"info\"" in icons
    assert "info: InformationCircleIcon," in icons


def test_space_action_handler_never_falls_back_to_delete():
    """兜底绝不能是「删除」。

    这不是假想问题：加「属性详情」时就踩到过——子组件热更新出了新菜单项，父组件的
    handler 还是旧版没有这个分支，`properties` 直接落进兜底，用户点一下就被问
    「确定删除吗」。任何新增动作都会重演，所以必须显式穷举。
    """
    view = _read(VIEW)
    body = view.split("async function handleSpaceAction(space: TeamSpace, action: TeamSpaceAction) {", 1)[1]
    body = body.split("\n}", 1)[0]
    # 删除必须是显式分支
    assert 'if (action === "delete") {' in body
    # 且 handler 的最后一条语句不能是删除
    statements = [line.strip() for line in body.split("\n") if line.strip()]
    assert statements[-1] != "askDeleteSpace(space)", "删除不能作为兜底"
    assert "askDeleteSpace(space)\n}" not in body
    # 未知动作要留痕，否则以后再加动作又是静默失效
    assert "未处理的空间动作" in body


def test_space_menu_separates_destructive_actions():
    """编辑/删除与查看类动作之间要有分割线。"""
    tree = _read(TREE)
    assert "separatorBefore?: boolean" in tree
    assert "separatorBefore: true" in tree
    # 模板真的渲染了分割线
    assert 'v-if="entry.separatorBefore"' in tree
    assert 'role="separator"' in tree
    # 分割线画在「编辑（改名）」之前
    rename_pos = tree.index("key: 'rename', label: '编辑（改名）'")
    assert "separatorBefore: true" in tree[rename_pos - 40:rename_pos + 120]
