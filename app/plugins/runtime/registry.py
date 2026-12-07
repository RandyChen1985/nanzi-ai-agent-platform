"""极薄插件注册表：单活解析。"""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from app.plugins.runtime.errors import PluginNotFoundError

_Factory = Callable[[], Any]

_REGISTRY: Dict[str, _Factory] = {}
_ACTIVE_KEY: str = "ecology10"


def register_plugin(key: str, factory: _Factory) -> None:
    _REGISTRY[key] = factory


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


def clear_registry_for_tests() -> None:
    _REGISTRY.clear()
    global _ACTIVE_KEY
    _ACTIVE_KEY = "ecology10"
