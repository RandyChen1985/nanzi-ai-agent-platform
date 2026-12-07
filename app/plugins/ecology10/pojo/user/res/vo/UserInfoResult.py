"""与 Java ``UserInfoResult`` 同构（关键字段 + extra）。"""

from __future__ import annotations

from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict


class UserInfoResult(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    userid: Optional[Any] = None
    name: Optional[str] = None
    jobNum: Optional[str] = None
    mobile: Optional[str] = None
    email: Optional[str] = None
    sex: Optional[str] = None
    status: Optional[str] = None
    department: Optional[List[Any]] = None
    avatar: Optional[Any] = None
