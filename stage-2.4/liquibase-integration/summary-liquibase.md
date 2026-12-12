# Заключительная серия нативных тестов Liquibase

Ревизия `45e281ee987b5e591583b66cb64ec52b3d81dfc0`. Штатные тесты запускались отдельными командами с `-count=1 -v -timeout=20m`. Контекст каждой fixture ограничен 15 минутами. Отдельный процесс sqlrs-engine и клиент CLI в серии не используются. Длительности ниже относятся к команде go test вместе с подготовкой и штатным освобождением ресурсов.

| Тест | Статус | Exit code | Длительность команды |
|---|---|---:|---:|
| TestPlanningDBHandoffDocker | PASS | 0 | [67.519 с](TestPlanningDBHandoffDocker.log) |
| TestMainPathLiquibasePrepareDocker | PASS | 0 | [88.335 с](TestMainPathLiquibasePrepareDocker.log) |
| TestWorkingInstanceHandoffDockerOwnership | PASS | 0 | [32.457 с](TestWorkingInstanceHandoffDockerOwnership.log) |

## Стенд и изоляция

macOS 15.7.9 ARM64, Go 1.27.3, Docker Desktop 28.1.1 с Linux ARM64, файловая SQLite, backend снимков `copy`. На хосте перед запуском было 160 GiB свободного места и 16 GiB физической памяти, оценка свободной памяти `memory_pressure -Q` составляла 38%. Docker VM — 10 логических CPU и 8 218 034 176 байт RAM. Запуски шли последовательно. PostgreSQL 17 использовал ранее сохранённый digest `sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9`. JDBC 42.7.13 сверялся с SHA-256 из манифеста. Liquibase 5.0.4 загружен отдельным `docker pull --platform linux/arm64`. [Версии, пути и контрольная сумма](environment.txt) · [Журнал pull](docker-pull.log) · [Команды](commands.txt)

Каждый тест начинает с `t.TempDir()`, собственного changelog, SQLite, каталога секретов и хранилища снимков. Три changeset создают таблицу `sqlrs_reuse_probe` и добавляют две строки. Runtime-обёртки фиксируют вызовы, физические идентификаторы и распределение временных контейнеров, затем делегируют настоящему Docker runtime. PostgreSQL и Liquibase не подменены. Файл engine в fixture служит лишь якорем расположения JAR. Тестовая очистка работает по точным идентификаторам контейнеров, созданных данной fixture. Часть assertions штатной очистки выполняется до страхующей очистки `t.Cleanup`. [Конструкция fixture и сбор идентификаторов](https://github.com/kimak-irmagi/sqlrs/blob/45e281ee987b5e591583b66cb64ec52b3d81dfc0/backend/local-engine-go/internal/prepare/main_path_prepare_docker_test.go#L30-L184)

## Проверки и область вывода

### TestPlanningDBHandoffDocker

Холодный prepare проводит планирование и все три changeset на **одной** физической БД. Перед SQL читаются SQLite-записи передачи, точные runtime ID, путь clone, исходный source и physical identity, готовность runner и удаление приватных артефактов планирования. Успешная публикация должна передать в instance этот же PostgreSQL. Нативный SELECT сверяет три записи DATABASECHANGELOG и две строки таблицы. Устаревший владелец планирования не получает право очистить переданную копию. До fallback остаются только разрешённые runtime, приватные capture slots освобождаются. [Assertions холодного пути](https://github.com/kimak-irmagi/sqlrs/blob/45e281ee987b5e591583b66cb64ec52b3d81dfc0/backend/local-engine-go/internal/prepare/planning_db_handoff_native_test.go#L43-L121)

При полном hit тест требует две отдельные БД — планировочную и для результата — и отсутствие нового применения changeset. Эта планировочная БД утилизируется отдельно. Затем сами fixtures удаляют свои instance и конечный state, а следующий prepare использует кэшированный префикс, исполняет ровно третий changeset и снова даёт три записи журнала и две строки. Повторный запуск также проверяет, что планировочная база с курсором образа не подменяет сохранённый префикс. Тест завершает проверку штатным удалением своих ресурсов. Область — повторное использование, владение и сохранность используемого префикса, прежде всего I4/I5 на штатном пути. [Assertions полного и частичного hit](https://github.com/kimak-irmagi/sqlrs/blob/45e281ee987b5e591583b66cb64ec52b3d81dfc0/backend/local-engine-go/internal/prepare/planning_db_handoff_native_test.go#L122-L205)

### TestMainPathLiquibasePrepareDocker

Холодный prepare требует три вызова на одном runner и одной БД, итоговые три записи DATABASECHANGELOG и две строки. Проверяются точный runtime опубликованного instance, отсутствие временных контейнеров до fallback, полный hit с теми же данными, а также `plan` и `cache explain` без применения новых changeset. Для объяснения кэша проверяются совпадение state ID и отсутствие результата instance. [Холодный путь и полный hit](https://github.com/kimak-irmagi/sqlrs/blob/45e281ee987b5e591583b66cb64ec52b3d81dfc0/backend/local-engine-go/internal/prepare/main_path_prepare_docker_test.go#L187-L257)

**Ключевая проверка промежуточных снимков:** после штатного завершения и проверки очистки тест отдельно создаёт и запускает PostgreSQL из каждого из двух промежуточных state. По первому выполняет SELECT и требует **1 запись DATABASECHANGELOG и 0 строк** пользовательской таблицы. По второму — **2 записи и 1 строку**. Временный runtime каждой проверки очищается. После намеренного удаления конечного state своей fixture тест требует применения только третьего changeset и передачи рабочей БД в новый instance. Эти assertions проверяют физическую читаемость промежуточных снимков после штатной очистки и повторное использование префикса, а не только метаданные кэша. Область — I4/I5 на штатном пути и разделение cache decision и результата instance. [Восстановление префиксов и штатное удаление](https://github.com/kimak-irmagi/sqlrs/blob/45e281ee987b5e591583b66cb64ec52b3d81dfc0/backend/local-engine-go/internal/prepare/main_path_prepare_docker_test.go#L259-L324)

### TestWorkingInstanceHandoffDockerOwnership

Холодный prepare публикует ровно один instance с ID физического PostgreSQL, который обслужил последний из трёх вызовов. Остальные выделенные контейнеры уже отсутствуют до fallback. После удаления завершённого **собственного задания** тест повторно обращается к тому же живому instance, получает **3 записи DATABASECHANGELOG и 2 строки** и подтверждает существование каталога runtime. Затем удаление самого instance освобождает его контейнер и удаляет каталог. Область — I5: удаление истории задания не забирает переданные живые данные, а явное удаление instance владеет его освобождением. Повторное использование snapshot или повторный cache lookup этим тестом отдельно не проверяются. [Assertions владения и удаления](https://github.com/kimak-irmagi/sqlrs/blob/45e281ee987b5e591583b66cb64ec52b3d81dfc0/backend/local-engine-go/internal/prepare/working_instance_handoff_test.go#L95-L144)

## Границы и инвентаризация

Три fixture проверяют штатные переходы. Аварийное завершение engine, конкурентную публикацию lb, полноту восстановления `recovery_required` и отказ при частичной активации они не моделируют. Доступ к данным проверяется реальными соединениями PostgreSQL, но отдельный HTTP/CLI маршрут здесь отсутствует. Утверждения выше принадлежат конкретным тестам и подтверждаются лишь при их PASS.

| Ресурс | До | После | Добавлено | Убыло |
|---|---:|---:|---:|---:|
| containers | 20 | 20 | 0 | 0 |
| images | 98 | 100 | 2 | 0 |
| volumes | 108 | 108 | 0 | 0 |
| networks | 5 | 5 | 0 | 0 |

Идентификаторы и состояния исходных контейнеров совпали до и после. Новых контейнеров в итоговой инвентаризации нет.

Для всех наблюдённых create в окнах тестов зарегистрированы соответствующие destroy.

Фактические ссылки образов, зарегистрированные в Docker create: `liquibase/liquibase@sha256:88f155232187f5359129c1e106c42febc0e0d28728f540481da33b80f825057a`, `postgres@sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9`.

[Сравнение инвентаризации](resource-diff.json) · [Сводка событий](native-events-summary.json) · [Git](../git-final.txt)
