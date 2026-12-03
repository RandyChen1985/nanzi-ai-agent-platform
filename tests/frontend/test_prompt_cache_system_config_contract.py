"""提示词缓存布局配置（layout_mode / rollout）的前后端同口径契约。

## 为什么单独钉这一块

`legacy` 已从界面整体下线，只保留 `enabled`（默认）/ `observe`。老库里仍可能存着
`agent_prompt_layout_mode='legacy'`，而旧界面在 mode≠enabled 时只是**隐藏**灰度滑块、
并不重置它的值，所以「enabled→20→保存→legacy→保存」会在库里留下 `legacy + 20`。

这种残留必须被当成「全量启用」而不是「按 20% 灰度」：

- 按原比例生效，等于在管理员不知情时把新布局放到一部分会话上，比全量更难排查；
- 前端若展示成「enabled + 20%」（或干脆显示 0%），与运行时实际比例不一致，
  管理员会以为自己的回退仍然生效。

因此归一规则统一收敛到 `frontend/src/utils/promptLayout.ts`，由
`prompt_layout_probe.cjs` 真跑断言（而不是「源码里有某个变量名」），后端同口径分支
由 `tests/ai/test_prompt_assembler.py` 覆盖。
"""

import subprocess
from pathlib import Path

FRONTEND_ROOT = Path(__file__).resolve().parents[2] / "frontend"
SYSTEM_CONFIG = FRONTEND_ROOT / "src" / "views" / "SystemConfig.vue"
PROMPT_LAYOUT = FRONTEND_ROOT / "src" / "utils" / "promptLayout.ts"
PROBE = Path(__file__).resolve().parent / "prompt_layout_probe.cjs"


def test_prompt_cache_settings_precede_agent_iteration_limit():
    """SystemConfig 中 agent_prompt_layout_mode 与 agent_prompt_cache_rollout_percent 必须排在 agent_max_iterations 之前。"""
    assert SYSTEM_CONFIG.exists(), f"{SYSTEM_CONFIG} 不存在"
    source = SYSTEM_CONFIG.read_text(encoding="utf-8")

    category_idx = source.index("category === 'agent'")
    order_idx = source.index("const order = [", category_idx)
    order_block = source[order_idx : source.index("]", order_idx)]

    assert "agent_prompt_layout_mode" in order_block
    assert "agent_prompt_cache_rollout_percent" in order_block
    assert "agent_max_iterations" in order_block

    assert order_block.index("agent_prompt_layout_mode") < order_block.index("agent_max_iterations")
    assert order_block.index("agent_prompt_cache_rollout_percent") < order_block.index("agent_max_iterations")


def test_prompt_cache_settings_only_expose_enabled_and_observe():
    """legacy 选项整体下线：控件里只剩 enabled / observe，且仍带专门的提示文案。"""
    source = SYSTEM_CONFIG.read_text(encoding="utf-8")

    assert "agent_prompt_layout_mode" in source
    assert "agent_prompt_cache_rollout_percent" in source
    assert '<option value="legacy">' not in source
    assert '<option value="observe">' in source
    assert '<option value="enabled">' in source
    assert "observe (仅观测" in source
    assert "enabled (启用优化" in source


def test_legacy_layout_normalization_uses_shared_util():
    """归一必须走 utils/promptLayout.ts 这一份事实源，组件里不许再留旁路判断。"""
    config = SYSTEM_CONFIG.read_text(encoding="utf-8")
    layout = PROMPT_LAYOUT.read_text(encoding="utf-8")

    assert "normalizePromptLayoutConfig" in config
    assert "normalizeRolloutPercentForSave" in config
    assert "normalizeLayoutMode" in config
    assert "collectLegacyLayoutSyncKeys" in config
    # 组件里不能自己再判一次 legacy 或手抄合法模式白名单（两份规则必然漂移）
    assert ".trim().toLowerCase() === 'legacy'" not in config
    assert "!['enabled', 'observe'].includes(" not in config
    assert "legacyNormalized" in layout

    # 老库归一后保存必须成对补推 mode / rollout，否则切 mode 会激活库里旧 0%、拉 0% 会弹回 100%
    assert "legacyLayoutNormalizedOnLoad" in config
    assert "autoSyncedLayoutKeys" in config


def test_prompt_layout_normalization_matches_backend_rules():
    """真跑归一函数：legacy+非零灰度、空值、显式 enabled+0% 刹车等分支。"""
    result = subprocess.run(
        ["node", str(PROBE)],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )

    assert result.returncode == 0, f"stdout={result.stdout}\nstderr={result.stderr}"
    assert "全部通过" in result.stdout
