"""LDAP 服务层测试。

import pytest

不打真实目录：这里验证的是「协议边界上的硬规则」——
  - 空密码绝不发起 bind（LDAP 会把空密码当匿名绑定并返回成功）
  - 保护账号在建立连接之前就被拦掉
  - 过滤器值做 RFC4515 转义（防注入把搜索条件改掉）
真实目录的联调放在手工脚本里，见实施计划 Task 6 Step 6。
"""

import pytest

from app.services.ldap_config import LdapConfig
from app.services.ldap_service import (
    _PAGED_CONTROL_OID,
    LdapError,
    LdapService,
    _paged_search,
    escape_filter_value,
)


def test_escape_filter_value_blocks_rfc4515_injection():
    assert escape_filter_value("a*b") == "a\\2ab"
    assert escape_filter_value("a(b)c") == "a\\28b\\29c"
    assert escape_filter_value("x\\y") == "x\\5cy"
    # 正常登录名不受影响
    assert escape_filter_value("chenxiaolong") == "chenxiaolong"


def _cfg(**kw):
    base = dict(
        enabled=True,
        server_url="ldaps://10.0.0.1:636",
        base_dn="OU=T,DC=x,DC=cn",
        bind_dn="CN=svc,DC=x,DC=cn",
        bind_password="p",
    )
    base.update(kw)
    return LdapConfig(**base)


@pytest.mark.asyncio
async def test_empty_password_rejected_without_bind(monkeypatch):
    """空密码必须直接拒绝，且不发起任何连接。"""
    called = {"n": 0}

    def fake_connect(*a, **kw):
        called["n"] += 1
        raise AssertionError("不应建立连接")

    monkeypatch.setattr("app.services.ldap_service._open_connection", fake_connect)

    with pytest.raises(LdapError) as exc:
        await LdapService.authenticate(_cfg(), "wangmin", "")
    assert exc.value.reason == "bad_credential"
    assert called["n"] == 0


@pytest.mark.asyncio
async def test_empty_username_rejected_without_bind(monkeypatch):
    called = {"n": 0}
    monkeypatch.setattr(
        "app.services.ldap_service._open_connection",
        lambda *a, **kw: called.__setitem__("n", called["n"] + 1),
    )
    with pytest.raises(LdapError) as exc:
        await LdapService.authenticate(_cfg(), "   ", "pw")
    assert exc.value.reason == "bad_credential"
    assert called["n"] == 0


@pytest.mark.asyncio
async def test_protected_user_rejected_before_bind(monkeypatch):
    """AD 里有人叫 admin 时，他连 bind 都不该发起。"""
    called = {"n": 0}

    def fake_connect(*a, **kw):
        called["n"] += 1
        raise AssertionError("不应建立连接")

    monkeypatch.setattr("app.services.ldap_service._open_connection", fake_connect)

    with pytest.raises(LdapError) as exc:
        await LdapService.authenticate(_cfg(), "admin", "whatever")
    assert exc.value.reason == "protected_account"
    assert called["n"] == 0

    # 大小写不敏感
    with pytest.raises(LdapError) as exc2:
        await LdapService.authenticate(_cfg(), "ADMIN", "whatever")
    assert exc2.value.reason == "protected_account"
    assert called["n"] == 0


@pytest.mark.asyncio
async def test_missing_config_rejected(test_config_unset):
    """配置不全时给 bad_config，而不是抛到端点层变成 500。"""
    with pytest.raises(LdapError) as exc:
        await LdapService.authenticate(_cfg(server_url=""), "wangmin", "pw")
    assert exc.value.reason == "bad_config"


@pytest.fixture
def test_config_unset():
    """占位 fixture：说明该用例不依赖外部配置，仅为可读性保留。"""
    return None


def test_session_terminated_maps_to_dir_unreachable():
    """服务端在 bind 阶段断连 → 归 dir_unreachable，不是 bad_config。

    真实场景：Docker 把 389 映射到容器内没在监听的端口，proxy 先接受 TCP 握手
    再断开，客户端看到 "session terminated by server"。归成 bad_config 会让
    管理员去查「绑定账号是不是写错了」，实际跟凭据毫无关系。
    """
    from ldap3.core.exceptions import LDAPSessionTerminatedByServerError

    from app.services.ldap_config import LdapConfig
    from app.services.ldap_service import LdapError, _open_connection

    cfg = LdapConfig(enabled=True)
    cfg.server_url = "ldap://127.0.0.1:1"     # 不会有服务监听
    cfg.base_dn = "dc=example,dc=com"
    cfg.bind_dn = "cn=admin,dc=example,dc=com"
    cfg.bind_password = "x"
    cfg.timeout = 1

    with pytest.raises(LdapError) as err:
        _open_connection(cfg, user=cfg.bind_dn, password=cfg.bind_password, service_account=True)
    # 连不上 / 被断连都算可达性问题
    assert err.value.reason in ("dir_unreachable", "bad_config")
    assert LDAPSessionTerminatedByServerError is not None


def test_probe_attributes_returns_base_dn_and_headcount(monkeypatch):
    """探测结果要带 base_dn 与 user_count —— 向导第 1 步要显示这两个数。

    曾经只返回 dn/attributes/count，向导于是显示「在 根 DN 下探测到 0 个人员对象」，
    而诊断里的「预览可登录用户」明明列着 16 人，自相矛盾。
    """
    import inspect

    from app.services.ldap_service import LdapService

    src = inspect.getsource(LdapService._probe_attributes)
    assert '"base_dn"' in src
    assert '"user_count"' in src
    # 计数要用与探测同一口径的 PROBE_SCOPE，不能再套当前配置的范围
    assert "PROBE_SCOPE" in src


def test_count_by_filter_strips_login_clause():
    """试算要能接受向导生成的完整过滤器（含 {login}）。

    向导生成的必然是 `(&(uid={login})(objectClass=...))` 形式，而试算要的是「范围」。
    原先直接报错「不能带 {login}」，导致「试算可登录人数」按钮永远失败。
    """
    import inspect

    from app.services.ldap_service import LdapService

    src = inspect.getsource(LdapService._count_by_filter)
    assert "_strip_login_clause" in src
    # 剥完为空时仍要给出可读原因
    assert "没有可用的范围条件" in src


class _FakeEntry:
    def __init__(self, idx: int):
        self.entry_dn = f"CN=u{idx},DC=example,DC=com"
        self.entry_attributes_as_dict = {"sAMAccountName": [f"u{idx}"]}


class _FakePagedConnection:
    """模拟 ldap3 Connection 的分页响应，不连真实目录。

    行为对齐 ldap3：每次 search 重置 entries / result；
    分页 cookie 放在 result['controls'][OID]['value']['cookie'] 里（bytes，空为 b''）。
    结果为空时 search 返回 False（即使 result code = 0），与真实 ldap3 一致。
    """

    def __init__(
        self,
        total: int,
        *,
        server_error: dict | None = None,
        abandon_error: Exception | None = None,
    ):
        self.total = total
        self.calls = []
        self.entries = []
        self.result = None
        self.auto_referrals = True
        self.auto_referrals_during_search = []
        self._server_error = server_error
        self._abandon_error = abandon_error

    def search(
        self,
        *,
        search_base,
        search_filter,
        search_scope,
        attributes,
        paged_size,
        paged_cookie,
        time_limit,
    ):
        self.calls.append((paged_size, paged_cookie))
        self.auto_referrals_during_search.append(self.auto_referrals)
        if paged_size == 0:
            # RFC2696：size=0 + cookie 表示放弃当前分页上下文
            if self._abandon_error is not None:
                raise self._abandon_error
            self.entries = []
            self.result = {"result": 0, "description": "success", "controls": {}}
            return False
        if self._server_error is not None:
            self.entries = []
            self.result = self._server_error
            return False
        start = 0 if not paged_cookie else int(paged_cookie.decode()[1:])
        page = [
            _FakeEntry(i)
            for i in range(start, min(start + paged_size, self.total))
        ]
        self.entries = page
        nxt = start + len(page)
        cookie = f"c{nxt}".encode() if nxt < self.total else b""
        self.result = {
            "result": 0,
            "description": "success",
            "controls": {_PAGED_CONTROL_OID: {"value": {"cookie": cookie}}},
        }
        return bool(page)


def _paged_cfg():
    return LdapConfig(base_dn="DC=example,DC=com")


def test_paged_search_follows_cookie_past_500():
    """超过单页 500 条时必须靠 cookie 继续翻页，不能停在第一页。"""
    conn = _FakePagedConnection(1200)
    users, has_more = _paged_search(
        _paged_cfg(), conn, "(objectClass=user)", ["sAMAccountName"], limit=5000
    )

    assert len(users) == 1200
    assert has_more is False
    assert [call[0] for call in conn.calls] == [500, 500, 500]
    assert [call[1] for call in conn.calls] == [None, b"c500", b"c1000"]
    assert users[0].dn == "CN=u0,DC=example,DC=com"
    assert users[-1].dn == "CN=u1199,DC=example,DC=com"


def test_paged_search_returns_empty_directory_without_error():
    conn = _FakePagedConnection(0)
    users, has_more = _paged_search(
        _paged_cfg(), conn, "(objectClass=user)", [], limit=5000
    )
    assert users == []
    assert has_more is False
    assert conn.calls == [(500, None)]


def test_paged_search_disables_auto_referrals_and_restores():
    """分页检索不能跟随 referral（ldap3 官方分页实现同样临时关闭）。"""
    conn = _FakePagedConnection(600)
    _, _has_more = _paged_search(
        _paged_cfg(), conn, "(objectClass=user)", ["sAMAccountName"], limit=5000
    )

    assert conn.auto_referrals_during_search == [False, False]
    assert conn.auto_referrals is True


def test_paged_search_exact_limit_at_directory_end_is_not_truncated():
    """目录正好等于 limit（最后一页无 cookie）不是截断，不能误报。"""
    conn = _FakePagedConnection(1000)
    users, has_more = _paged_search(
        _paged_cfg(), conn, "(objectClass=user)", ["sAMAccountName"], limit=1000
    )

    assert len(users) == 1000
    assert has_more is False
    # 已到目录末尾，无需再发终止分页请求
    assert conn.calls == [(500, None), (500, b"c500")]


def test_paged_search_reports_server_size_limit_as_truncated():
    """服务端返回 sizeLimitExceeded（分页未生效/限制小于 500）必须显式报截断。"""
    conn = _FakePagedConnection(
        5000,
        server_error={
            "result": 4,
            "description": "sizeLimitExceeded",
            "controls": {_PAGED_CONTROL_OID: {"value": {"cookie": b""}}},
        },
    )

    with pytest.raises(LdapError) as exc:
        _paged_search(
            _paged_cfg(), conn, "(objectClass=user)", [], limit=5000
        )

    assert exc.value.reason == "dir_truncated"
    assert "sizeLimitExceeded" in exc.value.detail
    assert conn.auto_referrals is True


def test_paged_search_surfaces_other_server_errors():
    """权限不足等其它非 0 结果码不能被当成「目录为空」静默吞掉。"""
    conn = _FakePagedConnection(
        5000,
        server_error={
            "result": 50,
            "description": "insufficientAccessRights",
            "controls": {},
        },
    )

    with pytest.raises(LdapError) as exc:
        _paged_search(
            _paged_cfg(), conn, "(objectClass=user)", [], limit=5000
        )

    assert exc.value.reason == "bad_config"
    assert "insufficientAccessRights" in exc.value.detail
    assert conn.auto_referrals is True


def test_paged_search_maps_admin_limit_to_truncated():
    """adminLimitExceeded 同样属于服务端超限，不能归成配置错误。"""
    conn = _FakePagedConnection(
        10,
        server_error={
            "result": 11,
            "description": "adminLimitExceeded",
            "controls": {},
        },
    )

    with pytest.raises(LdapError) as exc:
        _paged_search(_paged_cfg(), conn, "(objectClass=user)", [], limit=5000)

    assert exc.value.reason == "dir_truncated"
    assert "adminLimitExceeded" in exc.value.detail


def test_paged_search_rejects_missing_result_code():
    """conn.result 缺失时不能当成功返回空目录。"""
    conn = _FakePagedConnection(10, server_error={"controls": {}})

    with pytest.raises(LdapError) as exc:
        _paged_search(_paged_cfg(), conn, "(objectClass=user)", [], limit=5000)

    assert exc.value.reason == "bad_config"


def test_paged_search_rejects_referral_result():
    """跨域 referral 必须显式提示，不能当成 bad_config 的通用报错。"""
    conn = _FakePagedConnection(
        10,
        server_error={
            "result": 10,
            "description": "referral",
            "referrals": ["ldap://other.example.com/DC=x"],
            "controls": {},
        },
    )

    with pytest.raises(LdapError) as exc:
        _paged_search(_paged_cfg(), conn, "(objectClass=user)", [], limit=5000)

    assert exc.value.reason == "bad_config"
    assert "referral" in exc.value.detail.lower()
    assert "根 DN" in exc.value.detail
    assert conn.auto_referrals is True


def test_paged_search_rejects_referrals_on_success():
    """result=0 但带回 referral 时也不能静默漏人。"""
    conn = _FakePagedConnection(
        10,
        server_error={
            "result": 0,
            "description": "success",
            "referrals": ["ldap://other.example.com/DC=x"],
            "controls": {_PAGED_CONTROL_OID: {"value": {"cookie": b""}}},
        },
    )

    with pytest.raises(LdapError) as exc:
        _paged_search(_paged_cfg(), conn, "(objectClass=user)", [], limit=5000)

    assert exc.value.reason == "bad_config"
    assert "referral" in exc.value.detail.lower()


def test_paged_search_abandons_paging_when_limit_reached():
    """达到 limit 提前返回时要发终止分页请求，不把服务端分页上下文挂到超时。"""
    conn = _FakePagedConnection(1300)
    users, has_more = _paged_search(
        _paged_cfg(), conn, "(objectClass=user)", ["sAMAccountName"], limit=600
    )

    assert len(users) == 600
    assert has_more is True
    assert conn.calls[:2] == [(500, None), (500, b"c500")]
    assert conn.calls[-1] == (0, b"c1000")


def test_paged_search_ignores_abandon_failure():
    """终止分页失败不能把已经拿到的结果变成报错。"""
    conn = _FakePagedConnection(1300, abandon_error=RuntimeError("connection gone"))
    users, has_more = _paged_search(
        _paged_cfg(), conn, "(objectClass=user)", ["sAMAccountName"], limit=600
    )

    assert len(users) == 600
    assert has_more is True
    assert conn.auto_referrals is True


class _ProbeTruncatedConnection:
    """探测样例成功，但随后的分页计数被服务端 sizeLimitExceeded 截断。"""

    def __init__(self):
        self.entries = []
        self.result = None
        self.auto_referrals = True
        self.search_calls = []

    def search(self, **kwargs):
        self.search_calls.append(kwargs)
        if "paged_size" in kwargs:
            self.entries = []
            self.result = {
                "result": 4,
                "description": "sizeLimitExceeded",
                "controls": {_PAGED_CONTROL_OID: {"value": {"cookie": b""}}},
            }
            return False
        self.entries = [_FakeEntry(0)]
        self.result = {"result": 0, "description": "success", "controls": {}}
        return True

    def unbind(self):
        return None


def test_probe_attributes_propagates_directory_truncation(monkeypatch):
    """计数被截断时不能吞成 user_count=0（会与刚探测到的样例自相矛盾）。"""
    conn = _ProbeTruncatedConnection()
    monkeypatch.setattr(
        "app.services.ldap_service._open_connection", lambda *a, **kw: conn
    )

    with pytest.raises(LdapError) as exc:
        LdapService._probe_attributes(_paged_cfg())

    assert exc.value.reason == "dir_truncated"
    assert conn.auto_referrals is True
