"""Presentation of one frozen report in a recruiter's chosen units."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import re

from .analysis import pay_shape
from .jobposting import MARKET_PATTERNS
from .model import MARKETS, RU_BRACKETS, england_net, gross_from_net


CURRENCIES = ("USD", "AED", "GBP", "CHF", "EUR", "RUB")


@dataclass(frozen=True)
class PayFormat:
    currency: str = "USD"
    period: str = "year"
    basis: str = "gross"
    swiss_rate: float | None = None

    @classmethod
    def from_query(cls, query):
        def read(name, default):
            return query.get(name, [default])[0]

        ccy, period, basis = read("ccy", "USD"), read("period", "year"), read("basis", "gross")
        if ccy not in CURRENCIES or period not in ("year", "month") or basis not in ("gross", "net"):
            raise ValueError("Выберите валюту, период и налоговую основу из списка.")
        supplied = read("ch", None)
        rate = None
        if supplied:
            try:
                rate = float(supplied.replace(",", "."))
            except ValueError:
                raise ValueError("Укажите процент удержаний от 0 до 99.") from None
            if not 0 <= rate <= 99:
                raise ValueError("Укажите процент удержаний от 0 до 99.")
        return cls(ccy, period, basis, rate)

    @property
    def unit(self):
        return " · ".join((self.currency, "в год" if self.period == "year" else "в месяц",
                           "до налогов" if self.basis == "gross" else "на руки"))


def presentation_values(values):
    """Three significant digits for comparisons. Original quotes retain full precision."""
    def rounded(value):
        if value is None:
            return None
        dec = Decimal(str(value))
        step = Decimal(1).scaleb(max(0, dec.adjusted() - 2))
        return int(dec.quantize(step, rounding=ROUND_HALF_UP))
    return [rounded(value) for value in values]


def russian_net(gross):
    bottom, taxable = 0, gross
    for top, rate in RU_BRACKETS:
        taxable -= max(0, min(gross, top) - bottom) * rate
        if gross <= top:
            break
        bottom = top
    return taxable


def english_gross(net):
    # The published PAYE/NI function is monotone, including the personal allowance taper.
    lower, upper = net, 4 * net
    for _ in range(55):
        middle = (lower + upper) / 2
        if england_net(middle) < net:
            lower = middle
        else:
            upper = middle
    return (lower + upper) / 2


def tax_rule(market, source_basis, target, asof, component, local):
    """Return the payroll currency and annual tax transformation, or an actionable reason."""
    if source_basis not in ("gross", "net"):
        return None, None, "Налоги не указаны"
    if source_basis == target.basis:
        return None, None, ""
    if not local:
        return None, None, "Неизвестна страна налогообложения"
    if component == "total":
        return None, None, "Нужен состав пакета для расчёта налога"
    to_net = target.basis == "net"
    if market == "RU" and asof >= "2025-01-01":
        return "RUB", russian_net if to_net else gross_from_net, "Оценка по НДФЛ"
    if market == "UK" and "2026-04-06" <= asof <= "2027-04-05":
        return "GBP", england_net if to_net else english_gross, "Оценка по PAYE и NI"
    if market == "CH":
        if target.swiss_rate is None:
            return None, None, "Нужна ставка удержаний"
        factor = 1 - target.swiss_rate / 100
        return "CHF", (lambda n: n * factor if to_net else n / factor), f"Удержания по сценарию {target.swiss_rate:g}%".replace(".", ",")
    if market == "AE":
        return None, lambda n: n, "Сценарий ОАЭ без личных удержаний"
    return None, None, "Нет налогового сценария на дату отчёта"


def exchange(value, source, target, rates):
    if source == target and source:
        return value
    if not rates.get(source) or not rates.get(target):
        raise ValueError("В отчёте нет курса валюты")
    return value * rates[source] / rates[target]


def quote(bounds, ccy, period, basis, market, component, local, fx, target, asof=None):
    result = dict(values=[None, None], note="", reason="")
    if not any(n is not None for n in bounds):
        return dict(result, reason="Оплата не раскрыта")
    if pay_shape(dict(low=bounds[0], high=bounds[1])) is None:
        return dict(result, reason="Границы суммы требуют проверки")
    if not ccy:
        return dict(result, reason="Валюта не указана")
    if period not in ("month", "year"):
        return dict(result, reason="Период не указан")
    payroll_ccy, calculate, note = tax_rule(market, basis, target, asof or fx["date"], component, local)
    if not calculate and note:
        return dict(result, reason=note)
    def convert(amount):
        if amount is None:
            return None
        annual = amount * (12 if period == "month" else 1)
        if calculate:
            annual = calculate(exchange(annual, ccy, payroll_ccy or ccy, fx["rub"]))
        displayed = exchange(annual, payroll_ccy or ccy, target.currency, fx["rub"])
        return displayed / (12 if target.period == "month" else 1)
    try:
        values = [convert(v) for v in bounds]
        return dict(result, values=values, rounded=presentation_values(values), note=note)
    except ValueError as error:
        return dict(result, reason=str(error))


def local_employment(row):
    scope, market = row.get("scope"), row["market"]
    if scope == "local":
        return True
    if market == "AE":
        return scope in (None, "", "same_employer") and bool(re.search(r"dubai|дуба", row.get("location", ""), re.I))
    return (not scope and market in ("UK", "CH")
            and bool(re.search(MARKET_PATTERNS[market], row.get("location", ""), re.I)))


def market_view(key, report, fx, target):
    market = report["markets"][key]
    empty_reason = "Нет сопоставимых вакансий" if report.get("include_archived", True) else "Нет сопоставимых открытых вакансий"
    plan = (report.get("planning_ranges") or {}).get(key)
    if plan:
        lo, hi = plan["low"], plan["high"]
        ids = list(dict.fromkeys(s["id"] for side in (lo, hi) for s in side["sources"]))
        bands = [lo["value"], hi["value"]]
        result = quote(bands, plan["currency"], plan["period"], plan["tax"], key, "base", True, fx, target, report.get("asof"))
        sources = {s["id"]: s for side in (lo, hi) for s in side["sources"]}
        archives = [s for s in sources.values() if s["status"] == "archived"]
        years = sorted({s["date"][:4] for s in archives if s.get("date")})
        note = ""
        if archives:
            note = f"Из архива {len(archives)}"
            if years:
                note += " · " + (years[0] if len(years) == 1 else years[0] + "–" + years[-1])
        if plan["state"] == "empty":
            result.update(reason=empty_reason)
        elif plan["state"] == "conflict":
            result.update(values=[None, None], rounded=[None, None], reason="Расчётные границы расходятся")
        return dict(result, ids=ids, archive=note, scope="plan", low_ids=[s["id"] for s in lo["sources"]],
                    high_ids=[s["id"] for s in hi["sources"]])
    # Old, immutable editions contain the IDs of the strict sample. Use those exact rows.
    ids = list(market["ids"])
    if ids:
        # Convert the median actually published, including the original averaging of even samples.
        result = quote(market["local"], market["currency"], "year", "gross", key, "base", True, fx, target, report.get("asof"))
        if key == "RU" and market.get("scenario") and target.basis == "gross":
            result["note"] = "Оценка по НДФЛ"
    else:
        reference = (report.get("russia_pay") or {}).get("archived_reference") if key == "RU" else None
        if reference:
            ids = reference["ids"]
            result = quote([reference["low"], reference["high"]], "RUB", "month", "net", key, "base", True, fx, target, report.get("asof"))
            return dict(result, ids=ids, archive="Архивный ориентир", scope="plan", low_ids=ids, high_ids=ids)
        result = dict(values=[None, None], reason=empty_reason, note="")
    archive = "В архиве" if market["archived"] and market["archived"] == len(ids) else (f"В архиве: {market['archived']}" if market["archived"] else "")
    return dict(result, ids=ids, archive=archive, scope="calc", low_ids=ids, high_ids=ids)


BONUS_ON_BASE = re.compile(
    r"(?:бонус[а-я]*|преми[а-я]*|bonus)\s*(?:составляет|of|is|at|:|—)?\s*"
    r"(?:(до|от|up to|from)\s*)?[~≈]?\s*(\d+(?:[.,]\d+)?)"
    r"\s*(?:%?\s*(?:[–—−-]|до|to)\s*(\d+(?:[.,]\d+)?))?\s*%\s*"
    r"(?:(?:от|of)(?: the)?\s+)?(?:(?:годового\s+)?оклада|(?:annual\s+)?base(?:\s+(?:pay|salary))?)\b", re.I)


def salary_bonus_factors(row):
    """Known multiplier of base pay. A share of fund profits has no such multiplier."""
    quote_text = (row.get("quote") or "").strip()
    shorthand = re.fullmatch(r"[£$€]\s*[\d,.]+[kK]?\s*\+\s*(\d+(?:[.,]\d+)?)\s*%[.!]?", quote_text)
    if shorthand:
        factor = 1 + float(shorthand[1].replace(",", ".")) / 100
        return [factor, factor], False
    for clause in (quote_text, row.get("bonus") or ""):
        match = BONUS_ON_BASE.search(clause)
        if not match:
            continue
        kind, first, last = match.groups()
        lo = 1 + float(first.replace(",", ".")) / 100
        hi = 1 + float(last.replace(",", ".")) / 100 if last else lo
        if lo > hi:
            continue
        kind = (kind or "").lower()
        if not last and kind in ("до", "up to"):
            return [1, hi], True
        if not last and kind in ("от", "from"):
            return [lo, None], False
        return [lo, hi], False
    return None


def package_view(row, fx, target, asof):
    """Disclosed total, or conditional cash including an explicitly quantified bonus."""
    bounds = [row.get("low"), row.get("high")]
    if not pay_shape(row):
        return None
    period = row.get("period")
    amount = row.get("bonus_if_paid")
    if row.get("pay") == "total":
        label = "Полный пакет по объявлению"
    elif isinstance(row.get("total_target"), (float, int)) and row["total_target"] > 0:
        label = "Ориентир полного пакета"
        bounds, period = [row["total_target"]] * 2, "year"
    elif row.get("pay") == "base" and isinstance(amount, (int, float)) and amount > 0 and period in ("month", "year"):
        label = "Фикс с бонусом при выплате"
        bounds = [None if v is None else v * (12 if period == "month" else 1) + amount for v in bounds]
        period = "year"
    elif row.get("pay") == "base":
        terms = salary_bonus_factors(row)
        if not terms:
            return None
        factors, capped = terms
        label = "Фикс с бонусом до указанного предела" if capped else "Фикс с бонусом при выплате"
        bounds = [None if v is None or f is None else v * f for v, f in zip(bounds, factors)]
    else:
        return None
    component = "total" if row.get("pay") == "total" or row.get("total_target") else "base"
    result = quote(bounds, row.get("currency"), period, row.get("tax"), row["market"],
                   component, local_employment(row), fx, target, asof)
    return dict(result, label=label)


def build_view(report, target):
    fx = report["fx"]
    rows = {}
    for row in report["rows"]:
        bounds = [row.get("low"), row.get("high")]
        item = quote(bounds, row.get("currency"), row.get("period"), row.get("tax"), row["market"],
                     row.get("pay"), local_employment(row), fx, target, report.get("asof"))
        try:
            item["fx_only"] = ([exchange(n, row.get("currency"), target.currency, fx["rub"]) if n is not None else None
                                for n in bounds] if pay_shape(row) else [None, None])
        except ValueError:
            item["fx_only"] = [None, None]
        item["fx_rounded"] = presentation_values(item["fx_only"])
        item["package"] = package_view(row, fx, target, report.get("asof"))
        rows[row["id"]] = item
    markets = {k: market_view(k, report, fx, target) for k in MARKETS}
    excluded_archive_ids = set(report.get("excluded_archive_ids", ()))
    for key, market in markets.items():
        values = [rows[uid]["values"][i] for i, side in enumerate(("low_ids", "high_ids"))
                  for uid in market[side] if uid in rows and rows[uid]["values"][i] is not None]
        market["spread"] = [min(values), max(values)] if values else []
        market["spread_rounded"] = presentation_values(market["spread"])
        if (report.get("planning_ranges") or {}).get(key, {}).get("method") == "all_verified":
            kept = set(market["ids"])
            counts = dict(priced=0, role=0, geography=0, conditions=0)
            if not report.get("include_archived", True):
                counts["archive"] = 0
            for row in report["rows"]:
                if row["market"] != key or not pay_shape(row):
                    continue
                counts["priced"] += 1
                if row["id"] not in kept:
                    group = ("archive" if row["id"] in excluded_archive_ids else
                             "role" if row.get("relevance") != "direct" else
                             "geography" if row.get("scope") in ("international_remote", "relocation", "multiple_locations")
                             else "conditions")
                    counts[group] += 1
            market["selection"] = counts
    offer = quote(report["offer"], "USD", "year", "net", "AE", "base", True, fx, target)
    scenario = None
    if bonus := report.get("offer_bonus"):
        bounds = [v * (1 + p / 100) for v, p in zip(report["offer"], bonus["percent"])]
        scenario = {**quote(bounds, "USD", "year", "net", "AE", "base", True, fx, target), **bonus}
    return dict(currency=target.currency, period=target.period, basis=target.basis, swiss_rate=target.swiss_rate,
                unit=target.unit, include_archived=report.get("include_archived", True),
                offer=offer, offer_package=scenario, markets=markets, rows=rows)
