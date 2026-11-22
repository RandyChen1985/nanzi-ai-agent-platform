-- =====================================================================
-- 应用中心 app_catalog（PostgreSQL）
-- 变更原因：Phase 1 —— 目录登记入库；listing_status 与 runtime_enabled 分立。
-- 需求背景：docs/superpowers/specs/2026-11-20-app-center-mozi-design.md §5/§6
-- 计划：docs/superpowers/plans/2026-11-20-app-center-phase1.md
-- 创建时间：2026-11-20
-- 注意事项：本脚本仅由 Agent 生成，不得自动执行，请由用户手工导入更新到数据库。
--           幂等：CREATE IF NOT EXISTS + 按 app_id 判重种子。
-- =====================================================================

CREATE TABLE IF NOT EXISTS "ai_app_catalog" (
    "id" SERIAL PRIMARY KEY,
    "app_id" VARCHAR(64) NOT NULL,
    "name" VARCHAR(128) NOT NULL,
    "description" VARCHAR(512) NULL,
    "full_description" TEXT NULL,
    "category" VARCHAR(64) NULL,
    "keywords_json" TEXT NULL,
    "capabilities_json" TEXT NULL,
    "path" VARCHAR(256) NOT NULL,
    "icon" VARCHAR(32) NULL,
    "tone" VARCHAR(32) NULL,
    "publisher" VARCHAR(128) NULL,
    "permissions_hint" VARCHAR(512) NULL,
    "listing_status" VARCHAR(16) NOT NULL DEFAULT 'draft',
    "runtime_enabled" BOOLEAN NOT NULL DEFAULT TRUE,
    "bound_agent_id" VARCHAR(64) NULL,
    "sort_order" INTEGER NOT NULL DEFAULT 100,
    "created_at" TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT "uk_ai_app_catalog_app_id" UNIQUE ("app_id")
);

CREATE INDEX IF NOT EXISTS "idx_ai_app_catalog_listing_sort"
    ON "ai_app_catalog" ("listing_status", "sort_order");

COMMENT ON TABLE "ai_app_catalog" IS '应用中心目录登记（发现与绑定；业务事实不在此表）';
COMMENT ON COLUMN "ai_app_catalog"."listing_status" IS 'draft|published|unpublished；目录下架≠运行停用';
COMMENT ON COLUMN "ai_app_catalog"."runtime_enabled" IS 'FALSE=运行停用，拒绝该 app_id 新执行';

-- ========== 种子（与 Phase 0 前端 catalog 对齐；可重复执行）==========
INSERT INTO "ai_app_catalog"
    ("app_id", "name", "description", "full_description", "category", "keywords_json", "capabilities_json",
     "path", "icon", "tone", "publisher", "permissions_hint", "listing_status", "runtime_enabled", "bound_agent_id", "sort_order")
SELECT 'approval', '审批中心', '待办审批、催办与简易流转（示意）',
       '集中查看待我处理的审批、催办与简易流转。当前为示意壳：列表与操作均为假数据，不计入平台闭环验收；审批业务另立专项设计。',
       '审批协作', '["审批","待办","催办","流转","报销"]', '["Agent","事件"]',
       '/dashboard/apps/approval', 'approval', 'blue', '平台内置',
       '打开后可查看待办列表；通过 / 退回仅为示意，不会写入真实审批流。',
       'published', TRUE, NULL, 10
WHERE NOT EXISTS (SELECT 1 FROM "ai_app_catalog" c WHERE c.app_id = 'approval');

INSERT INTO "ai_app_catalog"
    ("app_id", "name", "description", "full_description", "category", "keywords_json", "capabilities_json",
     "path", "icon", "tone", "publisher", "permissions_hint", "listing_status", "runtime_enabled", "bound_agent_id", "sort_order")
SELECT 'expense', '费用分析', '费用概览与异常提示的只读分析入口',
       '平台通道②样板：打开 → 门禁 → 调已发布 Agent → execution_id 可追溯。可在管理台绑定 Agent。不写回业务权威源。',
       '数据分析', '["费用","分析","异常","报表","财务"]', '["Agent"]',
       '/dashboard/apps/expense', 'chart', 'emerald', '平台内置',
       '只读；绑定已发布 Agent 后可调用。',
       'published', TRUE, NULL, 20
WHERE NOT EXISTS (SELECT 1 FROM "ai_app_catalog" c WHERE c.app_id = 'expense');

INSERT INTO "ai_app_catalog"
    ("app_id", "name", "description", "full_description", "category", "keywords_json", "capabilities_json",
     "path", "icon", "tone", "publisher", "permissions_hint", "listing_status", "runtime_enabled", "bound_agent_id", "sort_order")
SELECT 'inbox-digest', '消息摘要', '把站内通知收成一张可读清单',
       '将站内通知收成一张可读摘要清单。当前为占位壳。',
       '消息通知', '["消息","通知","摘要","inbox","清单"]', '["事件"]',
       '/dashboard/apps/inbox-digest', 'inbox', 'amber', '平台内置',
       '占位应用，打开后无真实消息数据。',
       'published', TRUE, NULL, 30
WHERE NOT EXISTS (SELECT 1 FROM "ai_app_catalog" c WHERE c.app_id = 'inbox-digest');

INSERT INTO "ai_app_catalog"
    ("app_id", "name", "description", "full_description", "category", "keywords_json", "capabilities_json",
     "path", "icon", "tone", "publisher", "permissions_hint", "listing_status", "runtime_enabled", "bound_agent_id", "sort_order")
SELECT 'ops-checklist', '运维检查单', '按场景打开一次性检查清单（占位）',
       '按运维场景打开一次性检查清单。当前为占位壳。',
       '运维工具', '["运维","检查","清单","值班","巡检"]', '[]',
       '/dashboard/apps/ops-checklist', 'tools', 'slate', '平台内置',
       '占位应用。',
       'published', TRUE, NULL, 40
WHERE NOT EXISTS (SELECT 1 FROM "ai_app_catalog" c WHERE c.app_id = 'ops-checklist');
