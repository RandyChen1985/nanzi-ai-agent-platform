import pytest

pytestmark = pytest.mark.no_infrastructure


def test_unconfigured_denies():
    from app.services.events.ip_policy import evaluate_ip_policy

    ok, rule = evaluate_ip_policy("1.2.3.4", None)
    assert ok is False and rule == "unconfigured"
    ok2, rule2 = evaluate_ip_policy("1.2.3.4", [])
    assert ok2 is False and rule2 == "unconfigured"


def test_allow_all_zero():
    from app.services.events.ip_policy import evaluate_ip_policy

    policy = [{"pattern": "0.0.0.0", "action": "allow"}]
    ok, rule = evaluate_ip_policy("203.0.113.9", policy)
    assert ok is True and rule == "allow:0.0.0.0"


def test_wildcard_and_order():
    from app.services.events.ip_policy import evaluate_ip_policy

    policy = [
        {"pattern": "10.10.1.1", "action": "deny"},
        {"pattern": "10.10.*.*", "action": "allow"},
    ]
    ok, rule = evaluate_ip_policy("10.10.1.1", policy)
    assert ok is False and rule == "deny:10.10.1.1"
    ok2, _ = evaluate_ip_policy("10.10.2.3", policy)
    assert ok2 is True


def test_default_deny_when_no_match():
    from app.services.events.ip_policy import evaluate_ip_policy

    policy = [{"pattern": "10.0.0.1", "action": "allow"}]
    ok, rule = evaluate_ip_policy("10.0.0.2", policy)
    assert ok is False and rule == "default_deny"


def test_normalize_rejects_bad_pattern():
    from app.services.events.ip_policy import normalize_ip_policy

    with pytest.raises(ValueError):
        normalize_ip_policy([{"pattern": "10.*.1.1", "action": "allow"}])  # 非整段 * 非法
    with pytest.raises(ValueError):
        normalize_ip_policy([{"pattern": "1.2.3.4", "action": "block"}])


def test_invalid_client_ip_not_allowed():
    from app.services.events.ip_policy import evaluate_ip_policy

    ok, rule = evaluate_ip_policy("not-an-ip", None)
    assert ok is False and rule == "unconfigured"

    policy = [{"pattern": "0.0.0.0", "action": "allow"}]
    ok2, rule2 = evaluate_ip_policy("not-an-ip", policy)
    assert ok2 is False and rule2 == "default_deny"


def test_evaluate_skips_malformed_stored_patterns():
    from app.services.events.ip_policy import evaluate_ip_policy

    policy = [
        {"pattern": "1.2.3", "action": "allow"},
        {"pattern": "1.2.3.4", "action": "allow"},
    ]
    ok, rule = evaluate_ip_policy("1.2.3.4", policy)
    assert ok is True and rule == "allow:1.2.3.4"


def test_assert_ip_allowed_pass_and_deny():
    from app.services.events.ip_policy import IpPolicyError, assert_ip_allowed

    policy = [{"pattern": "203.0.113.0", "action": "allow"}]
    matched = assert_ip_allowed("203.0.113.0", policy)
    assert matched == "allow:203.0.113.0"

    with pytest.raises(IpPolicyError) as exc_info:
        assert_ip_allowed("10.0.0.1", policy)
    err = exc_info.value
    assert err.code == "ip_denied"
    assert err.matched_rule == "default_deny"
    assert err.message == "来源 IP 未在允许范围内"


def test_cidr_matching_and_order():
    from app.services.events.ip_policy import evaluate_ip_policy, normalize_ip_policy

    policy = normalize_ip_policy(
        [
            {"pattern": "10.20.1.50/32", "action": "deny"},
            {"pattern": "10.20.0.0/16", "action": "allow"},
            {"pattern": "192.168.1.99/24", "action": "allow"},
        ]
    )
    assert policy == [
        {"pattern": "10.20.1.50/32", "action": "deny"},
        {"pattern": "10.20.0.0/16", "action": "allow"},
        {"pattern": "192.168.1.0/24", "action": "allow"},
    ]

    ok_deny, rule_deny = evaluate_ip_policy("10.20.1.50", policy)
    assert ok_deny is False and rule_deny == "deny:10.20.1.50/32"

    ok_allow, rule_allow = evaluate_ip_policy("10.20.88.5", policy)
    assert ok_allow is True and rule_allow == "allow:10.20.0.0/16"

    ok_norm, rule_norm = evaluate_ip_policy("192.168.1.12", policy)
    assert ok_norm is True and rule_norm == "allow:192.168.1.0/24"

    ok_miss, rule_miss = evaluate_ip_policy("172.16.0.1", policy)
    assert ok_miss is False and rule_miss == "default_deny"


def test_normalize_rejects_bad_cidr():
    from app.services.events.ip_policy import normalize_ip_policy

    with pytest.raises(ValueError):
        normalize_ip_policy([{"pattern": "10.20.0.0/33", "action": "allow"}])
    with pytest.raises(ValueError):
        normalize_ip_policy([{"pattern": "10.20.0.0/abc", "action": "allow"}])
    with pytest.raises(ValueError):
        normalize_ip_policy([{"pattern": "2001:db8::/32", "action": "allow"}])
