"""插件管理用的注册元数据（非 Java SDK 表面）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List


@dataclass(frozen=True)
class PluginCapability:
    module: str
    name: str
    method: str
    path: str


@dataclass(frozen=True)
class PluginMeta:
    key: str
    display_name: str
    summary: str
    capabilities: List[PluginCapability] = field(default_factory=list)
    #: 面向 OA 开放平台授权的对照清单（与 capabilities 独立）
    open_permissions: List[PluginCapability] = field(default_factory=list)
