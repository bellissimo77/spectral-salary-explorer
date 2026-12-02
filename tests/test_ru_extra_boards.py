import unittest
from datetime import date
from unittest.mock import patch

from app import ru_extra_boards as board


class RecruiterPostsTest(unittest.TestCase):
    day = date(2026, 12, 2)

    def post(self, **overrides):
        data = dict(id="7", channel="recrytingIT", date="2026-11-06T09:10:00+00:00",
                    url="https://t.me/recrytingIT/7", links=[], edited=True,
                    quote="Разработчик C++,\nSenior;\nЛокация: РФ, Беларусь;\nФормат работы: Удаленно\n"
                          "Вилка: 180-210\nРазработка ПО торговых и клиринговых систем.")
        return {**data, **overrides}

    def test_unitless_range_kept_verbatim_and_only_once_across_searches(self):
        with patch.object(board, "read_channel", return_value=[self.post()]):
            result = board.recruiter_scan(None, self.day)
        row, = result["rows"]
        self.assertEqual(result["viewed"], 1)
        self.assertEqual(row["quote"], "Вилка: 180-210")
        self.assertEqual((row["low"], row["high"], row["currency"], row["salary_url"]), (None, None, "", ""))
        self.assertEqual(row["scope"], "international_remote")
        self.assertEqual(row["telegram_post_url"], self.post()["url"])
        self.assertTrue(row["telegram_edited"])

    def test_explicit_local_salary_and_subsequent_correction(self):
        text = self.post()["quote"].replace("РФ, Беларусь", "Москва").replace("Вилка: 180-210", "Оклад: 180–210 тыс. ₽/мес на руки")
        row = board.recruiter_row(self.post(quote=text), self.day)
        self.assertEqual((row["low"], row["high"], row["currency"], row["pay"], row["period"], row["tax"]),
                         (180000, 210000, "RUB", "base", "month", "net"))
        self.assertEqual(row["scope"], "local")
        self.assertEqual(row["salary_url"], row["url"])
        self.assertIsNone(board.recruiter_row(self.post(quote=text.replace("Senior", "Junior")), self.day))
        self.assertIsNone(board.recruiter_row(self.post(quote=text.replace("Москва", "Минск")), self.day))
        self.assertIsNone(board.recruiter_row(self.post(quote=text, date="2026-12-03"), self.day))

    def test_source_error_propagates(self):
        with patch.object(board, "read_channel", side_effect=TimeoutError("Telegram не ответил")):
            with self.assertRaises(TimeoutError):
                board.recruiter_scan(None, self.day)
