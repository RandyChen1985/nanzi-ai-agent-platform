-- V174: 通知表用户外键改级联删除（PostgreSQL）
--
-- 背景：tests/conftest.py 的测试清理器删除测试用户时，被
-- fk_portal_notifications_user 外键挡住（portal_notifications 残留引用），
-- 抛 ForeignKeyViolation 连锁 InFailedSqlTransaction，导致
-- tests/services/ai/test_agent_share.py 全簇红。
--
-- 语义修正：用户删除时其通知应随之消失（通知依附于用户，无独立保留价值）。
-- 幂等：先条件 DROP 再重建；约束不存在时跳过（DO 块容错）。

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'fk_portal_notifications_user'
    ) THEN
        ALTER TABLE "portal_notifications" DROP CONSTRAINT "fk_portal_notifications_user";
        ALTER TABLE "portal_notifications"
            ADD CONSTRAINT "fk_portal_notifications_user"
            FOREIGN KEY ("user_id") REFERENCES "ai_agent_users" ("id") ON DELETE CASCADE;
    END IF;
END $$;
