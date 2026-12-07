"""插件 runtime 插座（非 Java 同构层）。"""

from app.plugins.runtime.registry import get_active_plugin, register_plugin

__all__ = ["register_plugin", "get_active_plugin"]
