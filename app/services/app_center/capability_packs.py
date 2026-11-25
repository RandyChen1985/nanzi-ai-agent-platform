"""M1 能力包目录：人话能力名，以及包到平台操作的映射。

管理台只勾选能力包，不按 HTTP path 勾选。调用链用操作名反查所属包。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CapabilityPack:
    code: str
    title: str
    operations: frozenset[str]


def _pack(code: str, title: str, *operations: str) -> CapabilityPack:
    return CapabilityPack(code=code, title=title, operations=frozenset(operations))


# 顺序与规格 §4.3 一致。
# event.publish → POST .../apps/{id}/events/dry-run
# notify.test → POST .../apps/{id}/notify/test（须用户会话）
_M1_PACKS: tuple[CapabilityPack, ...] = (
    _pack("app.catalog.read", "读应用目录 / 自身元数据", "app_center.catalog_read"),
    _pack("app.gate", "门禁预检", "app_center.gate"),
    _pack("app.invoke", "调绑定 Agent / 查结局", "app_center.invoke"),
    _pack("app.external_ticket", "外链打开凭证", "app_center.external_ticket"),
    _pack("event.publish", "事件投递（含试跑）", "event.publish"),
    _pack("notify.test", "通知试投", "notify.test"),
)

M1_PACK_CODES: tuple[str, ...] = tuple(pack.code for pack in _M1_PACKS)
CAPABILITY_PACKS: dict[str, CapabilityPack] = {pack.code: pack for pack in _M1_PACKS}

_OPERATION_TO_PACK: dict[str, str] = {
    operation: pack.code
    for pack in _M1_PACKS
    for operation in pack.operations
}


def pack_codes() -> tuple[str, ...]:
    """返回 M1 能力包 code，顺序与规格一致。"""
    return M1_PACK_CODES


def resolve_pack_for_operation(operation: str) -> str | None:
    """把平台操作名反查到能力包 code；未映射返回 None。"""
    key = (operation or "").strip()
    if not key:
        return None
    return _OPERATION_TO_PACK.get(key)
