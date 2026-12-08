"""命名只读 SQL 查询包：package.json + query_catalog.json。"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

PACKAGES_ROOT = Path(__file__).resolve().parent

# flowId 是字符串——费控请求 ID（10–32 位数字）或 KSC 单据编号（KSCCL 差旅报销 / KSCBX 费用报销等）
FLOW_ID_PATTERN = re.compile(
    r"^(?:[0-9]{10,32}|KSC[A-Z]{0,3}[0-9]{8,32})$", re.IGNORECASE
)


class SqlPackageError(ValueError):
    """查询包 / 入参错误（对人话）。"""


def validate_flow_id(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        raise SqlPackageError("flow_id 不能为空")
    if not FLOW_ID_PATTERN.match(text):
        raise SqlPackageError(
            "请输入真实报销请求ID或KSC单据编号"
            f"（flowId 为字符串：10–32 位数字或 KSCCL/KSCBX…），收到 {text!r}"
        )
    return text


def list_package_ids() -> list[str]:
    out: list[str] = []
    if not PACKAGES_ROOT.is_dir():
        return out
    for child in sorted(PACKAGES_ROOT.iterdir()):
        if not child.is_dir() or child.name.startswith(("_", ".")):
            continue
        if (child / "package.json").is_file():
            out.append(child.name)
    return out


@lru_cache(maxsize=32)
def load_package(package_id: str) -> dict[str, Any]:
    pid = str(package_id or "").strip()
    if not pid or "/" in pid or ".." in pid:
        raise SqlPackageError(f"非法 package：{package_id!r}")
    root = PACKAGES_ROOT / pid
    meta_path = root / "package.json"
    catalog_path = root / "query_catalog.json"
    if not meta_path.is_file():
        raise SqlPackageError(f"未知查询包：{pid}")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    catalog: dict[str, Any] = {}
    if catalog_path.is_file():
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    return {"id": pid, "root": root, "meta": meta, "catalog": catalog}


def resolve_named_sql(
    package_id: str,
    query: str,
) -> tuple[str, dict[str, Any]]:
    """返回 (base_sql, query_meta)。

    query 可为 ``travel_main`` 或 ``fee.travel_main``；bundle 查询由工具层处理。
    """
    pkg = load_package(package_id)
    catalog = pkg["catalog"]
    meta = pkg["meta"] if isinstance(pkg["meta"], dict) else {}
    q = str(query or "").strip()
    if not q:
        raise SqlPackageError("query 不能为空")

    section = "fee"
    name = q
    if "." in q:
        section, name = q.split(".", 1)
        section = section.strip()
        name = name.strip()

    if q in {"travel_claim", "claim_bundle", "__claim_bundle__"}:
        return "", {"kind": "bundle", "section": "fee"}

    section_map = catalog.get(section) if isinstance(catalog.get(section), dict) else None
    if section_map is None and isinstance(catalog.get("fee"), dict) and q in catalog["fee"]:
        section_map = catalog["fee"]
        section = "fee"
        name = q
    if not isinstance(section_map, dict) or name not in section_map:
        raise SqlPackageError(f"查询包 {package_id} 无命名查询 {query!r}")

    base_sql = str(section_map[name] or "").strip()
    if not base_sql:
        raise SqlPackageError(f"命名查询 {query!r} SQL 为空")

    default_secret = str(
        meta.get("default_secret_key")
        or catalog.get("default_secret_key")
        or ""
    ).strip()
    source_names = []
    if section == "fee":
        source_names = list(catalog.get("fee_source_names") or [])
    elif section == "ecology":
        source_names = list(catalog.get("ecology_source_names") or [])

    return base_sql, {
        "kind": "named",
        "section": section,
        "name": name,
        "default_secret_key": default_secret,
        "source_names": source_names,
        "lookup_columns": list(
            meta.get("lookup_columns")
            or ["lookup_requestid", "lookup_bill_number"]
        ),
    }


def wrap_lookup_sql(base_sql: str, *, lookup_column: str) -> str:
    col = str(lookup_column or "").strip()
    allowed = {"lookup_requestid", "lookup_bill_number"}
    if col not in allowed:
        raise SqlPackageError(f"非法筛单列 {col!r}，仅允许 {sorted(allowed)}")
    inner = base_sql.strip().rstrip(";")
    return f"SELECT * FROM ({inner}) AS named_q WHERE named_q.{col} = %s"


def pick_lookup_column(flow_id: str) -> str:
    fid = validate_flow_id(flow_id)
    if fid.upper().startswith("KSC"):
        return "lookup_bill_number"
    return "lookup_requestid"
