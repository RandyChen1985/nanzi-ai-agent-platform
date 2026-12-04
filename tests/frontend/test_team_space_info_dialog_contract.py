"""团队空间「属性详情」面板的契约。

用户要的是：点开后能看到**谁创建的**、**给哪些人有什么权限**、**有多少文件文件夹**。

设计取舍：
- 单独一屏，不塞进授权抽屉：授权抽屉回答「**这个目录**谁能做什么」，属性面板回答
  「**这个空间**是谁的、占多少、一共给了谁什么」。层级不同，合在一起会让
  「在根上授权」和「看全局名单」互相干扰。
- 只看授权与统计：**授权名单**的修改入口都在别处（行菜单的「授权」「编辑」）。
  同一浮层里既看又改，用户会分不清保存的是哪一份。
- 唯一的写操作是「停用 / 启用」这个开关：它改的是**空间级状态**（一行字段），
  不涉及任何授权名单，也不会与「刚才那次授权生效了没」的核对语义混淆；而停用后
  空间会从所有成员视图里消失，入口必须放在用户唯一能找到这个空间的地方（属性面板）。
  仅 `can_manage` 可见，走页面内确认框。
- 后端 `GET .../overview` 现算、不缓存：用户点开它往往正是为了确认「刚才那次授权生效了没」。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIALOG = ROOT / "frontend" / "src" / "components" / "workspace" / "TeamSpaceInfoDialog.vue"
VIEW = ROOT / "frontend" / "src" / "views" / "WorkspaceManage.vue"
API = ROOT / "frontend" / "src" / "api" / "fsTeam.ts"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_dialog_shows_ownership_time_and_status():
    src = _read(DIALOG)
    # 归属：所有者展示名，拿不到时回退「已删除账号 #id」而不是空白
    assert "overview.owner_user_name" in src
    assert "已删除账号 #" in src
    # 时间：ISO 字符串本地化
    assert "formatMoment(overview.created_at)" in src
    assert "formatMoment(overview.updated_at)" in src
    # 状态
    assert "启用中" in src and "已停用" in src


def test_dialog_shows_four_stat_cards_including_files_and_dirs():
    src = _read(DIALOG)
    for label in ("文件", "文件夹", "占用", "授权对象"):
        assert f"label: '{label}'" in src, f"统计卡片缺少「{label}」"
    # 扫描被截断时如实说明，不假装数字是准确的
    assert "overview.stats.truncated" in src
    assert "已扫描前" in src


def test_grants_are_grouped_by_target_not_rendered_row_by_row():
    """按「对象」聚合，否则同一个人被授了 5 个目录就会出现 5 行同名。"""
    src = _read(DIALOG)
    assert "const groupedGrants = computed(" in src
    body = src.split("const groupedGrants = computed(() => {", 1)[1]
    assert "const key = `${grant.target_type}_${grant.target_id}`" in body
    # 多目录时取最宽：面板回答「最高能做什么」
    assert "if (grant.permission === 'write') existing.permission = 'write'" in body
    # 每个对象的覆盖范围逐条列出，用户才知道「他到底能看哪儿」
    assert "row.scopes" in src
    assert "（含下级）" in src
    # 对象名缺失时回退占位，不显示裸 id 也没有空白
    assert "已失效对象 #" in src


def test_dialog_is_read_only_and_closes():
    src = _read(DIALOG)
    # 不提供任何**授权名单**的写操作（改名单只走授权抽屉，避免「看的是这份、存的是那份」）
    for forbidden in ("saveGrants", "deleteTeamSpace", "submit"):
        assert forbidden not in src, f"属性面板不该有授权写操作：{forbidden}"
    # 允许的唯一写操作是空间级状态开关，且必须由 canManage 门控 + 走确认框
    if "updateTeamSpace" in src:
        assert "canManage" in src
        assert "useConfirm" in src
    assert "emit('close')" in src
    assert 'role="dialog"' in src
    assert 'aria-modal="true"' in src


def test_api_exposes_overview_without_caching():
    src = _read(API)
    assert "export interface SpaceOverview" in src
    assert "export async function fetchSpaceOverview" in src
    assert "/overview`" in src
    # 不写缓存层
    body = src.split("export async function fetchSpaceOverview", 1)[1].split("\n}", 1)[0]
    assert "cache" not in body.lower()


def test_page_wires_properties_action_and_gates_it():
    src = _read(VIEW)
    assert 'if (action === "properties") {' in src
    assert "openSpaceInfo(space)" in src
    # 第二道闸：组件侧已按 can_manage 收敛，页面再兜一次
    open_body = src.split("const openSpaceInfo = (space: TeamSpace) => {", 1)[1].split("\n}", 1)[0]
    assert "space.can_manage" in open_body
    # 弹框挂上，且只在选中目标时渲染
    assert "<TeamSpaceInfoDialog" in src
    assert 'v-if="infoSpaceTarget"' in src
    assert ':space-id="infoSpaceTarget.id"' in src
