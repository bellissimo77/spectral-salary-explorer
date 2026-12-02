from datetime import date
import unittest

from app.niche_russia import channel_scan, silver_scan, terms
from app.public_telegram import read_channel


def message(channel, key, heading, content):
    return f"""<section class="tgme_channel_history"><div class="tgme_widget_message" data-post="{channel}/{key}">
    <div class="tgme_widget_message_text">{heading}<br>{content}</div>
    <a><span>edited</span><time datetime="2026-11-12T10:00:00+00:00">10:00</time></a></div></section>""".encode()


class RussianNicheSources(unittest.TestCase):
    def test_money_preserves_unspecified_basis_and_one_sided_limits(self):
        self.assertEqual(terms("ЗП: $6000 - $10000")["period"], "unknown")
        salary=terms("от $6,000 gross/month base salary")
        self.assertEqual((salary["low"],salary["high"],salary["tax"],salary["period"]),(6000,None,"gross","month"))
        self.assertEqual(terms("ЗП: до 15k USD в месяц")["high"],15000)
        self.assertEqual(terms("$4–8k base + бонусы до ~100% оклада")["low"],4000)
        self.assertIsNone(terms("Объём торгов $8–10k в час")["low"])
        self.assertEqual(terms("Total compensation: USD 5,000–10,000 USD per year")["pay"],"total")

    def test_telegram_copies_have_the_same_original_but_keep_their_own_date_and_pay_link(self):
        for channel,key in (("hiddengurus","2914"),("GameDev_and_Tech_vacancy","2460")):
            body=message(channel,key,"Senior System Developer (C++ / HFT)",
                         "Remote, европейские часовые пояса.<br>Зарплатная вилка: $6000 - $10000<br>Market Data, Order Execution. @Martsun_Partners")
            r=channel_scan(lambda _:body,date(2026,12,1),channel)["rows"][0]
            self.assertEqual((r["same_as"],r["salary_url"],r["telegram_date"]),([],r["url"],"2026-11-12"))
            self.assertEqual((r["period"],r["status"],r["scope"]),("unknown","unknown","international_remote"))
            self.assertTrue(r["telegram_edited"])
            self.assertTrue(r["review_reasons"])

    def test_classifies_execution_by_work_and_distinguishes_empty_from_failure(self):
        body=message("jobs","200","Execution Engineer","HFT, C++ Linux, Москва. Биржевые шлюзы и обработка market data.")
        r=channel_scan(lambda _:body,date(2026,12,1),"jobs")["rows"][0]
        self.assertEqual((r["role"],r["scope"],r["low"]),("Execution Engineer","local",None))
        self.assertEqual(read_channel(lambda _:b'<section class="tgme_channel_history"></section>',"jobs"),[])
        with self.assertRaises(ValueError):
            read_channel(lambda _:b"<html>not available</html>","jobs")

    def test_silver_open_role_does_not_inherit_historical_moscow_salary(self):
        def read(url):
            if url.endswith("/career"):
                return b'<a href="/Developer">Details</a>'
            return b"<title>Senior C++ Developer</title> Design and implement core HFT infrastructure. Remote / Office"
        row=silver_scan(read,date(2026,12,1))["rows"][0]
        self.assertEqual(row["scope"],"unspecified")
        self.assertIsNone(row["low"])
        self.assertEqual(row["status"],"active")
