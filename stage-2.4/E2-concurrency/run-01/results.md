# E2-concurrency/run-01

Время в UTC. Запуск клиента отмечается непосредственно перед созданием процесса. Принятие и начало работы engine дополнительно фиксируются по SQLite. Задержка клиентская и включает запуск CLI, ожидание engine и получение ответа.

| Клиент | Запуск UTC | Завершение UTC | Секунды | Код | job_id | instance_id | state_id |
|---|---|---|---:|---:|---|---|---|
| A | 2026-12-04T18:51:19.055989+00:00 | 2026-12-04T18:51:30.839741+00:00 | 11.783742 | 0 | `0c4877fd15b96dd4bf4c7e8a59c9ff71` | `d923a6b6220567cceed8f6389e4d38cf` | `37af5f59803ccca41a4905deae3237fb6a46290944143038e5f81bd69132ae85` |
| B | 2026-12-04T18:51:19.055964+00:00 | 2026-12-04T18:51:27.652947+00:00 | 8.596968 | 0 | `49cd16a2b6e0499fe47b357abc867895` | `6c367e8973b5db978e1c54ca1e1e505e` | `37af5f59803ccca41a4905deae3237fb6a46290944143038e5f81bd69132ae85` |

| job_id | Статус | Принят | Начало | Конец |
|---|---|---|---|---|
| `0c4877fd15b96dd4bf4c7e8a59c9ff71` | succeeded | 2026-12-04T18:51:19.064867Z | 2026-12-04T18:51:19.068954Z | 2026-12-04T18:51:30.775921Z |
| `49cd16a2b6e0499fe47b357abc867895` | succeeded | 2026-12-04T18:51:19.064902Z | 2026-12-04T18:51:19.070079Z | 2026-12-04T18:51:27.619289Z |

| job_id | Шаг | Статус | cached | Начало UTC | Конец UTC |
|---|---|---|---|---|---|
| `0c4877fd15b96dd4bf4c7e8a59c9ff71` | plan | succeeded | None | 2026-12-04T18:51:19.079341Z | 2026-12-04T18:51:19.082193Z |
| `0c4877fd15b96dd4bf4c7e8a59c9ff71` | execute-0 | succeeded | 0 | 2026-12-04T18:51:19.08351Z | 2026-12-04T18:51:27.530978Z |
| `0c4877fd15b96dd4bf4c7e8a59c9ff71` | prepare-instance | succeeded | None | 2026-12-04T18:51:27.532826Z | 2026-12-04T18:51:30.774759Z |
| `49cd16a2b6e0499fe47b357abc867895` | plan | succeeded | None | 2026-12-04T18:51:19.075892Z | 2026-12-04T18:51:19.077715Z |
| `49cd16a2b6e0499fe47b357abc867895` | execute-0 | succeeded | 0 | 2026-12-04T18:51:19.079272Z | 2026-12-04T18:51:27.531337Z |
| `49cd16a2b6e0499fe47b357abc867895` | prepare-instance | succeeded | None | 2026-12-04T18:51:27.533322Z | 2026-12-04T18:51:27.618118Z |

| SQL | Ответ | Код | Секунды |
|---|---|---:|---:|
| select-a | `42` | 0 | 0.111927 |
| select-b | `42` | 0 | 0.097813 |

Событий snapshot start/complete: 1/1. snapshot: start у `49cd16a2b6e0499fe47b357abc867895` в 2026-12-04T18:51:24.964581Z. snapshot: complete у `49cd16a2b6e0499fe47b357abc867895` в 2026-12-04T18:51:25.079846Z.

SQLite: state `37af5f59803ccca41a4905deae3237fb6a46290944143038e5f81bd69132ae85`, строк 1, размер по каталогу метаданных 40503761 байт, use_count=2.
Файлы: `/historical/stage-2.4/E2-concurrency/run-01/store/engines/postgres/sha256_97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9/states/37af5f59803ccca41a4905deae3237fb6a46290944143038e5f81bd69132ae85`. Верхний уровень .build.ok, pgdata. PG_VERSION=17, pg_control=True, base=True, .build.ok содержит `ok`, .build.lock присутствует=False.

### Признаки попадания в кэш

```text
2026/12/04 18:51:19 prepare job=49cd16a2b6e0499fe47b357abc867895 state cache decision task=execute-0 input_kind=image input_id=46cc9dbf62a8ddef26e5309a9df28555b0826aba74ee1bc64544c958f2fd6289 task_hash=9b97d2ee5c01a2d275589b95a21229bc912cd6e189722227a2dddc07c588017c output_state=37af5f59803ccca41a4905deae3237fb6a46290944143038e5f81bd69132ae85 cached=false
2026/12/04 18:51:19 prepare job=0c4877fd15b96dd4bf4c7e8a59c9ff71 state cache decision task=execute-0 input_kind=image input_id=46cc9dbf62a8ddef26e5309a9df28555b0826aba74ee1bc64544c958f2fd6289 task_hash=9b97d2ee5c01a2d275589b95a21229bc912cd6e189722227a2dddc07c588017c output_state=37af5f59803ccca41a4905deae3237fb6a46290944143038e5f81bd69132ae85 cached=false
```

Пересечение клиентов 8.596958 с, интервалов выполнения заданий в SQLite 8.549210 с.
Пересечение execute-0 по SQLite 8.447468 с.
Оба первичных решения cached=false. Учитывается последующее использование результата победителя, которое видно по одному завершившемуся снимку и двум рабочим instance.
Отдельной строки cached output_state у второго задания в этом прогоне нет. Ветка выхода из ожидания по одному маркеру остаётся объяснением из кода, которое журнал напрямую не доказывает.

### Ресурсы после прогона

Engine PID 73259, endpoint http://127.0.0.1:56203, наблюдение 2026-12-04T18:51:31.155466+00:00.
- `fb0cbf888b386bbc0f73eb6a721ae4a9bf6a402d3487f4b830ca95521edc9c9b` — running, образ `sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9`.
- `52aecde7076cbf132bae12c14692d0badd4b3a6165ba6a97c5ff0e732e778dba` — running, образ `sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9`.
Лишние контейнеры с bind mount этого стенда: 0.

Все соответствующие prepare и SQL-команды вернули код 0.
