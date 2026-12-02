from datetime import date
import json
import unittest
from urllib.parse import parse_qs, urlsplit
from urllib.error import URLError
from collections import Counter

from app import public_telegram, recheck, ru_sobes

DAY = date(2026, 12, 2)
UUID = "c9740ccd-e9a9-4149-bbea-03b843a27805"
PATH = "/vacancies/" + UUID + "-engineer"
POST = """Должность - Разработчик С++, Senior.
Компания - Пример
Требования: гражданство и локация РФ.
Разработка торговых и клиринговых систем.
Вилка до 250к рублей на руки."""


def widget(channel, number, quote):
    return (f'<div class="tgme_widget_message" data-post="{channel}/{number}">'
            '<div class="tgme_widget_message_text">'+quote.replace("\n","<br>")+'</div>'
            '<time datetime="2026-08-17T10:15:41+00:00"></time></div>').encode()


def vacancy(url):
    posting = {"@type":"JobPosting", "url":url, "identifier":{"value":UUID},
               "hiringOrganization":{"name":"Пример"}, "title":"Разработчик C++",
               "applicantLocationRequirements":[{"@type":"Country", "name":"RU"}],
               "baseSalary":{"currency":"RUB", "value":{"maxValue":250000,"unitText":"MONTH"}}}
    return ('<link rel="canonical" href="'+url+'"><script type="application/ld+json">'+
            json.dumps(posting,ensure_ascii=False)+'</script>'+
            ''.join(f'<a href="https://t.me/{channel}/23" aria-label="Original: {channel}"></a>'
                    for channel in ("one","two","three"))).encode()


class SobesEvidence(unittest.TestCase):
    def read(self, url):
        if "?search=" in url:
            q = parse_qs(urlsplit(url).query)["search"][0]
            return (f'<input name="search" value="{q}"><h2><a href="{PATH}">Разработчик C++</a></h2>'+
                    '<span>Москва · Senior · удалённо</span><strong>до 250 000 ₽</strong><time>17 авг.</time>').encode()
        if "/vacancies/" in url:
            return vacancy(url)
        if "/s/" in url:
            return b"<html>Open Telegram</html>"
        channel = urlsplit(url).path.split("/")[1]
        # Third mirror has a different ceiling. A grouping on the board alone
        # must neither corroborate that amount nor give it the identity of this job.
        return widget(channel, "23", POST.replace("250к", "500к") if channel=="three" else POST)

    def test_dynamic_discovery_and_post_evidence(self):
        result = ru_sobes.scan(self.read, DAY)
        self.assertEqual(result["viewed"], 1)
        row, = result["rows"]
        self.assertEqual((row["low"],row["high"],row["currency"],row["tax"]),(None,250000,"RUB","net"))
        self.assertEqual((row["period"],row["status"],row["scope"],row["relevance"]),("unknown","unknown","local","adjacent"))
        self.assertIn("Senior",row["role"])
        self.assertEqual(set(row["same_as"]), {"https://t.me/one/23","https://t.me/two/23"})
        self.assertEqual(row["salary_url"],"https://t.me/one/23")
        self.assertFalse(row["verified_salary"])
        self.assertIn("250к",row["quote"])
        check = recheck.telegram_post(row,row["url"],self.read,DAY)
        self.assertEqual(check["state"],"unconfirmed")
        self.assertIn("250к",check["quote"])

    def test_sobes_retries_one_timeout_on_the_same_catalogue_or_detail(self):
        counts = Counter()
        def sometimes_slow(url):
            counts[url] += 1
            if url.startswith(ru_sobes.BASE) and counts[url] == 1:
                raise URLError(TimeoutError("_ssl.c:993: The handshake operation timed out"))
            return self.read(url)
        row, = ru_sobes.scan(sometimes_slow, DAY)["rows"]
        self.assertEqual(row["high"], 250000)
        board_counts = [n for url,n in counts.items() if url.startswith(ru_sobes.BASE)]
        self.assertEqual(board_counts, [2] * (len(ru_sobes.QUERIES) + 1))

    def test_persistent_sobes_timeout_and_non_timeout_failure_are_observable(self):
        for error, expected in ((TimeoutError("timeout"), 2), (ConnectionRefusedError("refused"), 1)):
            with self.subTest(error=type(error).__name__):
                attempts = []
                def unavailable(url):
                    attempts.append(url)
                    raise URLError(error)
                with self.assertRaises(URLError): ru_sobes.scan(unavailable, DAY)
                self.assertEqual(len(attempts), expected)
                self.assertEqual(len(set(attempts)), 1)

    def test_wrong_country_and_wrong_title_are_not_local_salary_evidence(self):
        job = {"hiringOrganization":{"name":"Пример"}, "title":"Разработчик C++",
               "baseSalary":{"currency":"RUB", "value":{"maxValue":250000}}}
        post = {"date":"2026-08-17", "quote":POST}
        for change in (POST.replace("локация РФ","локация РФ или Беларусь"),
                       POST.replace("Разработчик С++","Разработчик Python"),
                       POST.replace("250к","300к")):
            self.assertIsNone(ru_sobes.post_terms(dict(post,quote=change),job,DAY))
        self.assertIsNone(ru_sobes.post_terms(post,dict(job,applicantLocationRequirements=[{"name":"BY"}]),DAY))

    def test_different_or_missing_post_cannot_supply_a_salary_or_an_open_status(self):
        def wrong(url):
            return widget("one","24",POST) if "/s/" in url else widget("another","23",POST)
        self.assertIsNone(public_telegram.read_post(wrong, "one", "23"))
        self.assertEqual(recheck.telegram_post({}, "https://t.me/one/23", wrong, DAY)["quote"], "")
        def down(url): raise TimeoutError("network timeout")
        with self.assertRaises(TimeoutError):public_telegram.read_post(down,"one","23")
        with self.assertRaises(ValueError):public_telegram.read_post(wrong,"../23","23")
