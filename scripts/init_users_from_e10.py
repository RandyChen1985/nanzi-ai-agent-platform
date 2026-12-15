#!/usr/bin/env python3
"""通过 ecology10 插件初始化/刷新平台用户（幂等，可重复跑）。

走插件 OpenAPI：``acquire_access_token`` 换 token → 分页 ``UserService.queryEmployee``
（``needAccountInfo=true`` 拿 loginid）→ 按登录名对账写入 ``ai_agent_users``，
部门挂靠 ``e10_<部门ID>``（与 ``init_departments_from_e10.py`` 同口径）。

对账口径：
- 登录名优先 ``loginid``，否则 ``account``；都空则跳过；
- 新增：E10 有、本地无 → ``AuthService.generate_api_key`` 建号（role=user）；
- 更新：real_name / email / remark / extra_data 变化就刷新；不改密码、不改系统角色；
- 部门：来源 ``department`` → 本地 ``e10_<id>``；找不到只跳过挂靠，账号仍同步；
- 保护：``admin`` 与本地 ``role=admin`` 一律跳过（避免覆盖超管）；
- 默认只拉在职（接口默认 normal）；不传 containUserInfo（免依赖人事档案模块）。

用法（容器内）：
  python scripts/init_users_from_e10.py
  python scripts/init_users_from_e10.py --dry-run
  python scripts/init_users_from_e10.py --page-size 100 --max-pages 2
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CODE_PREFIX = "e10_"
SYNC_REMARK = "E10同步"
USER_NAME_MAX = 50
PROTECTED_USER_NAMES = frozenset({"admin"})


def _as_dict(row: Any) -> dict[str, Any]:
    if isinstance(row, dict):
        return row
    if hasattr(row, "model_dump"):
        try:
            return row.model_dump()
        except Exception:
            pass
    out: dict[str, Any] = {}
    for key in (
        "id",
        "username",
        "loginid",
        "account",
        "loginEmail",
        "email",
        "mobile",
        "loginMobile",
        "department",
        "job_num",
        "jobNum",
        "status",
    ):
        if hasattr(row, key):
            out[key] = getattr(row, key)
    return out


def _pick_str(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _flatten(raw: list[Any]) -> list[dict[str, Any]]:
    """E10 人员行压平成 user_name/real_name/dept_code/…；无登录名的行丢弃。"""
    out: list[dict[str, Any]] = []
    for node in raw:
        row = _as_dict(node)
        login = _pick_str(row.get("loginid"), row.get("account"))
        if not login:
            continue
        if len(login) > USER_NAME_MAX:
            login = login[:USER_NAME_MAX]

        real_name = _pick_str(row.get("username"), login)
        if len(real_name) > 50:
            real_name = real_name[:50]

        email = _pick_str(row.get("loginEmail"), row.get("email"))
        dept_id = _pick_str(row.get("department"))
        employee_id = _pick_str(row.get("id"))
        job_num = _pick_str(row.get("job_num"), row.get("jobNum"))
        extra = {
            "e10_employee_id": employee_id or None,
            "e10_job_num": job_num or None,
            "e10_department_id": dept_id or None,
        }
        out.append(
            {
                "user_name": login,
                "real_name": real_name,
                "email": email or None,
                "dept_code": f"{CODE_PREFIX}{dept_id}" if dept_id else None,
                "remark": SYNC_REMARK,
                "extra_data": json.dumps(
                    {k: v for k, v in extra.items() if v}, ensure_ascii=False
                ),
            }
        )
    return out


def _page_payload(data: Any) -> tuple[list[Any], int]:
    """返回 (rows, total)。兼容 data 直接是 list 的宽放形态。"""
    if data is None:
        return [], 0
    if isinstance(data, list):
        return data, len(data)
    if isinstance(data, dict):
        rows = data.get("data") or []
        if not isinstance(rows, list):
            rows = []
        return rows, int(data.get("total") or len(rows) or 0)
    rows = getattr(data, "data", None) or []
    if not isinstance(rows, list):
        rows = []
    return rows, int(getattr(data, "total", None) or len(rows) or 0)


def _raise_on_api_error(res: Any) -> None:
    msg = getattr(res, "message", None)
    errcode = str(
        getattr(msg, "errcode", None)
        or (msg.get("errcode") if isinstance(msg, dict) else None)
        or "0"
    ).strip()
    if errcode and errcode != "0":
        errmsg = getattr(msg, "errmsg", None) or (
            msg.get("errmsg") if isinstance(msg, dict) else None
        )
        raise RuntimeError(f"E10 queryEmployee 返回错误 {errcode}：{errmsg or ''}")


async def _fetch_employees(
    token: str,
    base_url: str,
    *,
    page_size: int,
    max_pages: Optional[int],
) -> tuple[int, list[dict[str, Any]]]:
    """分页拉全量，返回 (原始行数, 去重后有效人员)。"""
    from app.plugins.ecology10.pojo.user.params.UserVo import UserVo
    from app.plugins.ecology10.service.UserService import UserService

    raw_count = 0
    skipped_no_login = 0
    items: list[dict[str, Any]] = []
    page = 1
    total: Optional[int] = None

    while True:
        if max_pages is not None and page > max_pages:
            break
        result = await UserService.queryEmployee(
            UserVo(
                accessToken=token,
                current=page,
                pageSize=page_size,
                needAccountInfo=True,
                containUserInfo=False,
                containEmployeeExtend=False,
                containUserInfoExtend=False,
            ),
            base_url,
        )
        _raise_on_api_error(result)
        rows, page_total = _page_payload(result.data)
        if total is None:
            total = page_total
        if not rows:
            break

        raw_count += len(rows)
        before = len(items)
        flat_page = _flatten(rows)
        skipped_no_login += len(rows) - len(flat_page)
        items.extend(flat_page)
        print(
            f"  第 {page} 页：原始 {len(rows)} 行，本页有效 {len(items) - before} "
            f"（累计有效 {len(items)}，跳过无登录名 {skipped_no_login}）"
        )
        if len(rows) < page_size:
            break
        if total is not None and page * page_size >= total:
            break
        page += 1

    # 同登录名去重（后写覆盖前写）
    by_name = {it["user_name"]: it for it in items}
    return raw_count, list(by_name.values())


async def main(argv: Optional[list[str]] = None) -> int:
    from sqlalchemy import select

    from app.core import database
    from app.core.orm import AsyncSessionLocal
    from app.models.department import Department
    from app.models.user import User
    from app.services.auth_service import AuthService
    from app.services.department_service import DepartmentService
    from app.services.ecology10_runtime import acquire_access_token
    from app.services.fs_share_access import invalidate_user_acl_snapshots
    from app.services.plugin_settings_service import require_runtime_config

    parser = argparse.ArgumentParser(description="从 ecology10 同步人员到本平台")
    parser.add_argument("--dry-run", action="store_true", help="只拉取并对账统计，不写库")
    parser.add_argument(
        "--page-size",
        type=int,
        default=100,
        help="queryEmployee 分页大小（最大建议 1000，默认 100）",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=None,
        help="最多拉几页（联调试跑用）；默认拉全量",
    )
    args = parser.parse_args(argv)
    page_size = max(1, min(int(args.page_size), 1000))
    dry_run = bool(args.dry_run)

    await database.init_db()
    try:
        async with AsyncSessionLocal() as db:
            cfg = await require_runtime_config(db, "ecology10")
            print(f"插件配置：{cfg.base_url}（source={cfg.source}）")

            token = await acquire_access_token(cfg)
            print("accessToken 获取成功")

            raw_count, items = await _fetch_employees(
                token,
                cfg.base_url,
                page_size=page_size,
                max_pages=args.max_pages,
            )
            print(f"E10 返回人员 {raw_count} 个，有效 {len(items)} 个")
            if dry_run:
                print("（dry-run：不会写库）")
            if not items:
                print("没有可同步的人员，结束")
                return 0

            names = [u["user_name"] for u in items]
            existing = {
                str(row.user_name): row
                for row in (
                    await db.execute(select(User).where(User.user_name.in_(names)))
                ).scalars().all()
            }
            print(f"本地已有同名账号 {len(existing)} 个")

            codes = {
                str(u.get("dept_code")).strip()
                for u in items
                if u.get("dept_code")
            }
            dept_code_to_id: dict[str, int] = {}
            if codes:
                dept_rows = await db.execute(
                    select(Department.code, Department.id).where(
                        Department.code.in_(codes)
                    )
                )
                dept_code_to_id = {
                    str(code): int(pk) for code, pk in dept_rows.all()
                }

            created = updated = unchanged = skipped_protected = failed = 0
            dept_linked = dept_skipped = 0

            for it in items:
                username = it["user_name"]
                if username.lower() in PROTECTED_USER_NAMES:
                    skipped_protected += 1
                    continue
                row = existing.get(username)
                if row is not None and str(row.role or "") == "admin":
                    skipped_protected += 1
                    continue

                raw_code = (it.get("dept_code") or "").strip()
                dept_id = dept_code_to_id.get(raw_code) if raw_code else None

                try:
                    if dry_run:
                        if row is None:
                            created += 1
                        else:
                            # dry-run 无法逐字段比对，算作「将检查更新」
                            updated += 1
                        if dept_id is not None:
                            dept_linked += 1
                        elif raw_code:
                            dept_skipped += 1
                        continue

                    user_id: Optional[int] = None
                    if row is None:
                        await AuthService.generate_api_key(
                            user_name=username,
                            real_name=it.get("real_name"),
                            role="user",
                            remark=it.get("remark") or SYNC_REMARK,
                            extra_data=it.get("extra_data"),
                            email=None,
                            db=db,
                        )
                        created_id = (
                            await db.execute(
                                select(User.id).where(User.user_name == username)
                            )
                        ).scalar()
                        user_id = int(created_id) if created_id is not None else None
                        if user_id is not None and it.get("email"):
                            normalized = AuthService.normalize_email(it["email"])
                            if normalized and not await AuthService.is_user_email_taken(
                                normalized, exclude_user_id=user_id, db=db
                            ):
                                user_row = await db.get(User, user_id)
                                if user_row is not None:
                                    user_row.email = normalized
                                    await db.commit()
                        if user_id is not None:
                            refreshed = await db.get(User, user_id)
                            if refreshed is not None:
                                existing[username] = refreshed
                        created += 1
                    else:
                        dirty = False
                        if it.get("real_name") and row.real_name != it["real_name"]:
                            row.real_name = it["real_name"]
                            dirty = True
                        if it.get("email"):
                            normalized = AuthService.normalize_email(it["email"])
                            if (
                                normalized
                                and row.email != normalized
                                and not await AuthService.is_user_email_taken(
                                    normalized,
                                    exclude_user_id=int(row.id),
                                    db=db,
                                )
                            ):
                                row.email = normalized
                                dirty = True
                        want_remark = it.get("remark") or SYNC_REMARK
                        if want_remark != (row.remark or ""):
                            row.remark = want_remark
                            dirty = True
                        if it.get("extra_data") and row.extra_data != it["extra_data"]:
                            row.extra_data = it["extra_data"]
                            dirty = True
                        await db.commit()
                        user_id = int(row.id)
                        if dirty:
                            updated += 1
                        else:
                            unchanged += 1

                    if user_id is not None and dept_id is not None:
                        await DepartmentService(db).set_user_departments(
                            int(user_id), [int(dept_id)]
                        )
                        await db.commit()
                        await invalidate_user_acl_snapshots([user_id])
                        dept_linked += 1
                    elif raw_code:
                        dept_skipped += 1
                        print(
                            f"  ⚠ {username} 部门编码 {raw_code} 本地不存在，已跳过挂靠"
                        )
                except Exception as exc:  # noqa: BLE001
                    await db.rollback()
                    failed += 1
                    print(f"  ✗ {username} 同步失败：{exc}")

            print(
                f"\n完成{'（dry-run）' if dry_run else ''}："
                f"新增 {created}、更新 {updated}、无变化 {unchanged}；"
                f"保护跳过 {skipped_protected}、失败 {failed}；"
                f"挂部门 {dept_linked}、部门未匹配 {dept_skipped}"
            )

            total_users = len((await db.scalars(select(User))).all())
            print(f"库内用户共 {total_users} 个")
            return 0 if failed == 0 else 1
    finally:
        await database.close_db()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
