"""API 调试页（Playground）把 Scalar 改成懒加载的契约。

背景：`@scalar/api-reference` 源码约 55MB、数千模块，静态 import 会让它进入常规
chunk 图，Rollup 生成阶段拼接的 chunk 过大直接撞 JS 堆上限（`./dev.sh` 的
`vite build` 报 `Reached heap limit`）。改成动态 import 后它单独成 chunk，
只有打开本页才下载。

三条不能退化的点：
1. 组件必须走动态 import（不能有人图省事改回静态 import）；
2. CSS 必须**保持静态**引入——本页 `<style scoped>` 用大量 `:deep()` 覆盖 Scalar
   内部类名，CSS 改成运行时注入会排到覆盖规则之后，把覆盖顶掉；
3. 重试成功后必须清掉错误态，否则「点了重试但还显示错误块」。
"""

from __future__ import annotations

from pathlib import Path

PAGE = Path(__file__).resolve().parents[2] / "frontend" / "src" / "views" / "Playground.vue"


def _src() -> str:
    return PAGE.read_text(encoding="utf-8")


def test_scalar_component_is_loaded_dynamically():
    src = _src()
    assert "import { ApiReference } from '@scalar/api-reference'" not in src, (
        "组件不能静态 import：55MB 的来源，静态引入会让构建撞堆上限"
    )
    assert "await import('@scalar/api-reference')" in src
    # 组件通过 shallowRef + <component :is> 挂载
    assert "shallowRef<Component | null>(null)" in src
    assert '<component :is="ApiReference"' in src


def test_scalar_css_stays_static_to_keep_deep_overrides_working():
    src = _src()
    assert "import '@scalar/api-reference/style.css'" in src
    # 不能把 CSS 也改成动态 import
    assert "await import('@scalar/api-reference/style.css')" not in src
    # 覆盖样式仍在（说明这个决策有依据）
    assert ":deep(.show-api-client-button)" in src


def test_loading_and_error_states_are_separate():
    src = _src()
    # 组件自身的加载失败与「凭证失效」分开：处置动作不同（重试 vs 重新登录）
    assert 'v-else-if="scalarError"' in src
    assert "? '正在解析 API 定义文件...' : '正在加载 API 调试器...'" in src.replace('"', "'")
    # 重试成功后必须清空错误态，否则组件永远不会显示
    loader = src.split("const loadScalarReference = async (): Promise<void> => {", 1)[1].split(
        "\n}", 1
    )[0]
    assert "scalarError.value = ''" in loader
