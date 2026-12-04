"""契约：团队共享空间的 HTTP 封装（Task 11）。

为什么单独一层：工作空间页、授权抽屉、移动端 Bottom Sheet 都从这里取数。端点字符串
写散在组件里，联调阶段改一次路径要全仓搜一遍，而且 `{code, message, data}` 信封会被
每个调用点各拆一次（漏拆就是 `res.data.spaces` 静默变 undefined → 左栏永远空）。

这里锁三件事：
1. 六个函数与它们各自的端点（含 PATCH 更新、`/grants`、`/effective`）；
2. `TeamSpace` 带 `is_owner`：徽标文案只认 `my_permission`，`is_owner` 只用于
   「能否管理授权 / 改名」这类入口判断，两者不能互相推导；
3. 关键类型名导出稳定，避免下游 `import type` 各自复制一份结构体。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "frontend/src/api/fsTeam.ts"


def _source() -> str:
    assert API.exists(), "团队空间接口封装不存在：frontend/src/api/fsTeam.ts"
    return API.read_text(encoding="utf-8")


def test_api_module_covers_space_and_grant_endpoints():
    text = _source()
    for endpoint in ("/api/v1/chat/fs/team-spaces", "/grants", "/effective"):
        assert endpoint in text
    assert "listTeamSpaces" in text and "saveGrants" in text


def test_api_module_exports_the_six_calls_the_pages_need():
    text = _source()
    for name in (
        "listTeamSpaces",
        "createTeamSpace",
        "updateTeamSpace",
        "listGrants",
        "saveGrants",
        "fetchEffective",
    ):
        assert f"export async function {name}" in text, f"缺少导出函数：{name}"


def test_team_space_item_matches_backend_shape():
    text = _source()
    for field in (
        "id",
        "slug",
        "name",
        "description",
        "owner_user_id",
        "my_permission",
        "is_owner?",
        "member_count?",
    ):
        assert field in text, f"TeamSpace 缺少字段：{field}"
    # 权限只有两档，与后端 PERMISSIONS = ('read', 'write') 对齐
    assert "TeamPermission" in text
    assert "'read' | 'write'" in text or '"read" | "write"' in text


def test_grant_and_effective_payloads_keep_inheritance_fields():
    text = _source()
    # 抽屉要把「本目录显式授权」和「从上层继承」分两块渲染，靠的就是这两个字段
    for field in ("target_type", "target_id", "include_children", "rel_path", "inherited"):
        assert field in text, f"授权/生效结构缺少字段：{field}"
    for target_type in ("'user'", "'dept'", "'role'"):
        assert target_type in text, f"授权对象类型缺少：{target_type}"


def test_requests_unwrap_the_standard_envelope():
    text = _source()
    # 统一信封 `{code, message, data}`：拆信封只允许发生在这个文件里
    assert "StandardResponse" in text
    # 真正的拆信封点：一个 `unwrap`，调用方直接拿业务数据（而不是各自写 res.data.data）
    assert "function unwrap<T>(payload: StandardResponse<T>): T" in text
    assert "return payload.data" in text
    # 列表函数返回 `spaces` 这一层，说明信封是在这里拆掉的
    assert "unwrap(res.data).spaces" in text
