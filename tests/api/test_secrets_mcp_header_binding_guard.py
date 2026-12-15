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


def _server_stub(auth_headers: dict, *, scope: str = "global", user_id: int | None = None):
    return type(
        "McpServerStub",
        (),
        {
            "id": "srv-1",
            "auth_headers": json.dumps(auth_headers),
            "scope": scope,
            "user_id": user_id,
        },
    )()


class _FakeDb:
    def __init__(self, server, secrets: dict | None = None):
        self._server = server
        self._secrets = dict(secrets or {})
        self.committed = 0
        self.rolled_back = 0

    async def execute(self, _stmt):  # noqa: ANN001
        server = self._server

        class _Result:
            def scalar_one_or_none(self):
                return server

        return _Result()

    async def get(self, _model, pk):  # noqa: ANN001
        return self._secrets.get(pk)

    async def commit(self):
        self.committed += 1

    async def rollback(self):
        self.rolled_back += 1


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
    """管理员在平台服务上改用全局系统凭据时，后端顺手清掉表达式，而不是拿库里旧值拒掉他。

    真实场景：界面里先清空、再点「来自凭据」——清空只是草稿，没保存就不在库里；
    如果这里按库里状态拒绝，管理员怎么点都过不去（清空重选也一样）。
    """
    from app.services.mcp.mcp_auth_policy import mcp_configured_headers

    server = _server_stub({"X-Tenant": "{user.dept_code}", "X-Env": "prod"}, scope="global")
    db = _FakeDb(server)

    await _reject_context_header_binding(
        db,
        consumer_type="mcp_server",
        consumer_id="srv-1",
        slot="header:X-Tenant",
        allow_replace=True,
        user_info={"user_id": 1, "role": "admin"},
        effective_global=True,
    )

    headers = mcp_configured_headers(server)
    # 表达式被清成空串，头名保留（绑定槽位要靠它命中）
    assert headers["X-Tenant"] == ""
    assert headers["X-Env"] == "prod"
    # 不在这里 commit：调用方末尾统一提交，「清表达式 + 建绑定」同一事务
    assert db.committed == 0


async def test_normal_user_cannot_replace_platform_context_header():
    """普通用户传 replace_context_header=True 不能清空管理员配置的公共动态请求头。"""
    from app.services.mcp.mcp_auth_policy import mcp_configured_headers

    server = _server_stub({"X-Tenant": "{user.dept_code}", "X-Env": "prod"}, scope="global")
    db = _FakeDb(server)

    with pytest.raises(HTTPException) as exc:
        await _reject_context_header_binding(
            db,
            consumer_type="mcp_server",
            consumer_id="srv-1",
            slot="header:X-Tenant",
            allow_replace=True,
            user_info={"user_id": 42, "role": "user"},
            effective_global=False,
        )

    assert exc.value.status_code == 403
    assert mcp_configured_headers(server)["X-Tenant"] == "{user.dept_code}"


async def test_admin_personal_binding_cannot_clear_platform_context_header():
    """即使是管理员，对平台公共服务做个人绑定（effective_global=False）也不能清空公共动态头。"""
    from app.services.mcp.mcp_auth_policy import mcp_configured_headers

    server = _server_stub({"X-Tenant": "{user.dept_code}"}, scope="global")
    db = _FakeDb(server)

    with pytest.raises(HTTPException) as exc:
        await _reject_context_header_binding(
            db,
            consumer_type="mcp_server",
            consumer_id="srv-1",
            slot="header:X-Tenant",
            allow_replace=True,
            user_info={"user_id": 1, "role": "admin"},
            effective_global=False,
        )

    assert exc.value.status_code == 400
    assert "个人绑定" in str(exc.value.detail)
    assert mcp_configured_headers(server)["X-Tenant"] == "{user.dept_code}"


async def test_personal_server_owner_can_replace_but_other_user_cannot():
    """个人私有服务的动态头只能由本人（或管理员）替换，他人越权替换必须 403。"""
    from app.services.mcp.mcp_auth_policy import mcp_configured_headers

    server = _server_stub({"X-Tenant": "{user.dept_code}"}, scope="personal", user_id=7)
    db = _FakeDb(server)

    with pytest.raises(HTTPException) as exc:
        await _reject_context_header_binding(
            db,
            consumer_type="mcp_server",
            consumer_id="srv-1",
            slot="header:X-Tenant",
            allow_replace=True,
            user_info={"user_id": 99, "role": "user"},
            effective_global=False,
        )
    assert exc.value.status_code == 403
    assert mcp_configured_headers(server)["X-Tenant"] == "{user.dept_code}"

    # 本人可以替换自己的私有服务动态请求头
    await _reject_context_header_binding(
        db,
        consumer_type="mcp_server",
        consumer_id="srv-1",
        slot="header:X-Tenant",
        allow_replace=True,
        user_info={"user_id": 7, "role": "user"},
        effective_global=False,
    )
    assert mcp_configured_headers(server)["X-Tenant"] == ""


async def test_replace_without_user_info_is_denied_fail_closed():
    """缺少调用者身份时不允许替换动态请求头（Fail-Closed）。"""
    from app.services.mcp.mcp_auth_policy import mcp_configured_headers

    server = _server_stub({"X-Tenant": "{user.dept_code}"}, scope="global")
    db = _FakeDb(server)

    with pytest.raises(HTTPException) as exc:
        await _reject_context_header_binding(
            db,
            consumer_type="mcp_server",
            consumer_id="srv-1",
            slot="header:X-Tenant",
            allow_replace=True,
        )

    assert exc.value.status_code == 403
    assert mcp_configured_headers(server)["X-Tenant"] == "{user.dept_code}"


async def test_create_binding_blocks_normal_user_and_personal_secret_replacement(monkeypatch):
    """端到端校验 create_binding：
    1. 普通用户携带 replace_context_header=True 绑个人凭据 → 403，公共配置不被清除；
    2. 管理员携带 replace_context_header=True + is_global=True 但选个人凭据 → 400，公共配置不被清除；
    3. 管理员携带 replace_context_header=True + is_global=True 且选系统级凭据 → 成功清空公共动态头。
    """
    from app.api.portal.endpoints import secrets as module
    from app.services.mcp.mcp_auth_policy import mcp_configured_headers

    personal_secret = type("SecretStub", (), {"id": "sec-user", "owner_scope": "user"})()
    system_secret = type("SecretStub", (), {"id": "sec-sys", "owner_scope": "system"})()

    bound_calls = []

    async def _fake_bind_secret(*args, **kwargs):
        bound_calls.append(kwargs)
        return type("BindingStub", (), {"id": "b-1", "slot": kwargs["slot"], "value_path": ""})()

    monkeypatch.setattr(module.center, "bind_secret", _fake_bind_secret)

    # 1) 普通用户尝试替换平台公共动态头 → 403
    server = _server_stub({"X-Tenant": "{user.dept_code}"}, scope="global")
    db = _FakeDb(server, {"sec-user": personal_secret, "sec-sys": system_secret})
    with pytest.raises(HTTPException) as exc1:
        await module.create_binding(
            module.BindRequest(
                secret_id="sec-user",
                consumer_type="mcp_server",
                consumer_id="srv-1",
                slot="header:X-Tenant",
                is_global=False,
                replace_context_header=True,
            ),
            user_info={"user_id": 42, "role": "user"},
            db=db,
        )
    assert exc1.value.status_code == 403
    assert mcp_configured_headers(server)["X-Tenant"] == "{user.dept_code}"
    assert bound_calls == []

    # 2) 管理员用个人凭据（会被降级为本人绑定）尝试替换平台公共动态头 → 400
    with pytest.raises(HTTPException) as exc2:
        await module.create_binding(
            module.BindRequest(
                secret_id="sec-user",
                consumer_type="mcp_server",
                consumer_id="srv-1",
                slot="header:X-Tenant",
                is_global=True,
                replace_context_header=True,
            ),
            user_info={"user_id": 1, "role": "admin"},
            db=db,
        )
    assert exc2.value.status_code == 400
    assert mcp_configured_headers(server)["X-Tenant"] == "{user.dept_code}"
    assert bound_calls == []

    # 3) 管理员用系统级凭据设为全局绑定 → 允许替换并清空公共动态头
    res = await module.create_binding(
        module.BindRequest(
            secret_id="sec-sys",
            consumer_type="mcp_server",
            consumer_id="srv-1",
            slot="header:X-Tenant",
            is_global=True,
            replace_context_header=True,
        ),
        user_info={"user_id": 1, "role": "admin"},
        db=db,
    )
    assert res["code"] == 0
    assert mcp_configured_headers(server)["X-Tenant"] == ""
    assert len(bound_calls) == 1


async def test_create_binding_missing_secret_and_validation_failure_rollback(monkeypatch):
    """不存在的 secret_id 应明确报「凭据不存在」，绑定校验失败时应回滚会话。"""
    from app.api.portal.endpoints import secrets as module
    from app.services.mcp.mcp_auth_policy import mcp_configured_headers
    from app.services.secrets.center import SecretValidationError

    system_secret = type("SecretStub", (), {"id": "sec-sys", "owner_scope": "system"})()
    server = _server_stub({"X-Tenant": "{user.dept_code}"}, scope="GLOBAL")
    db = _FakeDb(server, {"sec-sys": system_secret})

    # 1) 不存在的 secret_id：报「凭据不存在」而不是误报「不能由个人绑定替换清空」
    with pytest.raises(HTTPException) as exc_missing:
        await module.create_binding(
            module.BindRequest(
                secret_id="sec-deleted",
                consumer_type="mcp_server",
                consumer_id="srv-1",
                slot="header:X-Tenant",
                is_global=True,
                replace_context_header=True,
            ),
            user_info={"user_id": 1, "role": "admin"},
            db=db,
        )
    assert exc_missing.value.status_code == 400
    assert "凭据不存在" in str(exc_missing.value.detail)
    assert mcp_configured_headers(server)["X-Tenant"] == "{user.dept_code}"

    # 2) 大写 scope="GLOBAL" 且 effective_global=False 同样被拦住
    with pytest.raises(HTTPException) as exc_case:
        await _reject_context_header_binding(
            db,
            consumer_type="mcp_server",
            consumer_id="srv-1",
            slot="header:X-Tenant",
            allow_replace=True,
            user_info={"user_id": 1, "role": "admin"},
            effective_global=False,
        )
    assert exc_case.value.status_code == 400

    # 3) bind_secret 校验失败时触发 rollback，避免遗留脏状态
    async def _fail_bind(*args, **kwargs):
        raise SecretValidationError("字段路径不存在")

    monkeypatch.setattr(module.center, "bind_secret", _fail_bind)
    with pytest.raises(HTTPException) as exc_val:
        await module.create_binding(
            module.BindRequest(
                secret_id="sec-sys",
                consumer_type="mcp_server",
                consumer_id="srv-1",
                slot="header:X-Tenant",
                is_global=True,
                replace_context_header=True,
                value_path="bad.field",
            ),
            user_info={"user_id": 1, "role": "admin"},
            db=db,
        )
    assert exc_val.value.status_code == 400
    assert db.rolled_back == 1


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


async def test_replace_context_header_preserves_legacy_sibling_header_without_500():
    """同服务其它 Header 含历史半截占位符时，replace_context_header=True 重加密不应因 check_context=True 报 500。"""
    import json
    from app.services.mcp.mcp_auth_policy import mcp_configured_headers

    server = type(
        "ServerStub",
        (),
        {
            "id": "srv-legacy",
            "scope": "global",
            "owner_user_id": None,
            "auth_headers": json.dumps(
                {"X-Tenant": "{user.dept_code}", "X-Legacy": "foo-{user."}
            ),
        },
    )()
    db = _FakeDb(server)

    await _reject_context_header_binding(
        db,
        consumer_type="mcp_server",
        consumer_id="srv-legacy",
        slot="header:X-Tenant",
        allow_replace=True,
        user_info={"user_id": 1, "role": "admin"},
        effective_global=True,
    )

    stored = mcp_configured_headers(server)
    assert stored["X-Tenant"] == ""
    assert stored["X-Legacy"] == "foo-{user."
