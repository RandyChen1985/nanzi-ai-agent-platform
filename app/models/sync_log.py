"""用户同步日志表（LDAP 目录同步与第三方用户同步共用）。

为什么独立建表而不是把结果塞进接口响应对应的一次性展示：
  1. 「上次什么时候跑的、跑成什么样」是排查定时同步的第一手证据，
     结果只在响应里返回一次，页面一关就没了；
  2. 参数页要显示「同步是否启用 / 会不会自己跑 / 上次结果」，
     这些信息必须能一次查询取到，不能倒着算；
  3. 定时任务由调度器在后台触发，没有任何前端在场，不落库等于没发生。

两种来源共用一张表，用 `source` 区分：两个抽屉展示逻辑完全一致，
共用一个查询接口与一个前端组件，避免两边行为漂移。

写入是旁路：见 app/services/sync_log_service.py。日志永远不能变成同步的主链路。
"""

import json
from datetime import datetime

from sqlalchemy import BigInteger, Column, DateTime, Integer, String, Text

from app.core.orm import Base

#: 来源标识。与前端 tab、查询接口的 source 参数一一对应。
SYNC_SOURCE_LDAP = "ldap"
SYNC_SOURCE_THIRD_PARTY = "third_party"

#: 触发方式。「定时」与「手动」必须能分开 —— 排查「定时是不是没跑」全靠这一列。
SYNC_TRIGGER_SCHEDULE = "schedule"
SYNC_TRIGGER_MANUAL = "manual"


class SyncLog(Base):
    __tablename__ = "ai_agent_sync_logs"

    id = Column(BigInteger, primary_key=True, index=True, autoincrement=True)
    source = Column(
        String(32), nullable=False, index=True, comment="来源: ldap / third_party"
    )
    #: 注意列名叫 trigger_type：`trigger` 是 MySQL 保留字
    trigger_type = Column(
        String(16), nullable=False, index=True, comment="触发方式: schedule / manual"
    )
    mode = Column(String(32), nullable=False, comment="模式: create / refresh / both")
    created = Column(Integer, nullable=False, default=0, comment="新建账号数")
    updated = Column(Integer, nullable=False, default=0, comment="更新账号数")
    skipped_count = Column(Integer, nullable=False, default=0, comment="跳过人数")
    failed_count = Column(Integer, nullable=False, default=0, comment="失败人数")
    duration_ms = Column(Integer, nullable=False, default=0, comment="耗时(毫秒)")
    operator = Column(
        String(64), nullable=False, default="", comment="操作人；定时任务记节点名或 system"
    )
    error_summary = Column(
        String(500), nullable=False, default="", comment="整体失败时的摘要（如目录不可达）"
    )
    #: 失败明细与跳过原因分组。列表页不解析它，只在点开某一行时才读，
    #: 因此单独一列而不是拆成子表 —— 一次同步的明细是一个整体，从不单独查询。
    detail_json = Column(Text, nullable=True, comment="失败明细与跳过原因分组")
    created_at = Column(DateTime, nullable=False, default=datetime.now, index=True)

    def to_dict(self, *, include_detail: bool = False) -> dict:
        """列表用轻量字典；`include_detail=True` 时带上失败明细。"""
        payload = {
            "id": int(self.id),
            "source": self.source,
            "trigger": self.trigger_type,
            "mode": self.mode,
            "created": int(self.created or 0),
            "updated": int(self.updated or 0),
            "skipped": int(self.skipped_count or 0),
            "failed": int(self.failed_count or 0),
            "duration_ms": int(self.duration_ms or 0),
            "operator": self.operator or "",
            "error_summary": self.error_summary or "",
            # 列表页据此判断该行是否值得展开（warnings/truncated 也可能只在 detail 里）
            "has_detail": bool((self.detail_json or "").strip()),
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M:%S")
            if self.created_at
            else None,
        }
        if include_detail:
            detail: dict = {}
            raw = (self.detail_json or "").strip()
            if raw:
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict):
                        detail = parsed
                except (TypeError, ValueError):
                    # 明细损坏不影响列表本身：这一行照样能看，只是展开为空
                    detail = {}
            payload["detail"] = detail
        return payload
