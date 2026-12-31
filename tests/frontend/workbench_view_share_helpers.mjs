import assert from "node:assert/strict";

import {
  uniqueSharedViewName,
  workbenchShareStatusLabel,
  workbenchShareTargetTypeLabel,
} from "../../frontend/src/utils/workbenchViewShare.ts";

assert.equal(uniqueSharedViewName("我的日常", ["我的日常"]), "我的日常 2");
assert.equal(uniqueSharedViewName("我的日常", ["我的日常", "我的日常 2"]), "我的日常 3");
assert.equal(uniqueSharedViewName("abc", ["ABC"]), "abc 2");
assert.equal(uniqueSharedViewName("", []), "分享的视图");
assert.equal(uniqueSharedViewName("非".repeat(40), ["非".repeat(32)]).length <= 32, true);
assert.equal(workbenchShareTargetTypeLabel("user"), "指定人");
assert.equal(workbenchShareTargetTypeLabel("department"), "部门");
assert.equal(workbenchShareTargetTypeLabel("role"), "角色");
assert.equal(workbenchShareStatusLabel("PENDING"), "待接受");
assert.equal(workbenchShareStatusLabel("ACCEPTED"), "已保存");

console.log("ok workbench view share helpers");
