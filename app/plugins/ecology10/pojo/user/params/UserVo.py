"""用户查询入参（仅审批最小集字段 + extra）。"""

from __future__ import annotations

from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict


class UserVo(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    accessToken: Optional[str] = None
    # findUserV3 / getUsersV3
    name: Optional[str] = None
    mobile: Optional[str] = None
    email: Optional[str] = None
    jobNum: Optional[str] = None
    userid: Optional[Any] = None
    # queryEmployee
    jobNumList: Optional[List[Any]] = None
    subcompanyIds: Optional[List[Any]] = None
    departmentIds: Optional[List[Any]] = None
    ids: Optional[List[Any]] = None
    containUserInfo: bool = False
    containEmployeeExtend: bool = False
    containUserInfoExtend: bool = False
    current: Optional[int] = None
    pageSize: Optional[int] = None
    userStatusList: Optional[List[Any]] = None
    nameLikeList: Optional[List[Any]] = None
    returnFieldList: Optional[List[Any]] = None
    multiFieldList: Optional[List[Any]] = None
    account: Optional[str] = None
    needAccountInfo: bool = False
