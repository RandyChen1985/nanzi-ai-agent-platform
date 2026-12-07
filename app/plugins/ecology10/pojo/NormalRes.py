"""与 Java ``NormalRes<T>`` 同构。"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import ConfigDict

from app.plugins.ecology10.pojo.MessageResult import MessageResult


class NormalRes(MessageResult):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    data: Optional[Any] = None
