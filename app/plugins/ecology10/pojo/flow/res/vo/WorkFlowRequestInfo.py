"""与 Java ``WorkFlowRequestInfo`` 同构。"""

from __future__ import annotations

from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict


class WorkFlowRequestInfo(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    workflowBaseInfo: Optional[Any] = None
    workflowRequestLogs: Optional[List[Any]] = None
    formData: Optional[Any] = None
    status: Optional[str] = None
