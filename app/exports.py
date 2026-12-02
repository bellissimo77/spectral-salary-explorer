"""Export an immutable report snapshot. Excel exposes each transformation as a formula."""
import io
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from html.parser import HTMLParser
from itertools import groupby
from xml.sax.saxutils import escape, quoteattr
from urllib.parse import urlsplit

from . import model
from .pay_display import presentation_values
from .analysis import EVIDENCE_SHAPES, EVIDENCE_STATUSES, explain


MARKET = {k: v[0] for k, v in model.MARKETS.items()} | {"AE": "Дубай"}
STATUS = {"active": "Открыта", "archived": "В архиве", "unknown": "Не подтверждён"}
GRADE = {"direct": "Прямой аналог", "adjacent": "Смежная роль", "context": "Контекст"}
PAY = {"base": "Оклад", "total": "Полная компенсация", "unspecified": "Не уточнено"}
PERIOD = {"month":"Месяц","year":"Год","unknown":"Не указан"}
TAX = {"gross": "До налогов", "net": "На руки", "unknown": "Не уточнено"}
AMOUNT_FORMAT = '#,##0;[Red](#,##0);0'
DATE_FORMAT = "dd.mm.yyyy"


def number(x):
    return "—" if x is None else f"{x:,.0f}".replace(",", " ")


def band(values):
    lo, hi = values
    return f"{number(lo)} – {number(hi)}" if lo is not None and hi is not None else "Нет оценки"


def salary_terms(row):
    lo, hi = row.get("low"), row.get("high")
    if lo is None and hi is None:
        return ""
    value = (f"до {number(hi)}" if lo is None else f"от {number(lo)}" if hi is None
             else number(lo) if lo == hi else band([lo, hi]))
    if row.get("upper_open"):
        value += "+"
    period = {"month":"мес.", "year":"год"}.get(row.get("period"), "период не указан")
    return f"{value} {row.get('currency') or row.get('currency_symbol') or ''} / {period} · {TAX.get(row.get('tax'), '')}"


PLANNING_TIERS = {"open_base": "Подтверждённый открытый оклад",
                  "open_salary": "Сумма открытой вакансии с оговорками",
                  "archived_base": "Архивный оклад", "archived_salary": "Оплата в архивных объявлениях",
                  "combined": "Все сопоставимые публикации", "open_only": "Открытые вакансии"}
PLANNING_SIDES = (("low", "Нижняя"), ("high", "Верхняя"))


def planning_units(plan):
    period = "в месяц" if plan["period"] == "month" else "в год"
    return f"{plan['currency']} {TAX[plan['tax']].lower()} {period}"


def planning_summary(plan):
    low, high = (plan[side]["value"] for side, _ in PLANNING_SIDES)
    if plan["state"] == "conflict":
        return f"Границы расходятся (от {number(low)}, до {number(high)}) · {planning_units(plan)}"
    if low is None and high is None:
        return "Недостаточно данных"
    amount = band([low, high]) if low is not None and high is not None else (
        f"от {number(low)}" if low is not None else f"до {number(high)}")
    return f"{amount} {planning_units(plan)}"


def russian_reference_note(report):
    if plan := report.get("planning_ranges", {}).get("RU"):
        return "Ориентир для найма по России · " + planning_summary(plan) + "."
    observed=(report.get("russia_pay") or {}).get("archived_reference")
    if report["markets"]["RU"]["n"] or not observed:
        return ""
    floor_ids = set(report["russia_pay"].get("open_floors", []))
    floors = [f"{r['company']} — от {number(r['low'])} рублей на руки в месяц" for r in report["rows"] if r["id"] in floor_ids]
    return (f"Россия · архивный ориентир {band([observed['low'],observed['high']])} рублей на руки в месяц. "
            f"Месяц публикации {observed['published_month']}, наблюдений {len(observed['ids'])}. "
            "Открытых вакансий с подтверждёнными обеими границами оклада в расчёте нет." +
            (" В открытом наборе " + ", ".join(floors) + "." if floors else ""))


FACTORS = (("fx", "Курс валют"), ("salary", "Оклад в исходной валюте"),
           ("composition", "Состав прежней выборки"), ("new", "Новые вакансии"))


def report_label(d):
    stage = "Срез сбора · до проверки" if d.get("ledger") else "Черновик" if d.get("preview") else "Утверждён"
    if isinstance(d.get("id"),int):stage+=f" · № {d['id']}"
    return ("Тест на сохранённых ответах · " if d.get("replay") else "Демо · " if d["demo"] else "") + stage


def archive_scope_label(report):
    return "С архивными вакансиями" if report.get("include_archived", True) else "Только открытые вакансии"


def priced_link(row):
    return row.get("salary_url") or row["url"]


def regional_sources(report):
    scope=report["collection_coverage"].get("source_scope")
    return scope=="regional" if scope else not report["demo"]


def source_summary(coverage):
    totals=coverage.get("source_totals")
    if totals is None:
        return "В этом снимке разбивка источников по рынкам не сохранена."
    return f"Ответили источники — {totals['responded']} из {totals['attempted']}."


def london_disclosure(comparison):
    v = comparison.get("london")
    if not v:
        return ""
    return (f"Лондон, {v['n']} открытых карточек прямых и смежных ролей. "
            f"Сумма бонуса раскрыта в {v['bonus_amount']}, численная полная компенсация — в {v['tc_amount']}.")



def training_rate(fx):
    return (urlsplit(fx.get("url") or "").hostname or "").endswith(".invalid")



def training_anchor(url):
    parsed = urlsplit(url)
    if parsed.hostname == "demo.invalid" and parsed.path == "/london-hft":
        return "london-hft"
    if parsed.hostname == "training.invalid":
        slug = parsed.path.rstrip("/").rsplit("/", 1)[-1]
        return "rates" if slug == "rate" else slug
    return None


@lru_cache(maxsize=1)
def training_conditions():
    """Use exactly the same exercise text in downloaded files and on the website."""
    class Sections(HTMLParser):
        def __init__(self):
            super().__init__()
            self.sections = {}
            self.current = self.field = None

        def handle_starttag(self, tag, attrs):
            if tag == "section":
                self.current = dict(attrs).get("id")
                if self.current:
                    self.sections[self.current] = {"h2": "", "p": ""}
            elif self.current and tag in ("h2", "p"):
                self.field = tag

        def handle_endtag(self, tag):
            if tag == "section":
                self.current = self.field = None
            elif tag == self.field:
                self.field = None

        def handle_data(self, data):
            if self.current and self.field:
                self.sections[self.current][self.field] += data

    parser = Sections()
    parser.feed((model.ROOT / "examples/january-source.html").read_text(encoding="utf-8"))
    return parser.sections


def source_target(url):
    anchor = training_anchor(url)
    if anchor and anchor in training_conditions():
        row = list(training_conditions()).index(anchor) + 2
        return f"#'Учебные условия'!A{row}"
    return url


def changes_summary(change):
    if not change:
        return "Нет снимка за предыдущий календарный месяц."
    base = "Сравнение с предыдущим снимком этого месяца. " if change.get("kind") == "revision" else ""
    text = base + f"Новых вакансий {len(change['new'])}, изменённых {len(change['updated'])}."
    if "new_priced" in change:
        text += (f" С оплатой среди новых — {len(change['new_priced'])}. "
                 f"Впервые раскрыли сумму в прежних вакансиях — {len(change.get('disclosed', []))}.")
    return text


def change_factors(change):
    if not change:
        return {}
    if "factors" in change:
        return change["factors"]
    # Retain exactly the decomposition available in a legacy frozen snapshot.
    return change.get("markets", {})


def as_date(s):
    """Excel serial, sortable with an ordinary date format."""
    return (date.fromisoformat(s[:10]) - date(1899, 12, 30)).days if s else None


def moscow_excel_time(iso):
    if not iso:
        return None
    observed = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    local = observed.astimezone(timezone(timedelta(hours=3))).replace(tzinfo=None)
    return (local - datetime(1899, 12, 30)) / timedelta(days=1)


def formula(code, cached):
    return {"f": "=" + code, "v": cached}


def sheet(name, widths, rows, headers=(1,), titles=(), formats=(), freeze=1):
    for row in rows:
        for i,value in enumerate(row):
            if isinstance(value,str) and value.startswith(("https://","http://")) and len(value)<=255 and "\n" not in value:
                target=source_target(value)
                label="Учебное условие" if target != value else value
                dest=target.replace('"','""')
                display=label.replace('"','""')
                row[i]=formula(f'HYPERLINK("{dest}","{display}")',label)
    return dict(name=name, widths=widths, rows=rows, headers=headers, titles=titles, formats=formats, freeze=freeze)


def planning_sheet(plans, records):
    rows = [["Рынок", "Граница", "Медиана", "Единицы", "Вакансий", "Основание", "Ориентир по рынку"]]
    details = []
    details_header = 3 + len(PLANNING_SIDES) * len(plans)
    for market, plan in plans.items():
        for side, label in PLANNING_SIDES:
            data = plan[side]
            start = details_header + len(details) + 1
            for source in data["sources"]:
                details.append([MARKET[market], label, source["value"], planning_units(plan), as_date(source["date"]),
                                source["company"], source["role"], STATUS[source["status"]], PAY[source["pay"]],
                                source["url"], " ".join(source["notes"]), salary_terms(records.get(source["id"], {})),
                                as_date(source.get("checked"))])
            end = details_header + len(details)
            median = formula(f"MEDIAN(C{start}:C{end})", data["value"]) if data["sources"] else None
            rows.append([MARKET[market], label, median, planning_units(plan), data["n"],
                         PLANNING_TIERS.get(data["tier"], "Нет данных"), planning_summary(plan)])
    rows.extend([[], ["Рынок", "Граница", "Сумма", "Единицы", "Дата", "Компания / рекрутер",
                      "Вакансия", "Статус", "Вид оплаты", "Источник суммы", "Оговорки", "Условия в объявлении", "Проверено"], *details])
    formats = [(f"C2:C{len(rows)}", AMOUNT_FORMAT)]
    if details:
        formats.append((f"E{details_header+1}:E{len(rows)}", DATE_FORMAT))
        formats.append((f"M{details_header+1}:M{len(rows)}", DATE_FORMAT))
    return {**sheet("Ориентиры найма", [16,13,16,24,16,36,50,16,22,55,64,43,16], rows,
                    headers=(1, details_header), formats=formats), "wrap_body": True}


def hr_amount(quote):
    lo, hi = presentation_values(quote["values"])
    if lo is None and hi is None:
        return quote["reason"]
    if lo is None:
        return "до " + number(hi)
    if hi is None:
        return "от " + number(lo)
    return number(lo) if lo == hi else number(lo) + " – " + number(hi)


def market_terms(report, key):
    if not report["display"]["markets"][key]["ids"]:
        return ""
    plan = (report.get("planning_ranges") or {}).get(key)
    if plan and any(src["pay"] == "unspecified" for side, _ in PLANNING_SIDES for src in plan[side]["sources"]):
        return "Оплата в объявлениях"
    return "Оклад"


def hr_sheets(report, records):
    view, fx = report["display"], report["fx"]
    unit = view["unit"]
    summary = [["Рынок", "От", "До", "Формат", "Вакансий в основе", "Условия"],
               ["Дубай", *presentation_values(view["offer"]["values"]), unit, None, "Фикс и отдельная доля прибыли. " +
                (view["offer"]["reason"] or view["offer"]["note"])]]
    for key in model.MARKETS:
        market = view["markets"][key]
        notes = [market_terms(report, key), market["reason"] or market["note"], market["archive"]]
        summary.append([MARKET[key], *presentation_values(market["values"]), unit, len(market["ids"]), ". ".join(filter(None, notes))])
    if pkg := view.get("offer_package"):
        summary.append(["Дубай с годовым бонусом", *pkg["rounded"], unit, None, pkg["assumption"], pkg["source"]])
    summary.extend([[], ["Выборка вакансий", archive_scope_label(report)],
                    ["Отчёт", report_label(report), report["asof"]], ["Курс", fx["date"], fx["url"]]])
    if report.get("view"):
        summary.append(["Версия среза", report["view"]])
    if view["swiss_rate"] is not None:
        summary.append(["Сценарий Швейцарии", "Суммарные удержания сотрудника, %", view["swiss_rate"]])
    salaries = [["Компания", "Вакансия", "Рынок", "От", "До", "Формат", "Состав оплаты", "Условия пересчёта",
                 "В объявлении", "Граница ориентира", "Статус вакансии", "Источник суммы", "С бонусом / пакет от", "С бонусом / пакет до", "Условия бонуса или пакета"]]
    formats = [(f"D2:D{max(2, len(records)+1)}", AMOUNT_FORMAT)]
    for i, row in enumerate(records, 2):
        item = view["rows"][row["id"]]
        market = view["markets"].get(row["market"], {})
        sides = [label for side, label in PLANNING_SIDES if row["id"] in market.get(side + "_ids", [])]
        pkg = item.get("package") or {}
        salaries.append([row["company"], row["role"], MARKET.get(row["market"], row["market"]),
                         *presentation_values(item["values"]), unit, PAY[row["pay"]], item["reason"] or item["note"],
                         salary_terms(row), ", ".join(sides), STATUS[row["status"]], priced_link(row),
                         *presentation_values(pkg.get("values", [None, None])), ". ".join(filter(None, (pkg.get("label"), pkg.get("reason"), row.get("bonus"))))])
        formats.append((f"E{i}:E{i}", '#,##0"+"' if model.has_open_upper(row) else AMOUNT_FORMAT))
    return [{**sheet("Сводка для HR", [26,32,55,38,19,62,56], summary, formats=[("B2:C6", AMOUNT_FORMAT)]), "wrap_body": True},
            {**sheet("Оплата для сравнения", [27,48,17,18,18,36,23,42,45,20,19,55,23,23,55], salaries,
                     formats=formats), "wrap_body": True}]


def workbook_spec(report):
    d = report if "comparison" in report else explain(report)
    fx = d["fx"]
    markets = {k:d["markets"][k] for k in model.MARKETS}
    records = sorted(d["rows"], key=lambda r: (r["market"], not r.get("included"), r["id"]))
    upper_formats = []
    for is_open, group in groupby(enumerate(records, 2), key=lambda entry: model.has_open_upper(entry[1])):
        indices = [index for index, _ in group]
        upper_formats.append((f"O{indices[0]}:O{indices[-1]}", '#,##0"+"' if is_open else AMOUNT_FORMAT))
    data = [["ID · ссылка на источник", "Компания / рекрутер", "Вакансия", "Рынок", "Локация", "Релевантность", "Статус",
             "Опубликовано", "Проверено", "Период", "Валюта", "Налоги", "Вид оплаты", "От", "До",
             "Цитата источника", "Переменная часть", "Участие в расчёте", "Основание", "Первоисточник",
             "Ключ независимости", "Примечания", "Область наблюдения", "Бонус при выплате, за год",
             "Источник суммы", "Другие публикации", "Впервые замечена", "Последняя проверка сборщиком",
             "Целевой полный пакет за год в исходной валюте", "Решение аналитика", "Что уточнить"]]
    builds = [["ID", "Рынок", "В выборке", "Периодов в году", "RUB за единицу", "За год от, исходная валюта",
               "За год до, исходная валюта", "За год от, USD*", "За год до, USD*", "Ступень НДФЛ от",
               "Ступень НДФЛ до", "Оклад gross от, USD", "Оклад gross до, USD", "Статус", "Исходная валюта",
               "На руки от, в источнике", "На руки до, в источнике", "На руки от, сценарий GBP",
               "На руки до, сценарий GBP", "Бонус при выплате", "Полная компенсация от",
               "Полная компенсация до", "Основа полной компенсации"]]
    fx_rows = [["Валюта", "RUB за 1 ед.", "Дата курса", "Источник"]]
    currency_rows = {}
    for ccy, rate in sorted(fx["rub"].items()):
        currency_rows[ccy] = len(fx_rows) + 1
        fx_rows.append([ccy, rate, as_date(fx["date"]), fx["url"]])
    if training_rate(fx):
        fx_rows.append(["Учебный курс из сценария"])
    fx_rows += [[], ["НДФЛ · резидент РФ", "Нижняя граница net, RUB", "Нижняя граница gross, RUB", "Ставка"]]
    tax_header = len(fx_rows)
    lower = lower_net = 0
    tax_rows = []
    for upper, pct in model.RU_BRACKETS:
        tax_rows.append((lower, lower_net, pct))
        fx_rows.append([len(tax_rows), lower_net, lower, pct])
        if math.isfinite(upper):
            lower_net += (upper-lower)*(1-pct)
            lower = upper
    tax_start, tax_end = tax_header+1, len(fx_rows)
    fx_rows += [[], ["Условия", d["tax_note"]], ["Шкала налога", model.FNS],
                ["Доход на руки в Англии", "Сценарий HMRC 2026/27, резидент Англии, обычный наёмный работник, NI A. Только указанный денежный доход, без студенческого займа, пенсионных взносов и иных вычетов."],
                ["Ставки HMRC", "https://www.gov.uk/guidance/rates-and-thresholds-for-employers-2026-to-2027"],
                ["Personal Allowance", "https://www.gov.uk/income-tax-rates"]]
    dollar = f"'Курсы'!$B${currency_rows['USD']}"
    nums = {}
    for i, r in enumerate(records, 2):
        nums[r["id"]] = i
        safe_id = r["id"].replace('"','""')
        link_col = "Y" if (r.get("low") is not None or r.get("high") is not None) else "T"
        target=source_target(priced_link(r))
        link_argument=f'"{target}"' if target!=priced_link(r) else f"{link_col}{i}"
        source_id = formula(f'HYPERLINK({link_argument},"{safe_id}")',r["id"]) if len(target)<=255 and len(safe_id)<=255 else r["id"]
        details = [source_id, r["company"], r["role"], MARKET.get(r["market"], r["market"]), r["location"],
                   GRADE[r["relevance"]], STATUS[r["status"]], as_date(r.get("published")), as_date(r["checked"]),
                   PERIOD.get(r["period"]), r["currency"] or r.get("currency_symbol",""), TAX[r["tax"]], PAY[r["pay"]],
                   r.get("low"), r.get("high"), r.get("quote"), r.get("bonus"), r.get("effect"), r.get("rationale"),
                   r["url"], r.get("independent_key"), r.get("notes"), r.get("scope"), r.get("bonus_if_paid"),
                   priced_link(r) if r.get("low") is not None or r.get("high") is not None else None,
                   "\n".join(url for url in r.get("links", []) if url != r["url"]), as_date(r.get("first_seen")), as_date(r.get("last_seen")), r.get("total_target"), r.get("review_note"), r.get("clarification")]
        data.append(details)
        factor = {"month":12,"year":1}.get(r["period"])
        src = "'Вакансии'!"
        lookup = f"VLOOKUP({src}K{i},'Курсы'!$A$2:$B${len(currency_rows)+1},2,FALSE)"
        build = [r["id"], details[3], 1 if r.get("included") else 0,
                 formula(f'IF({src}J{i}="Месяц",12,IF({src}J{i}="Год",1,""))', factor),
                 formula(f'IFERROR({lookup},"")', fx["rub"].get(r["currency"]))]
        for j,c in enumerate("NO"):
            build.append(formula(f'IF(OR({src}{c}{i}="",D{i}=""),"",{src}{c}{i}*D{i})', r["annual"][j]))
        for j,c in enumerate("FG"):
            build.append(formula(f'IF(OR({c}{i}="",E{i}=""),"",{c}{i}*E{i}/{dollar})', r["usd"][j]))
        for j,c in enumerate("FG"):
            annual = r["annual"][j]
            ix = sum(annual >= q[1] for q in tax_rows) if annual is not None else None
            build.append(formula(f'IF({c}{i}="","",MATCH({c}{i},\'Курсы\'!$B${tax_start}:$B${tax_end},1))', ix) if r["scenario"] else None)
        for j,(amt,idx,usd) in enumerate(zip("FG","JK","HI")):
            if r["scenario"]:
                tab = "'Курсы'!"
                nr = f"INDEX({tab}$B${tax_start}:$B${tax_end},{idx}{i})"
                gr = f"INDEX({tab}$C${tax_start}:$C${tax_end},{idx}{i})"
                tax = f"INDEX({tab}$D${tax_start}:$D${tax_end},{idx}{i})"
                expr = f"({gr}+({amt}{i}-{nr})/(1-{tax}))/{dollar}"
            elif r["tax"] == "gross" and r["pay"] == "base":
                expr = f"{usd}{i}"
            else:
                build.append(None)
                continue
            build.append(formula(f'IF({amt}{i}="","",{expr})', r["gross_usd"][j]))
        build.append(details[6])
        build.append(r["currency"])
        for j,c in enumerate("FG"):
            expr = f'IF({c}{i}="","",{c}{i})'
            build.append(formula(expr,r["annual"][j]) if r["tax"]=="net" else None)
        # HMRC scenarios are frozen model outputs, with their assumptions on «Курсы».
        build.extend(r.get("net_scenario",[None,None]))
        bonus = r.get("bonus_if_paid")
        build.append(formula(f"{src}X{i}",bonus) if bonus is not None else None)
        total=r.get("annual_total",[None,None])
        for j,c in enumerate("FG"):
            if total[j] is None:
                build.append(None)
            else:
                expr = f"{c}{i}+T{i}" if r["pay"]=="base" and bonus is not None else f"{c}{i}"
                build.append(formula(expr,total[j]))
        if any(v is not None for v in total):
            build.append("Сценарий · бонус выплачен целиком" if r["pay"]=="base" else "Опубликованная полная компенсация")
        else:
            build.append("Сумма неизвестна")
        builds.append(build)

    mode = report_label(d)
    summary = [[], ["Зарплаты Senior C++"], [f"{mode} · {d['month']} · оклад до налогов за год · {archive_scope_label(d)}"],
               [], ["Рынок", "Валюта", "В расчёте", "Открыты", "От, местная", "До, местная", "От, USD", "До, USD", "Уверенность", "Сверка от, USD", "Сверка до, USD", "Что подтверждено"]]
    scenarios = [["Рынок", "Выборка", "Вакансий", "От, USD gross / год", "До, USD gross / год", "Вакансии, ID"]]
    for i, (k,m) in enumerate(markets.items(), 6):
        ids = sorted(nums[key] for key in m["ids"])
        row = [m["name"], m["currency"], 0, m["active"], None, None, None, None, m["confidence"], None, None]
        if ids:
            beg,end = ids[0], ids[-1]
            if end-beg+1 != len(ids):
                raise ValueError("Разрыв в группе вакансий для расчёта медианы")
            col = f"'Пересчёт'!C{beg}:C{end}"
            row[2] = formula(f"SUM({col})", m["n"])
            row[3] = formula(f'COUNTIF(\'Пересчёт\'!N{beg}:N{end},"Открыта")', m["active"])
            local = f"'Курсы'!$B${currency_rows[m['currency']]}"
            for j,c in enumerate("LM"):
                usd = "GH"[j]
                row[4+j] = formula(f"{usd}{i}*{dollar}/{local}", m["local"][j])
                row[6+j] = formula(f"MEDIAN('Пересчёт'!{c}{beg}:{c}{end})", m["usd"][j])
                row[9+j] = formula(f"{usd}{i}-'Сценарии'!{'DE'[j]}{len(scenarios)+1}", 0)
        summary.append(row + [(russian_reference_note(d) if k=="RU" else "") or m["estimate_label"]])
        for title, v in [("Основная выборка", m), *m["scenarios"].items()]:
            scenarios.append([m["name"], title, v["n"], *v["usd"], ", ".join(v["ids"])[:32767]])
    summary += [[], [d["policy"]], [f"Дубай · {band(d['offer'])} USD на руки за год + доля прибыли."],
                [d["exceptions"]], [], [d["method"]], [f"В отчёте {len(records)} записей. * За год в USD сохраняет исходный вид оплаты и налогообложение."],
                ["Сверка показывает разницу между расчётом Excel и версией отчёта. Ноль означает совпадение."]]
    changes = d.get("delta") or d.get("changes")
    heading = "С прошлого утверждения" if changes and changes.get("kind") == "revision" else "Что изменилось"
    summary += [[], [heading], [changes_summary(changes)]]
    if changes and changes.get("assessment"):
        summary.append([changes["assessment"]])
    comparison = d["comparison"]
    summary += [[], ["Оклад на руки"], [comparison["message"]],
                [f"Нижняя граница покрывает {comparison['floor']} из {len(comparison['net'])} сопоставимых потолков, верхняя — {comparison['cap']}. Без оценки net — {len(comparison['unknown'])}."],
                [f"Расчёт предполагает, что опубликованные {band(d['offer'])} USD зафиксированы в договоре как оклад. Размер доли прибыли индивидуален."]]
    if london_disclosure(comparison):
        summary.append([london_disclosure(comparison)])
    questions=sum(bool(r.get("clarification")) for r in records)
    if questions:summary.append([f"Вопросы к источникам остались по {questions} карточкам. Подробности в колонке «Что уточнить» листа «Вакансии»."])
    scenario_headers = [1]
    if changes:
        scenario_headers.append(len(scenarios)+2)
        scenarios += [[], ["Рынок", "Причина изменения", "", "Изменение от, USD", "Изменение до, USD"]]
        for k,r in change_factors(changes).items():
            for field, name in FACTORS:
                if field in r:
                    scenarios.append([MARKET.get(k,k),name,None,*r[field]])
        scenarios.append(["Пустая ячейка означает отсутствие сопоставимых границ."])
        scenarios.append(["Пересчёт последовательно учитывает новый курс, пересмотренные суммы, состав прежней выборки и новые вакансии."])
        scenarios.append(["Одна вакансия с несколькими публикациями учитывается один раз по ключу независимости."])
    keyed = {r["id"]:r for r in records}
    offers = [["Рынок", "Вакансия", "Основа сравнения", "От, USD на руки", "До, USD на руки", "Источник суммы", "До, USD gross"]]
    for v in comparison["net"]:
        r = keyed[v["id"]]
        offers.append([MARKET[r["market"]], r["id"], v["basis"], *v["usd"], priced_link(r)])
    for key in comparison["unknown"]:
        r=keyed[key]
        offers.append([MARKET[r["market"]],key,"Нет сопоставимого net",None,None,priced_link(r)])
    for v in comparison["tc"]:
        r=keyed[v["id"]]
        offers.append([MARKET[r["market"]],r["id"],"Полный пакет, сценарий получения всей выплаты",
                       None,v["net_cash_usd"],priced_link(r),v["gross_usd"]])
    events=[["Событие", "Вакансия", "Обнаружена", "От", "До", "Валюта", "Период", "Налоги", "Вид оплаты", "Источник", "Фрагмент"]]
    for item in d.get("review_queue",[]):
        events.append(["Ожидает решения",item.get("id"),None,item.get("low"),item.get("high"),item.get("currency"),
                       item.get("period"),item.get("tax"),item.get("pay"),item.get("salary_url") or item.get("url"),
                       " · ".join(item.get("issues",[]))])
    if d.get("preview"):
        summary.append([f"Требуют проверки: {d.get('unresolved',0)}. Итоговый расчёт появится после решений аналитика."])
    for key in (changes or {}).get("new",[]) + (changes or {}).get("updated",[]):
        r=keyed.get(key)
        if r:
            events.append(["Новая" if key in changes["new"] else "Обновлена",key,as_date(r["checked"]),
                r.get("low"),r.get("high"),r["currency"],PERIOD.get(r["period"]),
                TAX[r["tax"]],PAY[r["pay"]],priced_link(r),r.get("quote")])
    for r in records:
        trail = r.get("pay_history") or []
        if len(trail) > 1:
            for v in trail:
                events.append(["История суммы",r["id"],as_date(v["seen"]),v.get("low"),v.get("high"),v.get("currency"),
                               PERIOD.get(v.get("period")),TAX.get(v.get("tax")),PAY.get(v.get("pay")),
                               v.get("url") or priced_link(r),v.get("quote")])
    sheets = [
        sheet("Сводка",[21,13,12,12,18,18,17,17,19,16,16,44],summary,headers=(5,),titles=(2,10,18,next(i for i,row in enumerate(summary,1) if row == ["Оклад на руки"])),freeze=5,
              formats=[("E6:H8",AMOUNT_FORMAT),("J6:K8",'0.00')]),
        sheet("Пересчёт",[27,17,12,14,15,20,20,18,18,15,15,19,19,19,16,19,19,19,19,17,20,20,42],builds,
              formats=[(f"E2:E{len(builds)}","0.00000"),(f"F2:I{len(builds)}",AMOUNT_FORMAT),(f"L2:M{len(builds)}",AMOUNT_FORMAT),(f"P2:V{len(builds)}",AMOUNT_FORMAT)]),
        sheet("Вакансии",[28,28,47,19,34,19,19,15,15,14,13,18,22,18,18,75,77,65,90,95,36,80,23,20,92,92,18,19,25,85,85],data,
              formats=[(f"H2:I{len(data)}",DATE_FORMAT),(f"N2:N{len(data)}",AMOUNT_FORMAT),*upper_formats,(f"X2:X{len(data)}",AMOUNT_FORMAT),(f"AA2:AB{len(data)}",DATE_FORMAT),(f"AC2:AC{len(data)}",AMOUNT_FORMAT)]),
        sheet("Курсы",[26,30,30,90],fx_rows,headers=(1,tax_header),
              formats=[(f"B2:B{len(currency_rows)+1}","0.00000"),(f"C2:C{len(currency_rows)+1}",DATE_FORMAT),
                       (f"B{tax_start}:C{tax_end}",AMOUNT_FORMAT),(f"D{tax_start}:D{tax_end}","0%")]),
        sheet("Сценарии",[20,33,12,19,19,95],scenarios,headers=scenario_headers,formats=[(f"D2:E{len(scenarios)}",AMOUNT_FORMAT)]),
        sheet("Сравнение оффера",[20,36,55,22,22,90,20],offers,formats=[(f"D2:E{max(2,len(offers))}",AMOUNT_FORMAT),(f"G2:G{max(2,len(offers))}",AMOUNT_FORMAT)]),
        sheet("Изменения",[21,37,18,18,18,14,16,16,23,92,85],events,formats=[(f"C2:C{max(2,len(events))}",DATE_FORMAT),(f"D2:E{max(2,len(events))}",AMOUNT_FORMAT)])]
    if d.get("planning_ranges"):
        sheets.insert(1, planning_sheet(d["planning_ranges"], keyed))
    posts=[["ID вакансии","Канал","Дата поста","Ссылка на пост","Цитата","Связанный оригинал","Источник суммы","Пометка о правке"]]
    for row in records:
        mentions=row.get("telegram_posts") or []
        if not mentions and row.get("telegram_post_url"):
            mentions=[dict(channel=row.get("telegram_channel"),date=row.get("telegram_date"),url=row["telegram_post_url"],
                           quote=row.get("telegram_quote") or row.get("quote"),edited=row.get("telegram_edited"),
                           provenance=row.get("salary_provenance"),original=row.get("telegram_original_url"))]
        for post in mentions:
            original=post.get("original") or (row["url"] if row["url"]!=post["url"] and not row["url"].startswith("https://t.me/") else None)
            posts.append([row["id"],post.get("channel"),as_date(post.get("date")),post["url"],post.get("quote"),
                          original,post.get("provenance"),"Пост изменён" if post.get("edited") else "Нет видимой пометки"])
    if len(posts)>1:
        sheets.append(sheet("Telegram",[28,28,16,65,75,75,65,26],posts,formats=[(f"C2:C{len(posts)}",DATE_FORMAT)]))
    if d.get("pay_evidence"):
        disclosures = [["Рынок", "С оплатой", *EVIDENCE_SHAPES.values(), "В основном расчёте"]]
        for market, evidence in d["pay_evidence"].items():
            disclosures.append([MARKET[market], evidence["priced"], *[len(evidence["groups"][key]) for key in EVIDENCE_SHAPES], evidence["included"]])
        disclosures.extend([[], ["Дополнительные вилки оклада в исходных единицах"],
                            ["Рынок", "Статус проверки", "Роль", "Валюта", "Период", "Налоги", "Наблюдений",
                             "Медиана нижних границ", "Медиана верхних границ", "ID на листе «Вакансии»", "Месяц публикации"]])
        header = len(disclosures)
        for market, evidence in d["pay_evidence"].items():
            for b in evidence["bands"]:
                medians = []
                for column, bound in (("N","low"), ("O","high")):
                    cells = ",".join(f"'Вакансии'!{column}{nums[key]}" for key in b["ids"])
                    medians.append(formula(f"MEDIAN({cells})", b[bound]) if len(b["ids"])<=255 and len(cells)<8000 else b[bound])
                disclosures.append([MARKET[market], EVIDENCE_STATUSES[b["status"]], GRADE[b["relevance"]],
                                    b["currency"], PERIOD[b["period"]], TAX[b["tax"]], len(b["ids"]),
                                    *medians, ", ".join(b["ids"]), b.get("published_month")])
        possible = [key for evidence in d["pay_evidence"].values() for key in evidence.get("possible_versions",[])]
        if possible:
            disclosures.extend([[], ["Возможные повторы объявлений"],
                                ["Рынок","Источник","Роль","Валюта","Период","Налоги","","Опубликовано от","Опубликовано до","ID"]])
            for key in possible:
                row = keyed[key]
                disclosures.append([MARKET[row["market"]],priced_link(row),row["role"],row["currency"],PERIOD[row["period"]],
                                    TAX[row["tax"]],None,row["low"],row["high"],key])
        sheets.append(sheet("Наблюдения оплаты", [20,40,23,17,26,19,19,25,25,90,20], disclosures,
                            headers=(1,header), titles=(header-1,), formats=[(f"H{header+1}:I{max(header+1,len(disclosures))}", AMOUNT_FORMAT)]))
    if d.get("collection_coverage"):
        coverage=d["collection_coverage"]
        regional=regional_sources(d)
        headings=["Рынок",*(["Ответило", "Опрошено"] if regional else []),"Новые за сбор","Из них с оплатой","Свежие оклады"]
        market_rows=[headings]
        for key,counts in coverage["markets"].items():
            sources=[counts["responded"],counts["configured"]] if regional else []
            market_rows.append([MARKET[key],*sources,counts["new"],counts["priced"],counts["fresh"]])
        if not regional:
            market_rows.extend([[],[source_summary(coverage)]])
        sheets.append(sheet("Сбор по рынкам",[46]+[21]*(len(headings)-1),market_rows))
        checks=[["Рынок","Вакансия","Проверка, МСК","Результат","Локация на странице","Доказательство","Источник","Причина","Последнее подтверждение суммы","Версия правила"]]
        for r in records:
            ck=r.get("verification")
            if ck:
                checks.append([MARKET.get(r["market"]),r["id"],moscow_excel_time(ck.get("observed_at") or ck["attempted"]),ck["label"],ck.get("location"),
                               ck.get("quote"),ck["url"],ck["reason"],as_date(r.get("salary_last_confirmed")),ck["rule"]])
        sheets.append(sheet("Проверка оригиналов",[18,38,28,30,30,65,58,65,25,20],checks,
                            formats=[(f"C2:C{max(2,len(checks))}","dd.mm.yyyy hh:mm:ss"),(f"I2:I{max(2,len(checks))}",DATE_FORMAT)]))
    if d.get("display"):
        sheets[:0] = hr_sheets(d, records)
    if any(isinstance(v, dict) and "#'Учебные условия'!" in v["f"] for s in sheets for row in s["rows"] for v in row):
        contents = [["Условие упражнения", "Исходный текст"]]
        contents += [[v["h2"],v["p"]] for v in training_conditions().values()]
        sheets.append({**sheet("Учебные условия",[42,100],contents), "wrap_body": True})
    return sheets


def portable_xlsx(spec):
    """Same workbook specification on a machine without the desktop JS runtime."""
    import xlsxwriter
    buf = io.BytesIO()
    book = xlsxwriter.Workbook(buf, {"in_memory": True, "strings_to_urls": False, "strings_to_formulas": False})
    for spec_sheet in spec:
        ws = book.add_worksheet(spec_sheet["name"])
        ws.hide_gridlines(2)
        ws.freeze_panes(spec_sheet["freeze"],0)
        for i,w in enumerate(spec_sheet["widths"]):
            ws.set_column(i,i,w)
        from xlsxwriter.utility import xl_cell_to_rowcol
        regions = []
        for address, fmt in spec_sheet["formats"]:
            first,last = address.split(":")
            regions.append((*xl_cell_to_rowcol(first),*xl_cell_to_rowcol(last),fmt))
        styles = {}
        for ri,row in enumerate(spec_sheet["rows"]):
            header = ri+1 in spec_sheet["headers"]
            title = ri+1 in spec_sheet["titles"]
            ws.set_row(ri,34 if header or title else 56 if spec_sheet.get("wrap_body") else 24)
            for ci,v in enumerate(row):
                fmt = next((f for r1,c1,r2,c2,f in regions if r1<=ri<=r2 and c1<=ci<=c2),None)
                style_key = header,title,fmt
                if style_key not in styles:
                    opts = {"font_name":"Arial", "font_size":17 if title else 10, "valign":"vcenter",
                            "bold":bool(header or title),"font_color":"#FFFFFF" if header else "#1A2038"}
                    if header: opts.update(bg_color="#1A2038",text_wrap=True)
                    if spec_sheet.get("wrap_body"): opts["text_wrap"]=True
                    if fmt: opts["num_format"]=fmt
                    styles[style_key] = book.add_format(opts)
                style = styles[style_key]
                if isinstance(v,dict):
                    ws.write_formula(ri,ci,v["f"],style,"" if v["v"] is None else v["v"])
                elif isinstance(v,str) and v.startswith(("https://","http://")):
                    ws.write_url(ri,ci,v,style)
                else:
                    ws.write(ri,ci,v,style)
    book.close()
    return buf.getvalue()


def xlsx(report):
    spec = workbook_spec(report)
    deps = Path(os.environ.get("SPECTRAL_RUNTIME", Path.home()/".cache/codex-runtimes/codex-primary-runtime/dependencies"))
    node, modules = deps/"node/bin/node", deps/"node/node_modules"
    if not (node.is_file() and (modules/"@oai/artifact-tool").is_dir()):
        return portable_xlsx(spec)
    with tempfile.TemporaryDirectory(prefix="spectral-sheet-") as directory:
        work = Path(directory)
        (work/"node_modules").symlink_to(modules)
        script = work/"export-sheet.mjs"
        shutil.copyfile(model.ROOT/"scripts/export-sheet.mjs",script)
        data, target = work/"model.json", work/"report.xlsx"
        data.write_text(json.dumps(spec,ensure_ascii=False,allow_nan=False),encoding="utf-8")
        subprocess.run([node,script,data,target],check=True,capture_output=True,timeout=120,cwd=work)
        return target.read_bytes()


def pdf(report):
    if "comparison" not in report:
        report = explain(report)
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import Paragraph, Table, TableStyle

    fonts = [("/System/Library/Fonts/Supplemental/Arial.ttf","/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
             ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf","/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
             ("C:/Windows/Fonts/arial.ttf","C:/Windows/Fonts/arialbd.ttf")]
    for lib in (Path(os.__file__).parent/"site-packages",Path(os.__file__).parent.parent/"site-packages"):
        face = lib/"matplotlib/mpl-data/fonts/ttf"
        fonts.append((str(face/"DejaVuSans.ttf"),str(face/"DejaVuSans-Bold.ttf")))
    for reg,bold in fonts:
        if Path(reg).exists() and Path(bold).exists(): break
    else: raise ValueError("Для PDF нужен системный шрифт Arial или DejaVu Sans.")
    pdfmetrics.registerFont(TTFont("SpectralSans",reg))
    pdfmetrics.registerFont(TTFont("SpectralBold",bold))
    out = io.BytesIO()
    page = Canvas(out,pagesize=A4)
    page.setTitle("Spectral Technologies · зарплаты Senior C++ · " + report["month"])
    page.setAuthor("Spectral Technologies · исследование рынка")
    w,h = A4
    x = 43
    width = w-2*x
    teal = "#293655"
    gray = "#596679"
    ink = "#1A2038"
    referenced_conditions = set()

    def par(text, y, size=11, leading=15, color=ink, bold=False, max_width=width, markup=False):
        style = ParagraphStyle("body",fontName="SpectralBold" if bold else "SpectralSans",fontSize=size,leading=leading,textColor=colors.HexColor(color))
        p = Paragraph(text if markup else escape(str(text)),style)
        _,ph=p.wrap(max_width,h)
        if y-ph < 52:
            page.showPage()
            y=masthead(page.getPageNumber())
        p.drawOn(page,x,y-ph)
        return y-ph

    def link(label,url):
        target=url
        anchor=training_anchor(url)
        if anchor and anchor in training_conditions():
            target="#exercise-"+anchor
            referenced_conditions.add(anchor)
            if label!="Учебное условие":
                label+=" · Учебное условие"
        return f"<link href={quoteattr(target)} color='{teal}'><u>{escape(label)}</u></link>"

    def masthead(num):
        page.setFont("SpectralBold",10); page.setFillColor(colors.HexColor(teal))
        page.drawString(x,h-42,"SPECTRAL TECHNOLOGIES")
        page.setFillColor(colors.HexColor(gray)); page.setFont("SpectralSans",9)
        page.drawRightString(w-x,h-42,report_label(report) + " · " + report["month"])
        page.setStrokeColor(colors.HexColor("#DCE0E6")); page.line(x,h-54,w-x,h-54)
        page.line(x,43,w-x,43)
        page.drawString(x,27,"Senior C++ Software Engineer   /   Дубай")
        page.drawRightString(w-x,27,str(num))
        return h-76

    def table(headers, rows, widths, y, right=(), font_size=9):
        def part(v,head,ci):
            style = ParagraphStyle("cell",fontName="SpectralBold" if head or ci==0 else "SpectralSans",
                       fontSize=font_size,leading=font_size+3,alignment=2 if ci in right else 0,
                       textColor=colors.HexColor("#FFFFFF" if head else ink))
            return Paragraph(escape(str(v)),style)
        grid = [[part(v,True,i) for i,v in enumerate(headers)]]
        grid += [[part(v,False,i) for i,v in enumerate(line)] for line in rows]
        tb=Table(grid,colWidths=widths)
        tb.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#1A2038")),
                  ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#F4F5F7")]),
                  ("VALIGN",(0,0),(-1,-1),"MIDDLE"),("LEFTPADDING",(0,0),(-1,-1),7),
                  ("RIGHTPADDING",(0,0),(-1,-1),7),("TOPPADDING",(0,0),(-1,-1),8),
                  ("BOTTOMPADDING",(0,0),(-1,-1),8)]))
        _,sz=tb.wrap(width,h); tb.drawOn(page,x,y-sz)
        return y-sz

    def finish():
        if referenced_conditions:
            page.showPage()
            y=masthead(page.getPageNumber())
            y=par("Условия учебного января",y,22,28,bold=True)-14
            for anchor, terms in training_conditions().items():
                if anchor in referenced_conditions:
                    page.bookmarkHorizontalAbsolute("exercise-"+anchor,y)
                    y=par(terms["h2"],y,14,18,bold=True)-3
                    y=par(terms["p"],y,10,14)-12
        page.save()
        return out.getvalue()

    if view := report.get("display"):
        y = masthead(1)
        y = par("Оффер в Дубае", y, 24, 28, bold=True) - 3
        y = par("Senior C++ Software Engineer · HFT", y, 11, 16, gray) - 20
        y = par("Рекомендуемый фикс", y, 11, 14, gray) - 3
        y = par(hr_amount(view["offer"]) + " " + view["currency"], y, 26, 31, teal, bold=True) - 4
        y = par(view["unit"], y, 11, 16) - 8
        if pkg := view.get("offer_package"):
            y = par("С годовым бонусом · " + hr_amount(pkg) + " " + view["currency"], y, 14, 18, bold=True) - 3
            basis = "Среднее за месяц. " if view["period"] == "month" else ""
            basis += f"Сценарий при выплате {pkg['percent'][0]}–{pkg['percent'][1]}% годового фикса. Размер зависит от PnL и личного результата."
            y = par(escape(basis) + " " + link("Условия Spectral", pkg["source"]), y, 9, 13, gray, markup=True) - 5
        y -= 13
        y = par("Ориентиры найма по рынкам", y, 16, 20, bold=True) - 3
        y = par(archive_scope_label(report), y, 10, 14, gray) - 6
        rows = []
        for key in model.MARKETS:
            market = view["markets"][key]
            details = [market_terms(report, key), market["archive"], market["note"]]
            rows.append([MARKET[key], hr_amount(market), len(market["ids"]), ". ".join(filter(None, details))])
        y = table(["Рынок", view["unit"], "Вакансий", "Основание"], rows,
                  [83, 150, 61, width-294], y, right=(1, 2)) - 18
        y = par("Объявления в расчёте", y, 14, 18, bold=True) - 5
        keyed = {r["id"]: r for r in report["rows"]}
        for key in model.MARKETS:
            market = view["markets"][key]
            sources = []
            for key_id in market["ids"][:6]:
                row = keyed[key_id]
                name = row["company"]
                if key_id not in market["low_ids"]:
                    name += " (верхняя граница)"
                elif key_id not in market["high_ids"]:
                    name += " (нижняя граница)"
                sources.append(link(name, priced_link(row)))
            if len(market["ids"]) > 6:
                sources.append(f"ещё {len(market['ids'])-6} в Excel")
            if sources:
                y = par(escape(MARKET[key]) + " — " + ", ".join(sources), y, 10, 14, markup=True) - 4
        y -= 10
        y = par(report["exceptions"], y, 10, 14) - 9
        y = par("Сценарии расчёта", y, 12, 16, bold=True) - 3
        y = par("Россия — зарплата резидента за полный год без вычетов. Англия — PAYE и взносы NI за 2026/27 без пенсии и студенческого займа. Дубай — наём без личного подоходного налога и пенсионных удержаний.", y, 9, 13, gray) - 4
        if view["basis"] == "net":
            swiss = "Для Швейцарии нужна ставка удержаний сотрудника."
            if view["swiss_rate"] is not None:
                rate = f"{view['swiss_rate']:g}".replace(".", ",")
                swiss = f"Швейцария — суммарные удержания сотрудника по заданному сценарию {rate}%."
            y = par(swiss, y, 9, 13, gray) - 4
        date_label = "Учебный курс" if training_rate(report["fx"]) else "Курс ЦБ"
        par("Отчёт на " + report["asof"] + " · " + link(date_label + " на " + report["fx"]["date"], report["fx"]["url"]),
            y, 9, 13, gray, markup=True)
        return finish()

    mlist = [report["markets"][k] for k in model.MARKETS]
    y = masthead(1)
    y = par("Какой оффер предложить в Дубае",y,24,28,bold=True)-10
    y = par(report["policy"],y,16,20,teal,bold=True)-8
    y = par(band(report["offer"])+" USD",y,26,30,bold=True)-5
    if bonus := report.get("offer_bonus"):
        values = [v*(1+p/100) for v,p in zip(report["offer"],bonus["percent"])]
        y = par("С годовым бонусом · " + band(values) + " USD. " + escape(bonus["assumption"]) + " " +
                link("Условия Spectral", bonus["source"]), y, 10, 14, markup=True)-4
    y = par("За год на руки плюс доля прибыли. Сравнение предполагает, что эту сумму закрепят в договоре как оклад.",y,11,15)-14
    y = par("Сравнение полных окладов" if report.get("planning_ranges") else "Локальные альтернативы",y,15,19,bold=True)-8
    y = table(["Рынок", "Оклад за год в местной валюте","Оклад за год в USD","В расчёте","Открыты"],
              [[m["name"],band(m["local"])+" "+m["currency"] if m["n"] else "—",band(m["usd"]) if m["n"] else "—",m["n"],m["active"]] for m in mlist],
              [86,151,135,70,width-442],y,right=(1,2,3,4),font_size=9)-8
    note="В таблице приведены годовые оклады до налогов. " + archive_scope_label(report) + "."
    if russian_reference_note(report):
        note+=" "+russian_reference_note(report)
    russia=report["markets"]["RU"]
    if russia["n"]==1:
        row=next(r for r in report["rows"] if r["id"]==russia["ids"][0])
        if row.get("scenario") and row["period"]=="month":
            status="архивном" if row["status"]=="archived" else "открытом"
            note+=f" В {status} объявлении по России указано {band([row['low'],row['high']])} рублей на руки в месяц. Годовой оклад рассчитан по сценарию НДФЛ."
    y = par(note,y,9,13,gray)-7
    compare = report["comparison"]
    count = len(compare["net"])
    y = par("Гарантированная часть на руки",y,14,18,bold=True)-4
    y = par(f"Нижняя граница оффера покрывает верхний оклад {compare['floor']} из {count} сопоставимых вакансий, "
            f"верхняя — {compare['cap']} из {count}. Без оценки суммы на руки — {len(compare['unknown'])}. "
            "Для Англии применён сценарий PAYE и NI. Российские объявления с суммой net сравниваются напрямую.",
            y,10,14)-5
    y = par(compare["message"],y,10,14,teal,bold=True)-10
    y = par("Правило оффера",y,14,18,bold=True)-4
    y = par(report["exceptions"],y,10,14)-10
    y = par("Переменная часть",y,14,18,bold=True)-4
    benchmark = next((r for r in report["rows"] if r["id"]=="ae-spectral"),None)
    if benchmark:
        y = par(benchmark["bonus"],y,10,14)-4
    max_tc = max((v for v in compare["tc"] if v["gross_usd"] is not None),
                 key=lambda v:v["gross_usd"], default=None)
    tc = next((r for r in report["rows"] if max_tc and r["id"]==max_tc["id"]),None)
    if tc:
        detail = f"{tc['company']} публикует потолок пакета {number(tc['annual'][1])} {tc['currency']} в год с бонусом."
        if max_tc["net_cash_usd"] is not None:
            detail += f" Если выплачен весь пакет деньгами, налоговый сценарий даёт {number(max_tc['net_cash_usd'])} USD на руки."
        y = par(detail,y,10,14)-4
    if london_disclosure(compare):
        y = par(london_disclosure(compare),y,9.5,13,gray)-4
    refs = [link("Пакет Spectral",model.BENCH)]
    if tc: refs.append(link(tc["company"],priced_link(tc)))
    getmatch = next((r for r in report["rows"] if r["id"]=="ae-getmatch"),None)
    if getmatch: refs.append(link("Архив Getmatch",getmatch["url"]))
    y = par("  ·  ".join(refs),y-6,9,12,markup=True)
    page.showPage()

    y=masthead(page.getPageNumber())
    y=par("Надёжность оценки",y,24,28,bold=True)-10
    y=par(report["method"],y,10.5,15)-16
    y=par("Как меняется вилка",y,15,19,bold=True)-7
    labels = [("Только открытые","Открытые"),("Прямые и смежные","Со смежными"),("Без наибольшего потолка","Без крупнейшей")]
    y=table(["Рынок"]+[v for _,v in labels],[[m["name"]]+[band(m["scenarios"][key]["usd"]) if m["scenarios"][key]["n"] else "Нет наблюдений" for key,_ in labels] for m in mlist],
            [90,139,139,width-368],y,right=(1,2,3),font_size=9)-5
    y=par("Годовой оклад до налогов в USD. Удаляется одно объявление с наибольшей верхней границей.",y,9,12,gray)-15
    y=par("Покрытие и уверенность",y,14,18,bold=True)-5
    for m in mlist:
        label = m["estimate_label"]
        if m["n"] == 1:
            lone = next(r for r in report["rows"] if r["id"] == m["ids"][0])
            label += (". Опубликовано " + lone["published"]) if lone.get("published") else ". Дата публикации не указана"
            label += ". Проверено " + lone["checked"]
        y=par(f"{m['name']}. {label}. Открыты {m['active']}, в архиве {m['archived']}. Уверенность {m['confidence']}.",y,10,14)-5
    questions=sum(bool(r.get("clarification")) for r in report["rows"])
    y=par(f"Карточки в реестре — {len(report['rows'])}. Оклады в локальных вилках — {report['n']}. Сопоставимые оклады на руки — {len(report['comparison']['net'])}.",y,10,14)-4
    if questions:y=par(f"Уточнения у источников нужны для {questions} карточек. Конкретные вопросы приведены в Excel.",y,9,12,gray)-4
    y-=8
    change=report.get("delta") or report.get("changes")
    heading = "С прошлого утверждения" if change and change.get("kind") == "revision" else "Что изменилось"
    y=par(heading,y,14,18,bold=True)-5
    y=par(changes_summary(change),y,10,14)-5
    if change and change.get("assessment"):
        y=par(change["assessment"],y,10,14)-6
    y=par("Курс и источники",y,14,18,bold=True)-4
    is_training=training_rate(report["fx"])
    rate_title="Учебный курс по условиям сценария" if is_training else "Курс Банка России"
    y=par(f"{rate_title} на {report['fx']['date']}. Сумма в USD равна годовой сумме в валюте объявления, умноженной на курс этой валюты в RUB и разделённой на курс USD в RUB.",y,10,14)-6
    refs=[link("Учебное условие" if is_training else "Курсы Банка России",report["fx"]["url"])]
    refs.append(link("ФНС России",model.FNS))
    y=par("  ·  ".join(refs),y,9,12,markup=True)-5
    for m in mlist:
        sample = [r for r in report["rows"] if r["id"] in m["ids"]]
        if sample:
            for start in range(0,len(sample),4):
                entries = " · ".join(link(r["company"], priced_link(r)) for r in sample[start:start+4])
                y=par(escape(m["name"])+" · "+entries,y,9,12,markup=True)-2
    if change:
        page.showPage()
        y=masthead(page.getPageNumber())
        title = "К предыдущему снимку за " if change.get("kind") == "revision" else "Изменения к "
        y=par(title + change["previous_month"],y,23,28,bold=True)-7
        y=par("Вклад в нижнюю и верхнюю границы медианного оклада за год, USD. Пересчёт идёт по столбцам слева направо. Повторные публикации исключены по ключу независимости. Прочерк означает, что одна из границ отсутствует.",y,10,14)-11
        factors=change_factors(change)
        labels=[(k,name) for k,name in FACTORS if any(k in r for r in factors.values())]
        values=[]
        for k,r in factors.items():
            cells=[]
            for field,_ in labels:
                lo,hi=r.get(field,[None,None])
                cells.append(number(lo)+" / "+number(hi))
            values.append([MARKET.get(k,k),*cells])
        if labels:
            col = (width-83)/len(labels)
            y=table(["Рынок"]+[name for _,name in labels],values,[83]+[col]*len(labels),y,right=tuple(range(1,len(labels)+1)),font_size=8.5)-12
        if not change.get("factors"):
            y=par("В этом снимке прежнего формата изменения зарплат объединены с изменением состава.",y,9,12,gray)-8
        by_id={r["id"]:r for r in report["rows"]}
        new_in_sample = [key for key in change["new"] if by_id.get(key, {}).get("included")]
        priority = dict.fromkeys(new_in_sample+change.get("salary_changed",[])+change.get("new_priced",[])+
                                 change.get("disclosed",[])+change["new"]+change["updated"])
        selected=[key for key in priority if key in by_id][:6]
        for key in selected:
            r=by_id[key]
            kind="Новая вакансия" if key in change["new"] else "Обновление"
            if r.get("exclude"):
                kind+=" · на проверке" if str(r["exclude"]).startswith("На проверке") else " · вне расчёта"
            label=kind+" · "+r["company"]+" · "+r["role"]
            y=par(link(label[:125],priced_link(r)),y,10,14,markup=True)-3
            hist=r.get("pay_history") or []
            if len(hist)>1:
                old,latest=hist[-2:]
                y=par(salary_terms(old)+" → "+salary_terms(latest)+" · "+latest["seen"][:10],y,9,12)-5
            elif salary_terms(r):
                y=par(salary_terms(r),y,9,12)-5
        displayed=len(selected)
        if len(change["new"])+len(change["updated"])>displayed:
            y=par("Полный список и подтверждения суммы приведены на листе «Изменения» в XLSX.",y,9,13,gray)
        if not displayed:
            y=par("Среди допущенных строк новых или изменённых условий нет.",y,10,14)
        queue=report.get("review_queue",[])
        if queue:
            if y<190:
                page.showPage()
                y=masthead(page.getPageNumber())
            y=par(f"Ожидают решения: {len(queue)}",y-12,14,18,bold=True)-5
            for row in queue[:3]:
                y=par((row.get("company","")+" · "+row.get("role",""))[:110],y,10,14,bold=True)-2
                y=par((" · ".join(row.get("issues",[])))[:160],y,9,12,gray)-6
            if len(queue)>3:
                y=par("Вся очередь приведена на листе «Изменения» в XLSX.",y,9,12,gray)

    if report.get("planning_ranges"):
        plan_rows = {r["id"]: r for r in report["rows"]}
        page.showPage()
        y=masthead(page.getPageNumber())
        y=par("Ориентиры для найма",y,22,28,bold=True)-8
        combined = any(p.get("method") == "all_verified" for p in report["planning_ranges"].values())
        method = ("Медиана каждой границы учитывает все независимые локальные вакансии с подтверждённой оплатой, включая архив за все годы. Одна граница участвует со своей стороны, точный оклад — с обеих. Исторические суммы номинальные, без индексации. Налоги и валюта приведены к условиям отчёта."
                  if combined else "Каждая граница — медиана опубликованных сумм выбранной группы. Сначала берутся открытые оклады. При отсутствии границы используются суммы открытых вакансий с оговорками, затем архивные оклады.")
        if not report.get("include_archived", True):
            method = "По каждой границе берём медиану сумм, которые указаны в открытых вакансиях этой редакции. Если опубликована одна граница, показываем только её."
        y=par(method,y,10,14)-12
        for market in ("RU", "UK", "CH"):
            plan = report["planning_ranges"][market]
            if y < 145:
                page.showPage()
                y=masthead(page.getPageNumber())
            y=par(f"{MARKET[market]} · {planning_summary(plan)}",y,14,18,bold=True)-5
            low, high = plan["low"], plan["high"]
            same_sources = (low["n"] and low["tier"] == high["tier"] and
                            [s["id"] for s in low["sources"]] == [s["id"] for s in high["sources"]])
            sides = [(label + " граница", plan[side]) for side, label in PLANNING_SIDES]
            if same_sources:
                sides = [("Обе границы", low)]
            for label, data in sides:
                if not data["sources"]:
                    y=par(f"{label} · нет подтверждённых наблюдений",y,10,14,gray)-4
                    continue
                amount = "" if same_sources else number(data["value"]) + " · "
                y=par(f"{label} · {amount}{PLANNING_TIERS[data['tier']]} · наблюдений {data['n']}",y,10,14,bold=True)-3
                for src in data["sources"]:
                    if y < 97:
                        page.showPage()
                        y=masthead(page.getPageNumber())
                        y=par(MARKET[market]+" · "+label, y, 12, 16, bold=True)-5
                    citation = link(src["company"] + " · " + src["role"],src["url"])
                    original = salary_terms(plan_rows.get(src["id"], {}))
                    date_label = src["date"] or ("проверено " + src["checked"] if src.get("checked") else "")
                    detail = " · ".join(filter(None, (original or number(src["value"]), STATUS[src["status"]], date_label)))
                    line = citation + " · " + escape(detail)
                    if src["notes"]:
                        line += "<br/>" + escape(" ".join(src["notes"]))
                    y=par(line,y,9,12,markup=True)-4
            y-=6

    if report.get("pay_evidence") and any(v["priced"] for v in report["pay_evidence"].values()):
        page.showPage()
        y=masthead(page.getPageNumber())
        y=par("Опубликованные суммы",y,22,28,bold=True)-9
        y=par("Одна строка в реестре может содержать оклад, полный пакет или сумму без разбивки. Для основной вилки нужны сопоставимые оклады.",y,10,14)-12
        evidence = {k:report["pay_evidence"][k] for k in model.MARKETS}
        rows = [[MARKET[k], str(v["priced"]), *[str(len(v["groups"][shape])) for shape in EVIDENCE_SHAPES], str(v["included"])] for k,v in evidence.items()]
        y=table(["Рынок","С оплатой","Две суммы","До","От","Одна сумма","В расчёте"], rows,
                [105,73,55,47,47,91,width-418], y, right=(1,2,3,4,5,6),font_size=9)-16
        by_id={r["id"]:r for r in report["rows"]}
        if any(v["bands"] for v in evidence.values()):
            y=par("Дополнительные вилки оклада",y,15,20,bold=True)-5
            y=par("Суммы приведены в валюте публикации. Для группы из нескольких вакансий берутся медианы нижних и верхних границ.",y,10,14)-9
            for market, v in evidence.items():
                for b in v["bands"]:
                    label = f"{MARKET[market]} · {band([b['low'],b['high']])} {b['currency']} / {PERIOD[b['period']].lower()} · {TAX[b['tax']].lower()}"
                    y=par(label,y,11,15,bold=True)-2
                    month = " · "+b["published_month"] if b.get("published_month") else ""
                    y=par(f"{EVIDENCE_STATUSES[b['status']]}{month} · {GRADE[b['relevance']].lower()} · наблюдений {len(b['ids'])}",y,9,13,gray)-2
                    for start in range(0,len(b["ids"]),4):
                        sample = [by_id[k] for k in b["ids"][start:start+4]]
                        y=par(" · ".join(link(r["company"]+" — "+r["role"],priced_link(r)) for r in sample),y,9,12,markup=True)-3
                    y-=5
        for market, v in evidence.items():
            possible=v.get("possible_versions",[])
            if possible:
                y=par(f"{MARKET[market]} · возможные повторы объявлений",y,13,17,bold=True)-4
                y=par("Задачи повторяются в нескольких публикациях одного работодателя или рекрутера. Эти суммы исключены из дополнительных медиан.",y,10,14)-5
            for start in range(0,len(possible),2):
                references=[]
                for key in possible[start:start+2]:
                    row=by_id[key]
                    label=f"{row['company']} · {band([row['low'],row['high']])} {row['currency']} / {PERIOD[row['period']].lower()}"
                    references.append(link(label,priced_link(row)))
                y=par("  ·  ".join(references),y,9,13,markup=True)-3
    if report.get("collection_coverage"):
        page.showPage()
        y=masthead(page.getPageNumber())
        y=par("Автоматический сбор",y,22,28,bold=True)-8
        coverage=report["collection_coverage"]
        y=par("Поиск и проверка первоисточников. Время среза "+coverage["cutoff"][:19].replace("T"," ")+" UTC.",y,10,14)-12
        regional=regional_sources(report)
        if not regional:
            y=par(source_summary(coverage),y,10,14)-8
        summary=[[MARKET[k],*([f"{v['responded']} / {v['configured']}"] if regional else []),
                  str(v["new"]),str(v["priced"]),str(v["fresh"])] for k,v in coverage["markets"].items()]
        headings=["Рынок",*(["Ответили источники"] if regional else []),"Новые","С оплатой","Свежие оклады"]
        widths=[92,125,70,88,width-375] if regional else [130,105,110,width-345]
        y=table(headings,summary,widths,y,font_size=9)-16
        if coverage.get("parent"):
            additions=", ".join(MARKET[k]+" — "+str(v["since_snapshot"])+", с оплатой "+str(v["since_snapshot_priced"]) for k,v in coverage["markets"].items())
            y=par("Прирост реестра с редакции № "+str(coverage["parent"])+". "+additions+".",y,10,14)-12
        y=par("Вакансии из предыдущего расчёта",y,15,20,bold=True)-6
        for market in coverage["markets"].values():
            for item in market["previous"] or market.get("exclusions",[]):
                if y<100:
                    page.showPage()
                    y=masthead(page.getPageNumber())
                y=par(item["company"]+" · "+item["reason"],y,10,14)-5
    return finish()


def export(report, typ):
    if typ == "pdf": return pdf(report)
    if typ == "xlsx": return xlsx(report)
    raise ValueError("Неизвестный формат выгрузки")
