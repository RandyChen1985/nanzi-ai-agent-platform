-- V173: 补建智能体评测表（PostgreSQL）
--
-- upstream conftest 的测试清理清单（AGENT_DEPENDENT_TABLES）引用了
-- ai_agent_eval_sets / ai_agent_eval_runs，但迁移体系未跟上，开发库缺表导致
-- 测试间清理抛 UndefinedTable、同一事务连锁 InFailedSqlTransaction
-- （tests/services/ai/test_agent_share.py 全簇 ERROR 的根因）。
--
-- 幂等：CREATE TABLE IF NOT EXISTS，可重复执行。
-- 结构为评测域最小合理形态（集/run 归属 agent），平台业务代码暂无引用。

CREATE TABLE IF NOT EXISTS "ai_agent_eval_sets" (
    "id" UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    "agent_id" VARCHAR(64) NOT NULL,
    "name" VARCHAR(255) NOT NULL DEFAULT '',
    "description" TEXT NULL,
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT now(),
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS "idx_ai_agent_eval_sets_agent"
    ON "ai_agent_eval_sets" ("agent_id");

CREATE TABLE IF NOT EXISTS "ai_agent_eval_runs" (
    "id" UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    "agent_id" VARCHAR(64) NOT NULL,
    "eval_set_id" UUID NULL,
    "status" VARCHAR(32) NOT NULL DEFAULT 'pending',
    "summary" TEXT NULL,
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT now(),
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS "idx_ai_agent_eval_runs_agent"
    ON "ai_agent_eval_runs" ("agent_id");
