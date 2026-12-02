"""Hiring estimates independently select evidence for each disclosed salary boundary."""
import re
from datetime import date
from statistics import median

from .analysis import PAY_FIELDS, explain, pay_shape, review_allows
from .jobposting import MARKET_PATTERNS
from .model import MARKETS, interval, market_summary
from .storage import detail_identity
from .pay_display import PayFormat, quote

# A source can be suitable for hiring-budget planning despite these known limitations.
# Other findings, including possible duplicates and analyst exclusions, still require review.
MIXED_GRADE = {
    "Объявление совместно для Middle и Senior.",
    "Одна вилка указана для Middle и Senior.",
    "Указана общая сумма для Middle и Senior.",
}
PLANNING_FINDINGS = MIXED_GRADE | {
    "Доход раскрыт с одной стороны.", "Нет двух границ вилки", "Не установлен состав оплаты",
    "Источник не уточнил, какая часть зарплаты относится к фиксированному окладу.",
    "Автор объявления указал доход, состав фиксированной части требует подтверждения.",
}
ARCHIVE_DATE = re.compile(r"В архиве [сc] \d{1,2} [а-яё]+ \d{4}\.?$", re.I)


def verified_status(row):
    check = row.get("verification") or {}
    if not check:
        # Manually reviewed records in snapshots can predate the automatic checker.
        return row.get("status") if row.get("verified_salary") or row.get("included") else None
    outcome = check.get("outcome")
    if row.get("status") == "archived" and outcome in ("unavailable", "not_checked") and check.get("archive_proof"):
        check = check["archive_proof"]
        outcome = "closed"
    if check.get("salary_missing") or outcome not in ("unchanged", "changed", "closed", "unconfirmed"):
        return None
    archived = row["status"] == "archived" and outcome == "closed"
    opened = row["status"] == "active" and (outcome in ("unchanged", "changed") or check.get("applications_open"))
    if not (archived or opened):
        return None
    urls = {row.get("salary_url") or row["url"], *row.get("matching_salary_urls", [])}
    if (check.get("url") not in urls or not check.get("quote") or check.get("location") != row.get("location")
            or any(check.get(k) != row.get(k) for k in PAY_FIELDS)):
        return None
    return "archived" if archived else "active"


def observation(row, month, target, fx):
    status = verified_status(row)
    if status not in ("active", "archived") or (status == "active" and row.get("outdated")):
        return None
    if (row.get("relevance") != "direct" or row.get("scope") not in (None, "", "local")
            or (row["market"] == "RU" and row.get("scope") != "local") or row.get("possible_versions")
            or not all(row.get(k) for k in ("company", "role", "location", "quote", "url"))
            or not re.search(MARKET_PATTERNS[row["market"]], row["location"], re.I)
            or row.get("pay") not in ("base", "unspecified")):
        return None
    findings = set(row.get("review_reasons") or [])
    allowed = PLANNING_FINDINGS
    if status == "archived":
        allowed = allowed | {finding for finding in findings if ARCHIVE_DATE.fullmatch(finding)}
    if not review_allows(row, allowed):
        return None
    shape = pay_shape(row)
    if not shape or (shape == "point" and row["pay"] != "base") or (shape == "ceiling" and row.get("upper_open")):
        return None
    published = row.get("published")
    # An explicitly closed posting may lack a publication date. Record the date of the
    # source check separately. Never silently present it as the publication date.
    stamp = published or (row.get("checked") if status == "archived" else None)
    if stamp:
        try:
            if date.fromisoformat(stamp).strftime("%Y-%m") > month:
                return None
        except ValueError:
            return None
    elif status == "archived":
        return None
    mixed = (bool(findings & MIXED_GRADE) or
             bool(re.search(r"\bmiddle\b.{0,12}\bsenior\b|\bsenior\b.{0,12}\bmiddle\b", row["role"], re.I)))
    tier = ("archived_" if status == "archived" else "open_") + ("base" if row["pay"] == "base" and not mixed else "salary")
    notes = []
    if mixed:
        notes.append("Общая ставка для Middle и Senior.")
    if row["pay"] == "unspecified":
        notes.append("Фиксированная часть дохода не раскрыта.")
    if row.get("upper_open"):
        notes.append("После верхней суммы стоит «+».")
    if shape == "point":
        notes.append("В источнике указана одна фиксированная ставка.")
    values = quote([row["low"], None if row.get("upper_open") else row["high"]],
                   row.get("currency"), row.get("period"), row.get("tax"), row["market"],
                   row["pay"], True, fx, target)
    if values["reason"]:
        return None
    if values["note"]:
        notes.append(values["note"] + " по правилам на дату отчёта.")
    source = dict(id=row["id"], company=row["company"], role=row["role"], url=row.get("salary_url") or row["url"],
                  date=published, checked=row.get("checked"), checked_url=((row.get("verification") or {}).get("archive_proof") or row.get("verification") or {}).get("url"),
                  status=status, pay=row["pay"], shape=shape, period=row["period"], notes=notes)
    return dict(tier=tier, source=source, original_low=row["low"], original_high=row["high"],
                low=values["values"][0], high=values["values"][1])


def distinct_observations(candidates):
    # A Telegram repost may share only the primary URL, another copy only the recruiter reference.
    groups = []
    for row, item in candidates:
        urls = (row["url"], row.get("salary_url"), row.get("telegram_original_url"), *row.get("matching_salary_urls", []))
        keys = {("url", detail_identity(url)) for url in urls if url}
        if row.get("independent_key"):
            keys.add(("key", row["independent_key"]))
        matches = [group for group in groups if keys & group[0]]
        same = [item]
        for group in matches:
            keys.update(group[0])
            same.extend(group[1])
            groups.remove(group)
        groups.append((keys, same))
    for _, records in groups:
        active = [r for r in records if r["source"]["status"] == "active"]
        eligible = active or records
        # A conflicting repost cannot create an additional bound, nor silently supply a missing one.
        if len({(r["tier"],r["low"],r["high"]) for r in eligible}) == 1:
            yield min(eligible, key=lambda r: (r["source"]["date"] or "9999", r["source"]["id"]))


def boundary(records, side):
    sources = []
    tiers = set()
    for record in records:
        if record[side] is not None:
            tiers.add(record["tier"])
            sources.append({**record["source"], "value": record[side], "original_value": record["original_" + side]})
    if not sources:
        return dict(value=None, tier=None, n=0, sources=[])
    return dict(value=median(s["value"] for s in sources), tier=next(iter(tiers)) if len(tiers) == 1 else "combined",
                n=len(sources), sources=sorted(sources, key=lambda s: s["id"]))


def range_state(low, high):
    if low["n"] and high["n"]:
        return "range" if low["value"] <= high["value"] else "conflict"
    return "floor" if low["n"] else "ceiling" if high["n"] else "empty"


def planning_ranges(rows, month, fx):
    ranges = {}
    for market, (_, currency) in MARKETS.items():
        period, tax = ("month", "net") if market == "RU" else ("year", "gross")
        target = PayFormat(currency, period, tax)
        candidates = []
        for row in rows:
            if row["market"] == market:
                item = observation(row, month, target, fx)
                if item:
                    candidates.append((row, item))
        records = list(distinct_observations(candidates))
        low, high = (boundary(records, side) for side in ("low","high"))
        ranges[market] = dict(method="all_verified", currency=currency, period=period, tax=tax,
                              low=low, high=high, state=range_state(low, high))
    return ranges


def open_boundary(bound):
    sources = [s for s in bound["sources"] if s["status"] == "active"]
    if len(sources) == len(bound["sources"]):
        return bound
    return dict(value=median(s["value"] for s in sources) if sources else None,
                tier="open_only" if sources else None, n=len(sources), sources=sources)


def open_vacancies_only(report):
    """Project the saved participants, using only observations in this edition."""
    rows = {r["id"]: dict(r) for r in report["rows"]}
    omitted = set()
    markets = {}
    for key, original in report["markets"].items():
        ids = original["ids"]
        base = [rows[uid] for uid in ids if rows[uid]["status"] == "active"]
        broad_ids = original["scenarios"]["Прямые и смежные"]["ids"]
        broad = [rows[uid] for uid in broad_ids if rows[uid]["status"] == "active"]
        if len(base) != len(ids):
            markets[key] = market_summary(key, base, broad, base, report["fx"])
        else:
            # Keep the published median (and its precision) when every contributor still participates.
            scenarios = {**original["scenarios"], "Прямые и смежные": interval(broad)}
            markets[key] = {**original, "scenarios": scenarios}
        for uid in ids:
            if rows[uid]["status"] == "archived":
                rows[uid].update(included=False, effect="Архив отключён для этого расчёта.")
                omitted.add(uid)
    scoped = {**report, "include_archived": False, "markets": markets, "rows": list(rows.values()),
              "snapshot_sample_ids": {key: market["ids"] for key, market in report["markets"].items()},
              "n": sum(m["n"] for m in markets.values()), "active": sum(m["active"] for m in markets.values()),
              "method": "Медианы границ полного оклада по открытым вакансиям из выборки этой редакции."}
    if plans := report.get("planning_ranges"):
        scoped["planning_ranges"] = {}
        for key, plan in plans.items():
            low, high = (open_boundary(plan[side]) for side in ("low", "high"))
            scoped["planning_ranges"][key] = {**plan, "low": low, "high": high, "state": range_state(low, high)}
            omitted.update(s["id"] for side in ("low", "high") for s in plan[side]["sources"] if s["status"] == "archived")
    elif not report["markets"]["RU"]["ids"]:
        reference = (report.get("russia_pay") or {}).get("archived_reference")
        if reference:
            omitted.update(reference["ids"])
    explain(scoped)
    scoped["russia_pay"]["archived_reference"] = None
    scoped["excluded_archive_ids"] = sorted(omitted)
    return scoped
