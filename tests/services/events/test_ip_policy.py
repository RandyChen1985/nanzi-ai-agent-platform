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