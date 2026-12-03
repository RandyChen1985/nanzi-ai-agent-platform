#!/usr/bin/env python3
"""本地联调配置：Mozi 费控凭据 → nanzi env/Secrets；确保 Agent/来源；轮换 Bearer。

明文密钥只写到 /tmp（不入库、不进 git）。勿把本脚本输出贴进工单。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import sys
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
MOZI = Path("/Users/xieyue/Documents/claude/mozi")
BEARER_OUT = Path("/tmp/nanzi-travel-expense-bearer.txt")
SECRET_KEY = "fee-control-mysql-readonly"
ECOLOGY_SECRET_KEY = "ecology-mysql-readonly"


def _load_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v
    return out


def _upsert_env_keys(path: Path, updates: dict[str, str]) -> None:
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    keys = set(updates)
    new_lines: list[str] = []
    seen: set[str] = set()
    for line in lines:
        raw = line.strip()
        if raw and not raw.startswith("#") and "=" in raw:
            k = raw.split("=", 1)[0].strip()
            if k in keys:
                new_lines.append(f"{k}={updates[k]}")
                seen.add(k)
                continue
        new_lines.append(line)
    missing = [k for k in updates if k not in seen]
    if missing:
        new_lines.append("")
        new_lines.append("# 差旅报销费控只读（Mozi「费控系统数据查询」，scripts/configure_travel_expense_local.py）")
        for k in missing:
            new_lines.append(f"{k}={updates[k]}")
    path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def _mozi_decrypt_conn(connection: object, *, storage_key: str) -> dict[str, object]:
    from cryptography.fernet import Fernet

    if isinstance(connection, str):
        connection = json.loads(connection)
    cipher = Fernet(storage_key.encode())
    prefix = "enc:v1:"

    def _dec(val: object) -> str:
        text = str(val or "")
        if text.startswith(prefix):
            return cipher.decrypt(text[len(prefix) :].encode()).decode()
        return text

    raw = dict(connection or {})
    host = str(raw.get("host") or "").strip()
    port = int(raw.get("port") or 3306)
    user = str(raw.get("username") or raw.get("user") or "").strip()
    password = _dec(raw.get("password"))
    database = str(raw.get("database") or "").strip()
    if not host or not user or not password:
        raise SystemExit("Mozi mysql_readonly 源缺 host/user/password")
    return {
        "host": host,
        "port": port,
        "username": user,
        "password": password,
        "database": database,
    }


def _fetch_mozi_mysql_conn(
    preferred_names: list[str],
    *,
    label: str,
) -> dict[str, object]:
    # 防止先前调试把 Mozi backend 塞进 sys.path，污染 import
    mozi_backend = str(MOZI / "backend")
    sys.path[:] = [p for p in sys.path if p.rstrip("/") != mozi_backend.rstrip("/")]

    mozi_env = _load_env_file(MOZI / ".env.stage")
    db_url = mozi_env.get("DATABASE_URL") or ""
    if not db_url:
        raise SystemExit("Mozi .env.stage 无 DATABASE_URL")
    storage_key = (mozi_env.get("STORAGE_SECRET_KEY") or "").strip()
    if not storage_key:
        raise SystemExit("Mozi .env.stage 无 STORAGE_SECRET_KEY，无法解密密码")

    sync_url = re.sub(r"^postgresql\+asyncpg://", "postgresql://", db_url)
    parsed = urlparse(sync_url)
    import psycopg

    order_sql = " ".join(
        f"WHEN %s THEN {i}" for i in range(len(preferred_names))
    )
    with psycopg.connect(
        host=parsed.hostname,
        port=parsed.port or 5432,
        user=parsed.username,
        password=parsed.password,
        dbname=(parsed.path or "/").lstrip("/") or "postgres",
    ) as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT name, connection
                FROM external_sources
                WHERE adapter_type = 'mysql_readonly'
                  AND status = 'active'
                  AND name = ANY(%s)
                ORDER BY CASE name
                  {order_sql}
                  ELSE {len(preferred_names)} END
                LIMIT 1
                """,
                (preferred_names, *preferred_names),
            )
            row = cur.fetchone()
    if not row:
        raise SystemExit(f"Mozi stage 未找到 {label} mysql_readonly 源：{preferred_names}")
    name, connection = row[0], row[1]
    out = _mozi_decrypt_conn(connection, storage_key=storage_key)
    print(
        f"Mozi {label} source={name!r} host={out['host']} port={out['port']} "
        f"user={out['username']} db={out['database'] or '(empty)'}"
    )
    return out


def _fetch_mozi_fee_conn() -> dict[str, object]:
    return _fetch_mozi_mysql_conn(
        ["费控系统数据查询", "费控测试库-8913"],
        label="fee",
    )


def _fetch_mozi_ecology_conn() -> dict[str, object] | None:
    try:
        conn = _fetch_mozi_mysql_conn(
            ["商旅订单只读库", "pulsar正式库"],
            label="ecology",
        )
    except SystemExit as exc:
        print(f"skip ecology: {exc}")
        return None
    # Mozi 源常不写 library；本机实测火车表在 ecology1207
    if not str(conn.get("database") or "").strip():
        conn["database"] = "ecology1207"
        print("ecology database defaulted to ecology1207")
    return conn


async def _upsert_system_mysql_secret(
    session,
    *,
    secret_key: str,
    name: str,
    conn: dict[str, object],
    remark: str,
) -> None:
    from sqlalchemy import select
    from app.models.secret import UserSecret
    from app.services.secrets.center import (
        SCOPE_SYSTEM,
        VALUE_FORMAT_JSON,
        create_secret,
        rotate_secret,
    )
    from app.services.secrets.policy import SCENE_AGENT, SCENE_API_TOOL

    value_obj = {
        "host": conn["host"],
        "port": int(conn["port"]),
        "username": conn["username"],
        "password": conn["password"],
        "database": conn.get("database") or "",
        "charset": "utf8mb4",
    }
    value_json = json.dumps(value_obj, ensure_ascii=False)
    existing = (
        await session.execute(
            select(UserSecret).where(
                UserSecret.owner_scope == SCOPE_SYSTEM,
                UserSecret.owner_id == "",
                UserSecret.secret_key == secret_key,
            )
        )
    ).scalars().first()
    from app.services.secrets.center import grant_secret
    from app.services.secrets.policy import GRANTEE_ALL

    secret_id: str
    if existing is None:
        created = await create_secret(
            session,
            owner_scope=SCOPE_SYSTEM,
            owner_id="",
            secret_key=secret_key,
            name=name,
            value=value_json,
            value_format=VALUE_FORMAT_JSON,
            value_template="mysql",
            value_secret_fields=["password"],
            allowed_scenarios=[SCENE_AGENT, SCENE_API_TOOL],
            category="数据获取",
            remark=remark,
            created_by="configure_travel_expense_local",
        )
        secret_id = str(getattr(created, "id", None) or created)
        print(f"created system secret key={secret_key}")
    else:
        await rotate_secret(
            session,
            secret_id=str(existing.id),
            new_value=value_json,
            rotated_by="configure_travel_expense_local",
            actor_is_admin=True,
            value_format=VALUE_FORMAT_JSON,
            value_template="mysql",
            value_secret_fields=["password"],
        )
        secret_id = str(existing.id)
        print(f"rotated system secret key={secret_key}")

    # 系统费控/商旅凭据：全体可用，否则 Agent 取数只能落 env 兜底（daemon 常漏 FEE_*）
    try:
        await grant_secret(
            session,
            secret_id=secret_id,
            grantee_type=GRANTEE_ALL,
            grantee_id="",
            granted_by="configure_travel_expense_local",
        )
        print(f"granted grantee=all for key={secret_key}")
    except Exception as exc:  # noqa: BLE001 — 已存在则视为已就绪
        if "已存在" in str(exc):
            print(f"grant already present for key={secret_key}")
        else:
            raise


async def _configure_nanzi(
    fee: dict[str, object],
    ecology: dict[str, object] | None = None,
) -> None:
    # 清污染
    os.environ.pop("ALLOWED_ORIGINS", None)
    for k, v in _load_env_file(ROOT / ".env").items():
        os.environ[k] = v
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    import app.core.config as cfg

    cfg.get_settings.cache_clear()
    cfg.settings = cfg.get_settings()

    from sqlalchemy import select, text
    from app.core.orm import AsyncSessionLocal, engine
    from app.services.approval import travel_expense_events as tee
    from app.services.events.ingest_service import build_encrypted_secret_ref
    from app.services.secrets import center as secret_center
    from app.services.secrets.center import (
        SCOPE_SYSTEM,
        VALUE_FORMAT_JSON,
        create_secret,
        rotate_secret,
    )
    from app.services.secrets.policy import SCENE_AGENT, SCENE_API_TOOL
    from app.models.secret import UserSecret
    from app.models.event_ingress import EventSource

    env_updates = {
        "FEE_CONTROL_MYSQL_HOST": str(fee["host"]),
        "FEE_CONTROL_MYSQL_PORT": str(fee["port"]),
        "FEE_CONTROL_MYSQL_USER": str(fee["username"]),
        "FEE_CONTROL_MYSQL_PASSWORD": str(fee["password"]),
        "FEE_CONTROL_MYSQL_DATABASE": str(fee.get("database") or ""),
        "TRAVEL_EXPENSE_REVIEW_AGENT_ID": "sys-agent-travel-expense-review",
    }
    if ecology:
        env_updates.update(
            {
                "ECOLOGY_MYSQL_HOST": str(ecology["host"]),
                "ECOLOGY_MYSQL_PORT": str(ecology["port"]),
                "ECOLOGY_MYSQL_USER": str(ecology["username"]),
                "ECOLOGY_MYSQL_PASSWORD": str(ecology["password"]),
                "ECOLOGY_MYSQL_DATABASE": str(ecology.get("database") or ""),
            }
        )
    # 1) .env 权威联调回退
    _upsert_env_keys(ROOT / ".env", env_updates)
    print("updated .env FEE_CONTROL_MYSQL_* (+ ECOLOGY_MYSQL_* if any; password not printed)")

    async with AsyncSessionLocal() as session:
        # 2) Secrets 中心系统凭据
        await _upsert_system_mysql_secret(
            session,
            secret_key=SECRET_KEY,
            name="费控系统数据查询（只读）",
            conn=fee,
            remark="对齐 Mozi「费控系统数据查询」；差旅报销命名 SQL",
        )
        if ecology:
            await _upsert_system_mysql_secret(
                session,
                secret_key=ECOLOGY_SECRET_KEY,
                name="商旅订单只读库",
                conn=ecology,
                remark="对齐 Mozi「商旅订单只读库」；B04 火车查重",
            )

        # 3) Agent + 来源/路由
        await tee.ensure_travel_expense_source_and_route(session, owner_user_id=1)
        source = (
            await session.execute(
                select(EventSource).where(
                    EventSource.source_key == tee.TRAVEL_EXPENSE_SOURCE_KEY
                )
            )
        ).scalars().first()
        if source is None:
            raise SystemExit("ensure source failed")

        plaintext = secrets.token_urlsafe(32)
        source.secret_ref = build_encrypted_secret_ref(plaintext)
        if getattr(source, "ip_policy_json", None) in (None, [], {}):
            source.ip_policy_json = [{"action": "allow", "pattern": "0.0.0.0"}]
        await session.commit()

        BEARER_OUT.write_text(
            plaintext + "\n",
            encoding="utf-8",
        )
        os.chmod(BEARER_OUT, 0o600)
        print(f"rotated source secret → {BEARER_OUT} (chmod 600)")
        print(f"source_id={source.id} source_key={source.source_key}")

    # 冒烟：费控主表是否能查到样例 flowId
    import aiomysql

    db_name = str(fee.get("database") or "").strip() or None
    pool_kwargs: dict = {
        "host": str(fee["host"]),
        "port": int(fee["port"]),
        "user": str(fee["username"]),
        "password": str(fee["password"]),
        "minsize": 1,
        "maxsize": 1,
        "autocommit": True,
    }
    if db_name:
        pool_kwargs["db"] = db_name
    pool = await aiomysql.create_pool(**pool_kwargs)
    try:
        async with pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT COUNT(1) FROM e10_core_business.ft_clbxlcbd "
                    "WHERE TENANT_KEY=%s AND DELETE_TYPE=0 AND FORM_DATA_ID=%s",
                    ("tw4olkx1hw", "1333564294337576960"),
                )
                n = (await cur.fetchone())[0]
                print(f"fee DB smoke sample flowId rows={n}")
    finally:
        pool.close()
        await pool.wait_closed()

    await engine.dispose()


def main() -> None:
    # 必须先于任何 app.* import
    root = str(ROOT.resolve())
    if root not in sys.path:
        sys.path.insert(0, root)
    os.chdir(root)
    fee = _fetch_mozi_fee_conn()
    ecology = _fetch_mozi_ecology_conn()
    asyncio.run(_configure_nanzi(fee, ecology))
    print("OK — next: restart ./dev.sh then trial-runs items")


if __name__ == "__main__":
    main()
