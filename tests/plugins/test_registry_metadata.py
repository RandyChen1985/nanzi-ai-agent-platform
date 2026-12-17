"""注册表元数据供插件管理使用。"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.no_infrastructure


def test_list_plugin_metas_includes_ecology10_capabilities():
    from app.plugins.runtime.registry import (
        clear_registry_for_tests,
        list_plugin_metas,
    )

    clear_registry_for_tests()
    import app.plugins.ecology10.plugin as eco_plugin

    eco_plugin.ensure_registered()
    metas = {m.key: m for m in list_plugin_metas()}
    assert "ecology10" in metas
    assert metas["ecology10"].display_name
    paths = {c.path for c in metas["ecology10"].capabilities}
    assert "/oauth2/access_token" in paths
    assert "/api/workflow/core/paService/v1/submitRequest" in paths
    assert "/workflow/v2/classify" in paths
    assert "/api/workflow/pathdef/openapi/getBaseInfoByCondition" in paths
    assert "/api/workflow/pathdef/openapi/getNodeInfoByCondition" in paths
    names = {c.name for c in metas["ecology10"].capabilities}
    assert "查询工作流信息" in names
    assert "/api/workflow/list/paService/v1/getHandledWorkflowRequestList" in paths
    assert "/api/workflow/list/paService/v1/getHandledWorkflowRequestCount" in paths
    assert "/api/workflow/list/paService/v1/getProcessedWorkflowRequestList" in paths
    assert "/api/workflow/list/paService/v1/getProcessedWorkflowRequestCount" in paths
    assert "已办流程列表（含未归档）" in names
    assert "已归档已办列表" in names


def test_ecology10_open_permissions_align_deploy_doc():
    from app.plugins.runtime.registry import (
        clear_registry_for_tests,
        list_plugin_metas,
    )

    clear_registry_for_tests()
    import app.plugins.ecology10.plugin as eco_plugin

    eco_plugin.ensure_registered()
    metas = {m.key: m for m in list_plugin_metas()}
    perms = metas["ecology10"].open_permissions
    paths = {c.path for c in perms}
    # 开放权限按开放平台登记路径（站点根相对，统一 /papi/openapi 前缀）
    assert all(p.startswith("/papi/openapi/") for p in paths)
    assert "/papi/openapi/oauth2/access_token" in paths
    assert (
        "/papi/openapi/api/workflow/list/paService/v1/getToDoWorkflowRequestList"
        in paths
    )
    assert (
        "/papi/openapi/api/workflow/core/paService/v1/getWorkflowRequest"
        in paths
    )
    assert (
        "/papi/openapi/api/workflow/core/paService/v1/submitRequest" in paths
    )
    assert (
        "/papi/openapi/api/workflow/core/paService/v1/rejectRequest" in paths
    )
    assert (
        "/papi/openapi/api/workflow/pathdef/openapi/getBaseInfoByCondition"
        in paths
    )
    assert "/papi/openapi/workflow/v2/classify" in paths
    methods = {(c.name, c.method) for c in perms}
    assert ("获取accessToken信息", "POST") in methods
    assert ("待办流程列表", "POST") in methods
    assert ("已办流程列表（含未归档）", "POST") in methods
    assert ("已归档已办列表", "POST") in methods
    assert ("获取全部工作流类型", "GET") in methods
    assert (
        "/papi/openapi/api/workflow/list/paService/v1/getHandledWorkflowRequestList"
        in paths
    )
