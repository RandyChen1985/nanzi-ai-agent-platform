#!/usr/bin/env python3
"""通过 ecology10 插件初始化/刷新平台部门树（幂等，可重复跑）。

走插件 OpenAPI：``acquire_access_token`` 换 token → ``DeptService.listDeptV2``
拉全量组织架构 → 按 ``e10_<部门ID>`` 业务键对账写入 ``ai_agent_departments``。

对账口径：
- 新增：E10 有、本地无 → 按层级插入，物化路径用 ``compute_department_path``；
- 更新：name / disporder（sort_order）/ status 变化就刷新；
- 挂载点变化（部门挪树）首版只告警不迁移子树（罕见，人工处理）；
- E10 ``delete=true`` 或 ``status=false`` 的部门 → 本地置 status=0（停用），不物理删；
- 本地非 ``e10_`` 前缀的行（如演示部门）一律不动。
"""
from __future__ import annotations

import asyncio
import sys
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app.core.orm import AsyncSessionLocal  # noqa: E402
from app.models.department import (  # noqa: E402
    DEPARTMENT_STATUS_DISABLED,
    DEPARTMENT_STATUS_ENABLED,
    Department,
)
from app.plugins.ecology10.pojo.dept.params.DeptListParam import DeptListParam  # noqa: E402
from app.plugins.ecology10.service.DeptService import DeptService  # noqa: E402
from app.services.department_service import compute_department_path  # noqa: E402
from app.services.ecology10_runtime import acquire_access_token  # noqa: E402
from app.services.plugin_settings_service import require_runtime_config  # noqa: E402

CODE_PREFIX = "e10_"


def _flatten(raw: list[Any]) -> list[dict[str, Any]]:
    """E10 返回的每个节点（parent 为嵌套对象）压平成 id/parent_id/name/… 字典。"""
    out: list[dict[str, Any]] = []
    for node in raw:
        nid = str(getattr(node, "id", "") or "").strip()
        if not nid:
            continue
        parent = getattr(node, "parent", None)
        pid = str(getattr(parent, "id", "") or "").strip() if parent else ""
        out.append(
            {
                "id": nid,
                "parent_id": pid or "",
                "name": str(getattr(node, "name", "") or "").strip() or f"部门{nid}",
                "disporder": int(getattr(node, "disporder", 0) or 0),
                "description": str(getattr(node, "description", "") or "").strip(),
                "alive": not (getattr(node, "delete", False) or getattr(node, "status", True) is False),
            }
        )
    return out


def _ordered_by_depth(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """父先子后（BFS）；parent 缺失的当根处理，保证插入时父 path 已就绪。"""
    by_id = {it["id"]: it for it in items}
    children: dict[str, list[dict[str, Any]]] = defaultdict(list)
    roots: list[dict[str, Any]] = []
    for it in items:
        pid = it["parent_id"]
        if pid and pid in by_id and pid != it["id"]:
            children[pid].append(it)
        else:
            if pid and pid not in by_id:
                print(f"  ⚠ 部门 {it['id']} {it['name']} 的上级 {pid} 不在返回里，按根处理")
            roots.append(it)
    ordered: list[dict[str, Any]] = []
    queue = deque(roots)
    while queue:
        node = queue.popleft()
        ordered.append(node)
        queue.extend(children.get(node["id"], []))
    return ordered


async def main() -> int:
    async with AsyncSessionLocal() as db:
        cfg = await require_runtime_config(db, "ecology10")
        print(f"插件配置：{cfg.base_url}（source={cfg.source}）")

        token = await acquire_access_token(cfg)
        print("accessToken 获取成功")

        result = await DeptService.listDeptV2(
            DeptListParam(accessToken=token), cfg.base_url
        )
        raw = list(result.department or [])
        items = _flatten(raw)
        print(f"E10 返回部门 {len(raw)} 个，有效 {len(items)} 个")

        existing = {
            row.code: row
            for row in await db.scalars(
                select(Department).where(Department.code.like(f"{CODE_PREFIX}%"))
            )
        }
        print(f"本地 e10_ 部门 {len(existing)} 个")

        created = updated = unchanged = disabled = reparent_warn = 0
        for it in _ordered_by_depth(items):
            code = f"{CODE_PREFIX}{it['id']}"
            status = DEPARTMENT_STATUS_ENABLED if it["alive"] else DEPARTMENT_STATUS_DISABLED
            parent_code = f"{CODE_PREFIX}{it['parent_id']}" if it["parent_id"] else None
            parent_row: Optional[Department] = existing.get(parent_code) if parent_code else None

            row = existing.get(code)
            if row is None:
                row = Department(
                    code=code,
                    name=it["name"],
                    parent_id=parent_row.id if parent_row else None,
                    sort_order=it["disporder"],
                    status=status,
                    description=it["description"] or None,
                    path="/",
                )
                db.add(row)
                await db.flush()  # 拿自增 id 再算物化路径
                row.path = compute_department_path(
                    parent_row.path if parent_row else None, int(row.id)
                )
                existing[code] = row
                created += 1
                continue

            dirty = False
            if row.name != it["name"]:
                row.name = it["name"]
                dirty = True
            if row.sort_order != it["disporder"]:
                row.sort_order = it["disporder"]
                dirty = True
            if row.status != status:
                row.status = status
                disabled += 0 if status else 1
                dirty = True
            if it["description"] and row.description != it["description"]:
                row.description = it["description"]
                dirty = True
            want_parent = parent_row.id if parent_row else None
            if row.parent_id != want_parent:
                # 挪树要重算整棵子树 path，首版不自动迁，只告警
                reparent_warn += 1
                print(
                    f"  ⚠ {code} {it['name']} 上级变化（本地 parent_id={row.parent_id} → E10 {want_parent}），"
                    f"未自动迁移子树，请人工处理"
                )
            if dirty:
                updated += 1
            else:
                unchanged += 1

        await db.commit()
        print(
            f"\n完成：新增 {created}、更新 {updated}、无变化 {unchanged}；"
            f"停用生效 {disabled} 条、挂载点告警 {reparent_warn} 条"
        )

        total = (
            await db.scalars(select(Department))
        ).all()
        roots = [r for r in total if r.parent_id is None]
        print(f"库内部门共 {len(total)} 个，根节点 {len(roots)} 个：" + "、".join(r.name for r in roots))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
