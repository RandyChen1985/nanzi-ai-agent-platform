from __future__ import annotations

import calendar
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytz
import sqlglot
from sqlglot import exp as sg_exp

from app.services.sql_dialect import to_sqlglot_dialect

_WEEKDAYS_CN = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
TIME_RANGE_GATE_PREFIX = "[TIME_RANGE_GATE]"

DateInterval = tuple[date | None, date | None]
DateIntervalSet = tuple[DateInterval, ...]
_ANY_DATE: DateIntervalSet = ((None, None),)


@lru_cache(maxsize=1)
def get_default_timezone() -> str:
    """Return business timezone for ChatBI anchors.

    Preference: platform timezone cache → TZ/PLATFORM_TIMEZONE env → host → Asia/Shanghai.
    """
    try:
        from app.services.platform_timezone import get_cached_platform_timezone

        cached = get_cached_platform_timezone()
        if cached:
            return cached
    except Exception:
        pass

    tz_env = (os.environ.get("PLATFORM_TIMEZONE") or os.environ.get("TZ") or "").strip()
    if tz_env:
        candidate = tz_env.lstrip(":")
        if candidate:
            try:
                ZoneInfo(candidate)
                return candidate
            except ZoneInfoNotFoundError:
                pass

    local_tz = datetime.now().astimezone().tzinfo
    if local_tz is not None:
        key = getattr(local_tz, "key", None)
        if isinstance(key, str) and key:
            return key

    from_localtime = _timezone_from_localtime_link()
    if from_localtime:
        return from_localtime

    return "Asia/Shanghai"


def _timezone_from_localtime_link() -> str | None:
    """Resolve IANA timezone from /etc/localtime symlink (macOS/Linux)."""
    link = Path("/etc/localtime")
    if not link.exists():
        return None
    try:
        target = link.resolve(strict=False)
    except OSError:
        return None
    parts = target.parts
    if "zoneinfo" not in parts:
        return None
    idx = parts.index("zoneinfo")
    name = "/".join(parts[idx + 1 :])
    if not name:
        return None
    try:
        ZoneInfo(name)
    except ZoneInfoNotFoundError:
        return None
    return name


def _coalesce_timezone(timezone: str | None) -> str:
    return timezone or get_default_timezone()


def _resolve_now(timezone: str, now: datetime | None) -> datetime:
    tz = pytz.timezone(timezone)
    if now is None:
        return datetime.now(tz)
    if now.tzinfo is None:
        return tz.localize(now)
    return now.astimezone(tz)


def _month_start(day: date) -> date:
    return day.replace(day=1)


def _next_month_start(day: date) -> date:
    if day.month == 12:
        return day.replace(year=day.year + 1, month=1, day=1)
    return day.replace(month=day.month + 1, day=1)


def build_data_query_time_anchor_block(
    timezone: str | None = None,
    now: datetime | None = None,
) -> str:
    """Build a deterministic time anchor block for agents that need calendar grounding."""
    tz_name = _coalesce_timezone(timezone)
    resolved = _resolve_now(tz_name, now)
    today = resolved.date()
    weekday_str = _WEEKDAYS_CN[today.weekday()]
    now_str = resolved.strftime(f"%Y-%m-%d %H:%M:%S {weekday_str}")

    cal = _anchor_calendar(tz_name, now)
    yesterday = cal["yesterday"]
    week_start = cal["week_start"]
    last_week_start = cal["last_week_start"]
    last_week_end = cal["last_week_end"]
    month_start = cal["month_start"]
    month_end = cal["month_end"]
    last_month_start = cal["last_month_start"]
    last_month_end = cal["last_month_end"]
    year_start = cal["year_start"]
    last_year_start = cal["last_year_start"]
    last_year_end = cal["last_year_end"]

    rolling_lines = []
    for days in (7, 14, 30):
        start = today - timedelta(days=days - 1)
        rolling_lines.append(
            f"- 近{days}天/最近{days}天（含今天）：{start.isoformat()} 至 {today.isoformat()}"
        )

    return (
        "[当前时间锚点]\n"
        f"- 基准时区：{tz_name}\n"
        f"- 当前时刻：{now_str}\n"
        f"- 今天：{today.isoformat()}\n"
        f"- 明天：{cal['tomorrow'].isoformat()}\n"
        f"- 后天：{cal['day_after_tomorrow'].isoformat()}\n"
        f"- 昨天：{yesterday.isoformat()}\n"
        f"- 本周（周一至今天）：{week_start.isoformat()} 至 {today.isoformat()}\n"
        f"- 上周（周一至周日）：{last_week_start.isoformat()} 至 {last_week_end.isoformat()}\n"
        f"- 下周（周一至周日）：{cal['next_week_start'].isoformat()} 至 {cal['next_week_end'].isoformat()}\n"
        + "\n".join(rolling_lines)
        + "\n"
        f"- 本月/当月（月初至今天）：{month_start.isoformat()} 至 {today.isoformat()}\n"
        f"- 本月完整自然月：{month_start.isoformat()} 至 {month_end.isoformat()}\n"
        f"- 上月：{last_month_start.isoformat()} 至 {last_month_end.isoformat()}\n"
        f"- 今年（年初至今天）：{year_start.isoformat()} 至 {today.isoformat()}\n"
        f"- 去年：{last_year_start.isoformat()} 至 {last_year_end.isoformat()}\n"
        "\n"
        "【相对时间使用规则】【相对时间 SQL 规则】\n"
        "1. 用户问题含相对时间时，必须使用以上锚点换算为具体 YYYY-MM-DD 起止日（含 API/SQL/MCP 参数），禁止臆测年份或月份。\n"
        "2. 「本月/当月」默认按「月初至今（含今天）」；若用户明确要求整月，使用「本月完整自然月」起止日。\n"
        "3. 本锚点已提供当前精确时刻与常用相对日期，优先直接引用，无需再调用 get_current_time / resolve_relative_dates"
        "（即使其他提示步骤要求先获取当前时间，也视为已由本锚点满足）；"
        "仅在需查询其他时区或锚点未覆盖的日期换算时最多各调用 1 次，禁止重复取时。\n"
        "4. ChatBI 执行 SQL 时，WHERE 须写出具体日期字面量，不得只写「本月」等模糊词。"
    )


@dataclass(frozen=True)
class RelativeTimeExpectation:
    """用户相对时间表述对应的期望日期区间。"""

    label: str
    start: date
    end: date


@dataclass(frozen=True)
class TimeRangeGateResult:
    """一次时间范围门禁的结构化结果。"""

    blocked: bool = False
    reason: str = ""
    expectations: tuple[RelativeTimeExpectation, ...] = ()
    actual_intervals: DateIntervalSet = ()
    evidence: tuple[str, ...] = ()
    used_fallback: bool = False


_EXPLICIT_ABSOLUTE_TIME_PATTERNS = (
    re.compile(r"\d{4}\s*年\s*\d{1,2}\s*月"),  # 2025年5月
    re.compile(r"\d{4}[-/年]\d{1,2}[-/月]\d{1,2}"),  # 2025-05-01 / 2025/5/1
    re.compile(r"\d{4}-\d{2}-\d{2}"),  # ISO 日期
)

_RELATIVE_TIME_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"最近\s*(\d+)\s*(?:天|日)"), "recent_days"),
    (re.compile(r"(?:近|过去)\s*(\d+)\s*(?:天|日)"), "near_days"),
    (re.compile(r"(?:今天|当日)"), "today"),
    (re.compile(r"(?:明天|明日)"), "tomorrow"),
    (re.compile(r"后天"), "day_after_tomorrow"),
    (re.compile(r"大后天"), "day_after_after_tomorrow"),
    (re.compile(r"昨天"), "yesterday"),
    (re.compile(r"前天"), "day_before_yesterday"),
    (re.compile(r"(?:上周|上星期)"), "last_week"),
    (re.compile(r"(?:本周|这周|本星期)"), "this_week"),
    (re.compile(r"(?:下周|下星期)"), "next_week"),
    (re.compile(r"(?:上月|上个月|上個月)"), "last_month"),
    (re.compile(r"(?:本月|当月|这个月)"), "this_month"),
    (re.compile(r"去年"), "last_year"),
    (re.compile(r"今年"), "this_year"),
)

# 用于判断用户是否提及相对时间（注入时间锚点、与绝对日期并存时仍识别相对词）
_RELATIVE_TIME_LANGUAGE = re.compile(
    r"(?:"
    r"今天|当日|昨天|前天|明天|明日|后天|大后天|"
    r"本周|这周|本星期|上周|上星期|下周|下星期|"
    r"本月|当月|这个月|上月|上个月|"
    r"今年|去年|"
    r"最近|近\s*\d+|过去\s*\d+|\d+\s*(?:天|日)(?!前)|"
    r"周[一二三四五六日天]|星期[一二三四五六日天]"
    r")"
)

_WEEKDAY_CN_TO_INDEX = {
    "一": 0,
    "二": 1,
    "三": 2,
    "四": 3,
    "五": 4,
    "六": 5,
    "日": 6,
    "天": 6,
}

_THIS_OR_NEXT_WEEKDAY = re.compile(
    r"(?P<prefix>本|这|下)(?:周|星期)(?P<wd>[一二三四五六日天])"
)

_SQL_DATE_LITERAL_PATTERNS = (
    re.compile(r"DATE\s+'(\d{4})-(\d{2})-(\d{2})'", re.IGNORECASE),
    re.compile(r"TO_DATE\s*\(\s*'(\d{4})-(\d{2})-(\d{2})'", re.IGNORECASE),
    re.compile(r"TO_DATE\s*\(\s*'(\d{4})/(\d{2})/(\d{2})'", re.IGNORECASE),
    re.compile(r"'(\d{4})-(\d{2})-(\d{2})'"),
    re.compile(r"'(\d{4})/(\d{2})/(\d{2})'"),
)


def has_explicit_absolute_time(text: str) -> bool:
    """用户问题是否已给出明确绝对年月日（此时不做相对时间门禁）。"""
    q = str(text or "").strip()
    if not q:
        return False
    return any(pattern.search(q) for pattern in _EXPLICIT_ABSOLUTE_TIME_PATTERNS)


def _anchor_calendar(
    timezone: str | None = None,
    now: datetime | None = None,
) -> dict[str, date]:
    tz_name = _coalesce_timezone(timezone)
    resolved = _resolve_now(tz_name, now)
    today = resolved.date()
    yesterday = today - timedelta(days=1)
    week_start = today - timedelta(days=today.weekday())
    last_week_end = week_start - timedelta(days=1)
    last_week_start = last_week_end - timedelta(days=6)
    month_start = _month_start(today)
    month_end = _next_month_start(today) - timedelta(days=1)
    last_month_end = month_start - timedelta(days=1)
    last_month_start = _month_start(last_month_end)
    year_start = today.replace(month=1, day=1)
    last_year_start = today.replace(year=today.year - 1, month=1, day=1)
    last_year_end = today.replace(year=today.year - 1, month=12, day=31)
    next_week_start = week_start + timedelta(days=7)
    next_week_end = next_week_start + timedelta(days=6)
    return {
        "today": today,
        "yesterday": yesterday,
        "day_before_yesterday": today - timedelta(days=2),
        "tomorrow": today + timedelta(days=1),
        "day_after_tomorrow": today + timedelta(days=2),
        "day_after_after_tomorrow": today + timedelta(days=3),
        "week_start": week_start,
        "last_week_start": last_week_start,
        "last_week_end": last_week_end,
        "next_week_start": next_week_start,
        "next_week_end": next_week_end,
        "month_start": month_start,
        "month_end": month_end,
        "last_month_start": last_month_start,
        "last_month_end": last_month_end,
        "year_start": year_start,
        "last_year_start": last_year_start,
        "last_year_end": last_year_end,
    }


def _weekday_on_or_after(anchor: date, weekday_index: int) -> date:
    """Return the first date on or after ``anchor`` with the given weekday (Mon=0)."""
    delta = (weekday_index - anchor.weekday()) % 7
    return anchor + timedelta(days=delta)


def _resolve_this_or_next_weekday(
    text: str,
    *,
    timezone: str | None = None,
    now: datetime | None = None,
) -> RelativeTimeExpectation | None:
    match = _THIS_OR_NEXT_WEEKDAY.search(str(text or ""))
    if not match:
        return None
    wd_char = match.group("wd")
    weekday_index = _WEEKDAY_CN_TO_INDEX.get(wd_char)
    if weekday_index is None:
        return None
    cal = _anchor_calendar(timezone, now)
    prefix = match.group("prefix")
    if prefix in {"本", "这"}:
        target = _weekday_on_or_after(cal["week_start"], weekday_index)
        return RelativeTimeExpectation(label=f"本{wd_char}", start=target, end=target)
    target = _weekday_on_or_after(cal["next_week_start"], weekday_index)
    return RelativeTimeExpectation(label=f"下{wd_char}", start=target, end=target)


def mentions_relative_time_language(text: str) -> bool:
    """用户文本是否包含相对时间表述（用于按需注入时间锚点）。"""
    q = str(text or "").strip()
    if not q:
        return False
    return bool(_RELATIVE_TIME_LANGUAGE.search(q))


# 与【当前时间锚点】功能重叠的取时工具名集合。
# 注意：锚点已注入时不再从本轮 tools 硬移除这些工具——业务自定义提示词或历史轮次可能
# 仍驱动模型调用 get_current_time，硬移除会触发 ToolGuard ghost tool 报红并白耗一轮
# LLM 推理，且跨轮次 tools 列表抖动不利于 Prompt Cache；重复取时由提示词引导跳过 +
# ToolLoopDetector（_TIME_ANCHOR_REPEAT_THRESHOLD = 2）兜底熔断。
TIME_QUERY_TOOL_NAMES = frozenset({"get_current_time", "resolve_relative_dates"})


def system_prompt_has_time_anchor(system_content: str | None) -> bool:
    return "[当前时间锚点]" in str(system_content or "")


def filter_redundant_time_tools(tools: list, system_content: str | None) -> list:
    """历史兼容入口：不再因已注入时间锚点而硬移除取时工具。

    保留函数签名避免外部调用方 ImportError；防重复取时由锚点提示词引导跳过与
    ``ToolLoopDetector``（单轮 2 次熔断）共同保证。
    """
    _ = system_content
    return list(tools or [])


def should_attach_time_anchor_block(user_question: str | None) -> bool:
    """是否在 system prompt 中附加【当前时间锚点】（泛化规则，非场景硬编码）。"""
    q = str(text or "").strip() if (text := user_question) else ""
    if not q:
        return False
    if mentions_relative_time_language(q):
        return True
    return resolve_relative_time_expectation(q) is not None


def append_time_anchor_for_user_question(
    system_content: str,
    user_question: str | None,
    *,
    timezone: str | None = None,
    now: datetime | None = None,
    prepend: bool = True,
) -> str:
    """在需要时将时间锚点块加入 system prompt（已含锚点时跳过）。

    ``prepend=True`` 保持传统行为——时间锚点块置于最前；
    ``prepend=False`` 将时间锚点块追加到末尾，供 prompt-cache 稳定前缀布局
    （enabled 桶）使用，避免动态锚点切断稳定前缀。
    """
    base = str(system_content or "")
    if not should_attach_time_anchor_block(user_question):
        return base
    if "[当前时间锚点]" in base:
        return base
    block = build_data_query_time_anchor_block(timezone=timezone, now=now)
    extra = ""
    expectation = resolve_relative_time_expectation(
        str(user_question or ""),
        timezone=timezone,
        now=now,
    )
    if expectation is None:
        expectation = _resolve_this_or_next_weekday(
            str(user_question or ""),
            timezone=timezone,
            now=now,
        )
    if expectation is not None:
        extra = (
            f"\n【本轮问题时间解读】「{expectation.label}」"
            f"→ {expectation.start.isoformat()} 至 {expectation.end.isoformat()}\n"
        )
    anchor_body = f"{block}{extra}"
    if prepend:
        return f"{anchor_body}\n\n{base}"
    return f"{base}\n\n{anchor_body}".strip("\n")


def _expectation_for_relative_match(
    kind: str,
    match: re.Match[str],
    cal: dict[str, date],
) -> RelativeTimeExpectation | None:
    if kind in {"recent_days", "near_days"}:
        days = max(int(match.group(1)), 1)
        start = cal["today"] - timedelta(days=days - 1)
        label = f"近{days}天" if kind == "near_days" else f"最近{days}天"
        return RelativeTimeExpectation(label=label, start=start, end=cal["today"])
    if kind == "today":
        return RelativeTimeExpectation(label="今天", start=cal["today"], end=cal["today"])
    if kind == "tomorrow":
        day = cal["tomorrow"]
        return RelativeTimeExpectation(label="明天", start=day, end=day)
    if kind == "day_after_tomorrow":
        day = cal["day_after_tomorrow"]
        return RelativeTimeExpectation(label="后天", start=day, end=day)
    if kind == "day_after_after_tomorrow":
        day = cal["day_after_after_tomorrow"]
        return RelativeTimeExpectation(label="大后天", start=day, end=day)
    if kind == "yesterday":
        return RelativeTimeExpectation(label="昨天", start=cal["yesterday"], end=cal["yesterday"])
    if kind == "day_before_yesterday":
        day = cal["day_before_yesterday"]
        return RelativeTimeExpectation(label="前天", start=day, end=day)
    if kind == "last_week":
        return RelativeTimeExpectation(
            label="上周",
            start=cal["last_week_start"],
            end=cal["last_week_end"],
        )
    if kind == "this_week":
        return RelativeTimeExpectation(
            label="本周",
            start=cal["week_start"],
            end=cal["today"],
        )
    if kind == "next_week":
        return RelativeTimeExpectation(
            label="下周",
            start=cal["next_week_start"],
            end=cal["next_week_end"],
        )
    if kind == "last_month":
        return RelativeTimeExpectation(
            label="上月",
            start=cal["last_month_start"],
            end=cal["last_month_end"],
        )
    if kind == "this_month":
        return RelativeTimeExpectation(
            label="本月",
            start=cal["month_start"],
            end=cal["today"],
        )
    if kind == "last_year":
        return RelativeTimeExpectation(
            label="去年",
            start=cal["last_year_start"],
            end=cal["last_year_end"],
        )
    if kind == "this_year":
        return RelativeTimeExpectation(
            label="今年",
            start=cal["year_start"],
            end=cal["today"],
        )
    return None


def resolve_relative_time_expectations(
    user_question: str,
    *,
    timezone: str | None = None,
    now: datetime | None = None,
) -> list[RelativeTimeExpectation]:
    """解析问题中所有不重叠的相对时间区间，按出现位置排序并去重。"""
    q = str(user_question or "").strip()
    if not q:
        return []
    if has_explicit_absolute_time(q) and not mentions_relative_time_language(q):
        return []

    cal = _anchor_calendar(timezone, now)
    candidates: list[tuple[int, int, int, RelativeTimeExpectation]] = []
    for order, (pattern, kind) in enumerate(_RELATIVE_TIME_RULES):
        for match in pattern.finditer(q):
            expectation = _expectation_for_relative_match(kind, match, cal)
            if expectation is not None:
                candidates.append((match.start(), match.end(), order, expectation))
    for match in _THIS_OR_NEXT_WEEKDAY.finditer(q):
        wd_char = match.group("wd")
        weekday_index = _WEEKDAY_CN_TO_INDEX.get(wd_char)
        if weekday_index is None:
            continue
        prefix = match.group("prefix")
        anchor = cal["week_start"] if prefix in {"本", "这"} else cal["next_week_start"]
        target = _weekday_on_or_after(anchor, weekday_index)
        expectation = RelativeTimeExpectation(
            label=f"{prefix}{wd_char}",
            start=target,
            end=target,
        )
        candidates.append((match.start(), match.end(), len(_RELATIVE_TIME_RULES), expectation))

    # 同一位置优先最长候选（例如「大后天」不能被「后天」抢占）。
    candidates.sort(key=lambda item: (item[0], -(item[1] - item[0]), item[2]))
    selected: list[RelativeTimeExpectation] = []
    seen: set[tuple[str, date, date]] = set()
    last_end = -1
    for start, end, _, expectation in candidates:
        if start < last_end:
            continue
        last_end = end
        key = (expectation.label, expectation.start, expectation.end)
        if key in seen:
            continue
        seen.add(key)
        selected.append(expectation)
    return selected


def resolve_relative_time_expectation(
    user_question: str,
    *,
    timezone: str | None = None,
    now: datetime | None = None,
) -> RelativeTimeExpectation | None:
    """从用户问题解析最主要的相对时间期望区间；无相对词或仅有绝对日期时返回 None。"""
    expectations = resolve_relative_time_expectations(
        user_question,
        timezone=timezone,
        now=now,
    )
    return expectations[0] if expectations else None


def resolve_relative_date_phrases(
    phrases: list[str],
    *,
    timezone: str | None = None,
    now: datetime | None = None,
) -> list[dict[str, str]]:
    """将若干相对日期短语解析为起止日期（与 ChatBI 时间锚点同源逻辑）。"""
    results: list[dict[str, str]] = []
    for raw in phrases or []:
        phrase = str(raw or "").strip()
        if not phrase:
            continue
        exp = resolve_relative_time_expectation(phrase, timezone=timezone, now=now)
        if exp is None:
            results.append({"phrase": phrase, "status": "unresolved"})
            continue
        results.append(
            {
                "phrase": phrase,
                "status": "ok",
                "label": exp.label,
                "start": exp.start.isoformat(),
                "end": exp.end.isoformat(),
            }
        )
    return results


def extract_sql_date_literals(sql: str) -> list[date]:
    """从 SQL 文本中提取 YYYY-MM-DD / YYYY/MM/DD 字面量（忽略字符串内注释需 mask，此处用正则粗提取）。"""
    text = str(sql or "")
    if not text.strip():
        return []

    dates: list[date] = []
    seen: set[date] = set()
    for pattern in _SQL_DATE_LITERAL_PATTERNS:
        for match in pattern.finditer(text):
            try:
                parsed = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
            except ValueError:
                continue
            if parsed not in seen:
                seen.add(parsed)
                dates.append(parsed)
    return dates


@dataclass(frozen=True)
class _SqlDateValue:
    """SQL 日期求值结果。

    - ``day`` / ``end_day``：单日值 ``end_day`` 为空；月粒度（``YYYY-MM``）覆盖整月首尾两天。
    - ``has_time_part``：字面量或表达式带时间部分（哪怕是 ``00:00:00``，``>`` 仍覆盖当天）。
    - ``has_nonzero_time``：落在当天非零时刻（``<`` 仍可能落在当天，不能按整日收缩）。
    """

    day: date
    end_day: date | None = None
    has_time_part: bool = False
    has_nonzero_time: bool = False

    @property
    def hi_day(self) -> date:
        return self.end_day or self.day


def _parse_sql_date_literal(raw: str) -> _SqlDateValue | None:
    """解析 SQL 日期/日期时间或 YYYY-MM 字符串，并保留时间精度标记。"""
    text = str(raw or "").strip()
    match = re.match(
        r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[ T].*)?$",
        text,
    )
    if match:
        try:
            day = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return None
        time_match = re.search(
            r"[ T](\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?",
            text,
        )
        has_time_part = bool(time_match)
        has_nonzero_time = bool(time_match) and any(int(part or 0) for part in time_match.groups())
        return _SqlDateValue(
            day=day,
            has_time_part=has_time_part,
            has_nonzero_time=has_nonzero_time,
        )
    month_match = re.match(r"^(\d{4})[-/](\d{1,2})$", text)
    if month_match:
        year = int(month_match.group(1))
        month = int(month_match.group(2))
        if 1 <= month <= 12 and 1 <= year <= 9999:
            start = date(year, month, 1)
            end = date(year, month, calendar.monthrange(year, month)[1])
            return _SqlDateValue(day=start, end_day=end)
    return None


def _max_lower_bound(a: date | None, b: date | None) -> date | None:
    if a is None:
        return b
    if b is None:
        return a
    return max(a, b)


def _min_upper_bound(a: date | None, b: date | None) -> date | None:
    if a is None:
        return b
    if b is None:
        return a
    return min(a, b)


def _normalize_intervals(intervals: Iterable[DateInterval]) -> DateIntervalSet:
    values = [
        (lo, hi)
        for lo, hi in intervals
        if lo is None or hi is None or lo <= hi
    ]
    values.sort(key=lambda pair: (pair[0] is not None, pair[0] or date.min))
    merged: list[DateInterval] = []
    for lo, hi in values:
        if not merged:
            merged.append((lo, hi))
            continue
        prev_lo, prev_hi = merged[-1]
        if prev_hi is None or lo is None or lo.toordinal() <= prev_hi.toordinal() + 1:
            if prev_hi is None or hi is None:
                merged[-1] = (prev_lo, None)
            else:
                merged[-1] = (prev_lo, max(prev_hi, hi))
        else:
            merged.append((lo, hi))
    return tuple(merged)


def _intersect_interval_sets(a: DateIntervalSet, b: DateIntervalSet) -> DateIntervalSet:
    parts: list[DateInterval] = []
    for alo, ahi in a:
        for blo, bhi in b:
            lo = _max_lower_bound(alo, blo)
            hi = _min_upper_bound(ahi, bhi)
            if lo is not None and hi is not None and lo > hi:
                continue
            parts.append((lo, hi))
    return _normalize_intervals(parts)


def _union_interval_sets(a: DateIntervalSet, b: DateIntervalSet) -> DateIntervalSet:
    return _normalize_intervals([*a, *b])


def _shift_sql_day(day: date, days: int) -> date | None:
    try:
        return date.fromordinal(day.toordinal() + days)
    except (OverflowError, ValueError):
        return None


def _add_sql_months(day: date, months: int) -> date | None:
    month_index = day.year * 12 + (day.month - 1) + months
    year, month_index = divmod(month_index, 12)
    month = month_index + 1
    if year < 1 or year > 9999:
        return None
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _shift_sql_date(day: date, amount: int, unit: str) -> date | None:
    if unit in {"DAY", "DAYS", "DD", "D"}:
        return _shift_sql_day(day, amount)
    if unit in {"WEEK", "WEEKS", "WK", "W"}:
        return _shift_sql_day(day, amount * 7)
    if unit in {"MONTH", "MONTHS", "MON", "MM"}:
        return _add_sql_months(day, amount)
    if unit in {"YEAR", "YEARS", "YYYY", "YY"}:
        return _add_sql_months(day, amount * 12)
    return None


def _eval_sql_date_amount(node: sg_exp.Expression | None) -> int | None:
    if node is None:
        return None
    if isinstance(node, sg_exp.Paren):
        return _eval_sql_date_amount(node.this)
    if isinstance(node, sg_exp.Neg):
        inner = _eval_sql_date_amount(node.this)
        return -inner if inner is not None else None
    try:
        if isinstance(node, sg_exp.Literal):
            return int(str(node.this).strip("'\""))
        return int(str(node.name).strip("'\""))
    except (TypeError, ValueError):
        return None


def _eval_sql_date_unit(node: sg_exp.Expression | None) -> str | None:
    if node is None:
        return None
    text = str(getattr(node, "name", "") or node.sql()).strip("'\"").upper()
    return text or None


def _eval_sql_date_expr(
    node: sg_exp.Expression | None,
    now_date: date,
) -> _SqlDateValue | None:
    """对 SQL 中可确定求值的日期表达式求值；含列引用/不支持表达式时返回 None。"""
    if node is None:
        return None
    if isinstance(node, sg_exp.Paren):
        return _eval_sql_date_expr(node.this, now_date)
    if isinstance(node, sg_exp.Literal):
        return _parse_sql_date_literal(node.this) if node.is_string else None
    if isinstance(node, sg_exp.Cast):
        to = node.args.get("to")
        target = str(to.sql()).upper() if to is not None and hasattr(to, "sql") else str(to or "").upper()
        if "DATE" not in target and "TIME" not in target:
            return None
        value = _eval_sql_date_expr(node.this, now_date)
        if value is None:
            return None
        if "DATE" in target and "TIME" not in target:
            return _SqlDateValue(day=value.day, end_day=value.end_day)
        return _SqlDateValue(
            day=value.day,
            end_day=value.end_day,
            has_time_part=True,
            has_nonzero_time=value.has_nonzero_time,
        )
    if isinstance(node, sg_exp.CurrentDate):
        return _SqlDateValue(day=now_date)
    if isinstance(node, sg_exp.CurrentTimestamp):
        return _SqlDateValue(day=now_date, has_time_part=True, has_nonzero_time=True)
    if isinstance(node, (sg_exp.DateAdd, sg_exp.DateSub)):
        base = _eval_sql_date_expr(node.this, now_date)
        amount_node = node.expression
        unit_node = node.args.get("unit")
        if isinstance(amount_node, sg_exp.Interval):
            unit_node = amount_node.args.get("unit") or unit_node
            amount_node = amount_node.this
        amount = _eval_sql_date_amount(amount_node)
        unit = _eval_sql_date_unit(unit_node)
        if base is None or amount is None or unit is None:
            return None
        signed_amount = amount if isinstance(node, sg_exp.DateAdd) else -amount
        shifted = _shift_sql_date(base.day, signed_amount, unit)
        return (
            _SqlDateValue(
                day=shifted,
                has_time_part=base.has_time_part,
                has_nonzero_time=base.has_nonzero_time,
            )
            if shifted is not None
            else None
        )
    if isinstance(node, sg_exp.Interval):
        return None
    if isinstance(node, (sg_exp.DateTrunc, sg_exp.TimestampTrunc)):
        base = _eval_sql_date_expr(node.this, now_date)
        unit = _eval_sql_date_unit(node.args.get("unit"))
        if base is None or unit is None:
            return None
        # DATE_TRUNC/TIMESTAMP_TRUNC 对时间戳截断到当天 00:00:00，结果仍保留 timestamp 语义
        # （has_time_part=base.has_time_part，has_nonzero_time=False）。
        if unit in {"MONTH", "MONTHS", "MON", "MM"}:
            return _SqlDateValue(day=base.day.replace(day=1), has_time_part=base.has_time_part)
        if unit in {"YEAR", "YEARS", "YYYY", "YY"}:
            return _SqlDateValue(
                day=base.day.replace(month=1, day=1),
                has_time_part=base.has_time_part,
            )
        if unit in {"DAY", "DAYS", "DD", "D"}:
            return _SqlDateValue(day=base.day, has_time_part=base.has_time_part)
        return None
    if isinstance(node, (sg_exp.Add, sg_exp.Sub)):
        base = _eval_sql_date_expr(node.this, now_date)
        interval = node.expression
        if base is None or not isinstance(interval, sg_exp.Interval):
            return None
        amount = _eval_sql_date_amount(interval.this)
        unit = _eval_sql_date_unit(interval.args.get("unit"))
        if amount is None or unit is None:
            return None
        signed_amount = amount if isinstance(node, sg_exp.Add) else -amount
        shifted = _shift_sql_date(base.day, signed_amount, unit)
        return (
            _SqlDateValue(
                day=shifted,
                has_time_part=base.has_time_part,
                has_nonzero_time=base.has_nonzero_time,
            )
            if shifted is not None
            else None
        )
    if isinstance(node, sg_exp.StrToDate):
        return _eval_sql_date_expr(node.this, now_date)
    if isinstance(node, (sg_exp.TsOrDsToDate, sg_exp.Date, sg_exp.DateStrToDate)):
        value = _eval_sql_date_expr(node.this, now_date)
        if value is None:
            return None
        return _SqlDateValue(day=value.day, end_day=value.end_day)
    if isinstance(
        node,
        (sg_exp.StrToTime, sg_exp.Timestamp, sg_exp.TimeStrToTime, sg_exp.TsOrDsToTimestamp),
    ):
        value = _eval_sql_date_expr(node.this, now_date)
        if value is None:
            return None
        return _SqlDateValue(
            day=value.day,
            end_day=value.end_day,
            has_time_part=True,
            has_nonzero_time=value.has_nonzero_time,
        )
    if isinstance(node, sg_exp.Anonymous):
        name = str(node.name or "").upper().replace("_", "")
        args = list(node.expressions or [])
        if name in {"NOW", "CURRENTTIMESTAMP", "SYSDATE"}:
            return _SqlDateValue(day=now_date, has_time_part=True, has_nonzero_time=True)
        if name in {"CURDATE", "CURRENTDATE", "TODAY"}:
            return _SqlDateValue(day=now_date)
        if name in {"TODATE", "DATE"} and args:
            value = _eval_sql_date_expr(args[0], now_date)
            if value is None:
                return None
            return _SqlDateValue(day=value.day, end_day=value.end_day)
        if name in {"TODATETIME", "TODATETIME64", "TOTIMESTAMP", "TIMESTAMP"} and args:
            value = _eval_sql_date_expr(args[0], now_date)
            if value is None:
                return None
            return _SqlDateValue(
                day=value.day,
                end_day=value.end_day,
                has_time_part=True,
                has_nonzero_time=value.has_nonzero_time,
            )
        if name == "STRTODATE" and args:
            return _eval_sql_date_expr(args[0], now_date)
        if name in {"DATEADD", "DATESUB"} and len(args) >= 2:
            base = _eval_sql_date_expr(args[0], now_date)
            amount = _eval_sql_date_amount(args[1])
            if base is None or amount is None:
                return None
            unit = _eval_sql_date_unit(args[2]) if len(args) >= 3 else "DAY"
            if unit is None:
                return None
            shifted = _shift_sql_date(
                base.day,
                amount if name == "DATEADD" else -amount,
                unit,
            )
            return (
                _SqlDateValue(
                    day=shifted,
                    has_time_part=base.has_time_part,
                    has_nonzero_time=base.has_nonzero_time,
                )
                if shifted is not None
                else None
            )
        return None
    return None


_SQL_COMPARISON_OP = {
    sg_exp.EQ: "eq",
    sg_exp.GT: "gt",
    sg_exp.GTE: "gte",
    sg_exp.LT: "lt",
    sg_exp.LTE: "lte",
}
_SQL_COMPARISON_REVERSED = {
    "eq": "eq",
    "gt": "lt",
    "gte": "lte",
    "lt": "gt",
    "lte": "gte",
}


_TIME_FORMAT_TOKEN_RE = re.compile(r"(?:%[HkhiIsSTr]|HH|MI|SS)", re.IGNORECASE)


def _format_arg_has_time(fmt_node: sg_exp.Expression | None) -> bool:
    if fmt_node is None:
        return False
    if isinstance(fmt_node, sg_exp.Literal) and fmt_node.is_string:
        return bool(_TIME_FORMAT_TOKEN_RE.search(str(fmt_node.this or "")))
    return False


def _is_pure_date_subject(expr: sg_exp.Expression) -> bool:
    """判断比较主体是否显式转成了纯 DATE 类型（如 DATE(col)、CAST(col AS DATE)、无时间格式 STR_TO_DATE）。"""
    while isinstance(expr, sg_exp.Paren) and expr.this is not None:
        expr = expr.this
    if isinstance(expr, (sg_exp.TsOrDsToDate, sg_exp.Date, sg_exp.DateStrToDate)):
        return True
    if isinstance(expr, sg_exp.StrToDate):
        return not _format_arg_has_time(expr.args.get("format"))
    if isinstance(expr, sg_exp.Cast):
        to = expr.args.get("to")
        target = str(to.sql()).upper() if to is not None and hasattr(to, "sql") else str(to or "").upper()
        return "DATE" in target and "TIME" not in target
    if isinstance(expr, sg_exp.Anonymous):
        name = str(expr.name or "").upper().replace("_", "")
        if name in {"DATE", "TODATE"}:
            return True
        if name == "STRTODATE":
            args = list(expr.expressions or [])
            return not _format_arg_has_time(args[1] if len(args) >= 2 else None)
    return False


def _date_interval_for_operator(
    op: str,
    value: _SqlDateValue,
    *,
    subject_is_pure_date: bool = False,
) -> DateIntervalSet | None:
    lo_day = value.day
    hi_day = value.hi_day
    if op == "eq":
        # 纯 DATE 主体（00:00:00）与非零时刻（如 '2026-12-22 12:00:00'）相等恒为假（空区间）。
        if subject_is_pure_date and value.has_nonzero_time:
            return ()
        return ((lo_day, hi_day),)
    if op == "gte":
        # 纯 DATE 主体 >= 非零时刻（如 DATE(dt) >= '2026-12-22 12:00:00'）不含当天，从次日开始。
        if subject_is_pure_date and value.has_nonzero_time:
            shifted = _shift_sql_day(lo_day, 1)
            return ((shifted, None),) if shifted is not None else None
        return ((lo_day, None),)
    if op == "lte":
        return ((None, hi_day),)
    if op == "gt":
        # 主体明确是纯 DATE（如 DATE(col) / STR_TO_DATE(col, '%Y-%m-%d')）时，
        # DATE 值按当日 00:00:00 参与比较，无论右值是裸日期还是带时间/CURRENT_TIMESTAMP 均不含当天，
        # 严格从次日开始；裸列无 schema 时可能是 TIMESTAMP，按当天保守处理避免误拦。
        if subject_is_pure_date:
            shifted = _shift_sql_day(hi_day, 1)
        else:
            shifted = hi_day
        return ((shifted, None),) if shifted is not None else None
    if op == "lt":
        # '< YYYY-MM-DD 00:00:00' 与 '< YYYY-MM-DD' 均不包含当天，只有非零时刻才覆盖当天。
        shifted = lo_day if value.has_nonzero_time else _shift_sql_day(lo_day, -1)
        return ((None, shifted),) if shifted is not None else None
    return None


def _collect_ambiguous_columns(expr: sg_exp.Expression) -> set[str]:
    """找出同一谓词作用域内被多个不同表别名限定的同名列，避免 JOIN 同名列错误合并；
    显式跳过 EXISTS / Subquery / Select 子树，防止子查询里的列污染外层歧义列集合。
    """
    col_tables: dict[str, set[str]] = {}
    stack: list[sg_exp.Expression] = [expr]
    while stack:
        cur = stack.pop()
        if isinstance(cur, (sg_exp.Subquery, sg_exp.Select, sg_exp.Exists)):
            continue
        if isinstance(cur, sg_exp.Column):
            name = str(cur.name or "").lower()
            table = str(cur.table or "").lower()
            if name and table:
                col_tables.setdefault(name, set()).add(table)
            continue
        for child in cur.iter_expressions():
            if isinstance(child, sg_exp.Expression):
                stack.append(child)
    return {name for name, tables in col_tables.items() if len(tables) > 1}


def _subject_key(
    expr: sg_exp.Expression,
    ambiguous_columns: set[str] | None = None,
) -> str:
    if isinstance(expr, sg_exp.Column):
        name = str(expr.name).lower()
        table = str(expr.table or "").lower()
        if table and ambiguous_columns and name in ambiguous_columns:
            return f"{table}.{name}"
        return name
    if isinstance(expr, (sg_exp.TsOrDsToDate, sg_exp.Date)):
        return _subject_key(expr.this, ambiguous_columns)
    if isinstance(expr, sg_exp.Cast):
        return _subject_key(expr.this, ambiguous_columns)
    if isinstance(expr, sg_exp.Anonymous):
        name = str(expr.name or "").upper().replace("_", "")
        args = list(expr.expressions or [])
        if name in {"DATE", "TODATE"} and args:
            return _subject_key(args[0], ambiguous_columns)
    try:
        return str(expr.sql()).lower()
    except Exception:
        return str(expr).lower()


_FALLBACK_NON_DATE_FUNC_RE = re.compile(
    r"(?:year|month|day|quarter|week|hour|minute|second|extract|datepart|datediff|timestampdiff|"
    r"dateformat|tochar|format|regexp|replace|substr|substring|concat|lower|upper|length|charlen|"
    r"trim|ltrim|rtrim|coalesce|ifnull|nullif|count|sum|avg|min|max|instr|position|left|right|split)",
    re.IGNORECASE,
)
_FALLBACK_DATE_CTOR_RE = re.compile(
    r"(?:^(?:to|parse|tryto|tryparse|strto|from|make|as|get|cast|convert|custom).*(?:date|time|dt|ts)|"
    r"^(?:date|time|timestamp|datetime)parse)",
    re.IGNORECASE,
)


def _is_fallback_date_constructor(node: sg_exp.Expression) -> bool:
    """仅允许明确具有日期/时间戳构造或解析语义的函数/Cast 节点走兜底求值，
    严格排除 YEAR/EXTRACT/DATE_FORMAT/CAST(... AS VARCHAR)/REGEXP_REPLACE 等非日期返回表达式。
    """
    if isinstance(node, (sg_exp.Cast, sg_exp.TryCast)):
        to = node.args.get("to")
        target = str(to.sql()).upper() if to is not None and hasattr(to, "sql") else str(to or "").upper()
        return "DATE" in target or "TIME" in target
    if isinstance(node, sg_exp.Anonymous):
        raw_name = str(node.name or "")
    elif isinstance(node, sg_exp.Func):
        raw_name = str(node.sql_name() or type(node).__name__)
    else:
        return False
    norm = re.sub(r"[^a-z0-9]", "", raw_name.lower())
    if not norm:
        return False
    if _FALLBACK_NON_DATE_FUNC_RE.search(norm):
        return False
    return bool(_FALLBACK_DATE_CTOR_RE.search(norm))


def _eval_fallback_date_expr(node: sg_exp.Expression | None) -> _SqlDateValue | None:
    """对未知方言日期包装函数（如 parseDateTimeBestEffort('2025-01-01') / custom_parse_dt('2025-05-01')）
    做严格安全兜底求值：
    - 节点（去括号后）必须具备日期/时间构造解析语义（拒绝 YEAR/EXTRACT/VARCHAR Cast/REGEXP_REPLACE 等）；
    - 子树不得含列引用、子查询、SELECT、EXISTS 或星号（绝不误扫子查询或列侧函数）；
    - 字符串字面量中仅解析出唯一一个日期值时才采用，多值或模糊时保守返回 None。
    """
    if node is None:
        return None
    unwrapped = node
    while isinstance(unwrapped, sg_exp.Paren) and unwrapped.this is not None:
        unwrapped = unwrapped.this
    if not _is_fallback_date_constructor(unwrapped):
        return None
    for forbidden in (sg_exp.Column, sg_exp.Select, sg_exp.Subquery, sg_exp.Exists, sg_exp.Star):
        if unwrapped.find(forbidden) is not None:
            return None
    parsed: list[_SqlDateValue] = []
    for lit in unwrapped.find_all(sg_exp.Literal):
        if not lit.is_string:
            continue
        val = _parse_sql_date_literal(lit.this)
        if val is not None:
            parsed.append(val)
    if len(parsed) != 1:
        return None
    return parsed[0]


def _subject_has_subquery(expr: sg_exp.Expression | None) -> bool:
    if expr is None:
        return False
    return any(
        expr.find(cls) is not None
        for cls in (sg_exp.Subquery, sg_exp.Select, sg_exp.Exists)
    )


def _eval_sql_date_expr_with_fallback(
    node: sg_exp.Expression | None,
    now_date: date,
    fallback_used: list[bool] | None = None,
) -> _SqlDateValue | None:
    val = _eval_sql_date_expr(node, now_date)
    if val is not None:
        return val
    fb = _eval_fallback_date_expr(node)
    if fb is not None and fallback_used is not None:
        fallback_used[0] = True
    return fb


def _atom_date_constraint(
    node: sg_exp.Expression,
    now_date: date,
    ambiguous_columns: set[str] | None = None,
    fallback_used: list[bool] | None = None,
) -> tuple[str, DateIntervalSet] | None:
    if isinstance(node, sg_exp.Between):
        if _subject_has_subquery(node.this):
            return None
        low = _eval_sql_date_expr_with_fallback(node.args.get("low"), now_date, fallback_used)
        high = _eval_sql_date_expr_with_fallback(node.args.get("high"), now_date, fallback_used)
        if low is None or high is None:
            return None
        if low.day > high.hi_day:
            return _subject_key(node.this, ambiguous_columns), ()
        return _subject_key(node.this, ambiguous_columns), _normalize_intervals([(low.day, high.hi_day)])
    if isinstance(node, sg_exp.In):
        if _subject_has_subquery(node.this):
            return None
        expressions = list(node.expressions or [])
        if not expressions:
            return None
        parsed = [_eval_sql_date_expr_with_fallback(expr, now_date, fallback_used) for expr in expressions]
        if any(day is None for day in parsed):
            return None
        return (
            _subject_key(node.this, ambiguous_columns),
            _normalize_intervals((value.day, value.hi_day) for value in parsed if value is not None),
        )
    if isinstance(node, (sg_exp.Like, sg_exp.ILike)):
        # sqlglot 在全方言下将 NOT LIKE / NOT ILIKE 表示为 negate=True（而非外层 Not），
        # 取反语义不能当成正向范围。
        if node.args.get("negate") or _subject_has_subquery(node.this):
            return None
        pattern_node = node.expression
        if isinstance(pattern_node, sg_exp.Literal) and pattern_node.is_string:
            raw_pattern = str(pattern_node.this or "").strip()
            if raw_pattern.endswith("%") and "%" not in raw_pattern[:-1] and "_" not in raw_pattern:
                raw_prefix = raw_pattern[:-1]
                # 仅接受定长补零的整月/整日前缀，避免把 '2026-1%' 误判为 1 月、'2026-12-2%' 误判为 2 日。
                if re.match(r"^\d{4}[-/]\d{2}[-/]?$", raw_prefix) or re.match(
                    r"^\d{4}[-/]\d{2}[-/]\d{2}(?:[ T].*)?$", raw_prefix
                ):
                    parsed_prefix = _parse_sql_date_literal(raw_prefix.rstrip("-/"))
                    if parsed_prefix is not None:
                        return (
                            _subject_key(node.this, ambiguous_columns),
                            ((parsed_prefix.day, parsed_prefix.hi_day),),
                        )
        return None
    op = _SQL_COMPARISON_OP.get(type(node))
    if op is None:
        return None
    left_value = _eval_sql_date_expr_with_fallback(node.this, now_date, fallback_used)
    right_value = _eval_sql_date_expr_with_fallback(node.expression, now_date, fallback_used)
    if left_value is None and right_value is None:
        return None
    if left_value is not None and right_value is not None:
        # 两侧都是常量，不是过滤条件。
        return None
    if right_value is not None:
        subject = node.this
        value = right_value
    else:
        subject = node.expression
        value = left_value
        op = _SQL_COMPARISON_REVERSED[op]
    if value is None:
        return None
    # 主体侧含子查询（如 (SELECT MAX(d) FROM x) >= ...）不作为简单列日期约束，避免误判
    if _subject_has_subquery(subject):
        return None
    intervals = _date_interval_for_operator(
        op,
        value,
        subject_is_pure_date=_is_pure_date_subject(subject),
    )
    if intervals is None:
        return None
    return _subject_key(subject, ambiguous_columns), intervals


def _eval_static_scalar(node: sg_exp.Expression | None) -> int | float | str | bool | None:
    if node is None:
        return None
    if isinstance(node, sg_exp.Paren):
        return _eval_static_scalar(node.this)
    if isinstance(node, sg_exp.Boolean):
        return bool(node.this)
    if isinstance(node, sg_exp.Neg):
        inner = _eval_static_scalar(node.this)
        if isinstance(inner, (int, float)) and not isinstance(inner, bool):
            return -inner
        return None
    if isinstance(node, sg_exp.Literal):
        if node.is_string:
            return str(node.this)
        raw = str(node.this)
        try:
            return int(raw)
        except ValueError:
            try:
                return float(raw)
            except ValueError:
                return None
    return None


def _flatten_binary_chain(
    node: sg_exp.Expression,
    op_cls: type[sg_exp.Expression],
) -> list[sg_exp.Expression]:
    """迭代摊平左深/右深 And 或 Or 链，消除超长布尔链的 RecursionError 与平方级重复求值。"""
    items: list[sg_exp.Expression] = []
    stack: list[sg_exp.Expression] = [node]
    while stack:
        cur = stack.pop()
        while isinstance(cur, sg_exp.Paren) and cur.this is not None:
            cur = cur.this
        if isinstance(cur, op_cls):
            if cur.expression is not None:
                stack.append(cur.expression)
            if cur.this is not None:
                stack.append(cur.this)
        else:
            items.append(cur)
    return items


def _eval_static_bool(node: sg_exp.Expression | None) -> bool | None:
    """折叠常见常量布尔表达式（如 1=0、1=1、FALSE、NOT TRUE），跨类型或无法静态确定返回 None。"""
    if node is None:
        return None
    while isinstance(node, sg_exp.Paren) and node.this is not None:
        node = node.this
    if isinstance(node, sg_exp.Boolean):
        return bool(node.this)
    if isinstance(node, sg_exp.Not):
        inner = _eval_static_bool(node.this)
        return (not inner) if inner is not None else None
    if isinstance(node, sg_exp.And):
        all_true = True
        for branch in _flatten_binary_chain(node, sg_exp.And):
            val = _eval_static_bool(branch)
            if val is False:
                return False
            if val is not True:
                all_true = False
        return True if all_true else None
    if isinstance(node, sg_exp.Or):
        all_false = True
        for branch in _flatten_binary_chain(node, sg_exp.Or):
            val = _eval_static_bool(branch)
            if val is True:
                return True
            if val is not False:
                all_false = False
        return False if all_false else None
    if isinstance(node, (sg_exp.EQ, sg_exp.NEQ, sg_exp.LT, sg_exp.LTE, sg_exp.GT, sg_exp.GTE)):
        lv = _eval_static_scalar(node.this)
        rv = _eval_static_scalar(node.expression)
        if lv is None or rv is None:
            return None
        # EQ/NEQ 也做同类型或纯数值兼容保护，避免 Python `1 == '1'` 为 False 误折叠 MySQL 真值
        same_kind = type(lv) is type(rv) or (
            isinstance(lv, (int, float))
            and isinstance(rv, (int, float))
            and not isinstance(lv, bool)
            and not isinstance(rv, bool)
        )
        if not same_kind:
            return None
        if isinstance(node, sg_exp.EQ):
            return lv == rv
        if isinstance(node, sg_exp.NEQ):
            return lv != rv
        if isinstance(node, sg_exp.LT):
            return lv < rv  # type: ignore[operator]
        if isinstance(node, sg_exp.LTE):
            return lv <= rv  # type: ignore[operator]
        if isinstance(node, sg_exp.GT):
            return lv > rv  # type: ignore[operator]
        if isinstance(node, sg_exp.GTE):
            return lv >= rv  # type: ignore[operator]
    return None


def _is_null_only_branch(node: sg_exp.Expression | None) -> bool:
    """判断分支是否只匹配空值（如 dt IS NULL 或其合取），不应视作覆盖任意非空日期。"""
    if node is None:
        return False
    while isinstance(node, sg_exp.Paren) and node.this is not None:
        node = node.this
    if isinstance(node, sg_exp.Is) and isinstance(node.expression, sg_exp.Null):
        return True
    if isinstance(node, sg_exp.And):
        for branch in _flatten_binary_chain(node, sg_exp.And):
            if _is_null_only_branch(branch):
                return True
    return False


def _eval_constraint_expression(
    node: sg_exp.Expression | None,
    now_date: date,
    ambiguous_columns: set[str] | None = None,
    fallback_used: list[bool] | None = None,
) -> dict[str, DateIntervalSet]:
    if node is None:
        return {}
    while isinstance(node, sg_exp.Paren) and node.this is not None:
        node = node.this
    if isinstance(node, sg_exp.And):
        merged: dict[str, DateIntervalSet] = {}
        for branch in _flatten_binary_chain(node, sg_exp.And):
            part = _eval_constraint_expression(branch, now_date, ambiguous_columns, fallback_used)
            for key, intervals in part.items():
                if key in merged:
                    merged[key] = _intersect_interval_sets(merged[key], intervals)
                else:
                    merged[key] = intervals
        return merged
    if isinstance(node, sg_exp.Or):
        effective_parts: list[dict[str, DateIntervalSet]] = []
        for branch in _flatten_binary_chain(node, sg_exp.Or):
            if _eval_static_bool(branch) is False:
                continue
            part = _eval_constraint_expression(branch, now_date, ambiguous_columns, fallback_used)
            # 仅是 IS NULL（如 dt = '2025-01-01' OR dt IS NULL）不覆盖任何有效日期区间，
            # 不能将另一侧已知日期条件扩成无界 (-∞, +∞)。
            if not part and _is_null_only_branch(branch):
                continue
            effective_parts.append(part)
        if not effective_parts:
            return {}
        merged = dict(effective_parts[0])
        for part in effective_parts[1:]:
            next_merged: dict[str, DateIntervalSet] = {}
            for key in set(merged) | set(part):
                if key in merged and key in part:
                    next_merged[key] = _union_interval_sets(merged[key], part[key])
                else:
                    # 另一个分支没有日期约束，不能据此证明该分支排除了期望区间。
                    next_merged[key] = _ANY_DATE
            merged = next_merged
        return merged
    atom = _atom_date_constraint(node, now_date, ambiguous_columns, fallback_used)
    if atom is None:
        return {}
    key, intervals = atom
    return {key: intervals}


def _merge_and_constraints(
    base: dict[str, DateIntervalSet],
    extra: dict[str, DateIntervalSet],
) -> dict[str, DateIntervalSet]:
    merged = dict(base)
    for key, intervals in extra.items():
        if key in merged:
            merged[key] = _intersect_interval_sets(merged[key], intervals)
        else:
            merged[key] = intervals
    return merged


def _unwrap_select(expr: sg_exp.Expression | None) -> sg_exp.Select | None:
    cur = expr
    while isinstance(cur, sg_exp.Subquery) and cur.this is not None:
        cur = cur.this
    return cur if isinstance(cur, sg_exp.Select) else None


def _extract_alias_columns(node: sg_exp.Expression | None) -> tuple[str, ...]:
    if node is None:
        return ()
    alias_node = node.args.get("alias")
    if isinstance(alias_node, sg_exp.TableAlias):
        cols = [
            str(col.name or "").strip().lower()
            for col in (alias_node.columns or ())
            if str(col.name or "").strip()
        ]
        return tuple(cols)
    return ()


def _single_upstream_select(
    select_node: sg_exp.Select,
    visible_ctes: dict[str, tuple[sg_exp.Expression, tuple[str, ...]]],
) -> tuple[sg_exp.Select, tuple[str, ...]] | None:
    """若当前 SELECT 无 JOIN 且唯一 FROM 来源是简单派生表或简单 CTE，
    返回 ``(上游 SELECT, 外部列别名列表)``。
    """
    if select_node.args.get("joins"):
        return None
    from_clause = select_node.args.get("from") or select_node.args.get("from_")
    if not isinstance(from_clause, sg_exp.From):
        return None
    source = from_clause.this
    while isinstance(source, sg_exp.Lateral) and source.this is not None:
        source = source.this
    if isinstance(source, sg_exp.Subquery):
        inner = _unwrap_select(source.this)
        if inner is None:
            return None
        return inner, _extract_alias_columns(source)
    if isinstance(source, sg_exp.Table) and not source.db and not source.catalog:
        table_name = str(source.name or "").strip().lower()
        if table_name and table_name in visible_ctes:
            cte_query, cte_cols = visible_ctes[table_name]
            inner = _unwrap_select(cte_query)
            if inner is None:
                return None
            # 若 FROM c AS x(dt) 表引用本身也声明了列名表，以表引用为准并合并 CTE 列名表
            ref_cols = _extract_alias_columns(source)
            return inner, (ref_cols or cte_cols)
    return None


def _is_date_shift_expr(expr: sg_exp.Expression) -> bool:
    """判断表达式是否包含日期加减偏移（如 DATE_ADD/DATE_SUB 或 ± INTERVAL）。"""
    if expr.find(sg_exp.DateAdd) is not None or expr.find(sg_exp.DateSub) is not None:
        return True
    for op_node in list(expr.find_all(sg_exp.Add)) + list(expr.find_all(sg_exp.Sub)):
        if isinstance(op_node.expression, sg_exp.Interval) or isinstance(op_node.this, sg_exp.Interval):
            return True
    for fn in expr.find_all(sg_exp.Anonymous):
        name = str(fn.name or "").upper().replace("_", "")
        if name in {"DATEADD", "DATESUB", "ADDDATE", "SUBDATE", "TIMESTAMPADD"}:
            return True
    return False


def _analyze_projection_lineage(
    select_node: sg_exp.Select,
    alias_columns: tuple[str, ...] = (),
) -> tuple[dict[str, str], set[str], set[str]]:
    """分析单层 SELECT 投影的列血缘（含 AS 别名与 CTE/派生表列名列表）：
    返回 ``(rename_map, transformed_outputs, shifted_outputs)``：
    - ``rename_map``：纯列改名 ``源列名 -> 输出列名``（如 ``dt AS order_date``，值未变，直通映射）；
    - ``transformed_outputs``：由非裸列表达式产出的输出列名（如 ``DATE_ADD(dt, 1) AS dt``），
      仅避免外层过滤同名输出列时与内层原列误求交，不丢弃上游普通的分组/聚合/格式化 WHERE；
    - ``shifted_outputs``：由日期加减偏移产出的输出列名，外层无过滤时也跳过该偏移列的原列边界。
    """
    expressions = list(select_node.expressions or ())
    has_star = any(isinstance(expr, sg_exp.Star) for expr in expressions)
    rename_map: dict[str, str] = {}
    transformed_outputs: set[str] = set()
    shifted_outputs: set[str] = set()

    def _record_mapping(out_col: str, raw_expr: sg_exp.Expression) -> None:
        inner = raw_expr.this if isinstance(raw_expr, sg_exp.Alias) else raw_expr
        while isinstance(inner, sg_exp.Paren) and inner.this is not None:
            inner = inner.this
        if isinstance(inner, sg_exp.Column):
            src_name = str(inner.name or "").strip().lower()
            if src_name and src_name != out_col:
                rename_map[src_name] = out_col
            return
        transformed_outputs.add(out_col)
        if _is_date_shift_expr(inner):
            shifted_outputs.add(out_col)

    if alias_columns and not has_star and len(expressions) == len(alias_columns):
        for out_col, expr in zip(alias_columns, expressions):
            if out_col:
                _record_mapping(out_col, expr)
        return rename_map, transformed_outputs, shifted_outputs

    for expr in expressions:
        if isinstance(expr, sg_exp.Alias):
            alias = str(expr.alias or "").strip().lower()
            if alias:
                _record_mapping(alias, expr)
    return rename_map, transformed_outputs, shifted_outputs


def _merge_upstream_constraints(
    outer: dict[str, DateIntervalSet],
    upstream: dict[str, DateIntervalSet],
    *,
    col_to_outer: dict[str, str],
    transformed_outputs: set[str],
    shifted_outputs: set[str],
) -> dict[str, DateIntervalSet]:
    """将单源上游约束合并进外层：
    - 纯列改名按 ``col_to_outer`` 映射到外层列名，保留约束并支持外层求交；
    - 仅当外层已过滤某被表达式变换的输出列（``transformed_outputs``），或某列经过日期加减偏移
      （``shifted_outputs``）时，跳过该列的上游原列约束；普通分组/聚合/格式化 CTE 的上游 WHERE 一律保留。
    """
    merged = dict(outer)
    for key, intervals in upstream.items():
        bare = key.split(".")[-1]
        mapped_bare = col_to_outer.get(bare, bare)
        target_key = mapped_bare if mapped_bare != bare else key
        if target_key in merged and mapped_bare in transformed_outputs:
            continue
        if target_key not in merged and mapped_bare in shifted_outputs:
            continue
        if target_key in merged:
            merged[target_key] = _intersect_interval_sets(merged[target_key], intervals)
        else:
            merged[target_key] = intervals
    return merged


def _collect_active_result_selects(
    root: sg_exp.Expression,
) -> tuple[
    list[sg_exp.Select],
    dict[int, dict[str, tuple[sg_exp.Expression, tuple[str, ...]]]],
    set[int],
    set[int],
]:
    """仅收集主查询结果集链路中真正生效的 SELECT：
    - 顶层 SELECT 及 UNION/INTERSECT/EXCEPT 分支；
    - FROM / JOIN 中的派生表与 LATERAL 子查询；
    - 被上述 FROM / JOIN 实际引用的可达 CTE（支持链式 CTE）。
    跳过未被引用的 CTE、EXISTS 以及 WHERE/HAVING/SELECT 投影中的标量子查询。
    同时返回：
    - 每个活跃 SELECT 可见的 CTE 映射（名称 -> (查询体, CTE 列名列表)）；
    - 被单源下游消费过的上游 SELECT ID 集合；
    - 被含 JOIN 的多源下游直接消费过的上游 SELECT ID 集合。
    """
    active: list[sg_exp.Select] = []
    select_visible_ctes: dict[int, dict[str, tuple[sg_exp.Expression, tuple[str, ...]]]] = {}
    single_source_consumed_ids: set[int] = set()
    multi_source_consumed_ids: set[int] = set()
    seen_nodes: set[int] = set()

    def _visit_query(
        query: sg_exp.Expression | None,
        visible_ctes: dict[str, tuple[sg_exp.Expression, tuple[str, ...]]],
    ) -> None:
        if query is None:
            return
        while isinstance(query, sg_exp.Subquery) and query.this is not None:
            query = query.this
        node_id = id(query)
        if node_id in seen_nodes:
            return
        seen_nodes.add(node_id)

        local_ctes = dict(visible_ctes)
        with_clause = query.args.get("with_") or query.args.get("with")
        if isinstance(with_clause, sg_exp.With):
            for cte in with_clause.expressions or ():
                if isinstance(cte, sg_exp.CTE) and cte.this is not None:
                    alias = str(cte.alias_or_name or "").strip().lower()
                    if alias:
                        local_ctes[alias] = (cte.this, _extract_alias_columns(cte))

        if isinstance(query, (sg_exp.Union, sg_exp.Intersect, sg_exp.Except)):
            _visit_query(query.this, local_ctes)
            _visit_query(query.expression, local_ctes)
            return

        if not isinstance(query, sg_exp.Select):
            return

        active.append(query)
        select_visible_ctes[id(query)] = local_ctes

        sources: list[sg_exp.Expression] = []
        from_clause = query.args.get("from") or query.args.get("from_")
        if isinstance(from_clause, sg_exp.From) and from_clause.this is not None:
            sources.append(from_clause.this)
        for join in query.args.get("joins") or ():
            if isinstance(join, sg_exp.Join) and join.this is not None:
                sources.append(join.this)
        has_joins = bool(query.args.get("joins"))

        for src in sources:
            while isinstance(src, sg_exp.Lateral) and src.this is not None:
                src = src.this
            if isinstance(src, sg_exp.Subquery):
                target = src.this
                inner_sel = _unwrap_select(target)
                if inner_sel is not None:
                    if has_joins:
                        multi_source_consumed_ids.add(id(inner_sel))
                    else:
                        single_source_consumed_ids.add(id(inner_sel))
                _visit_query(target, local_ctes)
            elif isinstance(src, sg_exp.Table):
                # 无 schema/db 限定的表名才可能是 CTE 引用
                if not src.db and not src.catalog:
                    table_name = str(src.name or "").strip().lower()
                    if table_name and table_name in local_ctes:
                        target, _ = local_ctes[table_name]
                        cte_sel = _unwrap_select(target)
                        if cte_sel is not None:
                            if has_joins:
                                multi_source_consumed_ids.add(id(cte_sel))
                            else:
                                single_source_consumed_ids.add(id(cte_sel))
                        _visit_query(target, local_ctes)

    _visit_query(root, {})
    return active, select_visible_ctes, single_source_consumed_ids, multi_source_consumed_ids


def _extract_sql_predicate_date_evidence(
    sql: str,
    *,
    now_date: date,
    dialect: str | None = None,
) -> tuple[DateIntervalSet, tuple[str, ...], bool, bool] | None:
    """从 WHERE/HAVING 日期谓词推导证据区间；sqlglot 解析失败返回 None。

    返回 ``(actual_intervals, evidence, has_date_constraints, used_fallback)``：
    ``has_date_constraints=True`` 且 ``actual_intervals=()`` 表示存在日期过滤条件
    但彼此矛盾（空区间），不能当作「无日期条件」放行；
    ``used_fallback=True`` 表示至少有一条日期原子通过未知日期包装函数兜底求值。
    """
    text = str(sql or "").strip()
    if not text:
        return (), (), False, False
    read = to_sqlglot_dialect(dialect) if dialect else None
    try:
        root = sqlglot.parse_one(text, read=read)
    except Exception:
        return None

    (
        active_selects,
        select_visible_ctes,
        single_source_consumed_ids,
        multi_source_consumed_ids,
    ) = _collect_active_result_selects(root)
    own_constraints: dict[int, dict[str, DateIntervalSet]] = {}
    evidence: list[str] = []
    has_standalone_constraints = False
    fallback_used = [False]

    for select_node in active_selects:
        combined: dict[str, DateIntervalSet] = {}
        for clause in (select_node.args.get("where"), select_node.args.get("having")):
            if clause is None or clause.this is None:
                continue
            ambiguous = _collect_ambiguous_columns(clause.this)
            clause_constraints = _eval_constraint_expression(
                clause.this, now_date, ambiguous, fallback_used
            )
            if not clause_constraints:
                continue
            combined = _merge_and_constraints(combined, clause_constraints)
            snippet = str(clause.this.sql()).strip()
            if snippet:
                evidence.append(snippet[:240])
        if combined:
            own_constraints[id(select_node)] = combined

    # 兜底处理非 Select 根节点（如独立 WHERE 片段或 UPDATE/DELETE）；
    # 排除所有 Select（含被跳过的未引用 CTE / EXISTS）自带的 WHERE/HAVING，防止已排除子查询回流。
    covered_clauses = {
        id(clause)
        for select_node in root.find_all(sg_exp.Select)
        for clause in (select_node.args.get("where"), select_node.args.get("having"))
        if clause is not None
    }
    standalone_intervals: list[DateInterval] = []
    for scope in list(root.find_all(sg_exp.Where)) + list(root.find_all(sg_exp.Having)):
        if id(scope) in covered_clauses or scope.this is None:
            continue
        ambiguous = _collect_ambiguous_columns(scope.this)
        constraints = _eval_constraint_expression(scope.this, now_date, ambiguous, fallback_used)
        if not constraints:
            continue
        has_standalone_constraints = True
        if not any(not values for values in constraints.values()):
            standalone_intervals.extend(
                interval for values in constraints.values() for interval in values
            )
        snippet = str(scope.this.sql()).strip()
        if snippet:
            evidence.append(snippet[:240])

    # 向每一个活跃 SELECT（包含自身无 WHERE 但单源来自 CTE/派生表的 UNION 分支等）
    # 沿单源上游链累计列改名映射与投影变换列，并合并上游约束：
    # - 纯列改名直通映射（dt AS order_date）；
    # - 任意中间跳（无论该层有无 WHERE）对输出列做了表达式变换时，外层已过滤同名列则跳过上游；
    # - 日期加减偏移列在外层无过滤时也跳过原列边界，普通分组/聚合/格式化 CTE 上游 WHERE 完整保留。
    effective_constraints: dict[int, dict[str, DateIntervalSet]] = {}
    for select_node in active_selects:
        select_id = id(select_node)
        merged = dict(own_constraints.get(select_id, {}))
        cur: sg_exp.Select | None = select_node
        visited_chain: set[int] = {select_id}
        # col_to_outer: 当前所处上游层的输出列名 -> 最外层 select_node 视角的列名
        col_to_outer: dict[str, str] = {}
        cumulative_transformed: set[str] = set()
        cumulative_shifted: set[str] = set()
        while cur is not None:
            upstream_step = _single_upstream_select(cur, select_visible_ctes.get(id(cur), {}))
            if upstream_step is None:
                break
            inner, alias_cols = upstream_step
            inner_id = id(inner)
            if inner_id in visited_chain:
                break
            visited_chain.add(inner_id)
            rename_map, step_transformed, step_shifted = _analyze_projection_lineage(inner, alias_cols)
            for out_col in step_transformed:
                cumulative_transformed.add(col_to_outer.get(out_col, out_col))
            for out_col in step_shifted:
                cumulative_shifted.add(col_to_outer.get(out_col, out_col))
            # 将当前层 rename_map（src -> out）复合到 col_to_outer（out -> outermost）
            next_col_to_outer = dict(col_to_outer)
            for src_col, out_col in rename_map.items():
                next_col_to_outer[src_col] = col_to_outer.get(out_col, out_col)
            col_to_outer = next_col_to_outer
            if inner_id in own_constraints:
                merged = _merge_upstream_constraints(
                    merged,
                    own_constraints[inner_id],
                    col_to_outer=col_to_outer,
                    transformed_outputs=cumulative_transformed,
                    shifted_outputs=cumulative_shifted,
                )
            cur = inner
        if merged:
            effective_constraints[select_id] = merged

    # 仅输出「非纯单源中间节点」的有效约束：
    # - 叶子输出 SELECT（含 UNION 各分支）均不在 single_source_consumed_ids，全部保留；
    # - 被 JOIN 直接引用的上游 SELECT 在 multi_source_consumed_ids，保留其有效约束；
    # - 仅被单源下游消费的中间 CTE/派生表，其约束已完整继承到所有下游消费者，不重复输出。
    intervals: list[DateInterval] = list(standalone_intervals)
    has_retained_select_constraints = False
    for select_id, constraints in effective_constraints.items():
        if select_id in single_source_consumed_ids and select_id not in multi_source_consumed_ids:
            continue
        has_retained_select_constraints = True
        # 同一 SELECT 的合取条件中若任意一列日期约束为空集（恒假），整条 SELECT 必然返回 0 行。
        if any(not values for values in constraints.values()):
            continue
        intervals.extend(interval for values in constraints.values() for interval in values)

    has_date_constraints = has_standalone_constraints or has_retained_select_constraints
    return (
        _normalize_intervals(intervals),
        tuple(dict.fromkeys(evidence)),
        has_date_constraints,
        fallback_used[0],
    )


def _format_date_interval(interval: DateInterval) -> str:
    lo, hi = interval
    if lo is None and hi is None:
        return "任意日期"
    if lo is None:
        return f"≤ {hi.isoformat()}"
    if hi is None:
        return f"≥ {lo.isoformat()}"
    if lo == hi:
        return lo.isoformat()
    return f"{lo.isoformat()} 至 {hi.isoformat()}"


def _build_time_range_mismatch_reason(
    expectations: tuple[RelativeTimeExpectation, ...],
    actual_intervals: DateIntervalSet,
    evidence: tuple[str, ...],
) -> str:
    expected_text = "；".join(
        f"「{exp.label}」{exp.start.isoformat()} 至 {exp.end.isoformat()}"
        for exp in expectations
    )
    actual_text = (
        "、".join(_format_date_interval(interval) for interval in actual_intervals)
        if actual_intervals
        else "空区间（日期条件互相矛盾）"
    )
    reason = (
        f"用户问题含相对时间 {expected_text}；按当前时间锚点，SQL 中日期过滤条件"
        f"本应落在上述区间之一，但由 SQL 日期条件推导出的区间为 {actual_text}，与之无交集。"
    )
    if evidence:
        reason += "\nSQL 时间条件：" + "；".join(
            snippet.replace("\n", " ")[:240] for snippet in evidence[:3]
        )
    return reason


def _any_expected_intersects(
    expectations: tuple[RelativeTimeExpectation, ...],
    actual_intervals: DateIntervalSet,
) -> bool:
    for exp in expectations:
        if _intersect_interval_sets(actual_intervals, ((exp.start, exp.end),)):
            return True
    return False


def evaluate_time_range_gate(
    user_question: str,
    sql: str,
    *,
    timezone: str | None = None,
    now: datetime | None = None,
    dialect: str | None = None,
) -> TimeRangeGateResult:
    """按用户相对时间校验 SQL 日期过滤条件，返回结构化结果。

    ``blocked=False`` 表示通过或未校验；只有解析到期望区间和 SQL 日期证据且无交集时才拦截。
    sqlglot 解析失败时回退旧的全文日期字面量 min/max 逻辑。
    """
    tz_name = _coalesce_timezone(timezone)
    expectations = tuple(
        resolve_relative_time_expectations(
            user_question,
            timezone=tz_name,
            now=now,
        )
    )
    if not expectations:
        return TimeRangeGateResult()

    now_date = _resolve_now(tz_name, now).date()
    try:
        parsed_evidence = _extract_sql_predicate_date_evidence(
            sql,
            now_date=now_date,
            dialect=dialect,
        )
    except RecursionError:
        parsed_evidence = None
    if parsed_evidence is None:
        sql_dates = extract_sql_date_literals(sql)
        if not sql_dates:
            return TimeRangeGateResult(expectations=expectations, used_fallback=True)
        actual_intervals = _normalize_intervals([(min(sql_dates), max(sql_dates))])
        if _any_expected_intersects(expectations, actual_intervals):
            return TimeRangeGateResult(
                expectations=expectations,
                actual_intervals=actual_intervals,
                used_fallback=True,
            )
        return TimeRangeGateResult(
            blocked=True,
            reason=_build_time_range_mismatch_reason(expectations, actual_intervals, ()),
            expectations=expectations,
            actual_intervals=actual_intervals,
            used_fallback=True,
        )

    actual_intervals, evidence, has_date_constraints, used_fallback = parsed_evidence
    if not has_date_constraints:
        return TimeRangeGateResult(expectations=expectations)
    if actual_intervals and _any_expected_intersects(expectations, actual_intervals):
        return TimeRangeGateResult(
            expectations=expectations,
            actual_intervals=actual_intervals,
            evidence=evidence,
            used_fallback=used_fallback,
        )
    return TimeRangeGateResult(
        blocked=True,
        reason=_build_time_range_mismatch_reason(expectations, actual_intervals, evidence),
        expectations=expectations,
        actual_intervals=actual_intervals,
        evidence=evidence,
        used_fallback=used_fallback,
    )


def detect_time_range_mismatch(
    user_question: str,
    sql: str,
    *,
    timezone: str | None = None,
    now: datetime | None = None,
    dialect: str | None = None,
) -> str:
    """
    检测 SQL 时间过滤是否与用户相对时间 + 当前时间锚点不一致。
    返回非空字符串表示应拦截并进入 repair；空字符串表示通过或未校验。
    """
    return evaluate_time_range_gate(
        user_question,
        sql,
        timezone=timezone,
        now=now,
        dialect=dialect,
    ).reason


def build_time_range_gate_message(reason: str) -> str:
    """构造统一的相对时间范围拦截消息（单源/联邦共用）。"""
    text = str(reason or "").strip()
    return (
        f"{TIME_RANGE_GATE_PREFIX} SQL 时间范围与用户相对时间不一致，已阻止执行：{text}\n"
        "请严格按【当前时间锚点】重写 WHERE 中的日期起止条件后再执行查询。"
    )
