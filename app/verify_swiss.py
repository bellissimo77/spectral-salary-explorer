"""Recheck the first-party SwissDevJobs posting without a browser dependency."""
from html.parser import HTMLParser
import re
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit

from .swiss_visible import job_payload, salary_in_header


class _Head(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.description = ""
        self.canonical = ""

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "meta" and values.get("name", "").lower() == "description":
            self.description = values.get("content", "")
        if tag == "link" and "canonical" in values.get("rel", "").split():
            self.canonical = values.get("href", "")


def verify(row, url, reader, day):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in ("swissdevjobs.ch", "www.swissdevjobs.ch"):
        return None
    match = re.fullmatch(r"/(?:(?:en|fr|de)/)?jobs/([^/]+)/?", parsed.path)
    if not match:
        return None
    slug = unquote(match[1])
    result = dict(state="unconfirmed", reason="", url=url, quote="", location=None,
                  low=None, high=None, currency="CHF", period="year", pay="base", tax="gross")
    # The unrendered shell is a successful HTTP response. Other public language versions
    # carry the same canonical ID and salary. Check those identities below before using them.
    alternatives = list(dict.fromkeys((url, f"https://swissdevjobs.ch/fr/jobs/{match[1]}",
                                       f"https://swissdevjobs.ch/jobs/{match[1]}/")))
    try:
        for alternative in alternatives:
            page = reader(alternative)
            if b'"JOB_PLACEHOLDER"' not in page:
                break
    except HTTPError as exc:
        if exc.code == 410:
            return dict(result, state="unavailable", reason="SwissDevJobs удалил страницу (HTTP 410). Статус найма не установлен.")
        return dict(result, state="unconfirmed" if exc.code == 404 else "unavailable",
                    reason=f"SwissDevJobs вернул HTTP {exc.code}. Активность и оплата не подтверждены.")
    except (OSError, URLError, TimeoutError) as exc:
        return dict(result, state="unavailable", reason="Ошибка запроса SwissDevJobs: " + str(exc))
    head = _Head()
    head.feed(page.decode("utf-8", "replace"))
    try:
        job = job_payload(page)
    except (ValueError, UnicodeError):
        return dict(result, reason="Данные объявления SwissDevJobs не удалось прочитать.")
    if not job or not job.get("_id") or job.get("jobUrl") != slug:
        return dict(result, reason="Страница не подтверждает индивидуальный идентификатор и адрес вакансии.")
    key = row.get("independent_key") or ""
    if key.startswith("swissdevjobs:") and key.split(":", 1)[1] != str(job["_id"]):
        return dict(result, reason="По прежнему адресу находится объявление с другим ID.")
    for field, name in (("role", "name"), ("company", "company")):
        if not job.get(name) or not row.get(field) or row[field].casefold().strip() != job[name].casefold().strip():
            return dict(result, reason="Название роли или организация отличаются. Нужно заново установить сопоставимость.")

    closed = job.get("isDisabledOrOutdated") is True or job.get("isPaused") is True
    if closed:
        result.update(state="closed", reason="Площадка закрыла или приостановила набор.")
    elif not all(job.get(field) is False for field in ("isDisabledOrOutdated", "isPaused")) or not job.get("candidateContactWay"):
        return dict(result, reason="Площадка не подтвердила активный статус и доступный способ отклика.")
    city = job.get("actualCity")
    if str(job.get("workplace") or "").casefold() == "remote" and row.get("scope") != "international_remote":
        return dict(result, location=city, reason="Вакансия полностью удалённая. Нужно подтвердить географию и применимость местного оклада.")
    if not head.canonical or urlsplit(head.canonical).hostname not in ("swissdevjobs.ch", "www.swissdevjobs.ch") or not unquote(urlsplit(head.canonical).path).rstrip("/").endswith("/jobs/" + slug):
        return dict(result, reason="Канонический адрес карточки не подтверждён.")
    if not city or not all(isinstance(s, str) and s and s.casefold() in head.description.casefold()
                           for s in (city, job.get("company"), job.get("name"))):
        return dict(result, reason="Роль, наниматель или город не совпали с описанием индивидуальной страницы.")
    low, high = job.get("annualSalaryFrom"), job.get("annualSalaryTo")
    if not all(isinstance(n, (float, int)) and not isinstance(n, bool) and n > 0 for n in (low, high)) or low > high:
        return dict(result, location=city, salary_missing=True, reason="В карточке отсутствуют численные границы оклада.")
    price = re.search(r"CHF\s*[0-9][0-9’' ,.]{2,12}\s*[-–—]\s*[0-9][0-9’' ,.]{2,12}\s+per year\b", head.description, re.I)
    if not price or not salary_in_header(price[0], low, high):
        return dict(result, location=city, salary_missing=True, reason="Зарплатная строка не подтверждает обе годовые границы.")
    return dict(result, state="closed" if closed else "open", url=head.canonical.rstrip("/"), quote=price[0].strip(), location=city,
                low=low, high=high, seniority=job.get("expLevel"),
                reason=("Набор закрыт. " if closed else "Открыт приём откликов. ") +
                       "Роль и город совпали. Обе границы годового оклада подтверждены текстом и полями вакансии.")
