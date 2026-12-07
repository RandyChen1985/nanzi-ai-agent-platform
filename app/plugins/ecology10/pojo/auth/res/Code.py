"""与 Java ``Code`` 同构。"""

from __future__ import annotations

from pydantic import ConfigDict

from app.plugins.ecology10.pojo.NormalResult import NormalResult


class Code(NormalResult):
    model_config = ConfigDict(extra="allow", populate_by_name=True)
