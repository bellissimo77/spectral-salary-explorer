import unittest
from unittest.mock import Mock
from app import model, public_telegram, storage


class PublicTelegram(unittest.TestCase):
    def test_archive_search_traverses_older_pages_once_and_preserves_dates(self):
        def page(numbers, cursor):
            posts = "".join(f'<div class="tgme_widget_message" data-post="desk_jobs/{number}">'
                            f'<div class="tgme_widget_message_text">C++</div>'
                            f'<time datetime="2021-06-02T10:00:00Z"></time></div>' for number in numbers)
            more = f'<a class="tme_messages_more" data-before="{cursor}" href="/s/desk_jobs?q=C%2B%2B&amp;before={cursor}">Older</a>'
            return f'<section class="tgme_channel_history">{more}{posts}</section>'.encode()
        read = Mock(side_effect=[page([51, 52], 51), page([40, 51], 51)])
        rows = public_telegram.read_channel(read, "desk_jobs", query="C++")
        self.assertEqual([row["id"] for row in rows], ["51", "52", "40"])
        self.assertEqual(rows[-1]["date"][:10], "2021-06-02")
        self.assertEqual(read.call_args_list[-1].args, ("https://t.me/s/desk_jobs?q=C%2B%2B&before=51",))

    def test_channel_search_can_recover_from_one_connection_timeout(self):
        read = Mock(side_effect=[TimeoutError(), b'<section class="tgme_channel_history"></section>'])
        self.assertEqual(public_telegram.read_channel(read, "desk_jobs", query="HFT"), [])
        self.assertEqual(read.call_count, 2)
        self.assertEqual(read.call_args_list[0], read.call_args_list[1])

    def test_links_dates_edits_and_missing_preview(self):
        def read(url):
            self.assertEqual(url, "https://t.me/s/desk_jobs?q=C%2B%2B")
            return b"""<section class="tgme_channel_history"><div class="tgme_widget_message" data-post="desk_jobs/78">
              <div class="tgme_widget_message_text">C++ engineer<br><b>GBP 160k</b> <a href="https://desk.example/job/5">career page</a></div>
              <span>edited</span><time datetime="2026-11-30T16:30:00+00:00"></time></div></section>"""

        row, = public_telegram.read_channel(read, "desk_jobs", query="C++")
        self.assertEqual(row["url"], "https://t.me/desk_jobs/78")
        self.assertEqual(row["date"][:10], "2026-11-30")
        self.assertEqual(row["links"], ["https://desk.example/job/5"])
        self.assertEqual(row["quote"], "C++ engineer\nGBP 160k career page")
        self.assertTrue(row["edited"])
        self.assertEqual(public_telegram.read_channel(lambda _: b'<section class="tgme_channel_history"></section>', "desk_jobs"), [])
        with self.assertRaises(ValueError):
            public_telegram.read_channel(lambda _: b"<html>Open in Telegram</html>", "desk_jobs")

    def test_published_amount_without_period_is_kept_before_conversion(self):
        fx={"rub": {"RUB": 1, "USD": 82}, "date": "2026-12-01"}
        r=storage.clean({"market":"RU", "role":"Senior C++", "company":"Desk", "location":"Remote",
                         "low":6000, "high":10000, "period":"unknown", "currency":"USD", "tax":"unknown",
                         "url":"https://t.me/desk_jobs/78", "quote":"$6000–10000", "relevance":"direct",
                         "pay":"base", "status":"active","checked":"2026-12-01"})
        fatal,review=storage.validate(r,fx)
        self.assertEqual(fatal, [])
        self.assertTrue(any("период" in reason for reason in review))
        calculated=model.normalise(r,fx)
        self.assertEqual((calculated["low"],calculated["high"]), (6000,10000))
        self.assertEqual(calculated["annual"],[None,None])
        self.assertEqual(calculated["usd"],[None,None])
        self.assertTrue(model.eligibility(calculated))
