"""系统配置 › 凭证中心 tab：与左侧菜单「系统管理 → 凭据中心」是同一个页面的第二入口。

锁住：
1. tab 按钮在「参数配置」之后、「品牌个性化」之前，且仅管理员可见（后端凭据中心
   接口是 require_admin）；
2. 内容直接复用 `AdminSecretCenter.vue`，不复制一份页面；
3. `?tab=secrets` 深链也认，且同样只对管理员生效。
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SYS_CFG = ROOT / "frontend/src/views/SystemConfig.vue"
ADMIN_SECRET = ROOT / "frontend/src/views/AdminSecretCenter.vue"
ROUTER = ROOT / "frontend/src/router/index.ts"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_tab_is_registered_after_configs_tab_and_admin_only():
    src = _text(SYS_CFG)

    assert "import AdminSecretCenter from './AdminSecretCenter.vue'" in src
    assert "'secrets'" in src
    # 与「参数配置」按钮同款的外框 class 与选中态，位置必须紧跟其后
    configs_at = src.index('@click="activeTab = \'configs\'"')
    secrets_at = src.index('@click="activeTab = \'secrets\'"')
    branding_at = src.index('@click="activeTab = \'branding\'"')
    assert configs_at < secrets_at < branding_at

    button_start = src.rindex("<button", 0, secrets_at)
    button_block = src[button_start:secrets_at]
    assert 'v-if="isAdmin"' in button_block
    assert "凭证中心" in src[secrets_at:secrets_at + 800]

    assert "activeTab === 'secrets' && isAdmin" in src
    assert "<AdminSecretCenter />" in src


def test_secrets_tab_reuses_the_same_admin_secret_center_page():
    src = _text(SYS_CFG)
    # 第二入口不自己实现一份页面：直接挂现有组件
    assert src.count("<AdminSecretCenter />") == 1

    # 左侧菜单的原入口 /dashboard/secrets 仍然存在，两条路都能到同一页面
    router = _text(ROUTER)
    assert "path: 'secrets'" in router
    assert "AdminSecretCenter.vue" in router


def test_secrets_deep_link_is_admin_only():
    assert "requestedTab === 'secrets' && userInfo.value?.role === 'admin'" in _text(SYS_CFG)
