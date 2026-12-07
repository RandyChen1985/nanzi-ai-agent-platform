"""与 Java ``FlowResultVo`` 同构（本期 count 等；字段宽放）。"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import ConfigDict

from app.plugins.ecology10.pojo.MessageResult import MessageResult


class FlowResultVo(MessageResult):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    data: Optional[Any] = None
