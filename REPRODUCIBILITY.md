# Воспроизведение

Команды выполняются в Bash или Zsh из корня комплекта. Потребуются Git, Python 3.13 и для тестов sqlrs совместимый Go toolchain. Исходная серия использовала Go 1.27.3. Файлы модулей проекта открываются с `GOFLAGS=-mod=readonly`. Для первого запуска Go может потребоваться сеть или настроенное зеркало модулей. Для проверки комплекта использовались прогретые кэши и `GOPROXY=off`.

## Подготовить изолированную копию и применить патчи

```bash
bundle=$(pwd -P)
work=$(mktemp -d)
rev=45e281ee987b5e591583b66cb64ec52b3d81dfc0
git clone --no-checkout https://github.com/kimak-irmagi/sqlrs.git "$work/upstream"
mkdir "$work/source"
git -C "$work/upstream" archive --format=tar "$rev" | tar -xf - -C "$work/source"
cd "$work/source"
git apply --check "$bundle/stage-2.4/fault-model-tests/fault-model.patch"
git apply "$bundle/stage-2.4/fault-model-tests/fault-model.patch"
git apply --check "$bundle/stage-2.4/recovery-interruption-e6c/e6c.patch"
git apply "$bundle/stage-2.4/recovery-interruption-e6c/e6c.patch"
```

При наличии репозитория sqlrs пропустите `git clone` и используйте `git -C "$SQLRS_LOCAL_REPO" archive --format=tar "$rev"` перед конвейером распаковки. `SQLRS_LOCAL_REPO` задаёт путь к существующей копии, содержащей объект ревизии. Исходные файлы патчей и приложенные тесты побайтово совпадают.

## E3–E8 и E6C

Из `$work/source` выполните команды ниже. PostgreSQL и Docker для них не нужны. Сценарий E6C использует собственные базы в каталоге `$work/e6c`, а его выходы 71 и 72 являются частью проверяемой трассы.

```bash
export GOFLAGS=-mod=readonly
unset SQLRS_LIQUIBASE_DOCKER_E2E SQLRS_E6C_PHASE SQLRS_E6C_ROOT SQLRS_PREPARE_COST SQLRS_PREPARE_TIMELINE
go test ./backend/local-engine-go/internal/prepare ./backend/local-engine-go/internal/prepare/queue \
  -count=1 -timeout=90s -v \
  -run '^TestFaultModelE(3StateRegistration|4MissingMarker|5LiquibasePublicationRollback|6RepeatedRecover|7ActivationIntent|8CleanupPreservesSnapshot)$'
go test -c ./backend/local-engine-go/internal/prepare -o "$work/prepare.test"
python3 -B "$bundle/stage-2.4/recovery-interruption-e6c/run-e6c.py" "$work/prepare.test" "$work/e6c"
```

Выбранные регрессионные тесты и параметры прошлых прогонов приведены в [командах E3–E8](stage-2.4/fault-model-tests/commands.txt) и [командах E6C](stage-2.4/recovery-interruption-e6c/commands.txt).

## Этап 2.5

Из корня комплекта в отдельной оболочке либо с переменной `bundle` из предыдущего блока:

```bash
bundle=${bundle:-$(pwd -P)}
cd "$bundle/stage-2.5"
model_run=$(mktemp -d)
python3 -B model.py "$model_run/results"
python3 -B -m unittest -v
for artifact in results/*.json results/results.tsv; do
  cmp "$artifact" "$model_run/$artifact" || exit 1
done
```

## E1–E2 с нативным runtime

Нужны macOS ARM64, `/usr/sbin/lsof`, Docker с изолированным стендом и образ PostgreSQL 17 для `linux/arm64`. Для сопоставимого прогона исходный digest указан в [окружении E1–E2](stage-2.4/environment.txt). Новый engine создаёт отдельные хранилища и слушает динамический порт loopback. Скрипт использует локальный дескриптор нового engine для получения временного токена. Выходные каталоги могут содержать локальные служебные данные и предназначены для собственного стенда.

Из `$work/source` соберите бинарники и скопируйте только исполнителя в новый каталог. Запускайте серию в отдельном Docker-окружении, чтобы созданные контейнеры и рабочие копии не смешивались с используемыми ресурсами.

```bash
cd "$work/source"
mkdir -p "$work/e1-e2/bin-retry" "$work/e1-e2/tmp"
GOFLAGS=-mod=readonly go build -o "$work/e1-e2/bin-retry/sqlrs" ./frontend/cli-go/cmd/sqlrs
GOFLAGS=-mod=readonly go build -o "$work/e1-e2/bin-retry/sqlrs-engine" ./backend/local-engine-go/cmd/sqlrs-engine
cp "$bundle/stage-2.4/run-experiment.py" "$work/e1-e2/"
cd "$work/e1-e2"
pg_image=postgres@sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9
docker pull --platform linux/arm64 "$pg_image"
docker tag "$pg_image" postgres:17
docker image inspect postgres:17 --format '{{json .RepoDigests}} {{.Os}}/{{.Architecture}}'
python3 -B run-experiment.py E1-retained
for run in run-01 run-02 run-03; do
  python3 -B run-experiment.py "$run"
done
```

Сценарий `E1-retained` воспроизводит успешный измерительный прогон с тремя сохранёнными заданиями. Первый E1 и его продолжение используют дескриптор того же процесса. Их результаты и команды сохранены как история. `render-results.py` строит таблицы из трасс и предназначен для копии рабочего каталога с результатами. [Исторические команды](stage-2.4/commands.txt)

## Интеграционные проверки Liquibase

Нужны Docker с отдельным окружением, образы PostgreSQL и Liquibase для `linux/arm64`, PostgreSQL JDBC 42.7.13 и Go. Задайте локальный абсолютный путь к JAR через `SQLRS_JDBC_JAR_PATH`. Его SHA-256 должен совпасть со значением в `scripts/external/manifest.yaml` той же ревизии и в [окружении](stage-2.4/liquibase-integration/environment.txt). Образы и их digest зафиксированы в [сводке Liquibase](stage-2.4/liquibase-integration/summary-liquibase.md). Если выполняется отдельная сессия, подготовьте тег `postgres:17` по предыдущему блоку.

```bash
cd "$work/source"
docker pull --platform linux/arm64 liquibase/liquibase:5.0.4
export SQLRS_JDBC_JAR_PATH=/absolute/path/to/postgresql-42.7.13.jar
test -f "$SQLRS_JDBC_JAR_PATH"
shasum -a 256 "$SQLRS_JDBC_JAR_PATH"
mkdir "$work/liquibase-tmp"
for test_name in TestPlanningDBHandoffDocker TestMainPathLiquibasePrepareDocker TestWorkingInstanceHandoffDockerOwnership; do
  SQLRS_LIQUIBASE_DOCKER_E2E=1 SQLRS_PREPARE_COST=0 GOFLAGS=-mod=readonly TMPDIR="$work/liquibase-tmp" \
    go test ./backend/local-engine-go/internal/prepare -count=1 -v -timeout=20m -run "^${test_name}$"
done
```

Для сверки событий Docker используйте интервал конкретного запуска, как в [исторических командах Liquibase](stage-2.4/liquibase-integration/commands.txt). Автоматическая выгрузка и обработка исходной серии сохранены в `run-integration.py` и `finalize.py` как исторические скрипты. Пути `/historical/…` в них и в стендовых журналах обозначают исходное окружение. `run-suite.py` также сохранён как запись исходной сборки и требует явной настройки путей при повторе. Нативные тесты E1–E2 и Liquibase при сборке комплекта повторно не запускались.
