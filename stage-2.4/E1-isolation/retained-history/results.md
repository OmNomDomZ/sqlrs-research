# E1-isolation/retained-history

Время в UTC. Запуск клиента отмечается непосредственно перед созданием процесса. Принятие и начало работы engine дополнительно фиксируются по SQLite. Задержка клиентская и включает запуск CLI, ожидание engine и получение ответа.

| Клиент | Запуск UTC | Завершение UTC | Секунды | Код | job_id | instance_id | state_id |
|---|---|---|---:|---:|---|---|---|
| A | 2026-12-04T18:52:55.479835+00:00 | 2026-12-04T18:53:04.394303+00:00 | 8.914456 | 0 | `691d258350749c03bb271a6f4e15daf3` | `ba717d1654bb095ad4e77704d786d76a` | `3cfe6b43cb40203647679b13f9b2caec5786ed7fc1bf3b74785c942e5e370d80` |
| B | 2026-12-04T18:53:04.400038+00:00 | 2026-12-04T18:53:07.667683+00:00 | 3.267629 | 0 | `fd9f70d333265b395e73af07125f24b9` | `45b14f32a92145f3b58976430644c42d` | `3cfe6b43cb40203647679b13f9b2caec5786ed7fc1bf3b74785c942e5e370d80` |
| C | 2026-12-04T18:53:07.982357+00:00 | 2026-12-04T18:53:11.235599+00:00 | 3.253233 | 0 | `a42ef1d8d7acbc5c691391009a5fb32c` | `57bbe4991c9569185418dd9caac4e749` | `3cfe6b43cb40203647679b13f9b2caec5786ed7fc1bf3b74785c942e5e370d80` |

| job_id | Статус | Принят | Начало | Конец |
|---|---|---|---|---|
| `691d258350749c03bb271a6f4e15daf3` | succeeded | 2026-12-04T18:52:55.488738Z | 2026-12-04T18:52:55.489435Z | 2026-12-04T18:53:04.362473Z |
| `fd9f70d333265b395e73af07125f24b9` | succeeded | 2026-12-04T18:53:04.408361Z | 2026-12-04T18:53:04.409143Z | 2026-12-04T18:53:07.606762Z |
| `a42ef1d8d7acbc5c691391009a5fb32c` | succeeded | 2026-12-04T18:53:07.988522Z | 2026-12-04T18:53:07.989335Z | 2026-12-04T18:53:11.175784Z |

| job_id | Шаг | Статус | cached | Начало UTC | Конец UTC |
|---|---|---|---|---|---|
| `691d258350749c03bb271a6f4e15daf3` | plan | succeeded | None | 2026-12-04T18:52:55.492209Z | 2026-12-04T18:52:55.492898Z |
| `691d258350749c03bb271a6f4e15daf3` | execute-0 | succeeded | 0 | 2026-12-04T18:52:55.493617Z | 2026-12-04T18:53:04.269416Z |
| `691d258350749c03bb271a6f4e15daf3` | prepare-instance | succeeded | None | 2026-12-04T18:53:04.270298Z | 2026-12-04T18:53:04.361597Z |
| `a42ef1d8d7acbc5c691391009a5fb32c` | plan | succeeded | None | 2026-12-04T18:53:07.99203Z | 2026-12-04T18:53:07.992702Z |
| `a42ef1d8d7acbc5c691391009a5fb32c` | execute-0 | succeeded | 1 | None | 2026-12-04T18:53:07.993626Z |
| `a42ef1d8d7acbc5c691391009a5fb32c` | prepare-instance | succeeded | None | 2026-12-04T18:53:07.994283Z | 2026-12-04T18:53:11.174902Z |
| `fd9f70d333265b395e73af07125f24b9` | plan | succeeded | None | 2026-12-04T18:53:04.411768Z | 2026-12-04T18:53:04.412432Z |
| `fd9f70d333265b395e73af07125f24b9` | execute-0 | succeeded | 1 | None | 2026-12-04T18:53:04.413214Z |
| `fd9f70d333265b395e73af07125f24b9` | prepare-instance | succeeded | None | 2026-12-04T18:53:04.413984Z | 2026-12-04T18:53:07.605687Z |

| SQL | Ответ | Код | Секунды |
|---|---|---:|---:|
| update-a | `UPDATE 1` | 0 | 0.105688 |
| select-a | `43` | 0 | 0.099332 |
| select-b | `42` | 0 | 0.103421 |
| select-c | `42` | 0 | 0.102754 |

Событий snapshot start/complete: 1/1. snapshot: start у `691d258350749c03bb271a6f4e15daf3` в 2026-12-04T18:53:01.580874Z. snapshot: complete у `691d258350749c03bb271a6f4e15daf3` в 2026-12-04T18:53:01.835745Z.

SQLite: state `3cfe6b43cb40203647679b13f9b2caec5786ed7fc1bf3b74785c942e5e370d80`, строк 1, размер по каталогу метаданных 40503761 байт, use_count=3.
Файлы: `/historical/stage-2.4/E1-isolation/retained-history/store/engines/postgres/sha256_97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9/states/3cfe6b43cb40203647679b13f9b2caec5786ed7fc1bf3b74785c942e5e370d80`. Верхний уровень .build.ok, pgdata. PG_VERSION=17, pg_control=True, base=True, .build.ok содержит `ok`, .build.lock присутствует=False.

### Признаки попадания в кэш

```text
2026/12/04 18:52:55 prepare job=691d258350749c03bb271a6f4e15daf3 state cache decision task=execute-0 input_kind=image input_id=a145e2dd6d2dfbadc4410eecaa0f1bf6fcc6d911e6803e5a70aff23fb193357f task_hash=9b97d2ee5c01a2d275589b95a21229bc912cd6e189722227a2dddc07c588017c output_state=3cfe6b43cb40203647679b13f9b2caec5786ed7fc1bf3b74785c942e5e370d80 cached=false
```

Штатный лимит сохранения истории в отдельном повторе поднят до 3. Все три строки job и их задачи присутствуют.

### Ресурсы после прогона

Engine PID 73579, endpoint http://127.0.0.1:56448, наблюдение 2026-12-04T18:53:11.457339+00:00.
- `fcc84b3c2dc40d933d32900b00e809c660130eb64be8ac55f5f3891f0406076a` — running, образ `sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9`.
- `d9796c7280eb766df2aff7c5c84afb0db62ffa675f3408b0eebc5d0cbe231fc9` — running, образ `sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9`.
- `9ac9542a24f151467e739111c701a2b624b25fc584ac4f14035851d5b762d2bf` — running, образ `sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9`.
Лишние контейнеры с bind mount этого стенда: 0.

Все соответствующие prepare и SQL-команды вернули код 0.
