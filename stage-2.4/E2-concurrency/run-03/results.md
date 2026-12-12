# E2-concurrency/run-03

Время в UTC. Запуск клиента отмечается непосредственно перед созданием процесса. Принятие и начало работы engine дополнительно фиксируются по SQLite. Задержка клиентская и включает запуск CLI, ожидание engine и получение ответа.

| Клиент | Запуск UTC | Завершение UTC | Секунды | Код | job_id | instance_id | state_id |
|---|---|---|---:|---:|---|---|---|
| A | 2026-12-04T18:51:44.042459+00:00 | 2026-12-04T18:51:52.628209+00:00 | 8.585735 | 0 | `a4e2ea9593616ce868247e3e2e4edfe3` | `907037a47b7d4ec16052022f536b4cd1` | `a59e29a92d6f89658af946139a24a2aeb2b45a85c4e528d230b4abcff144b262` |
| B | 2026-12-04T18:51:44.042438+00:00 | 2026-12-04T18:51:55.791751+00:00 | 11.749304 | 0 | `c78260d825466d6b6b6ec96ac6b18087` | `625e6ff4d7fb1655687a88e4d15946df` | `a59e29a92d6f89658af946139a24a2aeb2b45a85c4e528d230b4abcff144b262` |

| job_id | Статус | Принят | Начало | Конец |
|---|---|---|---|---|
| `c78260d825466d6b6b6ec96ac6b18087` | succeeded | 2026-12-04T18:51:44.049472Z | 2026-12-04T18:51:44.051368Z | 2026-12-04T18:51:55.722606Z |
| `a4e2ea9593616ce868247e3e2e4edfe3` | succeeded | 2026-12-04T18:51:44.049532Z | 2026-12-04T18:51:44.051396Z | 2026-12-04T18:51:52.586936Z |

| job_id | Шаг | Статус | cached | Начало UTC | Конец UTC |
|---|---|---|---|---|---|
| `a4e2ea9593616ce868247e3e2e4edfe3` | plan | succeeded | None | 2026-12-04T18:51:44.055708Z | 2026-12-04T18:51:44.056999Z |
| `a4e2ea9593616ce868247e3e2e4edfe3` | execute-0 | succeeded | 0 | 2026-12-04T18:51:44.05776Z | 2026-12-04T18:51:52.480075Z |
| `a4e2ea9593616ce868247e3e2e4edfe3` | prepare-instance | succeeded | None | 2026-12-04T18:51:52.481336Z | 2026-12-04T18:51:52.58557Z |
| `c78260d825466d6b6b6ec96ac6b18087` | plan | succeeded | None | 2026-12-04T18:51:44.057544Z | 2026-12-04T18:51:44.058839Z |
| `c78260d825466d6b6b6ec96ac6b18087` | execute-0 | succeeded | 0 | 2026-12-04T18:51:44.059868Z | 2026-12-04T18:51:52.509809Z |
| `c78260d825466d6b6b6ec96ac6b18087` | prepare-instance | succeeded | None | 2026-12-04T18:51:52.514617Z | 2026-12-04T18:51:55.721559Z |

| SQL | Ответ | Код | Секунды |
|---|---|---:|---:|
| select-a | `42` | 0 | 0.120606 |
| select-b | `42` | 0 | 0.109829 |

Событий snapshot start/complete: 1/1. snapshot: start у `a4e2ea9593616ce868247e3e2e4edfe3` в 2026-12-04T18:51:49.910149Z. snapshot: complete у `a4e2ea9593616ce868247e3e2e4edfe3` в 2026-12-04T18:51:50.037047Z.

SQLite: state `a59e29a92d6f89658af946139a24a2aeb2b45a85c4e528d230b4abcff144b262`, строк 1, размер по каталогу метаданных 40503761 байт, use_count=2.
Файлы: `/historical/stage-2.4/E2-concurrency/run-03/store/engines/postgres/sha256_97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9/states/a59e29a92d6f89658af946139a24a2aeb2b45a85c4e528d230b4abcff144b262`. Верхний уровень .build.ok, pgdata. PG_VERSION=17, pg_control=True, base=True, .build.ok содержит `ok`, .build.lock присутствует=False.

### Признаки попадания в кэш

```text
2026/12/04 18:51:44 prepare job=a4e2ea9593616ce868247e3e2e4edfe3 state cache decision task=execute-0 input_kind=image input_id=f846dcaf5ab71b52a146a224a331ed98f76c59d33a4715735af408506ce420e7 task_hash=9b97d2ee5c01a2d275589b95a21229bc912cd6e189722227a2dddc07c588017c output_state=a59e29a92d6f89658af946139a24a2aeb2b45a85c4e528d230b4abcff144b262 cached=false
2026/12/04 18:51:44 prepare job=c78260d825466d6b6b6ec96ac6b18087 state cache decision task=execute-0 input_kind=image input_id=f846dcaf5ab71b52a146a224a331ed98f76c59d33a4715735af408506ce420e7 task_hash=9b97d2ee5c01a2d275589b95a21229bc912cd6e189722227a2dddc07c588017c output_state=a59e29a92d6f89658af946139a24a2aeb2b45a85c4e528d230b4abcff144b262 cached=false
2026/12/04 18:51:52 prepare job=c78260d825466d6b6b6ec96ac6b18087 task=execute-0 cached output_state=a59e29a92d6f89658af946139a24a2aeb2b45a85c4e528d230b4abcff144b262
```

Пересечение клиентов 8.585750 с, интервалов выполнения заданий в SQLite 8.535540 с.
Пересечение execute-0 по SQLite 8.420207 с.
Оба первичных решения cached=false. Учитывается последующее использование результата победителя, которое видно по одному завершившемуся снимку и двум рабочим instance.
Есть явное сообщение cached output_state у второго задания.

### Ресурсы после прогона

Engine PID 73412, endpoint http://127.0.0.1:56324, наблюдение 2026-12-04T18:51:56.140119+00:00.
- `547784b2094bc895f5a258e60b21775bc06f5c939f2d04bfbc34b25e38b52c93` — running, образ `sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9`.
- `54c745b3bf0ccefcbd0ffdf3d7a6b4270ccfbed24a05cd27489bec20ad64c704` — running, образ `sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9`.
Лишние контейнеры с bind mount этого стенда: 0.

Все соответствующие prepare и SQL-команды вернули код 0.
