"""pathdef OpenAPI ``getNodeInfoByCondition`` 返回体（非 Java FlowService 表面）。"""

from __future__ import annotations

from typing import Any, List, Optional

from pydantic import ConfigDict

from app.plugins.ecology10.pojo.MessageResult import MessageResult


class NodeInfoByConditionResultVo(MessageResult):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    startNodeId: Optional[Any] = None
    nodeList: Optional[List[Any]] = None
