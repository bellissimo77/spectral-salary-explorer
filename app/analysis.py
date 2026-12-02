"""Salary evidence, comparable take-home scenarios and changes between frozen reports."""
from collections import defaultdict
from math import isfinite
from statistics import median

from .model import MARKETS, evaluate, has_open_upper, mark_open_bounds

PAY_FIELDS=("low","high","currency","period","pay","tax")
CONTENT=PAY_FIELDS+("status","bonus","relevance","scope","location")
def amount(r):return r.get("low") is not None or r.get("high") is not None

EVIDENCE_SHAPES = {"range": "Две суммы", "ceiling": "Только потолок",
                   "floor": "Только нижняя граница", "point": "Одна сумма"}
EVIDENCE_STATUSES = {"confirmed": "Открытый набор, оклад подтверждён",
                     "reported": "Текущие условия не подтверждены", "archived": "Архив",
                     "undated": "Дата публикации и актуальность не подтверждены",
                     "archived_undated": "Архив, дата публикации не указана"}
# Older snapshots store review findings as text. Recognise only the collector's
# complete status-only findings; an additional or edited finding requires review.
_STATUS_FINDINGS = (
    "Статус источника не подтверждён",
    "Подтвердить, что рекрутер ещё ведёт эту заявку; шаблонная форма не доказывает активный найм.",
    "Уточнить у нанимателя, открыт ли набор по этой публикации.",
    "Подтвердить открытый набор по объявлению рекрутера.",
    "Страница работодателя сейчас недоступна. Проверить статус найма.",
)


def pay_shape(row):
    low, high = row.get("low"), row.get("high")
    for bound in (low, high):
        if bound is not None and (type(bound) not in (int, float) or not isfinite(bound) or bound <= 0):
            return None
    if low is None:
        return "ceiling" if high is not None else None
    if high is None:
        return "floor"
    if low > high:
        return None
    return "point" if low == high else "range"


def review_allows(row, allowed_findings):
    if row.get("excluded") or any(issue not in allowed_findings for issue in (row.get("review_reasons") or [])):
        return False
    exclusion = row.get("exclude")
    if not exclusion:
        return not row.get("pending_review") or bool(row.get("review_reasons"))
    if not row.get("pending_review") or not isinstance(exclusion, str) or not exclusion.startswith("На проверке. "):
        return False
    findings = exclusion.removeprefix("На проверке. ").strip()
    if not findings:
        return False
    while findings:
        match = next((msg for msg in allowed_findings if findings == msg or findings.startswith(msg + " ")), None)
        if not match:
            return False
        findings = findings[len(match):].strip()
    return True


def _band_key(row):
    if (has_open_upper(row) or row.get("possible_versions") or not review_allows(row, _STATUS_FINDINGS) or row.get("scope") not in (None, "", "local")
            or not all(row.get(field) for field in ("role", "company", "location")) or row.get("pay") != "base"
            or row.get("relevance") not in ("direct", "adjacent") or row.get("tax") not in ("net", "gross")
            or row.get("period") not in ("year", "month") or row.get("currency") not in ("GBP", "CHF", "RUB", "USD", "EUR", "AED")
            or not row.get("quote") or not (row.get("salary_url") or row.get("url"))):
        return None
    check = row.get("verification") or {}
    outcome = check.get("outcome")
    published = row.get("published")
    if check.get("salary_missing") or (row.get("outdated") and published):
        return None
    checked_now = outcome in ("unchanged", "changed")
    if outcome and not checked_now:
        # A failed check can leave an older amount on the row. Count an
        # archived/undated band only when the check actually saw the quote
        # at the recorded pay source and confirmed the same location.
        original = row.get("salary_url") or row["url"]
        quote = " ".join(row["quote"].split())
        def matches_source(proof):
            return (proof.get("url") == original or
                    (proof.get("url") in row.get("matching_salary_urls",[]) and
                     all(proof.get(field)==row.get(field) for field in PAY_FIELDS)))
        if not any(matches_source(proof) and proof.get("location") == row["location"]
                   and not proof.get("salary_missing") and quote in " ".join((proof.get("quote") or "").split())
                   for proof in (check, *check.get("attempts", []))):
            return None
    elif not checked_now and not row.get("verified_salary"):
        return None
    if row.get("status") == "archived" or outcome == "closed":
        status = "archived" if published else "archived_undated"
    elif row.get("status") == "active" and not row.get("outdated") and (checked_now or not outcome):
        status = "confirmed"
    else:
        status = "reported" if published else "undated"
    publication_month = published[:7] if status in ("reported", "archived") else None
    return status, row["relevance"], row["currency"], row["period"], row["tax"], publication_month


def pay_evidence(rows):
    """Partition original disclosures and group only like-for-like supplemental base ranges."""
    result = {}
    for market in MARKETS:
        local = [r for r in rows if r.get("market") == market]
        groups = {shape: [] for shape in EVIDENCE_SHAPES}
        components = {"base": [], "total": [], "unspecified": []}
        included = [r for r in local if r.get("included")]
        used = {r.get("independent_key") or r["url"] for r in included}
        candidates = defaultdict(list)
        for r in local:
            shape = pay_shape(r)
            if not shape:
                continue
            groups[shape].append(r["id"])
            component = r.get("pay")
            components[component if component in components else "unspecified"].append(r["id"])
            identity = r.get("independent_key") or r.get("url")
            if shape == "range" and identity and identity not in used:
                key = _band_key(r)
                if key:
                    candidates[identity].append((key, r))

        grouped = defaultdict(list)
        for records in candidates.values():
            # Conflicting versions are visible in the registry but cannot define a single observation.
            if len({(key, r["low"], r["high"]) for key, r in records}) == 1:
                key, representative = min(records, key=lambda item: item[1]["id"])
                status = key[0]
                # Undated ads stay individual. Archived and unconfirmed ads of
                # different publication months also remain separate.
                individual = representative["id"] if status in ("undated", "archived_undated") else ""
                grouped[key, individual].append(representative)
        bands = []
        for ((status, relevance, currency, period, tax, publication_month), _), records in sorted(grouped.items()):
            bands.append(dict(status=status, relevance=relevance, currency=currency, period=period, tax=tax,
                              published_month=publication_month,
                              low=median(r["low"] for r in records), high=median(r["high"] for r in records),
                              ids=sorted(r["id"] for r in records)))
        possible_versions = [r["id"] for r in local if r.get("possible_versions") and pay_shape(r) == "range"]
        result[market] = dict(groups=groups, components=components, possible_versions=possible_versions, included=len(included),
                              priced=sum(len(ids) for ids in groups.values()), bands=bands)
    return result


def russian_context(report):
    """Keep local salary evidence, international alternatives and relocation independently traceable."""
    data = report["pay_evidence"]["RU"]
    groups = {k: [] for k in ("local", "international", "relocation", "unknown")}
    by_id = {row["id"]: row for row in report["rows"] if row["market"] == "RU"}
    for key in data["groups"]["range"]:
        scope = by_id[key].get("scope")
        group = {"local":"local", "international_remote":"international", "multiple_locations":"international",
                 "relocation":"relocation"}.get(scope, "unknown")
        groups[group].append(key)

    # A dated local base can inform a budget even when there is no verified live range.
    # Never pool months, currencies, grade-mixed roles, or archived and ongoing searches.
    archives = [band for band in data["bands"] if band["status"]=="archived"
                and band["relevance"]=="direct" and band["currency"]=="RUB" and band["period"]=="month"
                and band["tax"]=="net" and band.get("published_month")
                and all(key in groups["local"] for key in band["ids"])]
    reference = max(archives, key=lambda b:b["published_month"], default=None)
    floors = []
    for key in data["groups"]["floor"]:
        row = by_id[key]
        check = row.get("verification") or {}
        if (row.get("scope") != "local" or row.get("relevance") != "direct" or row.get("status") == "archived"
                or (row["currency"], row["period"], row["tax"]) != ("RUB", "month", "net")
                or not check.get("applications_open") or check.get("url") != row.get("salary_url")
                or any(check.get(k) != row.get(k) for k in ("low","high","currency","period","tax","location"))
                or check.get("salary_missing") or not check.get("quote")):
            continue
        floors.append(key)
    return {"groups":groups, "archived_reference":reference, "open_floors":floors}


def explain(rep):
    # Previously published rows retain the original salary quote and may predate the qualifier field.
    for row in rep["rows"]:
        mark_open_bounds(row)
    rep["pay_evidence"] = pay_evidence(rep["rows"])
    rep["russia_pay"] = russian_context(rep)
    fx=rep["fx"]["rub"]; lower,upper=rep["offer"]
    comparable=[]; unavailable=[]; large_tc=[]
    for r in rep["rows"]:
        yr_net=None;basis=""
        if r["tax"]=="net" and r["pay"]=="base":
            yr_net=r["usd"];basis="Опубликован оклад на руки"
        elif r["market"]=="UK" and r["pay"]=="base" and any(v is not None for v in r.get("net_scenario",[])):
            yr_net=[v*fx["GBP"]/fx["USD"] if v is not None else None for v in r["net_scenario"]];basis="Сценарий PAYE и NI, Англия 2026/27"
        if r.get("included"):
            if yr_net and all(v is not None for v in yr_net):
                comparable.append({"id":r["id"],"market":r["market"],"usd":yr_net,"basis":basis})
            else:unavailable.append(r["id"])
        if r["market"] in MARKETS and r["pay"]=="total" and r.get("status")=="active" and not r.get("outdated") and r["usd"][1] is not None:
            v=r.get("net_scenario",[None,None])[1]
            large_tc.append({"id":r["id"],"market":r["market"],"gross_usd":r["usd"][1] if r["tax"]=="gross" else None,
                             "net_cash_usd":None if v is None else v*fx[r["currency"]]/fx["USD"]})
    m=rep["markets"]
    for k,data in m.items():
        n=data["n"]
        if not n:label="Сопоставимых окладов нет"
        elif n==1:
            source=next(r for r in rep["rows"] if r["id"]==data["ids"][0])
            label=("Одно архивное объявление" if source["status"]=="archived" else "Одно открытое объявление")+" · "+source["location"]
        else:label=f"Медианы границ {n} объявлений"
        data["estimate_label"]=label
    fixed_over=[x["id"] for x in comparable if x["usd"][1]>upper]
    london=[r for r in rep["rows"] if r["market"]=="UK" and r["status"]=="active" and not r.get("outdated") and r["relevance"] in ("direct","adjacent")]
    disclosure={"n":len(london),"bonus_amount":sum(isinstance(r.get("bonus_if_paid"),(float,int)) for r in london),
                "tc_amount":sum(bool(r.get("total_target")) or (r["pay"]=="total" and amount(r)) for r in london)}
    rep["comparison"]={"london":disclosure,"net":comparable,"unknown":unavailable,"tc":large_tc,"floor":sum(x["usd"][1]<=lower for x in comparable),
        "cap":sum(x["usd"][1]<=upper for x in comparable),"exceeds":fixed_over,
        "message":"Есть сопоставимый оклад на руки выше потолка. Проверьте бюджет исключений." if fixed_over else
                  "Сопоставимые оклады на руки укладываются в потолок. Переменную часть проверяйте отдельно." if comparable else
                  "Сопоставимых окладов на руки для проверки потолка недостаточно."}
    return rep

def bridge(before,old,after,new):
    oid={r["id"]:r for r in old};nid={r["id"]:r for r in new}
    common=sorted(oid.keys()&nid.keys());added=sorted(nid.keys()-oid.keys())
    fx=after["fx"];month=after["month"]
    valued=evaluate(old,fx,before["month"])
    included_before={r["id"] for r in valued["rows"] if r.get("included")}
    priced=[]
    for r in old:
        new_r=nid.get(r["id"])
        same_units=r["id"] in included_before and new_r and all(x is not None for x in (new_r.get("low"),new_r.get("high"))) and all(r.get(k)==new_r.get(k) for k in ("currency","period","pay","tax"))
        priced.append({**r,"low":new_r.get("low"),"high":new_r.get("high")} if same_units else r)
    repriced=evaluate(priced,fx,before["month"])
    revised=evaluate([nid[k] for k in common],fx,month)
    factors={};legacy={}
    def differences(a,b):return [None if x is None or y is None else y-x for x,y in zip(a,b)]
    for k in MARKETS:
        stages=[p["markets"][k]["usd"] for p in (before,valued,repriced,revised,after)]
        factors[k]={name:differences(stages[i],stages[i+1]) for i,name in enumerate(("fx","salary","composition","new"))}
        legacy[k]={"fx":factors[k]["fx"],"composition":differences(stages[1],stages[3]),"new":factors[k]["new"]}
    updated=[k for k in common if any(oid[k].get(f)!=nid[k].get(f) for f in CONTENT)]
    result={"previous_month":before["month"],"new":added,"updated":updated,"new_priced":[k for k in added if amount(nid[k])],
            "disclosed":[k for k in common if not amount(oid[k]) and amount(nid[k])],
            "salary_changed":[k for k in updated if any(oid[k].get(f)!=nid[k].get(f) for f in PAY_FIELDS)],
            "rechecked":[k for k in common if k not in updated and nid[k]["checked"]!=oid[k]["checked"]],
            "deactivated":[k for k in common if oid[k]["status"]=="active" and nid[k]["status"]!="active"],
            "factors":factors,"markets":legacy}
    previous=explain(before)["comparison"];latest=after["comparison"]
    changed=bool(previous["exceeds"])!=bool(latest["exceeds"])
    result["offer_changed"]=changed
    result["assessment"]=("Сигнал пересмотра потолка изменился. " if changed else "Оснований менять правило единой вилки не появилось. ")+latest["message"]
    return result
