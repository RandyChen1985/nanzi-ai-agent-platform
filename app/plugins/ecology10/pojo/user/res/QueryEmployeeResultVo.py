"""与 Java ``QueryEmployeeResultVo`` 同构（宽放）。"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import ConfigDict

from app.plugins.ecology10.pojo.MessageResult import MessageResult


class QueryEmployeeResultVo(MessageResult):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    data: Optional[Any] = None
