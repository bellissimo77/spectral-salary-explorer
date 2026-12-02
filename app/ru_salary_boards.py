"""Walk getmatch's public C++ board, trading-company boards and systems-role catalogue."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin
import xml.etree.ElementTree as ET

from .discover_ru import CPP, CPP_SLUG, GETMATCH, TECH_ROLE, TRADING_SLUG, getmatch_row, plain, vacancy

BASE = "https://getmatch.ru"
ROLE_PATH = re.compile(r"/vacancies/\d+-[a-z0-9-]+")
EMPLOYERS = re.compile(r"(?:gara-capital|wunder-fund|silver-mont|sg-cap-trading|sparkland-trading|"
                       r"order-capital|alber-blanc|fast-forward|kompaniia-skryta-(?:high-frequency|quantitative)-trading)")
ROLE_FAMILY = re.compile(r"^(?:(?:s|c|cpp)-(?:team-lead|teamlead|lead)|(?:senior-)?(?:tech-lead|team-lead|teamlead|lead|regular)-(?:s|c|cpp)"
                         r"|(?:senior-)?(?:s|c|cpp)-(?:swe|developer-hft)|python-c-developer)(?:-|$)")
OTHER_DOMAIN = re.compile(r"(?:^|-)(?:net|3d|qml|transport|marketplace|poisk)(?:-|$)")
CONNECTIVITY = re.compile(r"market connectivity|exchange connectivity|биржев\w* (?:данн|шлюз|протокол)|market[ -]data|"
                          r"маршрутизац\w* и исполнени\w* заявок|парсеры биржев", re.I)
ENGINEERING = re.compile(r"торгов|бирж|market|trad|order|execution", re.I)


def map_urls(reader):
    root = ET.fromstring(reader(GETMATCH))
    if root.tag.split("}")[-1] != "urlset":
        raise ValueError("getmatch: вместо карты сайта получен иной документ")
    links = [node.text for node in root.findall(".//{*}loc") if node.text]
    if not any(url.startswith(BASE+"/vacancies/") for url in links):
        raise ValueError("getmatch: в карте больше нет раздела вакансий")
    return links


def source_row(reader, url, day):
    html = reader(url).decode()
    job = vacancy(html)
    brief = re.split(r"\b(?:О компании|About the company)\s*:", plain(job.get("offer_description") or ""), maxsplit=1, flags=re.I)[0]
    body = brief+" "+plain(job.get("description_markdown_html") or job.get("description_html") or "")
    desk = bool((CPP.search(job["position"]) or CPP.search(body)) and CONNECTIVITY.search(body) and ENGINEERING.search(brief))
    row = getmatch_row(html, url, day, desk_evidence=desk)
    if not row:
        return None
    if re.search(r"\bregular\b|team\s*lead|руководитель", job["position"], re.I):
        row.update(relevance="adjacent", rationale="Торговая инфраструктура C++. В названии указан другой уровень или управление командой.")
    if job["published_at"][:10] > day.isoformat():
        return None
    return row


def offers(reader, base_url):
    # Same public, unauthenticated JSON feed that renders the site's job board.
    result = {}
    offset = 0
    while True:
        data = json.loads(reader(base_url.format(offset=offset, page=offset//20+1)))
        if not isinstance(data.get("offers"),list) or not isinstance(data.get("meta",{}).get("total"),int):
            raise ValueError("getmatch: структура публичного списка предложений изменилась")
        before = len(result)
        for item in data["offers"]:
            path = item["url"]
            if not ROLE_PATH.fullmatch(path):
                raise ValueError("getmatch: неизвестный формат ссылки вакансии")
            result[urljoin(BASE,path)] = item["position"]
        offset += len(data["offers"])
        if offset >= data["meta"]["total"] or not data["offers"]:
            break
        if len(result) == before:
            raise ValueError("getmatch: каталог повторил страницу вакансий")
    return result


def read_cards(reader, urls, day):
    def one(url):
        try:
            return source_row(reader, url, day), None
        except (OSError, ValueError, KeyError, TypeError) as error:
            return None, f"{url} ({error})"

    with ThreadPoolExecutor(max_workers=3) as pool:
        cards = list(pool.map(one, urls))
    failed = [error for _, error in cards if error]
    if cards and len(failed) == len(cards):
        raise OSError("Все страницы подходящих вакансий недоступны. " + failed[0])
    return [row for row, _ in cards if row], failed


def live(reader, day):
    boards = [BASE + "/api/offers?sa=any&p={page}&offset={offset}&limit=20&pa=all&sp=c_cpp"]
    for url in map_urls(reader):
        board = re.fullmatch(r"https://getmatch\.ru/companies/([A-Za-z0-9]+)-([a-z0-9-]+)", url)
        if board and EMPLOYERS.fullmatch(board[2]):
            boards.append(BASE + "/api/companies/" + board[1] + "/vacancies?offset={offset}&limit=20")
    candidates = {}
    failed_boards = []
    for board in boards:
        try:
            candidates.update(offers(reader, board))
        except OSError as error:
            failed_boards.append(str(error))
    if len(failed_boards) == len(boards):
        raise OSError("Витрина и доски работодателей недоступны. " + failed_boards[0])
    urls = [url for url, title in candidates.items()
            if CPP.search(title) or re.search(r"market data|execution|trading systems?", title, re.I)]
    rows, failed_cards = read_cards(reader, urls, day)
    note = (f"Витрина C/C++ и доски {len(boards)-1} торговых компаний. "
            f"Недоступно досок: {len(failed_boards)}, карточек: {len(failed_cards)}.")
    return dict(viewed=len(candidates), rows=rows, note=note)


def families(reader, day):
    chosen=[]
    for url in map_urls(reader):
        job = re.fullmatch(r"https://getmatch\.ru/vacancies/(\d+)-([a-z0-9-]+)",url)
        if not job:
            continue
        slug = job[2]
        trading = TRADING_SLUG.search(slug) and TECH_ROLE.search(slug)
        cpp = CPP_SLUG.search(slug) or re.search(r"(?:^|-)cpp(?:-|$)", slug) or ROLE_FAMILY.search(slug)
        if trading or (cpp and not OTHER_DOMAIN.search(slug)):
            chosen.append((int(job[1]), url))
    selected=sorted(set(chosen),reverse=True)
    rows,failed=read_cards(reader,[url for _,url in selected],day)
    return dict(viewed=len(selected)-len(failed),rows=rows,note=f"В карте сайта найдено подходящих ссылок: {len(selected)}. Проверены открытые и архивные объявления C++ и торговой инфраструктуры. Недоступных карточек: {len(failed)}.")


SOURCES = [
    dict(key="ru-getmatch-desks",label="getmatch · C++ и торговые компании",market="RU",url=BASE+"/vacancies/c_cpp/__seo",scan=live),
    dict(key="ru-getmatch-systems",label="getmatch · инженерные роли и архив",market="RU",url=GETMATCH,scan=families),
]
