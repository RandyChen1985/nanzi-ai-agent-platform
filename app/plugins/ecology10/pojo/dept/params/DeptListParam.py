"""与 Java ``DeptListParam`` 同构。不传 deptId 时拉组织架构列表。"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, ConfigDict


class DeptListParam(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    accessToken: Optional[str] = None
    status: Optional[str] = None
    isDelete: Optional[str] = None
    deptId: Optional[Any] = None
