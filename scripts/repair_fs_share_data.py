#!/usr/bin/env python
"""团队空间数据体检与修复：悬挂授权 + 部门物化路径。

背景
----
`ai_fs_share_spaces` / `ai_fs_share_grants` 与 `ai_agent_departments` 一样**不建物理
外键**（见 `app/models/fs_share.py` 文件头）。删用户 / 删部门 / 删角色时已由
`detach_*_from_fs_shares()` 显式清理，但历史数据（功能上线前删过的主体、手工 SQL、
外部同步）仍可能留下两类脏数据，本脚本负责兜底：

1. **悬挂授权 / 无主空间**：授权指向不存在的空间、用户、部门或角色；空间所有者不存在。
   判定侧按 `target_id` 匹配，悬挂行永不命中任何人，**安全上无影响**；但自增 id 在表
   重建 / TRUNCATE 后可能被复用，新主体拿到旧 id 就继承了旧授权（对团队文件是读甚至写）。
2. **部门物化路径不合规**：`include_children` 的部门授权依赖 `Department.path` 的
   **前缀**语义。`compute_department_path()` 保证末尾带 `/`，但历史行可能是 `/1/7`
   （缺尾斜杠）或列默认值 `/`：
   - `/1/7` 会让 `/1/70/` 被当成自己的下级（把空间授权给错部门）；
   - `/` 会让前缀匹配命中**所有**部门（等于全平台可见）。

   判定层已在 `fs_share_policy.dept_path_covers()` 做了规范化加固（不再依赖尾斜杠，
   根级前缀一律不匹配），因此**脏数据不再造成越权**；本脚本负责把存量数据本身修好，
   让「组织树 → 授权范围」在界面上解释得通（否则页面显示的部门范围与实际生效范围会对不上）。

动作
----
* 删除指向不存在空间的授权行；
* 删除 target 指向不存在的用户 / 部门 / 角色的授权行；
* 删除 `rel_path` 非法（含 `..`、超长）的授权行 —— 这类行会让该空间的整份快照退化；
* 所有者不存在的空间：`owner_user_id` 置 0（无主），**保持 status 不变**，
  由管理员用 `PATCH /fs/team-spaces/{id}` 的 `owner_user_id` 指派新负责人；
* 部门路径：按 `parent_id` 链自顶向下重算（`/1/7/` 形态），悬挂 parent 视为根并告警。

安全约定
--------
* 默认 **dry-run**，只有显式 `--apply` 才写库；两边都打印明细，便于先审后改。
* 只删「确定不可能再命中主体」的行，不做任何推测性合并或重建。
* 任何一步失败都整体回滚（单事务），不会留下「删了一半」的状态。
* 幂等：可重复执行，第二次应该全部报告 0。

示例::

    python scripts/repair_fs_share_data.py              # 只体检，不改库
    python scripts/repair_fs_share_data.py --apply      # 执行修复
    python scripts/repair_fs_share_data.py --only dept  # 只体检部门路径
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _normalize_dept_path(raw: str | None) -> str:
    """与 `app.services.fs_share_policy.normalize_dept_path` 同一口径（脚本可独立运行）。"""
    text = str(raw or "").strip()
    if not text or text == "/":
        return "/"
    parts = [part for part in text.split("/") if part]
    if not parts:
        return "/"
    return "/" + "/".join(parts) + "/"


def _expected_dept_paths(
    rows: list[tuple[int, int | None]],
) -> tuple[dict[int, str], list[str]]:
    """按 parent 链自顶向下算出每个部门的规范路径。

    返回 `(id → 规范路径, 告警列表)`。parent 不存在（悬挂）的部门按根处理并告警：
    组织树上它已经接不到任何父级，按根重算是唯一能自洽的选择。
    """
    by_id = {int(dept_id): parent for dept_id, parent in rows}
    computed: dict[int, str] = {}
    warnings: list[str] = []
    visiting: set[int] = set()

    def resolve(dept_id: int) -> str | None:
        if dept_id in computed:
            return computed[dept_id]
        if dept_id in visiting:
            warnings.append(f"部门 {dept_id} 的 parent 链存在环，按根处理")
            return None
        visiting.add(dept_id)
        parent_id = by_id.get(dept_id)
        parent_path: str | None = None
        if parent_id is None:
            parent_path = None
        elif int(parent_id) not in by_id:
            warnings.append(
                f"部门 {dept_id} 的 parent_id={parent_id} 不存在（悬挂），按根处理"
            )
            parent_path = None
        else:
            parent_path = resolve(int(parent_id))
        visiting.discard(dept_id)
        base = _normalize_dept_path(parent_path)
        path = f"/{dept_id}/" if base == "/" else f"{base}{dept_id}/"
        computed[dept_id] = path
        return path

    for dept_id in by_id:
        resolve(dept_id)
    return computed, warnings


def classify_dept_issues(
    current: dict[int, str], expected: dict[int, str]
) -> tuple[list[tuple[int, str, str]], list[tuple[int, str, str]]]:
    """把部门路径不合规分成 `(格式问题, 结构冲突)` 两组。

    - **格式问题**：库里路径与 parent 链算出的路径规范化后相同，只差尾斜杠。
      纯格式，可以自动修。
    - **结构冲突**：两者实质不同。可能是 parent_id 错了，也可能是 path 错了，
      两种修法对组织树与授权范围的影响完全不同，**必须人工决策**。
    """
    format_issues: list[tuple[int, str, str]] = []
    conflicts: list[tuple[int, str, str]] = []
    for dept_id, path in sorted(expected.items()):
        before = current.get(dept_id, "")
        if before == path:
            continue
        if _normalize_dept_path(before) == path:
            format_issues.append((dept_id, before, path))
        else:
            conflicts.append((dept_id, before, path))
    return format_issues, conflicts


def find_duplicate_dept_paths(current: dict[int, str]) -> dict[str, list[int]]:
    """找出被多个部门共用的路径（规范化后比较）。

    这是最危险的一类脏数据：按 path 前缀匹配的部门授权会在这些部门之间**互相命中**
    —— 授权给人事部等于同时授权给财务部。判定层无法解决（数据本身矛盾）。
    """
    by_path: dict[str, list[int]] = {}
    for dept_id, path in current.items():
        by_path.setdefault(_normalize_dept_path(path), []).append(dept_id)
    return {path: ids for path, ids in by_path.items() if len(ids) > 1}


async def _run(only: str, apply: bool) -> int:
    from sqlalchemy import delete, select, update

    from app.core.orm import AsyncSessionLocal
    from app.models.department import Department
    from app.models.fs_share import FsShareGrant, FsShareSpace
    from app.models.permission import Role
    from app.models.user import User
    from app.services.fs_share_policy import normalize_rel_path

    problems = 0
    async with AsyncSessionLocal() as session:
        if only in ("all", "dept"):
            print("=== 部门物化路径 ===")
            dept_rows = (
                await session.execute(select(Department.id, Department.parent_id))
            ).all()
            name_rows = (
                await session.execute(select(Department.id, Department.name, Department.path))
            ).all()
            current = {int(dept_id): str(path or "") for dept_id, _name, path in name_rows}
            dept_names = {int(dept_id): str(name or "") for dept_id, name, _path in name_rows}
            parents = {
                int(dept_id): (int(parent) if parent is not None else None)
                for dept_id, parent in dept_rows
            }
            expected, warnings = _expected_dept_paths(
                [(int(i), (int(p) if p is not None else None)) for i, p in dept_rows]
            )
            for message in warnings:
                print(f"  [告警] {message}")
                problems += 1

            # 两类不合规必须分开处置：
            #
            # A 类「格式问题」：库里路径与 parent 链算出的路径**规范化后相同**，
            #   只差尾斜杠（`/1/7` vs `/1/7/`）。纯格式，自动修安全。
            # B 类「结构冲突」：两者实质不同（例如某个根部门的 path 被写成了别人的
            #   `/1/7/`）。这无法靠推断修——可能是 parent_id 错了，也可能是 path 错了，
            #   两种修法对组织树和授权范围的影响完全不同（前者把它变成子部门，后者
            #   把它变成独立根部门）。**只报告，不自动改**。
            format_issues, conflicts = classify_dept_issues(current, expected)
            duplicated = find_duplicate_dept_paths(current)

            if not format_issues and not conflicts:
                print(f"  {len(expected)} 个部门路径全部合规")
            for dept_id, before, after in format_issues:
                problems += 1
                print(f"  [格式不合规·可自动修] 部门 {dept_id}: {before!r} → {after!r}")
                if apply:
                    await session.execute(
                        update(Department)
                        .where(Department.id == dept_id)
                        .values(path=after)
                    )
            if format_issues and apply:
                print(f"  已修正 {len(format_issues)} 个部门路径")

            for dept_id, before, after in conflicts:
                problems += 1
                name = dept_names.get(dept_id, "?")
                parent_id = parents.get(dept_id)
                print(
                    f"  [结构冲突·需人工确认] 部门 {dept_id}（{name}，parent_id={parent_id}）"
                    f" 库里 path={before!r}，按 parent 链应为 {after!r}"
                )
                print(
                    "      两种修法二选一，脚本不替你决定："
                    f"① 若它是根部门 → UPDATE ai_agent_departments SET path='{after}' WHERE id={dept_id}；"
                    f"② 若它应挂在 parent 下 → 先修 parent_id 再按链重算 path"
                )
            for path, ids in duplicated.items():
                problems += 1
                names = "、".join(f"{i}({dept_names.get(i, '?')})" for i in sorted(ids))
                print(
                    f"  [路径冲突·需人工确认] path={path!r} 被多个部门共用：{names}"
                    " —— 按 path 前缀匹配的部门授权会在这几个部门之间互相命中"
                )

        if only in ("all", "orphans"):
            print("\n=== 团队空间悬挂数据 ===")
            space_ids = {
                str(i) for (i,) in (await session.execute(select(FsShareSpace.id))).all()
            }
            user_ids = {int(i) for (i,) in (await session.execute(select(User.id))).all()}
            dept_ids = {int(i) for (i,) in (await session.execute(select(Department.id))).all()}
            role_ids = {int(i) for (i,) in (await session.execute(select(Role.id))).all()}

            grants = (
                await session.execute(
                    select(
                        FsShareGrant.id,
                        FsShareGrant.space_id,
                        FsShareGrant.target_type,
                        FsShareGrant.target_id,
                        FsShareGrant.rel_path,
                    )
                )
            ).all()

            stale_space: list[int] = []
            stale_target: list[tuple[int, str]] = []
            invalid_path: list[tuple[int, str]] = []
            for grant_id, space_id, target_type, target_id, rel_path in grants:
                if str(space_id) not in space_ids:
                    stale_space.append(int(grant_id))
                    print(f"  [空间不存在] grant#{grant_id} → space={space_id}")
                    continue
                target_id = int(target_id)
                alive = (
                    (target_type == "user" and target_id in user_ids)
                    or (target_type == "dept" and target_id in dept_ids)
                    or (target_type == "role" and target_id in role_ids)
                )
                if not alive:
                    stale_target.append((int(grant_id), str(target_type)))
                    print(
                        f"  [对象不存在] grant#{grant_id} → {target_type}={target_id}"
                    )
                    continue
                try:
                    normalize_rel_path(rel_path)
                except ValueError as exc:
                    invalid_path.append((int(grant_id), str(rel_path)))
                    print(f"  [路径非法] grant#{grant_id} {rel_path!r}: {exc}")

            problems += len(stale_space) + len(stale_target) + len(invalid_path)
            if apply:
                doomed = stale_space + [gid for gid, _ in stale_target] + [
                    gid for gid, _ in invalid_path
                ]
                if doomed:
                    await session.execute(
                        delete(FsShareGrant).where(FsShareGrant.id.in_(doomed))
                    )
                    print(f"  已删除 {len(doomed)} 行授权")

            ownerless = (
                await session.execute(
                    select(FsShareSpace.id, FsShareSpace.slug, FsShareSpace.owner_user_id)
                )
            ).all()
            orphan_owners = [
                (str(space_id), str(slug), int(owner or 0))
                for space_id, slug, owner in ownerless
                if int(owner or 0) > 0 and int(owner) not in user_ids
            ]
            problems += len(orphan_owners)
            for space_id, slug, owner in orphan_owners:
                print(f"  [所有者不存在] 空间 {slug}（{space_id}）owner_user_id={owner} → 置无主")
            if orphan_owners and apply:
                await session.execute(
                    update(FsShareSpace)
                    .where(
                        FsShareSpace.id.in_([space_id for space_id, _, _ in orphan_owners])
                    )
                    .values(owner_user_id=0)
                )
                print(f"  已置无主 {len(orphan_owners)} 个空间（管理员可用 PATCH 指派新所有者）")

            if not (stale_space or stale_target or invalid_path or orphan_owners):
                print("  未发现悬挂数据")

        if apply:
            await session.commit()
            print("\n✅ 已提交修复。")
            # 授权与所有者都可能变了：让所有 ACL 快照换代
            from app.services.fs_share_access import invalidate_acl_snapshot

            await invalidate_acl_snapshot()
            print("   已使团队空间授权快照全部失效。")
        else:
            print("\n这是预览结果，加 --apply 才会真正改库。")

    print(f"\n=== 汇总 ===\n发现并处理问题项: {problems}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="团队空间数据体检与修复（悬挂授权 + 部门物化路径）",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="真正写库（默认只体检，不改任何数据）",
    )
    parser.add_argument(
        "--only",
        choices=["all", "dept", "orphans"],
        default="all",
        help="只处理某一类：dept=部门路径，orphans=悬挂授权/无主空间",
    )
    args = parser.parse_args(argv)
    try:
        return asyncio.run(_run(args.only, args.apply))
    except Exception as exc:  # noqa: BLE001 - 运维脚本：打印原因并给非零退出码
        print(f"❌ 执行失败：{exc}")
        import traceback

        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
