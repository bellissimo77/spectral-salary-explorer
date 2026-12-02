# Швейцария. Дополнительные источники и проверка первичных объявлений

1 декабря 2026 года на отдельной SQLite-копии с опубликованной редакцией № 4 выполнен живой сбор семи дополнительных каналов. Пять новых карточек, из них одна с опубликованными деньгами. **Новых независимых окладов для целевой роли — 0.** Действующая швейцарская точка сравнения подтверждена заново по оригиналу. Это одна рекрутерская вакансия в Цюрихе с окладом CHF 140–180 тыс. до налогов в год. Отдельная роль Rust Engineer с CHF 110–140 тыс. даёт контекст. Такого расширения недостаточно, чтобы изменить рекомендацию для Дубая.

## Результаты первого прогона

«Просмотрено» означает строки полученного каталога до отбора по стране и задачам. Для двух городов SelfMadeQuant ссылки предварительно объединяются. В «по профилю» входят прямые совпадения, смежные роли и контекст. «С оплатой» включает известные карточки. Последний столбец учитывает только независимые новые вакансии подходящего профиля с сопоставимым базовым окладом.

| Источник | Просмотрено | По профилю | С оплатой | Новых карточек | Новых окладов в сравнении |
|---|---:|---:|---:|---:|---:|
| [SwissDevJobs, полный XML-каталог](https://swissdevjobs.ch/job_feed.xml) | 204 | 2 | 2 | 1 | 0 |
| [Digital Wave Finance, Workable](https://apply.workable.com/dwf/) | 6 | 2 | 0 | 2 | 0 |
| [SelfMadeQuant, Цуг](https://selfmadequant.com/jobs/cities/zug) и [Женева](https://selfmadequant.com/jobs/cities/geneva) | 17 | 0 | 0 | 0 | 0 |
| [IMC, Greenhouse](https://boards-api.greenhouse.io/v1/boards/imc/jobs) | 147 | 1 | 0 | 0 | 0 |
| [Qube Research & Technologies, Greenhouse](https://job-boards.greenhouse.io/quberesearchandtechnologies) | 208 | 1 | 0 | 1 | 0 |
| [Vitol, SmartRecruiters](https://careers.smartrecruiters.com/Vitol) | 30 | 0 | 0 | 0 | 0 |
| [Swissquote, SmartRecruiters](https://careers.smartrecruiters.com/Swissquote) | 36 | 1 | 0 | 1 | 0 |
| **Итого** | **648** | **7** | **2** | **5** | **0** |

Полный XML и ранее подключённые RSS и Telegram SwissDevJobs публикует одна площадка. У каждого объявления есть собственный ID. Совпадение ID объединяет ссылки. Поиск по задачам в полном каталоге нашёл вакансию с первичным языком Rust, у которой C++ отсутствует в названии.

## Подтверждённая вакансия в Цюрихе

В браузере открыта индивидуальная страница **Rockstar Recruiting AG · C++ Engineer – Trading Systems**. Она вернула HTTP 200 и показала название, Seidengasse 6, Zurich, CHF 140'000–180'000 и доступную кнопку APPLY. Страница называет период: «You can earn CHF 140'000 - 180'000 per year.» Кандидата принимает рекрутер, конечный клиент не раскрыт. SwissDevJobs указывает, что сумма в карточке — годовой оклад до налогов, отдельно от акций и бонусов. [Объявление рекрутера](https://swissdevjobs.ch/jobs/Rockstar-Recruiting-AG-C-Engineer--Trading-Systems) · [FAQ площадки](https://swissdevjobs.ch/fr/foire-aux-questions) · [Определение годовой зарплаты, стр. 27](https://static.swissdevjobs.ch/market-reports/IT-Market-Report-2024-SwissDevJobs.pdf#page=27)

При повторной проверке парсер сверяет ID 691788a2f527e60fcc867bff, канонический адрес, роль, организацию, город, обе границы в описании страницы и объявлении. Признаки открытой позиции на момент проверки — isDisabledOrOutdated=false, isPaused=false и способ отклика Email. Если сайт отдал пустую оболочку приложения, проверяется публичное языковое представление той же карточки. Несовпадение идентичности или исчезновение суммы даёт «не подтверждено». Сетевой сбой даёт «недоступно», а явный признак снятия с публикации или приостановки — «закрыто». Первичная денежная цитата сохраняется в истории проверки. [Проверка SwissDevJobs](../app/verify_swiss.py)

## Новые и повторные наблюдения

- **Цюрих.** Для Rockstar Recruiting AG · Rust Engineer подтверждены CHF 110–140 тыс. до налогов в год и отдельный ID 6af1ec54c029d4021b1955d4. Обязанности включают соединения с торговыми площадками, восстановление сессий и снижение задержек. Основной опыт требуется в Rust, C++ указан как дополнительное преимущество. [Исходная вакансия](https://swissdevjobs.ch/fr/jobs/Rockstar-Recruiting-AG-Rust-Engineer)
- **Цуг.** Digital Wave Finance ищет Junior Software Engineer Low Latency Trading и Rust Developer Low Latency. Оплата отсутствует в обеих индивидуальных карточках. IMC Core Developer Digital Assets уже был в реестре, его исходная карточка тоже не раскрывает оклад. [Digital Wave Finance, Junior](https://apply.workable.com/dwf/j/ADA2324615/) · [Digital Wave Finance, Rust](https://apply.workable.com/dwf/j/02B89C11AD/) · [IMC](https://job-boards.eu.greenhouse.io/imc/jobs/4637267101)
- **Цюрих и другие офисы Qube.** Стажировка допускает направление C++ и low latency, деньги не указаны. В реестре вакансия помечена как контекст из-за уровня. [Qube](https://job-boards.greenhouse.io/quberesearchandtechnologies/jobs/8773084002)
- **Женева и Глан.** На доске Vitol проверены и работы с торговыми рисками. У них нет сопоставимой senior C++ роли в исполнении или обработке биржевых данных. В Swissquote найдена Site Reliability Engineer eFX & Crypto в Глане без суммы, с эксплуатационными задачами. В подборке SelfMadeQuant просмотрена первоначальная заявка IMC на DeFi, в которой C++ не требуется. [Swissquote](https://jobs.smartrecruiters.com/Swissquote/744000158518816-site-reliability-engineer-efx-crypto) · [IMC DeFi](https://job-boards.eu.greenhouse.io/imc/jobs/4356914101)

## Другие площадки

У Keyrock в Ashby просмотрены 11 позиций. Швейцарская вакансия касается compliance, высокочастотная инженерная роль требует Rust. У Swissblock в Бааре открыты две роли в quantitative research и risk management. В 88 позициях Squarepoint сопоставимой швейцарской C++ вакансии не найдено. На JOIN у цюрихской RULEMATCH найдены две позиции в продажах и AML. Эти результаты оставлены в разведке без новых регламентных запросов. Также проверены открытые ранее сообщества и способы импорта недоступных каналов. [Keyrock](https://jobs.ashbyhq.com/Keyrock) · [Swissblock](https://jobs.lever.co/swissblock) · [Squarepoint](https://www.squarepoint-capital.com/open-opportunities) · [RULEMATCH](https://join.com/companies/rulematch) · [Предыдущий протокол Telegram и рассылок](niche-swiss.md)

## Повтор и сбой источника

В контрольном живом прогоне после нормализации канонических адресов все семь каналов вернули «нет новых». Просмотрена 651 публикация, в том числе 207 в обновившемся XML-каталоге. Подтверждены те же две SwissDevJobs-вилки, число новых карточек и изменений равно нулю. При следующем проходе шесть каналов вернули «нет новых», а запрос к SelfMadeQuant получил настоящий HTTP 403. Журнал записал «источник недоступен». Такой ответ не позволяет сказать, сколько новых записей в канале. Старые наблюдения остались на месте.

Пять автоматических тестов покрывают совпадение ID, роли и суммы, замены объявления, снятие с публикации, изменение или исчезновение суммы, пустую страницу приложения, HTTP-сбой, применение к целевой роли и раздельную обработку сумм «до», пакета и бонуса. [Адаптеры](../app/expand_swiss.py) · [Тесты](../tests/test_expanded_swiss.py)
