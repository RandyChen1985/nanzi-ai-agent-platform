"""团队共享空间与目录级授权。

两张表刻意与 `ai_agent_departments` 一样**不建物理外键**，避免删用户的连坐链条。
代价是删用户 / 删部门后授权行会变成悬挂数据：判定侧按 target_id 匹配，悬挂行永远不会命中
任何人，因此**不影响安全**；清理（连同部门 id 复用场景）留作后续维护脚本，本期不做。

`rel_path` 的位次约定见规格 §5.3：一律存规范化 POSIX 相对路径，不带首尾斜杠，
空串表示空间根。判定必须带分隔符比较，否则 `财务` 会命中 `财务部`。

列名与索引名和迁移脚本（`db-prod/V226-create-fs-share-spaces.sql` /
`db-prod-pg/V126-create-fs-share-spaces.sql`）逐字一致，避免「迁移建了一套、模型写着
另一套」这种只在某个环境才暴露的漂移。
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Index,
    Integer,
    String,
    UniqueConstraint,
)

from app.core.orm import Base

TARGET_USER = "user"
TARGET_DEPT = "dept"
TARGET_ROLE = "role"
TARGET_TYPES = (TARGET_USER, TARGET_DEPT, TARGET_ROLE)

PERMISSION_READ = "read"
PERMISSION_WRITE = "write"
PERMISSIONS = (PERMISSION_READ, PERMISSION_WRITE)

SPACE_STATUS_DISABLED = 0
SPACE_STATUS_ENABLED = 1


class FsShareSpace(Base):
    """一个团队共享空间：对应磁盘上的 `data/team/<slug>` 根目录。"""

    __tablename__ = "ai_fs_share_spaces"
    __table_args__ = (
        # 唯一约束与索引都显式命名，和迁移脚本逐字一致；用 unique=True / index=True 会
        # 生成 ix_ai_fs_share_spaces_* 这种自动名，出现「迁移一套名、模型另一套名」的漂移。
        UniqueConstraint("slug", name="ux_fs_share_spaces_slug"),
        Index("idx_fs_share_spaces_owner", "owner_user_id"),
    )

    id = Column(String(36), primary_key=True, comment="空间标识")
    # 磁盘目录名，创建时冻结：改名不能让磁盘路径漂移（与 ai_file_shares.workspace_key 同思路）
    slug = Column(String(64), nullable=False, comment="磁盘目录名，创建时冻结")
    name = Column(String(120), nullable=False, comment="展示名")
    owner_user_id = Column(BigInteger, nullable=False, comment="空间所有者")
    description = Column(String(255), nullable=True)
    status = Column(
        Integer,
        nullable=False,
        default=SPACE_STATUS_ENABLED,
        comment="0=停用 1=启用",
    )
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class FsShareGrant(Base):
    """一条目录级授权：某个空间内的某段路径，给某人 / 部门 / 角色只读或可写。"""

    __tablename__ = "ai_fs_share_grants"
    __table_args__ = (
        UniqueConstraint(
            "space_id", "rel_path", "target_type", "target_id",
            name="ux_fs_share_grants_target",
        ),
        Index("idx_fs_share_grants_space", "space_id"),
        Index("idx_fs_share_grants_target", "target_type", "target_id"),
        # 列宽取 512 而不是 1024：唯一键必须把 rel_path 整列编进索引，utf8mb4 下
        # 512*4=2048 字节，加其余三列共 2264 字节，落在 InnoDB 3072 字节上限内；
        # 写 1024 时是 4096 字节，建表直接报 Error 1071（Specified key was too long）。
        # 也不单独给 rel_path 建二级索引：同样受键长限制，且按 space_id 过滤后
        # 授权记录只有几十条，路径比对在内存里做足够。
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    space_id = Column(String(36), nullable=False, comment="归属空间")
    rel_path = Column(
        String(512),
        nullable=False,
        default="",
        comment="相对空间根，空串=空间根；存规范化 POSIX 路径，不带首尾斜杠",
    )
    target_type = Column(String(16), nullable=False, comment="user / dept / role")
    target_id = Column(BigInteger, nullable=False, comment="用户 / 部门 / 角色 id")
    # 仅 dept 有意义：默认不含下级，勾选后按部门物化路径前缀匹配
    include_children = Column(
        Boolean,
        nullable=False,
        default=False,
        comment="仅 dept：是否含下级部门",
    )
    permission = Column(
        String(16),
        nullable=False,
        default=PERMISSION_READ,
        comment="read / write",
    )
    created_by = Column(BigInteger, nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)
