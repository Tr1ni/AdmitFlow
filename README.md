# AdmitFlow

AdmitFlow загружает опубликованные конкурсные списки вузов, нормализует их и атомарно синхронизирует с SQLite.

Сейчас реализован адаптер магистратуры Университета ИТМО: можно загрузить одну конкурсную программу либо автоматически обнаружить и последовательно синхронизировать весь текущий каталог магистратуры.

> **Статус проекта:** ingestion layer готов. Реализованы discovery, parsing, normalization, ranking validation и атомарная snapshot-синхронизация. Следующий этап — deterministic allocation engine, а затем probabilistic forecasting.
>
> Allocation engine, Monte Carlo, прогноз поступления, UI и REST API в текущую версию не входят.

## Disclaimer

AdmitFlow — независимый исследовательский проект и не является официальным сервисом Университета ИТМО.

Проект использует публично опубликованные данные. Источник может обновлять отдельные конкурсные списки в разное время, поэтому объединённый снимок каталога не гарантированно является атомарным состоянием всей приёмной кампании.

AdmitFlow сохраняет доступную информацию о времени обновления источника и не пытается скрытно исправлять противоречия между снимками разных моментов времени.

## Возможности

* автоматическое обнаружение всех опубликованных конкурсных программ магистратуры ИТМО;
* загрузка одной программы по URL;
* последовательная массовая синхронизация всего каталога;
* поддержка общего конкурса и целевой квоты как независимых конкурсных пулов;
* поддержка одного applicant одновременно в нескольких конкурсах одной программы;
* сохранение дробных конкурсных баллов без потери точности;
* устойчивый fallback для строк без `sspvo_id`;
* атомарная синхронизация каждой программы;
* UPSERT, diff-sync и деактивация исчезнувших заявок;
* sanity checks для подозрительно пустых и резко сократившихся snapshots;
* per-competition ranking validation;
* продолжение batch после ошибки отдельной программы;
* отдельная обработка программ без бюджетных мест и без конкурсного списка;
* сохранение `source_updated_at` для анализа свежести и согласованности данных.

## Требования и установка

* Python 3.12+
* доступ к публичным источникам ИТМО

Создание виртуального окружения:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Название локального virtual environment не является частью контракта проекта.

## Запуск

### Одна программа

```powershell
python main.py https://abit.itmo.ru/rating/master/budget/2362
```

### Весь каталог магистратуры

```powershell
python main.py https://abit.itmo.ru/ratings/master
```

Программы обнаруживаются автоматически и синхронизируются последовательно.

По умолчанию используется:

```text
data/admitflow.db
```

Другую БД можно указать явно:

```powershell
python main.py https://abit.itmo.ru/ratings/master --db data/another.db
```

Batch продолжает работу после ошибки отдельной программы. В конце выводятся:

* число обнаруженных программ;
* число успешно синхронизированных программ;
* число zero-budget/no-list программ;
* список ошибок;
* суммарное количество полученных, добавленных, изменённых, неизменных и деактивированных заявок.

Если ошибки были, процесс завершится ненулевым exit code только после попытки обработать весь каталог.

## Пример полного запуска

Пример одного из живых запусков 16.08.2026. Числа зависят от текущего состояния приёмной кампании и со временем меняются.

```text
Каталог: Магистратура ИТМО

Обнаружено программ: 91

Успешно:
  синхронизировано: 86
  без бюджетных мест/списка: 5

Ошибок: 0

Итог по заявкам:
Получено записей: 32647
Добавлено: 32647
Изменено: 0
Без изменений: 0
Деактивировано: 0
```

Повторный запуск по существующей БД не создаёт дубликаты: неизменные строки классифицируются как `unchanged`, реальные изменения источника — как `changed`, исчезнувшие строки полного snapshot — как `deactivated`.

## Получение данных ИТМО

### Discovery каталога

Каталог магистратуры является Next.js-приложением, однако discovery не зависит от визуального DOM и не хардкодит `buildId`.

В текущей версии сайта AdmitFlow использует структурированный endpoint:

```text
GET https://abitlk.itmo.ru/api/v1/rating/directions?degree=master
```

`discover_programs()` извлекает:

```text
competitive_group_id
direction_title
budget_min
```

Результат дедуплицируется по внешнему ID программы и детерминированно сортируется.

Диапазоны ID и вручную поддерживаемый список программ не используются.

### Страница отдельной программы

Страница отдельной программы разбирается по:

```text
script#__NEXT_DATA__
```

Исходные массивы:

```text
by_target_quota
general_competition
```

становятся независимыми `CompetitionData`.

Стабильные ключи source payload используются как:

```text
competition.external_key
```

Отображаемое название конкурса идентификатором не является.

## Конкурсные места

ИТМО публикует общее число бюджетных мест как:

```text
budget_min
```

а количество мест целевой квоты как:

```text
target_reception
```

Поэтому ITMO-specific parser формирует:

```text
target quota places = target_reception
general places      = budget_min - target_reception
```

Дополнительные поля целевой квоты — например `offer_number`, признак «Работа в России», идентификатор организации и другие source-specific атрибуты — сохраняются в `source_metadata`.

Они не протекают в универсальный domain/simulation API.

## Domain model

```text
ProgramRef
  external_id
  name
  url
  budget_places

ProgramData
  university_code
  external_id
  name
  budget_places
  list_available
  applications_complete

  competitions[]
    CompetitionData
      external_key
      type_raw
      places
      source_order
      source_metadata

      entries[]
        ApplicationData
          applicant.external_id
          source_rank

          exam_score
          individual_score
          total_score

          exam_type_raw
          priority
          diploma_gpa

          consent
          main_highest_priority
          passing_highest_priority

          source_metadata
```

Поля конкурсной строки принадлежат конкретному `Competition`.

Поэтому один applicant может одновременно находиться, например, в целевой квоте и общем конкурсе одной программы и иметь в этих конкурсах разные:

```text
rank
priority
score
source metadata
```

## Числовые данные

Конкурсные баллы и GPA не считаются целыми по определению.

В Python используются `Decimal`, в SQL:

```text
NUMERIC(20, 14)
```

Это позволяет корректно хранить, например:

```text
62.5
73.5
87.5
100
```

Значение `0` не превращается в `NULL`.

Численно эквивалентные значения:

```text
87.5
87.50
```

не создают ложный diff при повторной синхронизации.

## Applicant identity

Основным публичным идентификатором поступающего используется:

```text
sspvo_id
```

В части реальных строк `sspvo_id` равен `null`, однако поле `link` содержит source route вида:

```text
/window/0/application/92279/.../.../programs
```

В таком подтверждённом варианте AdmitFlow использует fallback:

```text
application:92279
```

Сам application route ID также сохраняется в source metadata.

Rank, индекс элемента массива и персональные данные не используются для построения идентификатора.

### Проверка fallback identity

На полном снимке каталога ИТМО 2026 route `/application/{id}` был отдельно проверен на согласованность.

В проверенном snapshot:

```text
Проверено строк:                  32650
Уникальных application route-ID: 8144

Один route-ID → несколько sspvo_id: 0
Один sspvo_id → несколько route-ID: 0
```

Fallback использовался только для нескольких application ID и при повторении на разных программах сохранял согласованные числовые данные и последовательность приоритетов.

Поэтому `/application/{id}` используется как **эмпирически стабильный fallback текущего источника**, но не объявляется официально документированным идентификатором ИТМО.

Если отсутствует и `sspvo_id`, и route строго ожидаемой формы, строка не пропускается.

Parser пишет безопасную диагностику:

```text
program
competition
entry index
source rank
raw keys
candidate identifier fields
```

после чего выбрасывает `StructureChangedError`, а транзакция программы откатывается.

## Согласованность snapshot

Отдельные конкурсные списки ИТМО могут обновляться не одновременно.

AdmitFlow сохраняет:

```text
programs.source_updated_at
```

что позволяет видеть фактическую свежесть каждого опубликованного списка.

На практике в одном массовом запуске могут одновременно присутствовать программы со snapshot разных моментов времени. Поэтому объединённая SQLite-база представляет собой максимально свежий доступный набор публичных списков, но не обязательно единую атомарную транзакцию информационной системы ИТМО.

Это может временно приводить, например, к противоречивым значениям приоритетов одного applicant между программами после изменения заявления.

AdmitFlow не пытается автоматически исправлять такие данные.

На будущих analytical/simulation-этапах подобные состояния должны явно учитываться как источник неопределённости.

## База данных

```text
universities
  id PK
  code UNIQUE
  name

programs
  id PK
  university_id FK

  external_id
  name
  url
  budget_places

  list_available
  applications_complete

  synced_at
  source_updated_at

  UNIQUE(university_id, external_id)

competitions
  id PK
  program_id FK

  external_key
  type_raw
  places
  source_order
  source_metadata

  UNIQUE(program_id, external_key)

applicants
  id PK
  university_id FK

  external_id
  updated_at

  UNIQUE(university_id, external_id)

applications
  id PK

  applicant_id FK
  program_id FK
  competition_id FK

  source_rank

  exam_score NUMERIC
  individual_score NUMERIC
  total_score NUMERIC

  exam_type_raw
  priority
  diploma_gpa NUMERIC

  consent
  main_highest_priority
  passing_highest_priority

  source_metadata
  is_active
  updated_at

  UNIQUE(applicant_id, competition_id)
```

Созданы индексы на:

```text
applications(applicant_id)
applications(program_id)
applications(competition_id)
applications(competition_id, is_active)
```

## Синхронизация

Каждая программа синхронизируется в собственной транзакции.

Конкурсы и заявки обновляются по естественным уникальным ключам.

Полный snapshot может привести к четырём основным состояниям:

```text
added
changed
unchanged
deactivated
```

Исчезнувшие строки полного снимка помечаются:

```text
is_active = FALSE
```

Неизменные строки сохраняют прежний:

```text
updated_at
```

Ошибка одной программы вызывает rollback только её транзакции и не останавливает batch.

## Защита от повреждения данных

Подозрительно пустой или резко сократившийся snapshot проверяется отдельно для каждого `Competition`.

Если snapshot выглядит некорректно, синхронизация соответствующей программы откатывается.

Особый случай — подтверждённая каталогом программа с:

```text
budget_places = 0
```

Такая программа:

```text
list_available = false
```

сохраняется без попытки загрузить отсутствующий конкурсный список.

Отсутствие списка в этом случае не считается parser error и не приводит к автоматической деактивации ранее сохранённых applications.

Сетевая загрузка выполняется последовательно:

```text
timeout = 15 seconds
```

с ограниченным retry для:

```text
HTTP 429
HTTP 5xx
```

## RankingPolicy

Ranking validation выполняется отдельно внутри каждого `Competition`.

Из текущего публичного payload подтверждается порядок по:

```text
total_score DESC
exam_score DESC
```

Далее:

```text
source_rank
```

используется только как технический fallback для воспроизведения опубликованного snapshot, а внешний ID — как последний deterministic fallback.

`source_rank` не объявляется официальным tie-breaker будущего allocation engine.

Validation отдельно фиксирует противоречия известным ranking criteria, поэтому совпадение с опубликованным source order не трактуется как доказательство полного восстановления внутренних правил ИТМО.

## Архитектура

```text
URL
 │
 ▼
Adapter registry
 │
 ▼
UniversityAdapter
 ├── UniversityParser
 │       │
 │       ▼
 │   Domain models
 │       │
 │       ▼
 │   Repository → SQLite
 │
 └── RankingPolicy
         │
         ▼
   per-competition validation
```

Распределение ответственности:

```text
adapters/
    связывает parser и ranking policy конкретного университета

parsers/
    знает URL, API и source payload
    не знает SQL

domain/
    содержит независимые domain models

ranking/
    содержит ranking policy и validation

database/
    знает domain models и SQLite/SQLAlchemy
    не знает HTML/JSON ИТМО

batch.py
    discovery + последовательный обход каталога
    изоляция ошибок
    итоговый summary

main.py
    composition root и CLI

tests/
    локальные fixtures и автоматические тесты
```

Core не должен содержать проверки вида:

```python
if university == "ITMO":
    ...
```

Специфика университета должна оставаться внутри adapter/parser/ranking policy.

## Структура проекта

```text
AdmitFlow/
├── adapters/
│   ├── base.py
│   ├── itmo.py
│   └── registry.py
│
├── database/
│   ├── models.py
│   └── repository.py
│
├── domain/
│   └── models.py
│
├── parsers/
│   ├── base.py
│   └── itmo.py
│
├── ranking/
│   ├── base.py
│   ├── itmo.py
│   └── validation.py
│
├── tests/
│   ├── fixtures/
│   ├── test_batch.py
│   ├── test_itmo_discovery.py
│   ├── test_itmo_parser.py
│   ├── test_parser_registry.py
│   ├── test_ranking.py
│   └── test_repository.py
│
├── batch.py
├── main.py
├── requirements.txt
└── README.md
```

## Пересоздание dev-БД

Текущая схема несовместима с ранними версиями AdmitFlow, где отсутствовала сущность `Competition`, а конкурсные баллы могли храниться иначе.

Alembic migration на dev-этапе не добавлялась.

Перед запуском новой версии старую:

```text
data/admitflow.db
```

следует архивировать или удалить.

После этого:

```powershell
python main.py https://abit.itmo.ru/ratings/master
```

создаст новую схему и заново загрузит текущий каталог.

`data/admitflow.db` является локальным runtime-артефактом и не хранится в Git.

Не запускайте новую версию поверх важной старой БД без резервной копии.

## Тесты

Запуск:

```powershell
pytest -q
```

Тесты используют локальные HTML/JSON fixtures и не зависят от сети.

Покрываются:

```text
catalog discovery
deduplication
single-program parser
target/general competition pools
zero-budget programs
missing applicant ID fallback
malformed applicant ID
Decimal scores
zero vs NULL
один applicant в нескольких competitions
diff sync
UPSERT
repeat sync
deactivation
database indexes
sanity rollback
ranking policy
ranking validation
batch isolation
```

На момент завершения ingestion layer:

```text
44 passed
```

## Roadmap

* [x] Универсальная domain-модель
* [x] ITMO master adapter
* [x] Single-program parsing
* [x] Full catalog discovery
* [x] Batch synchronization
* [x] General competition / target quota
* [x] Decimal scores
* [x] Stable applicant fallback identity
* [x] Snapshot diff / deactivation
* [x] Ranking validation
* [x] Source freshness metadata
* [ ] Priority consistency diagnostics
* [ ] Deterministic allocation engine
* [ ] Validation against published admission state
* [ ] Monte Carlo forecasting
* [ ] Admission probability curves
* [ ] Analytical reports
* [ ] Additional university adapters
* [ ] REST API
* [ ] UI

## Планируемая модель прогнозирования

Следующий крупный этап AdmitFlow — детерминированное воспроизведение распределения кандидатов по конкурсным программам с учётом:

```text
приоритетов
конкурсных пулов
баллов
числа мест
ranking policy
```

После валидации deterministic allocation engine поверх него планируется вероятностный слой.

Будущая модель должна позволять оценивать:

```text
P(admission | score, GPA, current campaign state)
```

и строить для программы кривую:

```text
P(admission | score)
```

с возможностью анализировать пороговые области, зоны максимальной чувствительности и области насыщения вероятности.

Вероятностный слой не должен заменять deterministic admission core: Monte Carlo будет генерировать возможные будущие состояния кампании, после чего каждое состояние будет обрабатываться одним и тем же проверяемым allocation engine.
