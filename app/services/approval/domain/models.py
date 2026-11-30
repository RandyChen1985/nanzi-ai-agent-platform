"""案卷 / 队列 DTO（V2 权威字段名）。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal, Optional

QueueRole = Literal["decide", "confirm", "auto", "done"]
SubmitAction = Literal["approve", "reject", "return"]

QUEUE_ROLES: tuple[QueueRole, ...] = ("decide", "confirm", "auto", "done")


@dataclass
class CaseSummary:
    case_id: str
    queue: QueueRole
    badge: str
    title: str
    applicant_name: str
    summary: str
    arrived_at: Optional[str]
    handler_name: str
    post_key: str
    external: dict[str, Any] = field(default_factory=dict)
    node_name: str = ""
    ai_badge: str = "未分析"
    risk: Optional[str] = None
    conf: Optional[str] = None
    sug_text: str = ""
    ai: Optional[dict[str, Any]] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CaseDetail:
    case_id: str
    queue: QueueRole
    badge: str
    title: str
    applicant_name: str
    summary: str
    arrived_at: Optional[str]
    handler_name: str
    post_key: str
    external: dict[str, Any]
    snapshot: Optional[dict[str, Any]] = None
    ai: Optional[dict[str, Any]] = None
    node_name: str = ""
    state: str = "opened"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        # Weaver 读单路径固定打标，验收：有 OIDC 时 source=weaver（非 fixture）
        data["source"] = "weaver"
        return data


@dataclass
class InboxPage:
    items: list[CaseSummary]
    next_cursor: Optional[str] = None
    total: Optional[int] = None
    role: QueueRole = "decide"

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [i.to_dict() for i in self.items],
            "next_cursor": self.next_cursor,
            "total": self.total,
            "role": self.role,
            "source": "weaver",
        }


@dataclass
class QueueStats:
    decide: int = 0
    confirm: int = 0
    auto: int = 0
    done: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "decide": self.decide,
            "confirm": self.confirm,
            "auto": self.auto,
            "done": self.done,
            "today": {
                "decide": self.decide,
                "confirm": self.confirm,
                "auto": self.auto,
                "done": self.done,
            },
            "source": "weaver",
        }
