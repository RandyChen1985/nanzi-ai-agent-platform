"""Event-source Markdown exchange format (DB remains runtime source of truth).

Format
------
YAML frontmatter + Markdown body. Schema id: ``nanzi.event_source/v1``.

Secrets
-------
Default export redacts secrets to ``{mode: ref, hint: configured|missing}``.
``include_secret=True`` may emit ``{mode: plaintext, value: ...}`` only when
``secret_ref`` is ``plaintext:<raw>`` (legacy/dev). Encrypted refs stay redacted.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Mapping, Optional

import yaml

SOURCE_MD_SCHEMA = "nanzi.event_source/v1"
_REQUIRED_MAPPING = frozenset({"external_id", "type_template"})
_FRONTMATTER_RE = re.compile(
    r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z",
    re.DOTALL,
)


class SourceMdError(ValueError):
    """Invalid or unsupported event-source Markdown."""


@dataclass
class SourceMdRoute:
    type_pattern: str
    dispatch_mode: str = "direct"
    target_agent_id: str = ""
    priority: int = 100
    enabled: bool = True
    prompt_template: Optional[str] = None

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "SourceMdRoute":
        if not isinstance(raw, Mapping):
            raise SourceMdError("route must be an object")
        pattern = str(raw.get("type_pattern") or "").strip()
        agent = str(raw.get("target_agent_id") or "").strip()
        if not pattern or not agent:
            raise SourceMdError("route requires type_pattern and target_agent_id")
        mode = str(raw.get("dispatch_mode") or "direct").strip() or "direct"
        if mode not in ("direct", "orchestrated"):
            raise SourceMdError(f"invalid dispatch_mode: {mode!r}")
        try:
            priority = int(raw.get("priority", 100))
        except (TypeError, ValueError) as exc:
            raise SourceMdError("route.priority must be an int") from exc
        enabled = bool(raw.get("enabled", True))
        prompt = raw.get("prompt_template")
        if prompt is not None:
            prompt = str(prompt)
        return cls(
            type_pattern=pattern,
            dispatch_mode=mode,
            target_agent_id=agent,
            priority=priority,
            enabled=enabled,
            prompt_template=prompt,
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SourceMdDocument:
    source_key: str
    name: str
    mapping: Dict[str, Any]
    routes: List[SourceMdRoute] = field(default_factory=list)
    description: Optional[str] = None
    enabled: bool = True
    verify_header: str = "x-signature"
    verify_prefix: Optional[str] = None
    secret: Dict[str, Any] = field(default_factory=lambda: {"mode": "ref", "hint": "missing"})
    body: str = ""
    #: Internal only for dumps when include_secret and plaintext available.
    secret_ref: Optional[str] = field(default=None, repr=False)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "SourceMdDocument":
        if not isinstance(raw, Mapping):
            raise SourceMdError("document must be an object")
        source_key = str(raw.get("source_key") or "").strip()
        name = str(raw.get("name") or "").strip()
        if not source_key or not name:
            raise SourceMdError("source_key and name are required")
        mapping = raw.get("mapping")
        if not isinstance(mapping, dict):
            raise SourceMdError("mapping must be an object")
        missing = _REQUIRED_MAPPING - set(mapping.keys())
        if missing:
            raise SourceMdError(f"mapping missing required keys: {', '.join(sorted(missing))}")
        routes_raw = raw.get("routes") or []
        if not isinstance(routes_raw, list):
            raise SourceMdError("routes must be a list")
        routes = [SourceMdRoute.from_dict(item) for item in routes_raw]
        secret = raw.get("secret")
        if secret is None and raw.get("secret_ref") is not None:
            # Builder path from ORM / tests may pass secret_ref directly.
            secret = None
        elif secret is not None and not isinstance(secret, dict):
            raise SourceMdError("secret must be an object")
        doc = cls(
            source_key=source_key,
            name=name,
            mapping=dict(mapping),
            routes=routes,
            description=(str(raw["description"]) if raw.get("description") is not None else None),
            enabled=bool(raw.get("enabled", True)),
            verify_header=str(raw.get("verify_header") or "x-signature"),
            verify_prefix=(
                str(raw["verify_prefix"]) if raw.get("verify_prefix") is not None else None
            ),
            secret=dict(secret) if isinstance(secret, dict) else {"mode": "ref", "hint": "missing"},
            body=str(raw.get("body") or ""),
            secret_ref=(str(raw["secret_ref"]) if raw.get("secret_ref") is not None else None),
        )
        if doc.secret_ref and not isinstance(secret, dict):
            # leave secret for dumps_source_md to compute
            pass
        return doc

    def to_frontmatter_dict(self, *, include_secret: bool) -> Dict[str, Any]:
        secret = self.secret
        if self.secret_ref is not None:
            if include_secret:
                secret = plaintext_secret_for_export(self.secret_ref)
            else:
                secret = redact_secret_for_export(self.secret_ref)
        elif include_secret and self.secret.get("mode") == "plaintext":
            secret = self.secret
        elif not include_secret and self.secret.get("mode") == "plaintext":
            secret = {"mode": "ref", "hint": "configured"}

        data: Dict[str, Any] = {
            "schema": SOURCE_MD_SCHEMA,
            "source_key": self.source_key,
            "name": self.name,
            "enabled": self.enabled,
            "verify": {
                "header": self.verify_header,
                "prefix": self.verify_prefix,
                "secret": secret,
            },
            "mapping": self.mapping,
            "routes": [r.to_dict() for r in self.routes],
        }
        if self.description is not None:
            data["description"] = self.description
        return data


def redact_secret_for_export(secret_ref: Optional[str]) -> Dict[str, Any]:
    raw = (secret_ref or "").strip()
    if not raw:
        return {"mode": "ref", "hint": "missing"}
    return {"mode": "ref", "hint": "configured", "kind": _secret_kind(raw)}


def plaintext_secret_for_export(secret_ref: Optional[str]) -> Dict[str, Any]:
    raw = (secret_ref or "").strip()
    if raw.startswith("plaintext:"):
        return {"mode": "plaintext", "value": raw[len("plaintext:") :]}
    # Never dump enc ciphertext as "plaintext"; keep ref shape.
    return redact_secret_for_export(raw)


def _secret_kind(secret_ref: str) -> str:
    if secret_ref.startswith("enc:v1:"):
        return "enc"
    if secret_ref.startswith("plaintext:"):
        return "plaintext"
    if secret_ref.startswith("credential:") or ":" in secret_ref:
        return "credential"
    return "unknown"


def dumps_source_md(doc: SourceMdDocument, *, include_secret: bool = False) -> str:
    fm = doc.to_frontmatter_dict(include_secret=include_secret)
    yaml_text = yaml.safe_dump(
        fm,
        allow_unicode=True,
        default_flow_style=False,
        sort_keys=False,
    ).rstrip()
    body = (doc.body or "").strip("\n")
    if body:
        return f"---\n{yaml_text}\n---\n{body}\n"
    return f"---\n{yaml_text}\n---\n"


def loads_source_md(text: str) -> SourceMdDocument:
    raw_text = text if isinstance(text, str) else str(text or "")
    match = _FRONTMATTER_RE.match(raw_text.lstrip("\ufeff"))
    if not match:
        raise SourceMdError("markdown must start with YAML frontmatter delimited by ---")
    try:
        meta = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        raise SourceMdError(f"invalid YAML frontmatter: {exc}") from exc
    if not isinstance(meta, dict):
        raise SourceMdError("frontmatter must be a mapping")
    schema = str(meta.get("schema") or "").strip()
    if schema != SOURCE_MD_SCHEMA:
        raise SourceMdError(f"unsupported schema: {schema!r} (expected {SOURCE_MD_SCHEMA})")

    verify = meta.get("verify") or {}
    if verify is None:
        verify = {}
    if not isinstance(verify, dict):
        raise SourceMdError("verify must be an object")
    secret = verify.get("secret")
    if secret is not None and not isinstance(secret, dict):
        raise SourceMdError("verify.secret must be an object")

    payload = {
        "source_key": meta.get("source_key"),
        "name": meta.get("name"),
        "description": meta.get("description"),
        "enabled": meta.get("enabled", True),
        "verify_header": verify.get("header") or meta.get("verify_header") or "x-signature",
        "verify_prefix": verify.get("prefix") if "prefix" in verify else meta.get("verify_prefix"),
        "secret": secret or {"mode": "ref", "hint": "missing"},
        "mapping": meta.get("mapping"),
        "routes": meta.get("routes") or [],
        "body": match.group(2) or "",
    }
    return SourceMdDocument.from_dict(payload)


def document_from_orm(
    *,
    source_key: str,
    name: str,
    description: Optional[str],
    enabled: bool,
    verify_header: str,
    verify_prefix: Optional[str],
    secret_ref: Optional[str],
    mapping: Optional[Mapping[str, Any]],
    routes: List[Mapping[str, Any]],
    body: str = "",
) -> SourceMdDocument:
    """Build a document from ORM-ish fields (mapping already chosen draft/spec)."""
    if not mapping:
        raise SourceMdError("mapping is required to export")
    return SourceMdDocument.from_dict(
        {
            "source_key": source_key,
            "name": name,
            "description": description,
            "enabled": enabled,
            "verify_header": verify_header,
            "verify_prefix": verify_prefix,
            "secret_ref": secret_ref,
            "mapping": dict(mapping),
            "routes": list(routes),
            "body": body,
        }
    )
