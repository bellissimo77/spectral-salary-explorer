"""One snapshot, one compensation model. Amounts retain their original tax basis."""
from datetime import date, timedelta
import math
import re
from pathlib import Path
import xml.etree.ElementTree as ET
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
MARKETS = {"UK": ("Лондон", "GBP"), "CH": ("Швейцария", "CHF"), "RU": ("Россия", "RUB")}
FNS = "https://www.nalog.gov.ru/rn64/news/activities_fts/16639359/"
UAE = "https://u.ae/en/about-the-uae/fact-sheet"
BENCH = "https://spectraltechnologies.com/ru/careers/senior-swe"
OFFER_BONUS = {"percent": [50, 100], "source": BENCH, "corroboration": "https://getmatch.ru/vacancies/36375-senior-c-swe",
               "quote": "avg +50−100% годового дохода", "assumption": "Проценты применены к годовому фиксу. Выплата зависит от PnL и личного результата."}
POLICY = "Единая вилка с правилами исключений"
TAX_NOTE = "Россия: постоянный налоговый резидент, обычная зарплата за полный год, один работодатель, без вычетов, льгот и иных доходов. Шкала НДФЛ 2026 года."
METHOD = "Медиана нижних и медиана верхних границ независимых двусторонних вилок. Только прямые локальные аналоги с установленным типом оклада. Учитываются архивы за последние 12 месяцев и открытые вакансии, проверенные в месяце снимка или замеченные сборщиком за 31 день до его начала. Цифры рекрутеров Великобритании трактуются как gross по местной конвенции. При n=1 показано одно предложение."
EXCEPTIONS = "Внутри вилки оценивайте уровень ответственности за критический путь, биржевые подключения и измеримый вклад. Выход за потолок — по решению руководителя найма и финансов при подтверждённом конкурирующем пакете. Утрачиваемый гарантированный бонус можно компенсировать разовой выплатой. Страна кандидата ставку не определяет."

def rates(xml):
    root = ET.fromstring(xml)
    when = date.fromisoformat("-".join(reversed(root.attrib["Date"].split("."))))
    rub = {"RUB": 1.0}
    for v in root.findall("Valute"):
        code = v.findtext("CharCode")
        if code in {"USD","EUR","GBP","CHF","AED"}:
            rub[code] = float(v.findtext("Value").replace(",",".")) / int(v.findtext("Nominal"))
    if set(rub) != {"RUB","USD","EUR","GBP","CHF","AED"} or min(rub.values()) <= 0:
        raise ValueError("Неполная таблица курсов ЦБ")
    return {"date":when.isoformat(), "rub":rub, "url":"https://www.cbr.ru/currency_base/daily/?UniDbQuery.Posted=True&UniDbQuery.To="+when.strftime("%d.%m.%Y")}

RU_BRACKETS = ((2400000,.13),(5000000,.15),(20000000,.18),(50000000,.20),(math.inf,.22))

def gross_from_net(n):
    if n is None: return None
    acc = 0.0
    for upper, pct in RU_BRACKETS:
        cap = (upper-acc)*(1-pct)
        if n <= cap: return acc + n/(1-pct)
        n -= cap
        acc = upper

def england_net(gross):
    """Annual PAYE + category A employee NI for England, tax year 2026/27."""
    if gross is None:return None
    allowance=max(0,12570-max(0,gross-100000)/2)
    taxable=max(0,gross-allowance)
    tax=.20*min(taxable,37700)+.40*min(max(0,taxable-37700),125140-37700)+.45*max(0,taxable-125140)
    ni=.08*max(0,min(gross,50270)-12570)+.02*max(0,gross-50270)
    return gross-tax-ni


_NUMBER = r"\d+(?:(?:[,\s]\d{3})+)?(?:\.\d+)?"
_SCALE = r"[kк]|тыс(?:яч(?:и|а)?)?\.?"
_CURRENCY = r"[$£€₽]|GBP|EUR|RUB|USD|CHF|AED|руб\.?"
_AFTER_PLUS = (r"$|[/,;)]|\.(?:\s|$)|per\s+(?:annum|year|month)\b|в\s+(?:год|месяц)\b|"
               r"(?:annually|monthly|годовых|gross|net)\b(?=\s*(?:$|[/,;.)]))")
_OPEN_RANGE = re.compile(
    rf"(?<![\d.])({_NUMBER})\s*({_SCALE})?\s*(?:{_CURRENCY})?\s*(?:[-–—]|\bдо\b|\bto\b)\s*"
    rf"(?:{_CURRENCY})?\s*({_NUMBER})\s*({_SCALE})?\s*(?:{_CURRENCY})?\s*\+"
    rf"(?=\s*(?:(?:{_CURRENCY})\s*)?(?:{_AFTER_PLUS}))",
    re.I,
)

_OPEN_CEILING = re.compile(
    rf"(?:\bдо|\bup to|\bmaximum(?: of)?)\s*(?:{_CURRENCY})?\s*({_NUMBER})\s*({_SCALE})?\s*(?:{_CURRENCY})?\s*\+"
    rf"(?=\s*(?:(?:{_CURRENCY})\s*)?(?:{_AFTER_PLUS}|на руки\b|до вычета\b))", re.I)


def has_open_upper(row):
    """A plus on the quoted upper amount allows higher offers; a plus before a bonus does not."""
    low, high = row.get("low"), row.get("high")
    if high is None:
        return False
    quote = row.get("quote")
    if not quote:
        return bool(row.get("upper_open"))
    if low is None:
        return any(float(re.sub(r"[\s,]", "", value)) * (1000 if unit else 1) == high
                   for value, unit in _OPEN_CEILING.findall(quote))
    for lower, lower_unit, upper, upper_unit in _OPEN_RANGE.findall(quote):
        lo, hi = (float(re.sub(r"[\s,]", "", value)) for value in (lower, upper))
        if lower_unit or (upper_unit and lo <= hi):
            lo *= 1000
        if upper_unit:
            hi *= 1000
        if (lo, hi) == (low, high):
            return True
    return False


def mark_open_bounds(row):
    row["upper_open"] = has_open_upper(row)
    if row.get("pay_history"):
        row["pay_history"] = [{**entry, "upper_open": has_open_upper(entry)} for entry in row["pay_history"]]

def normalise(row, fx):
    r = dict(row)
    mark_open_bounds(r)
    r.setdefault("currency","")
    factor = {"month": 12, "year": 1}.get(r["period"])
    rate = fx["rub"].get(r["currency"])
    annual = [float(r[side])*factor if factor and isinstance(r.get(side),(int,float)) and r[side]>0 else None for side in ("low","high")]
    usd = [None if x is None or rate is None else x*rate/fx["rub"]["USD"] for x in annual]
    gross = [None,None]
    scenario = r["market"] == "RU" and r["tax"] == "net" and r["currency"] == "RUB" and r["pay"] == "base"
    if scenario:
        gross = [None if x is None else gross_from_net(x)/fx["rub"]["USD"] for x in annual]
    elif r["tax"] == "gross" and r["pay"] == "base":
        gross = usd[:]
    net_scenario = [None,None]
    if r["market"]=="UK" and r["currency"]=="GBP" and r["tax"]=="gross" and r["pay"] in ("base","total") and "2026-04-06"<=fx["date"]<="2027-04-05":
        net_scenario = [england_net(x) for x in annual]
    bonus=r.get("bonus_if_paid")
    total=annual[:] if r["pay"]=="total" else [None,None]
    if r["pay"]=="base" and isinstance(bonus,(int,float)):
        total=[None if x is None else x+bonus for x in annual]
    r.update(annual=annual, usd=usd, gross_usd=gross, scenario=scenario,
             net_scenario=net_scenario,annual_total=total,bonus_if_paid=bonus)
    return r

def eligibility(r, adjacent=False):
    verification=r.get("verification") or {}
    if verification.get("outcome") in ("closed","unavailable","unconfirmed","not_checked"):
        return verification["label"]+". "+verification["reason"]
    if r.get("outdated"):return "Вне временного окна снимка"
    if has_open_upper(r):return "После верхней суммы стоит «+». Максимальный оклад не установлен."
    if r["status"]=="unknown":return "Статус вакансии не подтверждён"
    if r["market"] not in MARKETS: return "Пакет Spectral для сравнения"
    if r.get("scope") in ("international_remote","same_employer","relocation","unspecified"): return "Отдельная альтернатива вне локальной выборки"
    if r.get("exclude") or r.get("excluded"): return str(r.get("exclude") or r.get("excluded"))
    if r.get("scope")=="multiple_locations": return "Указаны несколько локаций. Отдельная ставка для выбранного рынка не подтверждена."
    if r["relevance"] not in (("direct","adjacent") if adjacent else ("direct",)): return "Смежная роль или обзор"
    if r.get("period") == "unknown": return "Не указан период оплаты"
    if None in r["annual"]: return "Нет полной двусторонней вилки"
    if r["low"]==r["high"]: return "Указана одна сумма. Две границы оклада не опубликованы."
    if r["pay"] != "base": return "Указан пакет или не установлено, что это оклад"
    if None in r["gross_usd"]: return "Основа оплаты не установлена для сравнения"
    return ""

def interval(rs):
    if not rs: return {"n":0,"usd":[None,None],"ids":[]}
    return {"n":len(rs),"usd":[median(r["gross_usd"][i] for r in rs) for i in (0,1)],"ids":[r["id"] for r in rs]}

def independent(rows):
    seen=set()
    for r in sorted(rows,key=lambda x:(x["status"]=="active",x.get("published") or ""),reverse=True):
        k = r.get("independent_key") or r["url"]
        if k not in seen:
            seen.add(k)
            yield r

def market_summary(market, base, broad, without_archives, fx):
    name, ccy = MARKETS[market]
    chosen = interval(base)
    active = [r for r in base if r["status"]=="active"]
    biggest = max(base,key=lambda r:r["gross_usd"][1],default=None)
    mixed = any(r["scenario"] for r in base)
    placed = [r for r in base if r.get("published")]
    chosen.update(name=name,currency=ccy,local=[x*fx["rub"]["USD"]/fx["rub"][ccy] if x is not None else None for x in chosen["usd"]],
                  active=len(active), archived=sum(r["status"]=="archived" for r in base),
                  cities=sorted({r["location"] for r in base}), scenario=mixed,
                  dates=sorted(r["published"] for r in placed),
                  confidence="ограниченная" if len(base)>=3 and len(active)>=2 else "низкая",
                  scenarios={"Прямые и смежные":interval(broad),"Без архивных":interval(without_archives),"Только открытые":interval(active),"Без наибольшего потолка":interval([r for r in base if r!=biggest])},
                  largest=biggest["id"] if biggest else None,
                  above=sum(r["gross_usd"][1]>300000 for r in base), floor_covers=sum(r["gross_usd"][1]<=180000 for r in base))
    return chosen


def evaluate(raw, fx, month, demo=False):
    rows = [normalise(r,fx) for r in raw]
    start = str(int(month[:4])-1)+month[4:]+"-01"
    for r in rows:
        pub = r.get("published")
        # A dated daily sighting carries at most 31 days into a new monthly cut.
        recent_feed=(r.get("observed_at") and r["checked"][:7]<=month and
                     (date.fromisoformat(month+"-01")-date.fromisoformat(r["checked"])).days<=31)
        r["outdated"] = (r.get("scope")=="historical" or
                         (r["status"]=="active" and r["checked"][:7]!=month and not recent_feed) or
                         (r["status"]!="active" and (not pub or pub<start)) or
                         (pub and pub[:7]>month))

    result = {}
    for market in MARKETS:
        local = [r for r in rows if r["market"]==market]
        base = list(independent(r for r in local if not eligibility(r)))
        broad = list(independent(r for r in local if not eligibility(r,True)))
        without_archives = list(independent(r for r in local if not eligibility(r) and r["status"]!="archived"))
        chosen = market_summary(market, base, broad, without_archives, fx)
        result[market]=chosen
        for r in local:
            r["included"]=r["id"] in chosen["ids"]
            r["effect"]="В основной вилке. Обе границы участвуют в расчёте медиан." if r["included"] else eligibility(r) or "Повтор независимой вакансии"
    for r in rows:
        if r["market"]=="AE":r.update(included=False,effect="Пакет Spectral; вне трёх локальных рынков.")
    from .planning import planning_ranges
    return {"month":month,"demo":demo,"fx":fx,"markets":result,"rows":rows,"planning_ranges":planning_ranges(rows, month, fx),"method":METHOD,"exceptions":EXCEPTIONS,"policy":POLICY,
            "offer":[180000,300000],"offer_bonus":dict(OFFER_BONUS),"n":sum(m["n"] for m in result.values()),"active":sum(m["active"] for m in result.values()),"tax_note":TAX_NOTE}
