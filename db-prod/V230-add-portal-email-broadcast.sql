-- V230: 群发记录表支持「邮件群发」
--
-- 背景：站内信群发（V218）是一次批量 insert、请求内即完成，所以记录表只需要
-- 「输入 + 命中人数」。邮件群发是另一套语义：逐人 SMTP、耗时几十秒到几十分钟、
-- 会中途失败、可能被中止，而没填邮箱的人还要被跳过。这些信息必须落库，
-- 否则前端无法回答「这次群发发到第几封了、谁没发出去、跳过了几个人」。
--
-- 为什么复用本表而不是新建一张：
--   • 两种群发的「输入」完全同构（范围 + 标题 + 正文快照 + 发送者），管理页可以
--     一个列表看全量历史；
--   • 差异只体现在结果侧，用 channel 区分，其余进度列对 portal 记录留默认值即可。
--   代价是同一张表承载两套结果语义，因此每个新列都在注释里标明只对 email 有意义。
--
-- channel / status 的取值口径（前端按此渲染，改动需同步）：
--   channel = portal | email
--   status  = sent（站内信恒为此值，同步完成）
--            | queued | running | done | aborted | failed（email 专用）
--
-- 本迁移是一次性到位的完整形态：记录表的 10 个新列 + 通道索引 + 两个节奏配置键
-- 都在这里，**不需要再执行其它文件**。
--
-- 幂等性：apply_sql.py 没有版本表，重跑靠 MySQL 的错误码被当作「幂等跳过」
-- （1060 列已存在 / 1061 索引重名）。**因此每一列都必须写成独立的 ALTER 语句**：
--   一条 ALTER 里塞 10 个 ADD COLUMN 时，只要有一个列已存在（手工补过、或本文件
--   将来再加第 11 列而某些环境执行过旧版），整条语句会因 1060 被整条跳过，
--   其余 9 列与索引静默缺失 —— 而且跳过只打一行日志，运维照着「请执行 V230」重跑
--   也永远补不齐。拆成一条一句后，1060/1061 才会逐列/逐索引独立跳过。
--
-- 关于 progress_at：它是并发护栏的判活心跳（后台任务每写一次进度就刷新），
-- 没有它的话，一条僵尸 queued/running 记录会永久锁死群发。开发过程中它曾一度
-- 单独拆成 V231，后因「尚未发布、按首次部署整理」重新并回本文件；已经手工补过
-- 该列的环境重跑本文件时，只有这一条 ALTER 会因 1060 被跳过，属预期。

ALTER TABLE `portal_broadcast_records`
  ADD COLUMN `channel` VARCHAR(16) NOT NULL DEFAULT 'portal'
    COMMENT '投递通道：portal=站内信（同步批量落库）/ email=邮件（后台逐人 SMTP）';

ALTER TABLE `portal_broadcast_records`
  ADD COLUMN `status` VARCHAR(16) NOT NULL DEFAULT 'sent'
    COMMENT '发送状态：sent=已完成（站内信恒为此值）/ queued / running / done / aborted / failed';

ALTER TABLE `portal_broadcast_records`
  ADD COLUMN `mailable_count` INT NOT NULL DEFAULT 0
    COMMENT '邮件：实际待发封数（命中账号里填写了邮箱的部分）';

ALTER TABLE `portal_broadcast_records`
  ADD COLUMN `skipped_count` INT NOT NULL DEFAULT 0
    COMMENT '邮件：因未填写邮箱被跳过的人数，不计为失败';

ALTER TABLE `portal_broadcast_records`
  ADD COLUMN `sent_count` INT NOT NULL DEFAULT 0
    COMMENT '邮件：已成功投递封数（进度）';

ALTER TABLE `portal_broadcast_records`
  ADD COLUMN `failed_count` INT NOT NULL DEFAULT 0
    COMMENT '邮件：投递失败封数';

ALTER TABLE `portal_broadcast_records`
  ADD COLUMN `failed_samples` JSON NULL
    COMMENT '失败明细样本（最多 50 条：user_id / email / reason），完整失败只统计不落盘';

ALTER TABLE `portal_broadcast_records`
  ADD COLUMN `started_at` DATETIME NULL COMMENT '邮件：任务实际开始时间';

ALTER TABLE `portal_broadcast_records`
  ADD COLUMN `finished_at` DATETIME NULL COMMENT '邮件：任务结束时间（done/aborted/failed）';

ALTER TABLE `portal_broadcast_records`
  ADD COLUMN `progress_at` DATETIME NULL
    COMMENT '邮件：最近一次进度心跳。护栏据此判断任务是否还活着，防止僵尸记录永久锁死群发';

-- 索引单独一句：MySQL 的 CREATE INDEX 不支持 IF NOT EXISTS，重跑靠 1061（重名）跳过
CREATE INDEX `idx_portal_broadcast_records_channel_created`
  ON `portal_broadcast_records` (`channel`, `created_at`);

-- ---------------------------------------------------------------------------
-- 多进程互斥：同一时刻只允许一条「活跃」邮件群发
--
-- 为什么需要 DB 级约束：并发护栏原来是进程内 asyncio.Lock + 「查有没有活跃记录」，
-- 这两样在「后端单进程」前提下成立（docker/README.md 明确不要 --workers）。但只要
-- 出现第二个进程（误加 --workers、未来多副本、滚动发布期间的短暂双活），两个进程
-- 会各自查到空集、各建一条 queued 记录，然后同时朝同一个 SMTP 出口逐封发送 ——
-- 两份名单在人群上必然重叠，同一批人会收到两封邮件，而这是「发出去收不回」的动作。
--
-- 为什么用「生成列 + 唯一索引」：MySQL 没有 PostgreSQL 那种部分索引（partial index），
-- 通行做法是造一个「只在活跃行为非空」的列再建唯一索引。
--   活跃行（channel=email 且 status ∈ queued/running）→ active_email_lock = 'email'
--   其余行 → NULL（唯一索引不把多个 NULL 视为重复）
-- 于是第二条活跃行插入时必然撞唯一键，与进程数无关。该列**业务不读**，只服务于约束；
-- ORM 也不映射它（插入时由数据库生成），所以它不会出现在任何查询里。
-- ---------------------------------------------------------------------------

ALTER TABLE `portal_broadcast_records`
  ADD COLUMN `active_email_lock` VARCHAR(16)
    GENERATED ALWAYS AS (
      CASE
        WHEN `channel` = 'email' AND `status` IN ('queued', 'running') THEN `channel`
        ELSE NULL
      END
    ) STORED
    COMMENT '仅用于唯一索引：活跃的邮件群发为 email，其余为 NULL（多进程互斥兜底，业务不读）';

CREATE UNIQUE INDEX `uk_portal_broadcast_active_email`
  ON `portal_broadcast_records` (`active_email_lock`);

-- ---------------------------------------------------------------------------
-- 发送节奏配置：同一个功能的参数，跟加列放在同一个迁移里
--
-- 为什么可配（而不是写死常量）：SMTP 服务商普遍有限速（企业邮常见 200 封/小时、
-- 部分云厂商 5 封/秒）。写死「每封 300ms」在内网中继上慢得没必要，在受限的
-- 外部服务商那里又会被退信/临时封禁——这个值只能由管理员按自己的出口调。
-- 重试次数同理：内网中继瞬时抖动多，外部服务商可能把重试当异常流量。
--
-- 取值口径：interval 单位毫秒（0 = 不等待，仅内网中继建议）；
--           max_retries 指「首次失败后再试几次」（0 = 不重试）。
-- 两个键都由 app/services/config_service.py 校验并带默认值回退，即使本迁移
-- 未执行（键不存在）也能按默认 300ms / 2 次工作。
-- ---------------------------------------------------------------------------

INSERT IGNORE INTO `system_configs` (`key`, `value`, `description`, `category`, `is_secret`) VALUES
('email_broadcast_interval_ms', '300', '邮件群发时每封信之间的间隔（毫秒）。用于匹配 SMTP 服务商的发送频率限制，0 表示不等待', 'email', 0),
('email_broadcast_max_retries', '2', '邮件群发单封发送失败后的重试次数（0 表示不重试）。重试仍在后台任务内完成并计入失败统计', 'email', 0);
