"""Public vacancy feeds with exchange-specific C++ work and links to employer offers."""
from datetime import date
import re

from . import hh_russia
from .discover_ru import plain
from .niche_russia import CPP, geo, post_meta, terms, variable_pay
from .public_telegram import read_channel
from .ru_pay_channels import only_russian_locations, original_url, FOREIGN, SENIOR


def search_posts(reader, channel, queries, day):
    posts = {p["id"]: p for q in queries for p in read_channel(reader, channel, q)}
    return len(posts), [p for p in posts.values() if date.fromisoformat(p["date"][:10]) <= day]


def rust_link(reader, post, day):
    # Telegram search sometimes indexes a preview whose entire public text is the URL.
    # Restrict this route to a single explicit link; a salary beside other positions is ambiguous.
    raw = post["quote"].strip()
    url = original_url(post["links"])
    if not url or raw not in post["links"] or original_url([raw]) != url:
        return None
    job, city, archive, active, pay = hh_russia.read_job(reader(url).decode(), url)
    title = job["title"]
    desc = plain(job.get("description", ""))
    pub = date.fromisoformat(job["datePosted"][:10])
    if (not CPP.search(title) or not hh_russia.DOMAIN.search(title+" "+desc)
            or not only_russian_locations(job) or FOREIGN.search(desc)
            or pub > day):
        return None
    reasons = []
    if pay["currency"] and pay["pay"] == "unspecified":
        reasons.append("Источник не уточнил, какая часть зарплаты относится к фиксированному окладу.")
    if pay["currency"] and (pay["low"] is None or pay["high"] is None):
        reasons.append("Доход раскрыт с одной стороны.")
    if re.search(r'middle.{0,12}senior|senior.{0,12}middle', title, re.I):
        reasons.append("Указана общая сумма для Middle и Senior.")
    job_id = hh_russia.JOB.fullmatch(url)[1]
    return dict(**pay, **post_meta(post), source_job_id=post["id"], id="ru-hh-"+job_id,
                url=url, salary_url=url if pay["currency"] else "", same_as=[post["url"]],
                telegram_quote=raw, telegram_original_url=url, published=pub.isoformat(), checked=day.isoformat(),
                company=job["hiringOrganization"]["name"], role=title, market="RU", location=city, scope="local",
                status="archived" if archive else "active" if active else "unknown", verified_salary=False,
                relevance=hh_russia.role_relevance(desc) if SENIOR.search(title) else "adjacent",
                bonus=variable_pay(desc), review_reasons=reasons,
                salary_provenance="Пост содержит ссылку. Оплата взята из объявления работодателя на hh.ru.",
                rationale="Роль, локация и оплата прочитаны по одной ссылке из Telegram, ID сверен в оригинале.")


def rust_jobs(reader, day):
    viewed, posts = search_posts(reader, "rust_jobs_feed", ("HFT", "low latency"), day)
    rows = [r for p in posts if (r := rust_link(reader, p, day))]
    return dict(viewed=viewed, rows=rows, note="В объявлениях-ссылках проверяются задачи, место работы и C++ в заголовке работодателя.")


def exchange_post(post, day):
    text = post["quote"]
    if re.search(r'#резюме|#resume|#junior', text, re.I):
        return None
    lines = text.splitlines()
    if len(lines) < 4 or not lines[0].startswith("#"):
        return None
    company, role = lines[1:3]
    task = next((line.strip("- ") for line in lines[3:] if re.search(
        r"торговой системы биржи|биржев\w* (?:шлюз|протокол)|ядр[оа] торговой систем|exchange connectivity", line, re.I)), "")
    if not task or not CPP.search(role) or not re.search(r"разработчик|инженер|developer|engineer", role, re.I):
        return None
    # The name "Московская Биржа" is the employer and alone says nothing about work location.
    where = next((line for line in lines[3:] if re.match(r"(Город|Локация|Место работы):", line,re.I)), "")
    scope, city = geo(where)
    if scope == "unspecified" and re.search(r"Формат работы:.*гибрид", text, re.I):
        city = "Удалённо / гибрид · город не указан" if re.search(r"Формат работы:.*удал",text,re.I) else "Гибрид · город не указан"
    pay = terms(text)
    quoted = pay['quote'] or task
    if not pay['quote']:
        pay['quote'] = task
    reasons = ["Уточнить у нанимателя, открыт ли набор по этой публикации."]
    return dict(**pay, **post_meta(post), source_job_id=post["id"], id="tg-c-rabota-"+post["id"],
                url=post["url"], salary_url=post["url"] if pay["currency"] else "", telegram_quote=quoted,
                published=post["date"][:10], checked=day.isoformat(), role=role, company=company,
                market="RU", location=city, scope=scope, relevance="direct" if re.search(r"#senior|ведущ",lines[0]+" "+role,re.I) else "adjacent",
                status="unknown", verified_salary=False, review_reasons=reasons,
                bonus=variable_pay(text), salary_provenance="Условия опубликованы в посте Telegram." if pay["currency"] else "",
                rationale=task)


def cpp_jobs(reader, day):
    viewed, posts = search_posts(reader, "c_rabota", ("торговых систем","биржевых","HFT"), day)
    rows = [r for p in posts if (r := exchange_post(p, day))]
    return dict(viewed=viewed, rows=rows, note="География и деньги берутся из текста отдельной вакансии. Название биржи не задаёт город найма.")


SOURCES = [
    dict(key="ru-tg-rust-hh", label="Rust Jobs · ссылки на hh.ru", market="RU",
         url="https://t.me/s/rust_jobs_feed?q=HFT", scan=rust_jobs),
    dict(key="ru-tg-c-rabota", label="C/C++ Работа · торговые системы", market="RU",
         url="https://t.me/s/c_rabota?q=HFT", scan=cpp_jobs),
]
