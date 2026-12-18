"""阶段 3.1：归因期间解析（本期 current vs 上期 baseline）。

支持：
- 显式月份："2018年8月相比7月"、"2018年8月相比2017年8月"、"与2017年8月相比，2018年8月..."
- 相对周："上周相比前一周"、"本周相比上周"
- 相对月："上月相比上上月"、"本月相比上月"
- 相对天："近30天相比前30天"、"近7天相比前7天"
- 默认：基准日所在自然月（本月）相比上一个自然月（上月）
相对时间以数据基准日（已送达订单的最新下单日期，Olist 为 2018-08-29）为锚点。
"""
import re
from datetime import date, datetime, timedelta
from functools import lru_cache

from .db import get_connection

MONTH_RE = re.compile(r"(?:(?P<year>20\d{2})\s*年\s*)?(?P<month>\d{1,2})\s*月")


@lru_cache(maxsize=1)
def get_base_date() -> date:
    """数据基准日 = 已送达订单的最新下单日期。"""
    with get_connection(readonly=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT MAX(order_purchase_timestamp)::date FROM orders WHERE order_status = 'delivered'")
            d = cur.fetchone()[0]
    if isinstance(d, datetime):
        return d.date()
    return d


def _month_bounds(year: int, month: int) -> tuple[datetime, datetime]:
    start = datetime(year, month, 1)
    if month == 12:
        end = datetime(year + 1, 1, 1)
    else:
        end = datetime(year, month + 1, 1)
    return start, end


def _period(start: datetime, end: datetime, label: str) -> dict:
    return {
        "start": start.strftime("%Y-%m-%d %H:%M:%S"),
        "end": end.strftime("%Y-%m-%d %H:%M:%S"),
        "label": label,
        "display": f"{label}（{start:%Y-%m-%d}~{(end - timedelta(days=1)):%Y-%m-%d}）",
    }


def _month_period(year: int, month: int, prefix: str = "") -> dict:
    start, end = _month_bounds(year, month)
    return _period(start, end, f"{prefix}{year}年{month}月")


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) + delta
    return total // 12, total % 12 + 1


def _week_start(d: date) -> datetime:
    return datetime(d.year, d.month, d.day) - timedelta(days=d.weekday())


def parse_periods(question: str, base_date: date | None = None) -> dict:
    """解析问题中的本期/上期。返回 {current, baseline, relation, method, base_date, matched}。"""
    q = question or ""
    base = base_date or get_base_date()

    # ---------- 1) 显式月份 ----------
    month_mentions = []
    for m in MONTH_RE.finditer(q):
        mo = int(m.group("month"))
        if not 1 <= mo <= 12:
            continue
        yr = int(m.group("year")) if m.group("year") else None
        if yr is None:
            prefix = q[max(0, m.start() - 2) : m.start()]
            if any(w in prefix for w in ("近", "最近", "过去", "前")):
                continue
        month_mentions.append({"pos": m.start(), "year": yr, "month": mo})

    if len(month_mentions) >= 2:
        m1, m2 = month_mentions[0], month_mentions[1]
        between = q[m1["pos"] : m2["pos"]]
        before_m1 = q[: m1["pos"]][-4:]
        reversed_order = False
        if ("相比" in between or "对比" in between) and any(t in before_m1 for t in ("与", "和", "跟", "较")):
            # 例如“与2017年8月相比，2018年8月……”：先出现的是上期
            reversed_order = True
        cur_m, base_m = (m2, m1) if reversed_order else (m1, m2)
        cur_year = cur_m["year"] if cur_m["year"] is not None else base.year
        if base_m["year"] is not None:
            base_year = base_m["year"]
        else:
            base_year = cur_year - 1 if base_m["month"] > cur_m["month"] else cur_year
        cur = _month_period(cur_year, cur_m["month"])
        bas = _month_period(base_year, base_m["month"])
        relation = "yoy" if (base_year == cur_year - 1 and base_m["month"] == cur_m["month"]) else "mom"
        return {"current": cur, "baseline": bas, "relation": relation, "method": "rule", "base_date": str(base), "matched": "explicit_months"}

    if len(month_mentions) == 1:
        m = month_mentions[0]
        if m["year"] is not None:
            cur_year = m["year"]
        else:
            cur_year = base.year if m["month"] <= base.month else base.year - 1
        cur = _month_period(cur_year, m["month"])
        if "同比" in q:
            bas = _month_period(cur_year - 1, m["month"])
            relation = "yoy"
        else:
            py, pm = _shift_month(cur_year, m["month"], -1)
            bas = _month_period(py, pm)
            relation = "mom"
        return {"current": cur, "baseline": bas, "relation": relation, "method": "rule", "base_date": str(base), "matched": "single_month"}

    # ---------- 2) 相对周 ----------
    this_week = any(w in q for w in ("本周", "这周", "本星期"))
    last_week = any(w in q for w in ("上周", "上个星期"))
    prev_week = any(w in q for w in ("前一周", "上一周", "上上周", "再上一周", "再上周"))
    if this_week or last_week or prev_week:
        ws = _week_start(base)
        if last_week or prev_week:
            cur_start, cur_end = ws - timedelta(days=7), ws
            bas_start, bas_end = ws - timedelta(days=14), ws - timedelta(days=7)
            cur_prefix = "上周" if last_week else "本周"
            if this_week and last_week and not prev_week:
                cur_start, cur_end = ws, ws + timedelta(days=7)
                bas_start, bas_end = ws - timedelta(days=7), ws
                cur_prefix = "本周"
            bas_prefix = "前一周"
        else:
            cur_start, cur_end = ws, ws + timedelta(days=7)
            bas_start, bas_end = ws - timedelta(days=7), ws
            cur_prefix, bas_prefix = "本周", "上周"
        return {
            "current": _period(cur_start, cur_end, cur_prefix),
            "baseline": _period(bas_start, bas_end, bas_prefix),
            "relation": "wow",
            "method": "rule",
            "base_date": str(base),
            "matched": "relative_week",
        }

    # ---------- 3) 相对月 ----------
    this_month = any(w in q for w in ("本月", "这个月"))
    last_month = any(w in q for w in ("上月", "上个月"))
    prev_month = any(w in q for w in ("上上月", "上上个月", "前一个月", "再上个月", "再上一月"))
    if this_month or last_month or prev_month:
        if last_month or prev_month:
            cy, cm = _shift_month(base.year, base.month, -1)
            by, bm = _shift_month(base.year, base.month, -2)
            cur_prefix = "上月"
            bas_prefix = "上上月"
            if this_month and last_month and not prev_month:
                cy, cm = base.year, base.month
                by, bm = _shift_month(base.year, base.month, -1)
                cur_prefix = "本月"
                bas_prefix = "上月"
        else:
            cy, cm = base.year, base.month
            by, bm = _shift_month(base.year, base.month, -1)
            cur_prefix, bas_prefix = "本月", "上月"
        cur = _month_period(cy, cm, cur_prefix)
        if "同比" in q:
            bas = _month_period(cy - 1, cm, "去年同期")
            relation = "yoy"
        else:
            bas = _month_period(by, bm, bas_prefix)
            relation = "mom"
        return {"current": cur, "baseline": bas, "relation": relation, "method": "rule", "base_date": str(base), "matched": "relative_month"}

    # ---------- 4) 相对天 ----------
    for days, markers in ((30, ("近30天", "最近30天", "过去30天")), (7, ("近7天", "最近7天", "过去7天"))):
        if any(w in q for w in markers):
            day0 = datetime(base.year, base.month, base.day)
            cur_start, cur_end = day0 - timedelta(days=days - 1), day0 + timedelta(days=1)
            bas_end = cur_start
            bas_start = bas_end - timedelta(days=days)
            return {
                "current": _period(cur_start, cur_end, f"近{days}天"),
                "baseline": _period(bas_start, bas_end, f"前{days}天"),
                "relation": "dod",
                "method": "rule",
                "base_date": str(base),
                "matched": "relative_days",
            }

    # ---------- 5) 默认：本月 vs 上月 ----------
    cur = _month_period(base.year, base.month, "本月")
    py, pm = _shift_month(base.year, base.month, -1)
    bas = _month_period(py, pm, "上月")
    return {"current": cur, "baseline": bas, "relation": "mom", "method": "default", "base_date": str(base), "matched": "default"}


RELATION_LABELS = {
    "mom": "环比",
    "yoy": "同比",
    "wow": "周环比",
    "dod": "日环比",
}
