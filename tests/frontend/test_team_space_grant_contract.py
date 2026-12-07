"""契约：团队空间授权抽屉（C1 / I1 / I2 / I3 / I4 / M4）。

这里锁的是**行为**，不是某一行写法：

1. 抽屉把「本目录显式授权」与「从上层继承」分成两块：合成一块时，用户看到名单里没有
   张三却能看见张三写的文件，会开始怀疑系统；继承块只读，并注明来自哪一层；
2. 保存走 `saveGrants`（整体替换该目录的授权集合），不是逐条增删；
3. 显式与继承都由**同一份** `chain` 派生——两次请求会拿到互相矛盾的快照（中途别人改了
   名单）；
4. 「添加授权」走候选接口 `GET .../grant-candidates`：成员 / 部门 / 角色三个页签勾选
   **真实**对象，不许让用户手输对象 ID，也不许放假候选列表；名字取后端解析的
   `target_name`，解析不到时退回「成员 #12」占位并在 title 里说明对象可能已被删除；
5. 授权入口只对空间所有者出现，不按平台管理员角色判断——后端 `_assert_space_admin`
   已经是「owner 或 admin」，前端多显示只会误导；
6. 团队条目的删除确认讲清「立即不可见 / 内容保留 / 平台管理员可找回」，**不写内部磁盘
   路径**（个人目录与公共目录的文案由既有契约锁着）。

本轮修复的行为契约（对应审查编号）：

- **C1**：加载失败仍可保存 = 用空名单整体覆盖，清空该目录授权。现在「名单加载成功」是
  保存的前置条件：按钮禁用 + `save()` 守卫 + 失败文案写明「名单未加载，暂不能保存，
  避免误清空」；
- **I1**：抽屉绑页面实时状态，后退 / 导航后把 A 空间的名单写到 B。现在页面在打开时冻结
  `grantTarget` 快照（`spaceId/relPath/spaceName`），抽屉只认这份快照；`reloadSeq` 丢弃
  过期响应；`relPath` 的空串（空间根）与 null（无目标）要分开处理；
- **I2**：目录级授权入口。团队目录工具栏提供「授权此目录」（仅 owner），左栏空间行的
  「授权」仍授权空间根；
- **I3**：未保存改动不静默丢弃。`initialDirect` 判 dirty，点遮罩 / ✕ / 取消 / Esc 都先走
  页面内确认框（不用原生 `confirm`）；保存失败 `emit('save-failed')` 交给页面 toast；
- **I4**：公共资源分组由后端 `publicEntries` 驱动，树组件里不再硬编码
  `branding / docs / skills`。
"""

from pathlib import Path
import re

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
COMPONENT = ROOT / "frontend/src/components/workspace/TeamSpaceGrantDrawer.vue"
API = ROOT / "frontend/src/api/fsTeam.ts"
ROW_ACTIONS = ROOT / "frontend" / "src" / "components" / "workspace" / "WorkspaceRowActions.vue"
TREE = ROOT / "frontend/src/components/workspace/TeamSpaceTree.vue"
VIEW = ROOT / "frontend/src/views/WorkspaceManage.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _inherited_block() -> str:
    """「从上层继承」那一块的模板，用于证明它是**只读**的。"""
    text = _read(COMPONENT)
    start = text.index("<!-- 从上层继承")
    end = text.index("<!-- 添加授权")
    return text[start:end]


def _reload_body() -> str:
    text = _read(COMPONENT)
    return text.split("async function reload()", 1)[1].split("\n}\n", 1)[0]


def _save_body() -> str:
    text = _read(COMPONENT)
    return text.split("async function save()", 1)[1]


def _request_close_body() -> str:
    text = _read(COMPONENT)
    return text.split("async function requestClose()", 1)[1].split("\n}\n", 1)[0]


def _ask_delete_body() -> str:
    text = _read(VIEW)
    start = text.index("const askDelete = (item: FsItem) => {")
    end = text.index("const askPurge = (item: FsItem) => {")
    return text[start:end]


def _can_manage_team_space_body() -> str:
    text = _read(VIEW)
    start = text.index("const canManageTeamSpace = computed(")
    return text[start:].split("\n)\n", 1)[0]


def _handle_space_action_body() -> str:
    text = _read(VIEW)
    start = text.index("async function handleSpaceAction")
    return text[start:].split("\n}\n", 1)[0]


def test_drawer_separates_direct_and_inherited_grants():
    text = _read(COMPONENT)
    assert "本目录显式授权" in text
    assert "从上层继承" in text
    assert "saveGrants" in text


def test_drawer_derives_both_blocks_from_one_effective_snapshot():
    """显式与继承必须来自同一份 `chain`：两次请求会拿到互相矛盾的快照。

    这里不锁 `fetchEffective` 的调用次数（实现可以换缓存 / 复用），只要求两块都从
    `preview.chain` 派生，且显式 / 继承用 `inherited` 标记切分。
    """
    text = _read(COMPONENT)
    body = _reload_body()
    assert "fetchEffective(" in body
    assert "preview.chain" in body
    assert "!entry.inherited" in body
    assert "entry.inherited" in body
    # 不能把两块各发一次请求、再用两个变量拼起来
    assert "Promise.all" not in text


def test_drawer_saves_the_whole_grant_set_for_this_directory():
    text = _read(COMPONENT)
    body = _save_body()
    # 整体替换：一次提交整份名单，不出现逐条增删的接口调用
    assert "await saveGrants(" in body
    assert "direct.value" in body
    assert "deleteGrant" not in body and "addGrant" not in body
    # 抽屉不读页面的实时态：写入目标只能来自 props（打开时冻结的快照）
    assert "activeSpaceId" not in text
    assert "activeTeamRelPath" not in text


def test_save_is_blocked_until_the_grant_list_is_loaded():
    """C1：加载失败仍可保存 = 用空名单整体覆盖，会把该目录的授权清空。"""
    text = _read(COMPONENT)
    reload_body = _reload_body()
    save_body = _save_body()

    assert "const loaded = ref(false)" in text
    # 只有成功分支置 true，且必须在 catch 之前（catch 里绝不能把它翻成 true）
    assert reload_body.index("loaded.value = true") < reload_body.index("} catch")
    # 加载开始 / 换目标时复位
    assert "loaded.value = false" in reload_body
    # 保存守卫：没加载成功直接返回
    assert "if (!loaded.value) return" in save_body
    # 按钮三态禁用
    assert ':disabled="saving || loading || !loaded"' in text
    # 失败文案必须写清「为什么不能保存」
    assert "名单未加载，暂不能保存，避免误清空" in text


def test_drawer_target_is_a_frozen_snapshot_not_live_page_state():
    """I1：抽屉开着时导航会换掉写入目标，必须用打开时冻结的快照。"""
    view = _read(VIEW)
    comp = _read(COMPONENT)

    # 页面维护快照，打开时写入、关闭时置 null
    assert "interface GrantTarget" in view
    assert "const grantTarget = ref<GrantTarget | null>(null)" in view
    assert "grantTarget.value = { spaceId: space.id, relPath, spaceName: space.name }" in view
    close_body = view.split("const closeGrantDrawer = () => {", 1)[1].split("\n}", 1)[0]
    assert "grantTarget.value = null" in close_body

    # 抽屉的写入目标来自快照，不能绑实时 activeSpaceId / activeTeamRelPath
    assert ':space-id="grantTarget?.spaceId' in view
    assert ':rel-path="grantTarget?.relPath' in view
    assert ':space-id="activeSpaceId"' not in view
    assert ':rel-path="activeTeamRelPath"' not in view
    # 组件只认 props（不许自己去读页面状态）
    assert "props.spaceId" in comp and "props.relPath" in comp


def test_drawer_discards_stale_effective_responses():
    """I1：慢请求回来时目标已经换了，过期响应不能回填。"""
    text = _read(COMPONENT)
    body = _reload_body()
    assert "++reloadSeq" in body
    assert "if (seq !== reloadSeq) return" in body
    assert "let reloadSeq = 0" in text


def test_save_guard_distinguishes_empty_rel_path_from_missing_target():
    """I1：空 relPath = 空间根，是合法目标；只有 null/undefined 才该拒绝保存。"""
    body = _save_body()
    assert "props.spaceId" in body and "props.relPath" in body
    # 空串不是「没有目标」
    assert "props.relPath !== ''" in body
    assert "if (relPath === null) return" in body


def test_close_confirms_before_discarding_unsaved_changes():
    """I3：未保存改动不能静默丢弃；Esc 与点遮罩走同一条确认路径。"""
    text = _read(COMPONENT)

    # 加载成功时的名单快照 + dirty 判定
    assert "const initialDirect = ref<DirectGrant[]>([])" in text
    assert "initialDirect.value = cloneRows(rows)" in text
    assert "const dirty = computed(" in text
    assert "JSON.stringify(direct.value)" in text
    assert "JSON.stringify(initialDirect.value)" in text

    # 遮罩 / ✕ / 取消三处都走 requestClose
    assert text.count('@click="requestClose"') == 3
    # Esc 关闭（capture 阶段优先消费），并复用同一条确认路径
    assert "document.addEventListener('keydown', onKeydown, true)" in text
    assert "event.key !== 'Escape'" in text
    assert "void requestClose()" in text

    # 有 dirty 先确认；用页面内确认框（原生 confirm 全站禁止，内嵌 WebView 还会被拦）
    assert "useConfirm" in text
    body = _request_close_body()
    assert "if (!dirty.value)" in body
    assert "await confirm(" in body
    # 注释里可以解释「为什么不用原生 confirm」，但代码里不能真的调用它
    assert not re.search(r"window\s*\.\s*confirm\s*\(", text)

    # 确认框还开着时，Esc 不能触发第二遍关闭
    assert "closing" in text


def test_save_failure_is_raised_to_the_page_as_a_toast():
    """I3：保存失败不能只在抽屉里悄悄写一行，页面要 toast。"""
    comp = _read(COMPONENT)
    view = _read(VIEW)
    assert "(e: 'save-failed', message: string)" in comp
    assert "emit('save-failed', message)" in comp
    assert '@save-failed="onGrantSaveFailed"' in view
    assert 'showToast(message || "授权保存失败，请稍后重试", "error")' in view
    # 保存中禁止再点
    assert "if (saving.value) return" in _save_body()


def test_inherited_block_is_read_only_and_names_the_source_layer():
    block = _inherited_block()
    assert "只读" in block
    assert "来自" in block
    # 来源必须真的渲染出 rel_path（空串是空间根），不能只说「来自上层」
    assert "entry.rel_path" in block
    # 继承块里不能有改权限 / 移除的控件
    assert "<select" not in block
    assert "移除" not in block
    assert "v-model" not in block


def test_drawer_uses_candidate_api_instead_of_hand_typed_ids():
    """候选接口已就绪：三个页签勾选真实对象，手输 ID 与假候选列表都不许回来。

    「输入对象 ID」的问题不是不友好，而是不可核对：ID 抄不出来，输错一位就授权给了
    另一个人，保存前用户根本没法确认自己选中了谁。
    """
    text = _read(COMPONENT)
    api = _read(API)

    # 候选来自后端接口（路径在 fsTeam.ts 里唯一一份）
    assert "getGrantCandidates" in text
    # H16：搜索词先 trim 成局部变量，因为「1 个字符」必须提前拦掉、不发请求
    # （后端要求 ≥2 字符，发出去只会 400，界面还会误报「没有可选成员」）
    assert "await getGrantCandidates(props.spaceId, trimmed)" in text
    assert "MIN_MEMBER_SEARCH_LENGTH" in text
    assert "/grant-candidates" in api
    assert "export async function getGrantCandidates" in api

    # 三页签：成员 / 部门 / 角色
    tabs = text.split("const ADD_TABS", 1)[1].split("]", 1)[0]
    for key in ("user", "dept", "role"):
        assert f"key: '{key}'" in tabs

    # 手输 ID 的入口已经拆掉（类型 / 权限 / 含下级部门改为勾选时带出）
    assert "draftTargetId" not in text
    assert 'type="number"' not in text
    assert 'placeholder="对象 ID' not in text

    # 成员搜索 300ms 防抖，并且只认最后一次响应（慢请求不能覆盖新结果）
    assert "SEARCH_DEBOUNCE_MS = 300" in text
    assert "clearTimeout(searchTimer)" in text
    assert "candidateRequestId" in text

    # 部门页签的「含下级部门」开关作用于新增的部门授权，默认关
    assert "含下级部门" in text
    assert 'v-model="deptIncludeChildren"' in text
    assert "const deptIncludeChildren = ref(false)" in text

    # 没有硬编码的候选名单
    assert "candidateOptions" not in text
    assert "mockCandidates" not in text


def test_grant_rows_show_target_name_with_placeholder_fallback():
    """名单用后端的 `target_name`；解析不到（对象已删）退回占位并说明原因。

    空白行会被当成渲染故障，直接删掉授权行又是在悄悄改历史数据——占位 + 悬停说明
    是唯一诚实的做法。部门授权逐条保留 `include_children` 开关：它只影响这一行。
    """
    text = _read(COMPONENT)
    api = _read(API)

    # 类型层要带上可读名，否则组件只能拼「成员 #12」
    assert "target_name?: string | null" in api
    assert "getGrantCandidates(spaceId: string, q = '')" in api

    assert "`${targetLabel(entry.target_type)} #${entry.target_id}`" in text
    assert "对象可能已被删除" in text
    # 显式块和继承块都按可读名显示
    assert "nameOf(grant)" in text
    assert "nameOf(entry)" in _inherited_block()
    # 显式名单里的部门行仍能逐条切「含下级」
    assert 'v-model="grant.include_children"' in text


def test_directory_level_grant_entry_lives_in_the_row_menu():
    """I2：子目录授权的入口在**目录行自己的 ⋯ 菜单**里，且只对空间所有者出现。

    为什么不是工具栏按钮：授权是「对某个目录」的动作，按钮却只能对「当前所在目录」生效，
    用户得先导航进去再点，等于把动作和对象拆开了。放到那一行的菜单里，对象就是这一行，
    工具栏也不用再挤第五颗按钮。
    """
    view = _read(VIEW)
    row = _read(ROW_ACTIONS)

    # 行菜单：目录 + 所有者才追加「授权此目录」，位置紧跟「打开目录」
    assert "allowGrantDirectory?: boolean" in row
    assert '(e: "grant-directory", item: RowItem): void' in row
    assert 'result.push({ key: "grant-directory", label: "授权此目录", icon: "grant-directory" })' in row
    grant_push = row.split('result.push({ key: "grant-directory"', 1)[0]
    assert 'item.key === "open-dir" && props.item.is_dir && props.allowGrantDirectory' in (
        grant_push.rsplit("if (", 1)[1]
    ), "「授权此目录」必须只对目录、且由 allowGrantDirectory 控制"

    # 页面：三处 WorkspaceRowActions 都接上，且由 canGrantDirectory 收紧到 is_owner + 目录 + 非回收站
    assert view.count(':allow-grant-directory="canGrantDirectory(item)"') == 3
    assert view.count('@grant-directory="askGrantDirectory"') == 3
    can_grant = view.split("const canGrantDirectory = (item: FsItem): boolean =>", 1)[1].split("\n\n", 1)[0]
    assert "canManageTeamSpace.value" in can_grant
    assert "item.is_dir" in can_grant
    assert "!inTrash.value" in can_grant

    # 目标 = 那一行目录自己：从条目 ref 切相对路径，切不到才回退按空间根相减
    rel_body = view.split("const teamRelPathOfItem = (item: FsItem): string => {", 1)[1].split("\n}", 1)[0]
    assert "item.ref" in rel_body
    assert "slice(`team/${spaceId}`.length)" in rel_body
    ask_body = view.split("const askGrantDirectory = (item: FsItem): void => {", 1)[1].split("\n}", 1)[0]
    assert "openGrantDrawerFor(activeTeamSpace.value, teamRelPathOfItem(item))" in ask_body

    # 工具栏不再有第五颗按钮（对象与动作分离，已移入行菜单）
    assert 'aria-label="授权此目录"' not in view

    # 左栏空间行的「授权」仍授权空间根
    assert 'openGrantDrawerFor(space, "")' in _handle_space_action_body()


def test_grant_entry_only_for_manager():
    """入口只对 `can_manage` 出现（owner 或平台管理员，由后端下发）。

    早期版本按 `is_owner` 收敛，理由是「管理员有管理权限 ≠ 有内容权限」。但那让
    后端刻意保留的管理员兜底（改授权、还原团队回收站、改名/停用）在 UI 上完全不可达，
    「成员删错东西找管理员救」在界面上是断的。现在改由后端下发 `can_manage`
    （`is_owner or is_fs_admin`）：前端不再自己猜角色，也不把「能管」误当成「能写」——
    内容权限仍只看 `my_permission`。
    """
    text = _read(VIEW)
    tree = _read(TREE)
    body = _can_manage_team_space_body()

    assert "canManageTeamSpace" in text
    assert ".can_manage === true" in body
    # 前端不自己判管理员角色：显隐只看后端下发的 can_manage
    assert 'scope.value === "admin_all"' not in body
    assert "isAdmin" not in body
    # 冻结点也再兜一道 can_manage（模板之外的第二道闸）
    open_grant_for = text.split("function openGrantDrawerFor(", 1)[1].split("\n}", 1)[0]
    assert "space.can_manage !== true" in open_grant_for
    # 菜单项本身只在 can_manage 时追加「授权 / 编辑 / 删除」
    assert "space.can_manage === true" in tree
    assert "'grant'" in tree and "'授权'" in tree
    # 页面接住 space-action 并落到同一个抽屉
    assert '@space-action="handleSpaceAction"' in text
    assert "handleSpaceAction" in text
    # 工具栏按钮已移除，入口在目录行菜单里（见 test_directory_level_grant_entry_lives_in_the_row_menu）
    assert "const askGrantDirectory" in text


def test_public_entries_come_from_backend_and_feed_both_trees():
    """I4：公共资源分组由后端 `prefer=public_root` 的条目驱动，不再硬编码子目录名。"""
    view = _read(VIEW)

    assert "async function loadPublicEntries" in view
    assert 'params: { prefer: "public_root" }' in view
    assert "loadPublicEntries()" in view  # 挂载时拉一次
    # 桌面左栏 + 移动端 Sheet 两处都喂同一份数据
    assert view.count(':public-entries="publicEntries"') == 2
    # 不再把根路径丢给树组件、让组件自己拼 branding/docs/skills
    assert ":public-root=" not in view
    assert "publicRoot" not in _read(TREE)


def test_team_delete_confirm_does_not_leak_internal_paths():
    """M4：删除确认只说用户能理解、能行动的话，不暴露内部磁盘路径。"""
    view = _read(VIEW)
    body = view.split("const askDeleteSpace = (space: TeamSpace) => {", 1)[1].split("\n}\n", 1)[0]

    assert "空间对所有人立即不可见" in body
    assert "内容会被保留" in body
    assert "由平台管理员协助找回" in body
    assert "data/team" not in body
    assert ".deleted" not in body


def test_team_delete_confirm_mentions_space_trash_only_for_team_items():
    """团队条目的删除文案要说「进团队回收站、只有所有者/管理员能还原」。

    归属判定在 review 修复里改成了后端的 `team_space_id`（规格 §8：前端不拿
    `my_permission` 这类派生值反推归属——祖先目录上它是 null，会把团队目录算成个人条目，
    文案就说错了地方）。同时删掉了「个人分支里拼一段恒为空的团队提示」这处死代码。
    """
    body = _ask_delete_body()

    assert "item.team_space_id" in body
    assert "Boolean(item.my_permission)" not in body, "归属判定不该再用 my_permission 反推"
    assert "团队回收站" in body
    assert "只有空间所有者或管理员能还原" in body
    # 个人目录文案保持原文（且不再拼接恒为空的团队提示片段）
    assert "「${displayFileName(item.name)}」会被移到回收站，可以再还原回来。" in body
    assert "${teamTrashNotice}" not in body, "恒为空的团队提示片段已删除，别再加回来"
    # 公共目录文案不受影响：永久删除那一段不能挂团队提示
    public_branch = body.split('title: "永久删除"', 1)[1].split('title: "移到回收站"', 1)[0]
    assert "团队回收站" not in public_branch
    assert "属于公共目录，删除后无法恢复，也不会进入回收站。" in public_branch


def test_drawer_shows_space_stats_and_owner():
    """授权抽屉要展示「几个人在用 / 占了多少盘 / 谁是负责人」。

    这三项后端都算好了（`SpaceItem.member_count` / `usage_bytes` / `file_count` /
    `owner_user_name`），但此前**只有接口没有界面**——用户看不到空间规模，也无从
    判断该不该清理；所有者账号被删后更看不出「这个空间已经无主」。
    """
    drawer = _read(COMPONENT)
    view = _read(VIEW)

    for prop in (
        "memberCount?: number",
        "usageBytes?: number",
        "fileCount?: number",
        "ownerUserId?: number",
        "ownerUserName?: string | null",
        "canAssignOwner?: boolean",
    ):
        assert prop in drawer, f"抽屉缺少 prop：{prop}"

    # 统计与负责人都必须真的渲染出来（有 prop 没模板 = 死字段）
    assert "成员" in drawer and "用量" in drawer and "个文件" in drawer
    assert "formatBytes(usageBytes)" in drawer
    assert "空间负责人" in drawer
    # 无主（0）与「账号已删除」要分开说：前者可指派，后者要先知道人没了
    assert "未指派（无主）" in drawer
    assert "（已删除）" in drawer

    # 页面把统计传给抽屉，且**不冻结**（该随列表刷新更新；冻结的只有写入目标）
    assert ':member-count="grantTargetSpace?.member_count ?? 0"' in view
    assert ':owner-user-name="grantTargetSpace?.owner_user_name ?? null"' in view
    assert "const grantTargetSpace = computed<TeamSpace | null>" in view


def test_owner_can_be_reassigned_by_admin_only():
    """指派负责人：仅后端下发的 `can_assign_owner` 为真时出现，且复用候选接口选人。"""
    drawer = _read(COMPONENT)
    view = _read(VIEW)

    # 入口按后端下发的权限显隐，前端不自己判角色
    assert 'v-if="canAssignOwner"' in drawer
    assert 'updateTeamSpace(props.spaceId, { owner_user_id: candidate.id })' in drawer
    # 复用授权候选接口（不新造一套选人器），且遵守后端 q>=2 的下限（先局部冻结 spaceId 防竞态）
    assert "const spaceId = props.spaceId" in drawer
    assert "getGrantCandidates(spaceId, keyword)" in drawer
    assert "keyword.length < 2" in drawer
    # 指派成功后要让页面重拉列表：左栏名字与 can_manage 都会变
    assert "emit('owner-changed')" in drawer
    assert '@owner-changed="onOwnerChanged"' in view
    assert "await loadTeamSpaces()" in view.split("const onOwnerChanged = async () => {", 1)[1].split("\n}", 1)[0]
