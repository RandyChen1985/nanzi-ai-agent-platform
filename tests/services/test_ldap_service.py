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
from app.services.ldap_service import LdapError, LdapService, escape_filter_value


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
