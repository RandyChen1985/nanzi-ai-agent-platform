"""Ordered IPv4 allow/deny policy matching (no IO)."""

from __future__ import annotations

import ipaddress

_ALLOW_ALL_SENTINEL = "0.0.0.0"
_VALID_ACTIONS = frozenset({"allow", "deny"})


class IpPolicyError(Exception):
    def __init__(
        self,
        *,
        code: str,
        message: str,
        matched_rule: str | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.matched_rule = matched_rule
        super().__init__(message)


def _parse_ipv4_octets(ip: str) -> list[int] | None:
    parts = ip.split(".")
    if len(parts) != 4:
        return None
    octets: list[int] = []
    for part in parts:
        if not part or not part.isdigit():
            return None
        value = int(part)
        if value < 0 or value > 255:
            return None
        octets.append(value)
    return octets


def _validate_pattern(pattern: str) -> str:
    pattern = pattern.strip()
    if not pattern:
        raise ValueError("empty pattern")
    if pattern == _ALLOW_ALL_SENTINEL:
        return pattern

    if "/" in pattern:
        try:
            net = ipaddress.IPv4Network(pattern, strict=False)
        except ValueError as exc:
            raise ValueError(f"invalid CIDR pattern: {pattern}") from exc
        return str(net)

    parts = pattern.split(".")
    if len(parts) != 4:
        raise ValueError(f"invalid pattern: {pattern}")

    seen_wildcard = False
    for part in parts:
        if part == "*":
            seen_wildcard = True
            continue
        if seen_wildcard:
            raise ValueError(f"literal octet after wildcard: {pattern}")
        if not part.isdigit():
            raise ValueError(f"invalid octet: {pattern}")
        value = int(part)
        if value < 0 or value > 255:
            raise ValueError(f"octet out of range: {pattern}")

    return pattern


def normalize_ip_policy(raw: list | None) -> list[dict]:
    if raw is None:
        return []

    normalized: list[dict] = []
    seen_patterns: set[str] = set()

    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("policy entry must be a dict")
        pattern = _validate_pattern(str(item.get("pattern", "")))
        action = str(item.get("action", "")).strip().lower()
        if action not in _VALID_ACTIONS:
            raise ValueError(f"invalid action: {action}")
        if pattern in seen_patterns:
            continue
        seen_patterns.add(pattern)
        normalized.append({"pattern": pattern, "action": action})

    return normalized


def _pattern_matches(pattern: str, client_ip: str) -> bool:
    if pattern == _ALLOW_ALL_SENTINEL:
        return _parse_ipv4_octets(client_ip) is not None

    if "/" in pattern:
        try:
            addr = ipaddress.IPv4Address(client_ip)
            net = ipaddress.IPv4Network(pattern, strict=False)
        except ValueError:
            return False
        return addr in net

    client_octets = _parse_ipv4_octets(client_ip)
    if client_octets is None:
        return False

    parts = pattern.split(".")
    for part, octet in zip(parts, client_octets, strict=True):
        if part == "*":
            continue
        if int(part) != octet:
            return False
    return True


def evaluate_ip_policy(
    client_ip: str,
    policy: list | None,
) -> tuple[bool, str | None]:
    if not policy:
        return False, "unconfigured"

    for rule in policy:
        pattern = str(rule.get("pattern", ""))
        action = str(rule.get("action", "")).lower()
        try:
            if not _pattern_matches(pattern, client_ip):
                continue
        except (ValueError, TypeError):
            continue
        summary = f"{action}:{pattern}"
        if action == "allow":
            return True, summary
        if action == "deny":
            return False, summary

    return False, "default_deny"


def assert_ip_allowed(client_ip: str, policy: list | None) -> str:
    allowed, matched_rule = evaluate_ip_policy(client_ip, policy)
    if allowed and matched_rule is not None:
        return matched_rule

    raise IpPolicyError(
        code="ip_denied",
        message="来源 IP 未在允许范围内",
        matched_rule=matched_rule,
    )
