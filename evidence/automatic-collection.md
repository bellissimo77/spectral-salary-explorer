# Автоматический сбор и проверка первоисточников

1 декабря 2026 года выполнены два полных живых прохода по 40 источникам вакансий и курсу Банка России. Первый полный проход начался в 21:02 МСК, повторный — в 21:04 МСК. Время в JSON записано вместе с часовым поясом. Код и данные сохраняют оба результата, включая временный отказ Huxley. Входом служили декабрьская редакция № 4 и журнал сборов. Ручного импорта в этих прогонах не было.

## Что получилось

| Рынок | Ответили / подключены | Новые к редакции № 4 | Из них с опубликованной суммой | Проверено из прежнего расчёта | Свежие оклады, полный → повторный |
| --- | --- | --- | --- | --- | --- |
| Лондон | 12 / 12 | 13 | 7 | 4 | 4 → 3 |
| Швейцария | 13 / 13 | 5 | 1 | 1 | 1 → 1 |
| Россия | 15 / 15 | 13 | 5 | 1 | 0 → 0 |

В реестре 102 карточки. По отношению к утверждённой редакции добавилась 31 карточка, из них 13 с суммой. Новых самостоятельных окладов целевой роли с открытым наймом и обеими границами относительно № 4 — 0 на каждом рынке. Учитываются также смежные вакансии, предложения без оплаты, односторонние границы и отдельные части пакета. Для расчёта локальной вилки применён строгий отбор по профилю, географии, статусу и типу оплаты.

Полный проход подтвердил £155–215 тыс. по четырём лондонским окладам. Во время повторного прохода Huxley ответил HTTP 403, а отдельная форма отклика не подтвердила сумму. В повторном срезе получилось £160–250 тыс. до налогов в год по трём вакансиям. В Цюрихе остался один оклад CHF 140–180 тыс. до налогов в год. В России текущей сравнимой вилки нет. Целевой дубайский оффер в сервисе составляет $180–300 тыс. на руки в год плюс доля прибыли.

## Вакансии предыдущего расчёта

| Рынок | Первоисточник | Полный прогон | Повторный прогон | Основание последнего результата |
| --- | --- | --- | --- | --- |
| Лондон | [Miller Maxwell](https://www.millermaxwell.co.uk/JobDetails.aspx?JobID=2914) | Открыта, оклад подтверждён | Открыта, оклад подтверждён | Совпали номер заявки, локация, действующая форма и опубликованный годовой оклад. |
| Лондон | [Huxley](https://www.huxley.com/en-gb/job/c-exchange-developer/4081206/) | Открыта, оклад подтверждён | Источник недоступен | Первоисточник вернул HTTP 403 |
| Лондон | [Oliver Bernard](https://uk.linkedin.com/jobs/view/senior-c%2B%2B-engineer-hedge-fund-at-oliver-bernard-4478982795) | Открыта, оклад подтверждён | Открыта, оклад подтверждён | Проверены кнопка отклика, локация и годовой baseSalary. Видимые границы совпадают с JobPosting. |
| Швейцария | [Rockstar Recruiting AG](https://swissdevjobs.ch/jobs/Rockstar-Recruiting-AG-C-Engineer--Trading-Systems) | Открыта, оклад подтверждён | Открыта, оклад подтверждён | ID вакансии, роль и город совпадают; площадка принимает отклики. Обе границы в описании страницы совпали с исходными полями годового gross. |
| Россия | [getmatch agency](https://getmatch.ru/vacancies/33614-c-developer-low-latency) | Приём закрыт | Приём закрыт | Getmatch пометил вакансию как архивную и указал, что компания больше не ищет сотрудника. |
| Лондон | [Westren Capital](https://www.westrencapital.com/careers/senior-cpp-developer) | Открыта, оклад подтверждён | Открыта, оклад подтверждён | Проверены кнопка отклика, локация и годовой baseSalary. Видимые границы совпадают с JobPosting. |

Второй проход проверил 98 известных карточек, включая прямые ссылки из реестра. Повторный поиск принёс 0 новых вакансий. Количество уникальных карточек в журнале подключённых лент составило 75 после полного прохода и 75 после повтора. Это отдельный счётчик от реестра, куда входят и исходные карточки исследования.

## Источники и вклад

Просмотрено и по профилю — объём ответа при повторном живом запросе. Число найденных карточек и карточек с суммой — накопленный прирост именно к редакции № 4 за время подключения и проверки. Вакансия зачислена первому нашедшему её источнику. У нескольких площадок есть отдельные входы на одном сайте, у некоторых рекрутеров сайт и канал объединены в одном сборщике. Курс ЦБ учитывается отдельно.

### Лондон

| Подключение | Просмотрено | По профилю | Новые уникальные | Из них с суммой |
| --- | --- | --- | --- | --- |
| [DRW · Greenhouse](https://boards-api.greenhouse.io/v1/boards/drweng/jobs?content=true) | 147 | 1 | 0 | 0 |
| [Wintermute · Lever](https://api.lever.co/v0/postings/wintermute-trading?mode=json) | 20 | 3 | 0 | 0 |
| [Oxford Knight · Лондон](https://oxfordknight.co.uk/jobs/) | 200 | 6 | 0 | 0 |
| [Ocean Red · JobPosting](https://oceanred.io/roles) | 12 | 1 | 0 | 0 |
| [Crypto.com · Lever, Лондон](https://api.lever.co/v0/postings/crypto?location=London&mode=json) | 11 | 1 | 0 | 0 |
| [Jobs Crypto EU · Telegram](https://t.me/s/job_crypto_eu?q=C%2B%2B) | 20 | 1 | 0 | 0 |
| [Durlston Partners · Лондон](https://durlstonpartners.com/roles/) | 120 | 5 | 0 | 0 |
| [DV Trading · Лондон](https://boards-api.greenhouse.io/v1/boards/dvtrading/jobs?content=true) | 69 | 2 | 0 | 0 |
| [Quant Capital · C++ / trading](https://www.quant-capital.co.uk/all-jobs/) | 1567 | 11 | 9 | 7 |
| [Jump Trading · Лондон](https://boards-api.greenhouse.io/v1/boards/jumptrading/jobs?content=true) | 82 | 1 | 1 | 0 |
| [Squarepoint Capital · Лондон](https://boards-api.greenhouse.io/v1/boards/squarepointcapital/jobs?content=true) | 88 | 2 | 2 | 0 |
| [Optiver · Лондон](https://boards-api.greenhouse.io/v1/boards/optiverus/jobs?content=true) | 150 | 1 | 1 | 0 |

### Швейцария

| Подключение | Просмотрено | По профилю | Новые уникальные | Из них с суммой |
| --- | --- | --- | --- | --- |
| [SwissDevJobs RSS](https://swissdevjobs.ch/rss) | 200 | 4 | 0 | 0 |
| [Mathrix · Recruitee](https://jobs.mathrix.com/api/offers/) | 9 | 1 | 0 | 0 |
| [Legacy Shift · Цуг](https://legacyshift.ch/) | 4 | 1 | 0 | 0 |
| [G-20 Group · Workable](https://apply.workable.com/api/v1/widget/accounts/g-20-advisors-ag?details=true) | 38 | 1 | 0 | 0 |
| [Jobgether · Швейцария](https://api.lever.co/v0/postings/jobgether?mode=json&team=IT&location=Switzerland&limit=100) | 50 | 1 | 0 | 0 |
| [SwissDevJobs · Telegram](https://t.me/s/switzerlanddevjobs) | 40 | 3 | 0 | 0 |
| [SwissDevJobs · полный каталог](https://swissdevjobs.ch/job_feed.xml) | 207 | 2 | 1 | 1 |
| [Digital Wave Finance · Цуг](https://apply.workable.com/api/v1/widget/accounts/dwf?details=true) | 6 | 2 | 2 | 0 |
| [SelfMadeQuant · Женева и Цуг](https://selfmadequant.com/jobs/cities/zug) | 17 | 0 | 0 | 0 |
| [IMC · Швейцария](https://boards-api.greenhouse.io/v1/boards/imc/jobs?content=true) | 147 | 1 | 0 | 0 |
| [Qube Research & Technologies · Швейцария](https://boards-api.greenhouse.io/v1/boards/quberesearchandtechnologies/jobs?content=true) | 208 | 1 | 1 | 0 |
| [Vitol · SmartRecruiters](https://api.smartrecruiters.com/v1/companies/Vitol/postings?limit=100) | 30 | 0 | 0 | 0 |
| [Swissquote · SmartRecruiters](https://api.smartrecruiters.com/v1/companies/Swissquote/postings?limit=100) | 36 | 1 | 1 | 0 |

### Россия

| Подключение | Просмотрено | По профилю | Новые уникальные | Из них с суммой |
| --- | --- | --- | --- | --- |
| [getmatch · Россия](https://getmatch.ru/sitemap.xml) | 18 | 6 | 0 | 0 |
| [Fast Forward · карьера](https://www.fastforward.pro/) | 4 | 1 | 0 | 0 |
| [Silver Mont · карьера](https://silvermont.com/career) | 2 | 1 | 0 | 0 |
| [Lucky Hunter · Telegram и вакансии](https://t.me/s/budny_lucky_hunter?q=HFT) | 20 | 2 | 0 | 0 |
| [Hidden Gurus · Telegram](https://t.me/s/hiddengurus?q=HFT) | 7 | 3 | 0 | 0 |
| [Jobs in GameDev & IT · Telegram](https://t.me/s/GameDev_and_Tech_vacancy?q=HFT) | 1 | 1 | 0 | 0 |
| [Phystech.Career · Telegram](https://t.me/s/phystechcareerchannel?q=HFT) | 20 | 1 | 0 | 0 |
| [RNG & Associates · вакансии](https://rng-associates.ru/vacancy/) | 12 | 1 | 1 | 1 |
| [Àlber Blanc · вакансии](https://alberblanc.com/careers/) | 14 | 1 | 1 | 0 |
| [Pinely · вакансии](https://pinely.com/careers) | 8 | 1 | 1 | 0 |
| [ProCxxJobs · Telegram](https://t.me/s/ProCxxJobs?q=HFT) | 15 | 5 | 2 | 0 |
| [C++ Вакансии · Telegram](https://t.me/s/cppdevjob?q=HFT) | 20 | 4 | 4 | 2 |
| [Hiring CT · Telegram](https://t.me/s/hiring_ct?q=HFT) | 20 | 1 | 0 | 0 |
| [Quant Side of the Moon · Telegram](https://t.me/s/quantside?q=HFT) | 19 | 2 | 2 | 2 |
| [hh.ru · торговые системы](https://hh.ru/search/vacancy/rss?text=HFT&area=113) | 44 | 3 | 2 | 0 |

Курсы для фактического отчёта получены на 2026-12-01. [Банк России](https://www.cbr.ru/currency_base/daily/?UniDbQuery.Posted=True&UniDbQuery.To=01.12.2026)

## Контролируемый январь

На резервной копии часы сборщика установлены на 1 января 2027, 09:00 МСК. Ответы сайтов и headless Chrome взяты из полного живого прохода 1 декабря в 21:02. Никаких записей CSV и ручного обновления дат. В доступной записи нет январского курса ЦБ. Тест использует официальный декабрьский курс с его исходной датой. Это проверка перехода между месяцами, а не наблюдение январского рынка.

В январской копии в расчёте остались Miller Maxwell, Huxley и Westren Capital. Лондонская вилка составила £160–180 тыс., швейцарская — CHF 140–180 тыс. по одной вакансии. У Oliver Bernard истёк указанный в публикации срок отклика. getmatch сохранил закрытый статус. После отдельного тестового ответа HTTP 503 Miller Maxwell исключён из расчёта, а подтверждённая сумма и время последнего успеха остались в истории. Повторный сбор дал 0 дублей. Контрольная сумма декабрьского снимка сохранилась.

```sh
./run.sh discover
./run.sh update
./run.sh replay-checks --month 2027-01 --recorded-at 2026-12-01T18:02:14.602658+00:00 --out /tmp/spectral-january.json
```

[Рабочий срез](http://127.0.0.1:8765/#page=overview&snapshot=collection) · [Утверждённая редакция № 4](http://127.0.0.1:8765/#page=overview&snapshot=4) · [Фактический результат, PDF](../reports/automatic/collection.pdf) · [Excel с доказательствами](../reports/automatic/collection.xlsx) · [Результаты январского теста](../reports/automatic/january-replay.json)

[Подробности по Лондону](expanded-london.md) · [по Швейцарии](expanded-swiss.md) · [по России](expanded-russia.md)
