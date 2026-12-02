"""Public career channels with per-role verification for digests and historical listings."""
import re
from urllib.parse import urlsplit

from .discover_ru import plain
from .jobposting import DetailPage
from .niche_russia import CPP, HFT, geo, post_meta, terms, trading_posts


def field(text, label):
    match = re.search(r"^" + label + r":\s*([^\n]+)", text, re.I | re.M)
    return match[1].strip() if match else ""


def careerspace_detail(html, url, title, company):
    page = DetailPage()
    page.feed(html)
    heading = re.search(r"<h1\b[^>]*>(.*?)</h1>", html, re.I | re.S)
    if page.canonical != url or not heading:
        raise ValueError("Карточка careerspace изменилась: требуется исходный адрес и заголовок.")
    visible = " ".join(" ".join(page.text).split())
    if plain(heading[1]).casefold() != title.casefold() or company.casefold() not in visible.casefold():
        return None
    cities = [plain(label) for label in re.findall(r'<span\b[^>]*class="job-lb__tx"[^>]*>(.*?)</span>', html, re.S)]
    salary = re.search(r'<div\b[^>]*class="price"[^>]*>(.*?)</div>',html,re.S)
    money = terms("Зарплата "+plain(salary[1])) if salary else terms("")
    if salary:
        money["quote"] = plain(salary[1])
    status_field = re.search(r'<div\b[^>]*class="j-d-h__hd[^"]*"[^>]*>(.*?)</div>',html,re.S)
    closed = plain(status_field[1]) if status_field else ""
    if not re.fullmatch(r"В архиве [сc] \d{1,2} [а-яё]+ \d{4}|Вакансия в архиве",closed,re.I):
        closed = ""
    return cities, money, closed


def careerspace_job(post, reader, day):
    text = post["quote"]
    title = field(text, "Позиция")
    company = field(text, "Компания")
    city = field(text, "Город")
    if not (company and CPP.search(title) and HFT.search(text) and re.search(r"senior|ведущ|старш", title, re.I)):
        return None
    originals = [link for link in post["links"] if re.fullmatch(r"https://careerspace\.app/job/\d+",link)]
    scope, city_label = geo(city)
    if len(originals) != 1 or scope != "local":
        return None
    url = originals[0]
    detail = careerspace_detail(reader(url).decode(),url,title,company)
    if not detail:
        return None
    cities, money, closed = detail
    if not cities or any(geo(label)[0] != "local" for label in cities) or city.casefold() not in [label.casefold() for label in cities]:
        return None
    quoted = next((line for line in text.splitlines() if re.search(r"^зарплата",line,re.I)), "")
    if money["currency"] and quoted:
        # The channel may omit the currency. Only transfer tax/period after matching
        # both values to the currency-bearing original; preserve the unmodified post.
        marked = quoted
        if not re.search(r"[$€₽]|\b(?:руб|usd|eur|rub)", quoted, re.I):
            symbol = {"RUB":"₽","EUR":"€","USD":"$"}[money["currency"]]
            marked = re.sub(r"\d", lambda m: symbol + m[0], quoted, count=1)
        stated = terms(marked)
        if all(stated[k] == money[k] for k in ("low","high","currency")):
            for key in ("period","tax"):
                if money[key] == "unknown":
                    money[key] = stated[key]
    reasons = ["Проверить структуру выплаты."] if money["currency"] else []
    if money["period"] == "unknown" and money["currency"]:
        reasons.append("В объявлении не указан период выплаты.")
    return dict(**money, **post_meta(post), source_job_id=post["id"], id="careerspace-"+urlsplit(url).path.split("/")[-1],
                url=url, telegram_original_url=url, telegram_quote=quoted or title, same_as=[post["url"]],
                salary_url=url if money["currency"] else "", company=company, role=title, market="RU",
                scope=scope, location=city_label, relevance="direct", status="archived" if closed else "unknown",
                checked=day.isoformat(), published=post["date"][:10], verified_salary=False, review_reasons=reasons,
                salary_provenance="Границы из поля зарплаты в карточке careerspace, цитата Telegram сохранена отдельно.",
                rationale=closed if closed else "Статус приёма откликов требует проверки.")


def careerspace(reader, day):
    posts = trading_posts(reader, "careerspace")
    rows = [row for post in posts if post["date"][:10] <= day.isoformat() and (row := careerspace_job(post,reader,day))]
    return dict(viewed=len(posts), rows=rows, note="В карточке careerspace сверены работодатель, должность, город и поле зарплаты.")


def nes(reader, day):
    posts = trading_posts(reader, "nes_cdlc")
    rows = []
    for post in posts:
        published = post["date"][:10]
        if published > day.isoformat() or not HFT.search(post["quote"]):
            continue
        listed = re.search(r"Открытые позиции:\s*\n((?:[—–•-][^\n]+(?:\n|$))+)", post["quote"], re.I)
        if not listed:
            continue
        matches = [line.lstrip("—–•- ") for line in listed[1].splitlines()
                   if CPP.search(line) and re.match(r"[—–•\s-]*(?:senior|старш\w+)\b", line, re.I)]
        if len(matches) != 1 or "," not in matches[0]:
            continue
        title, location = matches[0].split(",",1)
        location = location.split(".")[0].strip()
        scope, _ = geo(location)
        if re.search(r"ОАЭ|Европа|UAE|Europe",location,re.I):
            scope = "unspecified"  # multiple locations, without a separate Russian offer
        money = terms(matches[0])
        rows.append(dict(**money, **post_meta(post), source_job_id=post["id"], id="tg-nes-cdlc-"+post["id"],
                         url=post["url"], salary_url=post["url"] if money["currency"] else "",
                         telegram_quote=matches[0], company="Наниматель не раскрыт", role=title, market="RU",
                         scope=scope, location=location, relevance="direct", status="unknown", published=published,
                         checked=day.isoformat(), verified_salary=False,
                         rationale="Строка Senior C++ в карьерном дайджесте РЭШ. Условия других позиций не переносятся."))
    return dict(viewed=len(posts), rows=rows, note="Проверены строки Senior C++ в списках открытых позиций РЭШ.")


SOURCES = [
    dict(key="ru-tg-careerspace", label="careerspace · Telegram", market="RU", url="https://t.me/s/careerspace?q=HFT", scan=careerspace),
    dict(key="ru-tg-nes", label="РЭШ | Карьера · Telegram", market="RU", url="https://t.me/s/nes_cdlc?q=HFT", scan=nes),
]
