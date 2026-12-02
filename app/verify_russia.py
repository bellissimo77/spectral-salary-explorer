"""Recheck a specific public getmatch vacancy, including archives and one-sided offers."""
from datetime import date
import re
from urllib.error import URLError
from urllib.parse import urlsplit

from .discover_ru import plain, salary_fields, vacancy
from .jobposting import DetailPage, location, postings


def rng_check(html,url,day):
    page=DetailPage();page.feed(html)
    jobs=list(postings(page.scripts))
    result=dict(state="unconfirmed",reason="На странице нет однозначной вакансии RNG.",url=url,quote="",location="")
    heading=re.search(r"<h1\b[^>]*>(.*?)</h1>",html,re.I|re.S)
    if len(jobs)!=1 or not heading:return result
    j=jobs[0]
    if j.get("url")!=url or j.get("title")!=plain(heading[1]):return result
    result["location"]=location(j)
    try: expires=date.fromisoformat(j.get("validThrough","")[:10])
    except ValueError:return {**result,"reason":"Отсутствует срок действия опубликованной вакансии."}
    if expires<day:
        return {**result,"state":"closed","reason":"Истёк опубликованный рекрутером срок приёма откликов.","quote":"validThrough "+expires.isoformat()}
    if not any(link and re.search("откликнуться",label,re.I) for link,label in page.actions):
        return {**result,"reason":"В карточке отсутствует кнопка отклика."}
    fields={}
    for item in re.findall(r"<li\b[^>]*>(.*?)</li>",html,re.I|re.S):
        kind="currency" if "e-fas-ruble-sign" in item else "city" if "e-fas-location-arrow" in item else None
        if kind:fields[kind]=plain(item)
    base=j.get("baseSalary") or {}
    val=base.get("value") or {}
    point=val.get("value")
    if (result["location"].split(",")[0]!=fields.get("city") or not result["location"].endswith(", RU")
        or base.get("currency")!="RUB" or val.get("unitText")!="MONTH"
        or not isinstance(point,(int,float)) or not point>0 or str(point)!=fields.get("currency","").replace(" ","")):
        return {**result,"reason":"Видимые место работы или сумма со знаком рубля расходятся с JobPosting либо изменился формат оплаты."}
    desc=plain(j.get("description",""))
    tax="net" if re.search("на руки|после налогов",desc,re.I) else "gross" if re.search("до налогов|до вычета",desc,re.I) else "unknown"
    return {**result,"state":"open","reason":"Совпали город, видимая сумма, тип и период оклада в JobPosting. Отклик доступен.",
            "quote":fields["city"]+" · ₽ "+fields["currency"]+" · JobPosting: "+str(point)+" RUB / MONTH",
            "low":point,"high":point,"currency":"RUB","period":"month","pay":"base","tax":tax}


def verify(row, url, reader, day):
    parsed = urlsplit(url)
    if parsed.hostname == "careerspace.app" and re.fullmatch(r"/job/\d+", parsed.path):
        from .ru_career_channels import careerspace_detail
        outcome = dict(state="unconfirmed",url=url,location="",quote="",reason="Должность и работодатель в карточке careerspace не совпали с объявлением.")
        try:
            detail = careerspace_detail(reader(url).decode(),url,row["role"],row["company"])
        except (OSError, URLError, UnicodeError) as exc:
            return {**outcome,"state":"unavailable","reason":f"Не удалось прочитать страницу careerspace: {exc}."}
        except ValueError as exc:
            return {**outcome,"reason":str(exc)}
        if not detail:
            return outcome
        cities, money, closed = detail
        outcome.update(**money,location=" / ".join(cities))
        if closed:
            return {**outcome,"state":"closed","reason":"В заголовке исходной вакансии careerspace указана дата закрытия.",
                    "quote":" · ".join(filter(None,[closed,money["quote"]]))}
        return {**outcome,"reason":"Карточка careerspace доступна. Открытый приём откликов требует подтверждения."}
    if parsed.hostname=="h.careers":
        from .russia_sources import ROUTE, board_job
        if not ROUTE.fullmatch(parsed.path):return None
        observed=board_job(reader(url).decode(),url,day)
        base=dict(state="unconfirmed",url=url,location="",quote="",reason="Площадка не подтвердила сопоставимый оклад для российского рынка.")
        if not observed:return base
        if row.get("role") and row["role"].casefold()!=observed["role"].casefold():return base
        evidence={k:observed[k] for k in ("location","quote","currency","low","high","period","pay","tax")}
        if observed["status"]=="archived":
            return {**base,**evidence,"state":"closed","reason":"Площадка пометила объявление как архивное или срок приёма откликов истёк."}
        return {**base,**evidence,"reason":"Карточка Эйч доступна. Фиксированный оклад и открытый набор требуют подтверждения у работодателя."}
    if parsed.hostname=="hh.ru":
        from .hh_russia import verify_hh
        return verify_hh(row,url,reader,day)
    if parsed.hostname=="rng-associates.ru" and re.fullmatch(r"/vacancy/[\w-]+/?",parsed.path):
        try:return rng_check(reader(url).decode("utf-8"),url,day)
        except (OSError,URLError,UnicodeError) as exc:
            return dict(state="unavailable",url=url,reason=f"Не удалось прочитать страницу RNG: {exc}.",quote="",location="")
    route = re.fullmatch(r"/vacancies/(\d+)-[a-zA-Z0-9-]+/?", parsed.path)
    if parsed.hostname not in ("getmatch.ru", "www.getmatch.ru") or not route:
        return None
    outcome = {"state":"unconfirmed", "url":url, "quote":"", "location":""}
    try:
        html = reader(url).decode("utf-8")
    except (OSError, URLError, UnicodeError) as exc:
        return {**outcome,"state":"unavailable","reason":f"Не удалось получить прямую страницу getmatch: {exc}."}
    try:
        v = vacancy(html)
        visible = plain(html)
        heading = re.search(r"<h1\b[^>]*>(.*?)</h1>", html, re.I | re.S)
        if str(v.get("id")) != route[1] or not heading or plain(heading[1]) != v["position"]:
            return {**outcome,"reason":"ID или видимый заголовок не подтверждает, что это исходная вакансия."}
        if row.get("role") and row["role"].casefold()!=v["position"].casefold() and row.get("url")!=url:
            return {**outcome,"reason":"У альтернативной ссылки другой заголовок. Нельзя применить её статус к исходному объявлению."}
        if not isinstance(v["location_requirements"],list):
            return {**outcome,"reason":"Структура сведений о городе вакансии изменилась."}
        places=[loc.get("city") or loc.get("country") for loc in v["location_requirements"] if not loc.get("exclude")]
        loc=", ".join(dict.fromkeys(place for place in places if place))
        money, issues = salary_fields(html,v)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        return {**outcome,"reason":f"Не удалось сверить поля вакансии: {exc}."}
    outcome.update(location=loc,quote=money["quote"][:230])
    if money["verified_salary"] and not issues:
        outcome.update({key:money[key] for key in ("low","high","currency","period","pay","tax")})
    notices=(("Вакансия в архиве", "Компания больше не ищет сотрудника"),
             ("The vacancy has been archived", "The company is no longer hiring for this position"))
    notice=next((heading+". "+message for heading,message in notices if heading in visible and message in visible), "")
    archived=bool(notice)
    if v["is_active"] is False and archived:
        return {**outcome,"state":"closed","reason":"Getmatch пометил вакансию как архивную и указал, что компания больше не ищет сотрудника.",
                "quote":notice+". "+outcome["quote"]}
    apply = re.search(r">\s*(?:Откликнуться|Apply(?: now)?)\s*<",html,re.I)
    if v["is_active"] is not True or archived or not apply:
        return {**outcome,"reason":"Нет согласованных признаков открытого набора: статус и кнопка отклика должны подтверждать друг друга."}
    if not loc:
        return {**outcome,"reason":"Не удалось установить место работы по карточке."}
    if issues or ((row.get("low") is not None or row.get("high") is not None) and not money["verified_salary"]):
        return {**outcome,"salary_missing":not bool(money["verified_salary"]),"reason":"Набор открыт, но прежняя сумма работодателя не подтверждена. "+" ".join(issues)}
    return {**outcome,"state":"open","reason":"Открытая карточка getmatch: подтверждены идентификатор, локация, активный статус и кнопка отклика."}
