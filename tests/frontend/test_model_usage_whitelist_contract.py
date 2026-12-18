"""模型使用关系抽屉：角色/用户白名单引用契约。

锁定：
1. 抽屉展示「角色白名单」「用户直配」分区与统计项，并说明白名单语义；
2. 前端引用类型补齐后端返回的白名单字段；
3. 后端引用收集按 model_id 查询全局作用域的白名单行，并合并进 references。
"""

from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]
DRAWER = ROOT / "frontend/src/components/system/ModelUsageDrawer.vue"
MODEL_API = ROOT / "frontend/src/api/model.ts"
MODELS_ENDPOINT = ROOT / "app/api/portal/endpoints/models.py"
MODEL_REGISTRY = ROOT / "frontend/src/components/system/ModelRegistry.vue"


def test_drawer_renders_role_and_user_whitelist_sections():
    src = DRAWER.read_text(encoding="utf-8")

    assert "role_whitelist" in src
    assert "user_whitelist" in src
    assert "角色 / 用户白名单" in src
    assert "角色白名单" in src
    assert "用户直配" in src
    assert "限定可切换" in src
    assert "未配置白名单 = 不限制" in src
    assert "角色与用户直配取并集" in src
    assert "白名单内的该模型也会从聊天候选消失" in src
    assert "手动切换会被拒绝" not in src
    assert "whitelistReferences" in src
    assert "roleReferences" in src
    assert "userReferences" in src
    # 统计区从 3 格扩为 4 格（窄屏两列、桌面四列）
    assert "grid-cols-2 gap-2 sm:grid-cols-4" in src
    assert "角色/用户白名单" in src
    # 空态文案同步覆盖白名单
    assert "该模型暂未被系统默认配置、智能体版本或角色/用户白名单使用。" in src


def test_drawer_keeps_archived_agent_versions_hidden():
    src = DRAWER.read_text(encoding="utf-8")

    assert "reference.kind !== 'agent_version'" in src
    # 与后端可见性谓词一致：只排除归档（大小写不敏感），不再只放行 PUBLISHED / DRAFT
    assert "String(reference.version_status || 'DRAFT').toUpperCase() !== 'ARCHIVED'" in src


def test_drawer_stats_jump_to_sections_and_sections_can_collapse():
    src = DRAWER.read_text(encoding="utf-8")

    # 统计卡可点击跳转到对应分组（全部关系回顶部）
    assert "scrollToSection('all')" in src
    assert "scrollToSection('agent')" in src
    assert "scrollToSection('sys')" in src
    assert "scrollToSection('perm')" in src
    # 三个大分组标题都是折叠开关，带 aria-expanded 与滚动锚点
    assert src.count(':aria-expanded="!isSectionCollapsed(') == 3
    assert "toggleSection('sys')" in src
    assert "toggleSection('agent')" in src
    assert "toggleSection('perm')" in src
    assert 'id="model-usage-section-sys"' in src
    assert 'id="model-usage-section-agent"' in src
    assert 'id="model-usage-section-perm"' in src
    assert "collapsedSections" in src
    # 目标分组折叠时点击统计卡先展开再滚动定位
    assert "setSectionCollapsed(key, false)" in src
    assert "mainEl.querySelector<HTMLElement>(`#model-usage-section-${key}`)" in src


def test_model_reference_contract_declares_whitelist_fields():
    src = MODEL_API.read_text(encoding="utf-8")

    for field in (
        "role_id",
        "role_name",
        "role_code",
        "member_count",
        "whitelist_model_count",
        "user_id",
        "username",
        "display_name",
        "dept_name",
    ):
        assert f"{field}?: " in src


def test_backend_collects_role_and_user_model_whitelist_references():
    src = MODELS_ENDPOINT.read_text(encoding="utf-8")

    assert "async def _collect_model_whitelist_references" in src
    assert 'ResourcePermission.resource_type == "model"' in src
    assert "ResourcePermission.resource_id == model_identifier" in src
    # 与权限读取共用同一份全局作用域判定（智能体级行不生效）
    assert "_agent_scope_filters(None)" in src
    assert "references.extend(await _collect_model_whitelist_references(db, model))" in src
    assert '"role_whitelist"' in src
    assert '"user_whitelist"' in src
    # 列表引用计数与关系详情同权限口径，且 scope=chat 不返回计数
    assert "element:system:config_save" in src
    assert 'scope != "chat"' in src


def test_disable_or_delete_warning_mentions_whitelist_adjustment():
    src = MODEL_REGISTRY.read_text(encoding="utf-8")

    assert "个运行时配置引用此模型" in src
    assert "个角色/用户白名单包含此模型" in src
    assert "或调整角色/用户白名单" in src


def test_model_registry_shows_reference_count_badge_from_list_payload():
    registry = MODEL_REGISTRY.read_text(encoding="utf-8")
    api_src = MODEL_API.read_text(encoding="utf-8")

    assert "modelApi.list(undefined, true, true)" in registry
    # 表格 / 卡片 / 移动端三处「关系」按钮都带计数胶囊，零引用走弱化配色
    assert registry.count("m.reference_count > 0") == 3
    assert registry.count("typeof m.reference_count === 'number'") == 3
    assert "reference_count?: number | null" in api_src
    assert "includeReferenceCounts = false" in api_src
    assert "include_reference_counts: true" in api_src


def test_model_response_schema_declares_optional_reference_count():
    schema = (ROOT / "app/schemas/ai_model.py").read_text(encoding="utf-8")

    assert "reference_count: Optional[int] = None" in schema
    assert "data.reference_count = reference_count" in schema
