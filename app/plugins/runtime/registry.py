"""极薄插件注册表：单活解析 + 管理元数据。"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from app.plugins.runtime.errors import PluginNotFoundError
from app.plugins.runtime.metadata import PluginMeta

_Factory = Callable[[], Any]

_REGISTRY: Dict[str, _Factory] = {}
_META: Dict[str, PluginMeta] = {}
_ACTIVE_KEY: str = "ecology10"


def register_plugin(
    key: str,
    factory: _Factory,
    meta: Optional[PluginMeta] = None,
) -> None:
    _REGISTRY[key] = factory
    if meta is not None:
        _META[key] = meta


def set_active_plugin(key: str) -> None:
    if key not in _REGISTRY:
        raise PluginNotFoundError(f"plugin not registered: {key}")
    global _ACTIVE_KEY
    _ACTIVE_KEY = key


def get_active_plugin_key() -> str:
    return _ACTIVE_KEY


def get_active_plugin() -> Any:
    factory = _REGISTRY.get(_ACTIVE_KEY)
    if factory is None:
        raise PluginNotFoundError(f"active plugin not registered: {_ACTIVE_KEY}")
    return factory()


def list_plugin_metas() -> List[PluginMeta]:
    return [meta for key, meta in sorted(_META.items()) if key in _REGISTRY]


def get_plugin_meta(key: str) -> Optional[PluginMeta]:
    if key not in _REGISTRY:
        return None
    return _META.get(key)


def clear_registry_for_tests() -> None:
    _REGISTRY.clear()
    _META.clear()
    global _ACTIVE_KEY
    _ACTIVE_KEY = "ecology10"
