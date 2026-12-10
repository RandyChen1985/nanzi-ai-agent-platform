"""凭据绑定侧对「上下文属性 Header」的互斥收口。

前端（MCP 服务注册弹窗）已经把 ``{}`` 按钮和 🔑 按钮做成互斥，但「我的 MCP →
平台服务」面板是另一套 UI，它列候选槽位时看的是服务上配了哪些 Header。
不收口的话还能绑上：绑完表达式被藏进「来自凭据」芯片下面，运行期又被
``apply_mcp_bindings`` 覆盖——配置里留一条永远不生效的值，谁看都像正常配置。
"""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from app.api.portal.endpoints.secrets import _reject_context_header_binding

pytestmark = pytest.mark.no_infrastructure


def _server_stub(auth_headers: dict):
    return type(
        "McpServerStub",
        (),
        {"id": "srv-1", "auth_headers": json.dumps(auth_headers)},
    )()


class _FakeDb:
    def __init__(self, server):
        self._server = server
        self.committed = 0

    async def execute(self, _stmt):  # noqa: ANN001
        server = self._server

        class _Result:
            def scalar_one_or_none(self):
                return server

        return _Result()

    async def commit(self):
        self.committed += 1


async def test_context_header_slot_binding_is_rejected():
    db = _FakeDb(_server_stub({"X-Tenant": "{user.dept_code}", "X-Env": "prod"}))

    with pytest.raises(HTTPException) as exc:
        await _reject_context_header_binding(
            db,
            consumer_type="mcp_server",
            consumer_id="srv-1",
            slot="header:X-Tenant",
        )

    assert exc.value.status_code == 400
    assert "上下文属性" in str(exc.value.detail)
    assert "X-Tenant" in str(exc.value.detail)


async def test_plain_header_slot_is_allowed():
    db = _FakeDb(_server_stub({"X-Env": "prod"}))
    # 不抛就是通过
    await _reject_context_header_binding(
        db,
        consumer_type="mcp_server",
        consumer_id="srv-1",
        slot="header:X-Env",
    )


async def test_authorization_and_non_mcp_slots_are_skipped():
    db = _FakeDb(_server_stub({"Authorization": "Bearer {user.token}"}))
    await _reject_context_header_binding(
        db,
        consumer_type="mcp_server",
        consumer_id="srv-1",
        slot="header:Authorization",
    )
    await _reject_context_header_binding(
        db,
        consumer_type="api_tool",
        consumer_id="tool-1",
        slot="header:X-Tenant",
    )


async def test_unknown_server_does_not_block_binding():
    """服务查不到（历史残留/已删）时不拦，交给后续流程按「宿主不存在」处理。"""
    db = _FakeDb(None)
    await _reject_context_header_binding(
        db,
        consumer_type="mcp_server",
        consumer_id="ghost",
        slot="header:X-Tenant",
    )


async def test_replace_context_header_clears_the_expression_instead_of_failing():
    """用户明确要换成凭据时，后端要顺手清掉表达式，而不是拿库里旧值拒掉他。

    真实场景：界面里先清空、再点「来自凭据」——清空只是草稿，没保存就不在库里；
    如果这里按库里状态拒绝，用户怎么点都过不去（清空重选也一样）。
    """
    from app.services.mcp.mcp_auth_policy import mcp_configured_headers

    server = _server_stub({"X-Tenant": "{user.dept_code}", "X-Env": "prod"})
    db = _FakeDb(server)

    await _reject_context_header_binding(
        db,
        consumer_type="mcp_server",
        consumer_id="srv-1",
        slot="header:X-Tenant",
        allow_replace=True,
    )

    headers = mcp_configured_headers(server)
    # 表达式被清成空串，头名保留（绑定槽位要靠它命中）
    assert headers["X-Tenant"] == ""
    assert headers["X-Env"] == "prod"
    # 不在这里 commit：调用方末尾统一提交，「清表达式 + 建绑定」同一事务
    assert db.committed == 0


async def test_default_still_rejects_with_actionable_wording():
    """不声明替换意图时继续拒绝，且文案要指向界面上真实的入口。"""
    db = _FakeDb(_server_stub({"X-Tenant": "{user.dept_code}"}))

    with pytest.raises(HTTPException) as exc:
        await _reject_context_header_binding(
            db,
            consumer_type="mcp_server",
            consumer_id="srv-1",
            slot="header:X-Tenant",
        )

    detail = str(exc.value.detail)
    assert "来自凭据" in detail
    assert "不能再绑定凭据" in detail


async def test_unbinding_strategy_is_not_blocked_by_the_guard():
    """`strategy="none"`（回到模型填写 / 删掉绑定）不能被互斥守卫拦。

    它是走向「单一来源」，不是新增来源。拦下来的后果是整张映射表 400：
    用户只是改别的参数，却看到「上下文属性不能再绑定凭据」——而他根本没在绑。
    """
    import inspect

    from app.api.portal.endpoints import secrets as module

    source = inspect.getsource(module.create_bindings_batch)
    # 守卫必须位于 strategy 归一化之后，且只在非 none 时执行
    strategy_pos = source.index('if strategy == "none" or (strategy == "fixed" and not item.secret_id):')
    guard_pos = source.index("if strategy != \"none\":")
    assert strategy_pos < guard_pos
    assert "await _reject_context_header_binding(" in source[guard_pos:]
