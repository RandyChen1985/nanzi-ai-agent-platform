"""工作区文件在线分享表。

与会话分享（``ai_conversation_shares``）同一套语义，但**冻结的东西不一样**：

- 会话分享冻结的是正文快照（``content_json``），源会话被改被删都不影响已发出的分享；
- 文件分享**不复制文件**，只冻结三样东西——路径、大小、内容校验和（``content_sha256``）。
  下载前重新算一次哈希，对不上就拒绝并提示「文件已更新，请重新分享」。

这样做的好处是不占第二份磁盘空间，也不会出现「分享副本与源文件各自漂移、谁也说不清
对方拿到的是哪一版」；代价是源文件被更新后旧链接自动失效——这正是我们要的语义：
分享出去的内容不会在对方眼皮底下悄悄变掉。

``content_mode`` 把这个代价变成**可选**（2026-12-10，快照 / 实时两种内容模式）：

- ``snapshot``（默认，历史行即此值）：上面的语义原样保留，指纹对不上就拒绝；
- ``live``：跳过 size / sha256 比较，访客看到的是源文件**此刻**的内容。

**实时模式只影响内容判定，不影响权限判定**——这是本表最容易被误读的一条，单独强调：
``live`` 下 ``resolve_share_abs_path`` 的 realpath 归属复核、``isfile`` 检查、访问密码、
有效期、作废、分享人账号启用状态照常生效，唯一被跳过的是「内容有没有变」。
换句话说，``content_mode`` 换的是「内容冻结策略」，不是「谁能看」。源文件被删除或
移出工作区，链接在两种模式下都会失效（重命名等同于删除）。

``viewer_options`` 是访客页的 7 个展示开关（JSON，``NULL`` 等价于全部默认）。它只影响
**展示**：真正的裁剪由 ``build_download_meta`` 完成后才对外，原值绝不下发访客。
因此它和 ``watermark_enabled`` 是两件事——水印保护的是分享人，这些开关保护的是
「别暴露平台与我是谁」。

路径存 ``(workspace_key, rel_path)`` 两段，而不是绝对路径与不是 ``user_id``：

- 绝对路径会随工作区根目录配置（``agentscope_workspace_root``）变化而失效；
- ``user_id`` 拼不出目录名，用户目录名由 ``resolve_workspace_user_key`` 生成（如
  ``admin__1``），用户改名后目录名不跟着变，所以把创建当时的目录名原样冻下来最稳。

刻意不建物理外键，与 ``ai_conversation_shares`` 保持一致：删用户由管理侧统一清理。

索引与迁移脚本（``db-prod/V222-create-ai-file-shares.sql`` /
``db-prod-pg/V122-create-ai-file-shares.sql``）保持同名同列，避免「迁移建了一套、
模型写着另一套」这种只在某个环境才暴露的漂移。
"""

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, Column, DateTime, Index, Integer, JSON, String

from app.core.orm import Base


class FileShare(Base):
    """一条文件分享记录：路径 + 内容指纹 + 访问控制 + 下载计数。"""

    __tablename__ = "ai_file_shares"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    share_id = Column(String(32), nullable=False, unique=True, comment="对外链接 ID")
    owner_user_id = Column(String(64), nullable=False, comment="分享人用户 ID")
    owner_username = Column(String(64), nullable=True, comment="分享人用户名（展示用）")
    workspace_key = Column(
        String(128),
        nullable=False,
        comment="分享人工作区目录名（创建时冻结，如 admin__1）",
    )
    rel_path = Column(
        String(1024),
        nullable=False,
        comment="相对分享人工作区根的路径，如 docs/报表.xlsx",
    )
    source_scope = Column(
        String(16),
        nullable=False,
        default="personal",
        comment="personal / team：个人工作区，还是团队空间（2026-12-26 起）",
    )
    team_space_id = Column(
        String(36),
        nullable=True,
        comment="团队空间 ai_fs_share_spaces.id；source_scope=team 时有值",
    )
    share_kind = Column(
        String(16),
        nullable=False,
        default="file",
        comment="file / directory：分享单个文件，还是整个目录（整站式）",
    )
    file_name = Column(String(255), nullable=False, comment="展示用文件名")
    file_ext = Column(String(32), nullable=True, comment="小写扩展名，含点，如 .xlsx")
    file_size = Column(BigInteger, nullable=False, default=0, comment="分享时文件字节数")
    content_sha256 = Column(
        String(64),
        nullable=True,
        comment="分享时内容指纹；下载前比对，对不上即视为文件已变更",
    )
    mime_type = Column(String(128), nullable=True, comment="下载时响应的媒体类型")
    access_mode = Column(String(16), nullable=False, default="secret", comment="public / secret")
    watermark_enabled = Column(Boolean, nullable=False, default=True, comment="公开分享页是否展示防截屏水印")
    content_mode = Column(
        String(16),
        nullable=False,
        default="snapshot",
        comment="内容模式: snapshot=快照(创建时冻结指纹), live=跟随源文件最新内容",
    )
    viewer_options = Column(
        JSON,
        nullable=True,
        comment="访客页展示项(7 个布尔)；NULL 等价于全部默认，即标准页",
    )
    secret_cipher = Column(String(512), nullable=True, comment="访问密码密文（Fernet）")
    expires_at = Column(DateTime, nullable=True, comment="失效时间，NULL=永久")
    status = Column(String(16), nullable=False, default="active", comment="active / revoked")
    revoked_at = Column(DateTime, nullable=True, comment="作废时间")
    view_count = Column(Integer, nullable=False, default=0, comment="在线预览次数（打开链接即渲染即计数）")
    last_viewed_at = Column(DateTime, nullable=True, comment="最近一次在线预览")
    download_count = Column(Integer, nullable=False, default=0, comment="成功下载次数（存到本地）")
    last_downloaded_at = Column(DateTime, nullable=True, comment="最近一次成功下载")
    created_at = Column(DateTime, nullable=False, default=datetime.now, comment="创建时间")

    __table_args__ = (
        Index("idx_ai_file_shares_owner", "owner_user_id", "created_at"),
        Index("idx_ai_file_shares_created_at", "created_at"),
        # 按空间查分享用（团队空间 owner 的清单 / 未来的链接管理）。team_space_id 可空，
        # MySQL 与 PG 的二级索引都会自然跳过 NULL，不影响个人分享行。
        Index("idx_ai_file_shares_team_space", "team_space_id"),
        # 刻意不建 (owner_user_id, rel_path) 索引：rel_path 是 VARCHAR(1024)，utf8mb4 下
        # 4096 字节，加 owner_user_id 后超过 InnoDB 3072 字节键长上限（Error 1071）；
        # PG 的 btree 索引行也有约 2704 字节上限。该查询先按 owner 过滤再比对路径，
        # 单用户分享记录只有几十条，走 owner 索引足够。
    )
