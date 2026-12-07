"""与 Java ``DeptList`` 同构。department 为部门列表。"""

from __future__ import annotations

from typing import List, Optional

from pydantic import ConfigDict

from app.plugins.ecology10.pojo.MessageResult import MessageResult
from app.plugins.ecology10.pojo.dept.res.DeptInfo import DeptInfo


class DeptList(MessageResult):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    department: Optional[List[DeptInfo]] = None
