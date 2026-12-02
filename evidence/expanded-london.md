# Лондон · автоматическая проверка и расширение источников

Проверки выполнены 1 декабря 2026 года. В декабрьском опубликованном снимке №4 четыре лондонских годовых оклада до налогов. Ниже приведены результаты регионального прогона. Журнал рабочей базы показывает исход конкретной попытки и время обращения.

## Четыре первоисточника

| Публикация | Оклад, GBP в год | Что подтвердил публичный ответ |
|---|---:|---|
| [Miller Maxwell · Market Data](https://www.millermaxwell.co.uk/JobDetails.aspx?JobID=2914) | 160 000–180 000 | Номер MM-00002914, London, действующая форма Quick Apply. Цитата «Salary: £160,000 - £180,000 pa». В тексте отдельно описаны base и бонус. |
| [Huxley · C++ Exchange Developer](https://www.huxley.com/en-gb/job/c-exchange-developer/4081206/) | 120 000–150 000 | Заявка 4081206, издатель Huxley, London / United Kingdom, ссылка на отклик с тем же ID, срок 2 января 2027 года. Видимое «£120000 - £150000 per annum» совпало с годовым baseSalary в JobPosting. |
| [Oliver Bernard · Senior C++ Engineer](https://uk.linkedin.com/jobs/view/senior-c%2B%2B-engineer-hedge-fund-at-oliver-bernard-4478982795) | 150 000–250 000 | ID 4478982795, рекрутер Oliver Bernard, London Area / GB, кнопка отклика. Видимое «Base pay range £150,000.00/yr - £250,000.00/yr» совпало с JobPosting. Указанный издателем срок 20 декабря 2026 года. |
| [Westren Capital · Senior C++ Developer](https://www.westrencapital.com/careers/senior-cpp-developer) | 220 000–250 000 | На странице работодателя после исполнения JavaScript появились «Apply for this role» и «Annual base salary: £220,000 – £250,000 GBP». В JobPosting указан London / GB. Совпали адрес карточки, издатель и обе границы. Срок 20 сентября 2027 года. |

Все четыре ответа региональной проверки прочитаны с публичных адресов. Первые три получены штатным HTTP-клиентом проекта. Для Westren штатный HTTP вернул оболочку приложения, а установленный Chrome в отдельном временном профиле отрисовал первичную карточку. Повторная обработка сохранённых документов дала те же четыре вилки. В другом живом прогоне в тот же вечер Huxley вернул 403, LinkedIn — 429. Такая конкретная попытка получает результат «Источник недоступен». Старое подтверждение сохраняет исходную дату. Никаких пользовательских аккаунтов для сбора не требуется.

У Miller Maxwell также доступен [оригинал с параметрами каталога](https://www.millermaxwell.co.uk/JobDetails.aspx?JobID=2914&Page=1&Order=1&PageSize=8). [Форма Huxley](https://www.huxley.com/en-gb/job/c-exchange-developer/4081206/apply/) указывает номер объявления, но в ней нет суммы. Для Oliver есть [короткий адрес LinkedIn](https://www.linkedin.com/jobs/view/4478982795) и [карточка Qarera](https://www.qarera.com/job/2635264), которая отправляет отклик к исходному ID. Вторичный каталог годится для сверки принадлежности объявления. Для Westren [карьерная страница](https://www.westrencapital.com/careers) и [карта сайта](https://www.westrencapital.com/sitemap.xml) показывают путь к роли, а оплата проверяется в самой карточке. При отсутствии доступного Chrome фиксируется причина.

## Четыре новых автоматических источника

В таблице «Просмотрено» означает размер публичной доски. В Quant Capital отобраны и отдельно открыты 14 подходящих по заголовку и анонсу оригиналов. В Greenhouse описание каждой вакансии включено в ответ каталога. «С оплатой» включает точечные суммы, потолки и пакеты. «Новые» означает новые независимые карточки относительно исходной базы с опубликованным снимком №4.

| Источник | Просмотрено | Профильных публикаций | С оплатой | Новых карточек | Из них с оплатой | Новых окладов в основе |
|---|---:|---:|---:|---:|---:|---:|
| [Quant Capital · C++ / trading](https://www.quant-capital.co.uk/all-jobs/) | 1 567 | 11 | 9 | 9 | 7 | 0 |
| [Jump Trading · ATS](https://boards-api.greenhouse.io/v1/boards/jumptrading/jobs?content=true) | 82 | 1 | 0 | 1 | 0 | 0 |
| [Squarepoint Capital · ATS](https://boards-api.greenhouse.io/v1/boards/squarepointcapital/jobs?content=true) | 88 | 2 | 0 | 2 | 0 | 0 |
| [Optiver · ATS](https://boards-api.greenhouse.io/v1/boards/optiverus/jobs?content=true) | 150 | 1 | 0 | 1 | 0 | 0 |
| Итого | 1 887 | 15 | 9 | 13 | 7 | 0 |

Количества приведены после связывания доказанного репоста и проверки двух последовательных сборов. Оба раза все четыре источника ответили. При повторном сборе новых карточек и независимых окладов не прибавилось.

У Quant Capital [клиентская заявка](https://www.quant-capital.co.uk/jobs/low-latency-c-engineer-crypto-trading/) и [её вторая публикация](https://www.quant-capital.co.uk/jobs/low-latency-c-engineer-crypto-trading-2/) содержат идентичное основное описание длиной 1 686 символов и одинаковые финансовые условия £180 тыс. + 50%. В реестре это один найм с двумя URL и исходными ID 1581 и 1605. Дополнительно одна позиция каталога уже была известна сервису до прогона. Исправление прежнего раздвоения отдельно повторено два раза на копии: обнаружения Quant Capital свелись с 10 карточек / 8 с оплатой к 9 / 7. Содержимое опубликованных снимков сохранило исходную контрольную сумму.

У [Quant Capital на другой позиции](https://www.quant-capital.co.uk/jobs/senior-software-engineer-quant-trading-python-rust-c/) раскрыты £150–180 тыс. и отдельный бонус £50 тыс. [У торговой команды](https://www.quant-capital.co.uk/jobs/2038/) указан только потолок полного пакета 300 тыс., а валюта отсутствует. На недатированных карточках рекрутера стандартная форма годами остаётся доступной. Доказательств активного найма для включения этих сумм в декабрьский оклад нет. Диапазон, бонус, потолок и причина решения остаются в карточках.

У [Jump Trading](https://www.jumptrading.com/hr/job?gh_jid=8242766) и [Optiver](https://www.optiver.com/join-us/jobs/8937609002/?gh_jid=8937609002) найдены лондонские команды с C++ и торговой инфраструктурой. Местные оклады не опубликованы. [Market Data Integration](https://www.squarepoint-capital.com/open-opportunities?id=6715949&gh_jid=6715949) и [Order Gateway](https://www.squarepoint-capital.com/open-opportunities?id=609831&gh_jid=609831) у Squarepoint охватывают Лондон и другие города. Платёжные условия других офисов исключены из лондонского сравнения.

## Поисковые проверки без новых лондонских окладов

В публичном поиске Telegram просмотрены [Dev & ML Connectable Jobs](https://t.me/s/dev_connectablejobs?q=C%2B%2B) — 20 публикаций, [РЭШ / Карьера](https://t.me/s/nes_cdlc?q=London) — 20, [Data Jobs](https://t.me/s/datajobschannel?q=London) — 17, [Crypto Jobs](https://t.me/s/crypto_jobs?q=London) — 6, [Jobs Abroad](https://t.me/s/jobs_abroad?q=trading) — 20. По лондонскому запросу [Quant Jobs](https://t.me/s/quantjobs?q=London) и [C++ Jobs](https://t.me/s/cppjobs?q=London) не показали постов. Добавочных независимых лондонских окладов в этих выборках не оказалось. [HFT JOBS](https://t.me/jobs_hft) показывал карточку канала без публичной истории. Там требуется ручная ссылка на конкретный пост. Уже подключённый [Jobs Crypto EU](https://t.me/job_crypto_eu/10003) связывается с [вакансией Crypto.com](https://jobs.lever.co/crypto/6e73f32b-5892-441f-88d6-8748ad0aeb4d), оклад в ней не опубликован.

На [доске Maven Securities](https://boards-api.greenhouse.io/v1/boards/mavensecuritiesholdingltd/jobs?content=true) были 31 публикация и лондонское объявление с обязательным переездом в Чикаго. На проверенных досках [IMC](https://boards-api.greenhouse.io/v1/boards/imc/jobs?content=true) (147) и [Five Rings](https://boards-api.greenhouse.io/v1/boards/fiveringsllc/jobs?content=true) дополнительная лондонская вакансия указанного профиля не обнаружена. Страницы [Platinum & Partners](https://www.platinumandpartners.com/) и [Quant Trading Jobs](https://quanttradingjobs.com/locations/london) остаются для ручного поиска оригиналов. Источники, не давшие новых релевантных публикаций или устойчивого публичного доступа, не вошли в число четырёх подключений.
