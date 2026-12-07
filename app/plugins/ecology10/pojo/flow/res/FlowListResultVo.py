"""与 Java ``FlowListResultVo`` 同构。"""

from __future__ import annotations

from typing import List, Optional

from pydantic import ConfigDict

from app.plugins.ecology10.pojo.MessageResult import MessageResult
from app.plugins.ecology10.pojo.flow.res.vo.FlowList import FlowList


class FlowListResultVo(MessageResult):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    data: Optional[List[FlowList]] = None

