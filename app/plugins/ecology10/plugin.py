"""ecology10 自注册到 runtime（非 Java SDK 表面）。"""

from __future__ import annotations

from types import SimpleNamespace

from app.plugins.ecology10.service.AuthService import AuthService
from app.plugins.ecology10.service.FileService import FileService
from app.plugins.ecology10.service.FlowService import FlowService
from app.plugins.ecology10.service.UserService import UserService
from app.plugins.runtime.registry import register_plugin

PLUGIN_KEY = "ecology10"


def build_plugin() -> SimpleNamespace:
    return SimpleNamespace(
        key=PLUGIN_KEY,
        AuthService=AuthService,
        FlowService=FlowService,
        FileService=FileService,
        UserService=UserService,
    )


def ensure_registered() -> None:
    register_plugin(PLUGIN_KEY, build_plugin)


ensure_registered()
