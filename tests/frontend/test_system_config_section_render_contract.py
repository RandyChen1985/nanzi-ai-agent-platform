"""参数配置页「分区渲染 / 门控占位 / 审阅抽屉」的结构契约。

重做后这条链的每一环都容易被「看起来还在、其实没人管」地改坏，因此单独锁一层：

1. 页面必须按 configSchema.ts 的分区声明渲染（`activeSectionsToRender` → `cfgSection.items`），
   而不是又退回「一个大卡片 + 逐行 item.key 特判」；
2. 被开关挡掉的参数不能静默消失：必须落成占位条/汇总条，并给出「谁在拦」与一键入口；
3. 一键入口不得写出当前环境用不了的沙箱策略（后端不校验，前端是唯一防线）；
4. 归位机制：schema 说属 A 组的键，库里可能还在 B 组——要能归位，但**目标分组不存在时不能摘走**；
5. 新组件「审阅改动」抽屉要真的挂在页面上（不是写完放在那儿没人用）。
"""

import re
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]
SYSTEM_CONFIG = ROOT / "frontend/src/views/SystemConfig.vue"
CONFIG_SCHEMA = ROOT / "frontend/src/constants/configSchema.ts"
REVIEW_DRAWER = ROOT / "frontend/src/components/system/ConfigChangesDrawer.vue"


@pytest.fixture(scope="module")
def page() -> str:
    return SYSTEM_CONFIG.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def schema() -> str:
    return CONFIG_SCHEMA.read_text(encoding="utf-8")


def _section_blocks(schema: str) -> list[str]:
    """把 CONFIG_SECTIONS 里每个分区的声明行切出来。"""
    body = schema.split("export const CONFIG_SECTIONS", 1)[1].split("export const CONFIG_ITEM_META", 1)[0]
    return [line for line in body.splitlines() if "items:" in line]


# ── 1. 分区渲染 ────────────────────────────────────────────────────────────

def test_rows_render_inside_declared_sections(page: str):
    assert 'v-for="cfgSection in activeSectionsToRender"' in page
    assert 'v-for="item in cfgSection.items"' in page
    assert "{{ cfgSection.title }}" in page
    # 分区来源必须是 schema，而不是模板里再写死一份顺序
    assert "CONFIG_SECTIONS" in page
    assert "configSectionsFor(" in page


def test_schema_sections_do_not_share_keys(schema: str):
    """同一个键只能声明在一个分组里：归位逻辑（displayCatOf）依赖这个前提。"""
    seen: dict[str, str] = {}
    body = schema.split("export const CONFIG_SECTIONS", 1)[1].split("export const CONFIG_ITEM_META", 1)[0]
    for m in re.finditer(r"^  '([a-z_]+)': \[(.*?)^  \],", body, re.S | re.M):
        cat, block = m.group(1), m.group(2)
        for line in block.splitlines():
            if "items:" not in line:
                continue
            for key in re.findall(r"'([a-z0-9_]+)'", line.split("items:", 1)[1]):
                assert key not in seen, f"{key} 同时声明在 {seen[key]} 与 {cat}"
                seen[key] = cat


def test_every_declared_key_has_a_title(schema: str):
    meta_block = schema.split("export const CONFIG_ITEM_META", 1)[1]
    declared = set()
    for line in _section_blocks(schema):
        declared |= set(re.findall(r"'([a-z0-9_]+)'", line.split("items:", 1)[1]))
    missing = [key for key in declared if f"'{key}': {{" not in meta_block]
    assert not missing, f"这些键没有中文名：{missing}"


# ── 2. 门控占位 ────────────────────────────────────────────────────────────

def test_gated_items_become_a_notice_instead_of_disappearing(page: str):
    # 被 getVisibleItems 挡掉的键要落进 hiddenItems，并渲染成占位条
    assert "hiddenItems" in page
    assert "以下 {{ cfgSection.hiddenItems.length }} 项当前不生效" in page
    assert "configGateReasonOf(" in page
    # 「不起作用的值仍会保留」这句话必须还在——这是占位条最重要的安抚信息
    assert "不会被清空" in page


def test_group_level_gate_collapses_into_one_banner(page: str):
    """整组被同一个开关挡住时收成一行，不再按分区铺一墙黄框。

    判定条件本身不在这里断（字符串断言对「条件永远不成立」是瞎的）——
    行为由 test_config_gate_summary_contract.py 用 node 真跑纯函数覆盖。
    """
    assert "activeGateSummary" in page
    assert 'v-for="cfgSection in activeSectionsToRender"' in page
    # 汇总条里的「被挡分区 + 项数」徽章，以及「去下方选策略」的兜底提示
    assert "activeGateSummary.sections" in page
    assert "请在下方选择需要的策略" in page


def test_one_click_gate_respects_environment_capability(page: str):
    """sandbox_policy 的 docker / k8s 会按探测结果禁用；后端不校验，前端不能写出不可用的策略。"""
    assert "configGateBlockedReason" in page
    assert "sandboxPolicyOptions" in page
    gate_fn = page.split("const enableConfigGate", 1)[1][:800]
    assert "configGateBlockedReason(" in gate_fn, "一键开启没有做环境能力校验"


def test_gate_reason_covers_unknown_gate(page: str):
    """schema 没登记 gate 的隐藏键也要有可读原因，不能只写「依赖未满足」。"""
    reason_fn = page.split("const configGateReasonOf", 1)[1][:500]
    assert "CONFIG_GATE_REASON" in reason_fn
    assert "依赖其它设置" in reason_fn


# ── 3. 归位机制 ────────────────────────────────────────────────────────────

def test_display_category_prefers_schema_but_never_to_a_missing_group(page: str):
    fn = page.split("const displayCatOf", 1)[1][:900]
    assert "declaredCatOfKey" in fn
    # 目标分组不存在（迁移没跑完，没有 login 分类）→ 必须回落到库里分组，否则参数哪儿都不渲染
    assert "configGroups.value[declared]" in fn
    # 登录组是手写面板，只有面板真正渲染的键才允许摘过去
    assert "LOGIN_PARAM_PAGE_KEYS.has(key)" in fn


def test_visibility_uses_the_owner_group_rules(page: str):
    """跨组渲染时，显隐要按「该键在库里所属分组」的规则求值，不能一律视为可见。"""
    assert "visibleKeysByCat" in page
    fn = page.split("const buildRow", 1)[1][:1600]
    assert "visibleKeysByCat.value.get(ownerCat)" in fn


# ── 4. 非默认值口径与审阅抽屉 ──────────────────────────────────────────────

def test_zero_one_defaults_only_translate_for_boolean_keys(page: str):
    """0/1 只有真布尔键才读成开/关：image_max_images_per_call 默认 '1' 是「1 张」不是「开启」。"""
    assert "isZeroOneBoolean" in page
    default_fn = page.split("const configDefaultLabel", 1)[1][:700]
    assert "isZeroOneBoolean(item)" in default_fn


def test_review_drawer_is_wired_into_the_page(page: str):
    assert REVIEW_DRAWER.is_file(), "ConfigChangesDrawer.vue 不见了"
    drawer = REVIEW_DRAWER.read_text(encoding="utf-8")
    assert "原值" in drawer and "新值" in drawer
    # 页面真的挂载了它，并且工具条 / 吸底条都有入口
    assert "ConfigChangesDrawer" in page
    assert ':groups="configReviewGroups"' in page
    assert page.count('@click="openConfigReview"') >= 2
    # 保存前能看见「影响面」
    assert "保存后需要重建向量" in drawer
