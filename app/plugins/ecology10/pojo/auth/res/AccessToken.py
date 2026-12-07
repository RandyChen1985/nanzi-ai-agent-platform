"""与 Java ``AccessToken`` 同构。"""

from __future__ import annotations

from typing import Optional

from pydantic import ConfigDict

from app.plugins.ecology10.pojo.NormalResult import NormalResult


class AccessToken(NormalResult):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    accessToken: Optional[str] = None
    acessToken: Optional[str] = None  # SDK 拼写
    refreshToken: Optional[str] = None
    expiresIn: int = 0
