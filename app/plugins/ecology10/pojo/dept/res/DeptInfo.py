"""与 Java ``DeptInfo`` 同构。parent 为上级部门。"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict


class DeptInfo(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    id: Optional[str] = None
    name: Optional[str] = None
    rank: Optional[int] = None
    description: Optional[str] = None
    disporder: Optional[int] = None
    code: Optional[str] = None
    parent: Optional["DeptInfo"] = None
    status: Optional[bool] = None
    delete: Optional[bool] = None


DeptInfo.model_rebuild()
