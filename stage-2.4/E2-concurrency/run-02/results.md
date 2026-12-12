# E2-concurrency/run-02

Время в UTC. Запуск клиента отмечается непосредственно перед созданием процесса. Принятие и начало работы engine дополнительно фиксируются по SQLite. Задержка клиентская и включает запуск CLI, ожидание engine и получение ответа.

| Клиент | Запуск UTC | Завершение UTC | Секунды | Код | job_id | instance_id | state_id |
|---|---|---|---:|---:|---|---|---|
| A | 2026-12-04T18:51:31.581221+00:00 | 2026-12-04T18:51:43.278176+00:00 | 11.696945 | 0 | `d18feff38d56ff3e5355939d7eb65842` | `16cad968bd71206e879d8c9626a5eed2` | `43e6aa655d3d76463acdcc182889a514d8ca050e374bfb0f494dd95a5c49e194` |
| B | 2026-12-04T18:51:31.581201+00:00 | 2026-12-04T18:51:40.067309+00:00 | 8.486095 | 0 | `4d9fc02fa7b15e1353f60d732500fb22` | `ed2fe64bd594c069610028ad4c625770` | `43e6aa655d3d76463acdcc182889a514d8ca050e374bfb0f494dd95a5c49e194` |

| job_id | Статус | Принят | Начало | Конец |
|---|---|---|---|---|
| `4d9fc02fa7b15e1353f60d732500fb22` | succeeded | 2026-12-04T18:51:31.592213Z | 2026-12-04T18:51:31.594536Z | 2026-12-04T18:51:40.029827Z |
| `d18feff38d56ff3e5355939d7eb65842` | succeeded | 2026-12-04T18:51:31.592267Z | 2026-12-04T18:51:31.594571Z | 2026-12-04T18:51:43.21312Z |

| job_id | Шаг | Статус | cached | Начало UTC | Конец UTC |
|---|---|---|---|---|---|
| `4d9fc02fa7b15e1353f60d732500fb22` | plan | succeeded | None | 2026-12-04T18:51:31.599924Z | 2026-12-04T18:51:31.601151Z |
| `4d9fc02fa7b15e1353f60d732500fb22` | execute-0 | succeeded | 0 | 2026-12-04T18:51:31.602186Z | 2026-12-04T18:51:39.925217Z |
| `4d9fc02fa7b15e1353f60d732500fb22` | prepare-instance | succeeded | None | 2026-12-04T18:51:39.926429Z | 2026-12-04T18:51:40.028807Z |
| `d18feff38d56ff3e5355939d7eb65842` | plan | succeeded | None | 2026-12-04T18:51:31.602762Z | 2026-12-04T18:51:31.60463Z |
| `d18feff38d56ff3e5355939d7eb65842` | execute-0 | succeeded | 0 | 2026-12-04T18:51:31.606649Z | 2026-12-04T18:51:39.960681Z |
| `d18feff38d56ff3e5355939d7eb65842` | prepare-instance | succeeded | None | 2026-12-04T18:51:39.961599Z | 2026-12-04T18:51:43.2119Z |

| SQL | Ответ | Код | Секунды |
|---|---|---:|---:|
| select-a | `42` | 0 | 0.118795 |
| select-b | `42` | 0 | 0.102556 |

Событий snapshot start/complete: 1/1. snapshot: start у `4d9fc02fa7b15e1353f60d732500fb22` в 2026-12-04T18:51:37.341904Z. snapshot: complete у `4d9fc02fa7b15e1353f60d732500fb22` в 2026-12-04T18:51:37.480903Z.

SQLite: state `43e6aa655d3d76463acdcc182889a514d8ca050e374bfb0f494dd95a5c49e194`, строк 1, размер по каталогу метаданных 40503761 байт, use_count=2.
Файлы: `/historical/stage-2.4/E2-concurrency/run-02/store/engines/postgres/sha256_97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9/states/43e6aa655d3d76463acdcc182889a514d8ca050e374bfb0f494dd95a5c49e194`. Верхний уровень .build.ok, pgdata. PG_VERSION=17, pg_control=True, base=True, .build.ok содержит `ok`, .build.lock присутствует=False.

### Признаки попадания в кэш

```text
2026/12/04 18:51:31 prepare job=4d9fc02fa7b15e1353f60d732500fb22 state cache decision task=execute-0 input_kind=image input_id=508313bba0d88ea73148a7928421c765bfb1d0711622da97770181843893c954 task_hash=9b97d2ee5c01a2d275589b95a21229bc912cd6e189722227a2dddc07c588017c output_state=43e6aa655d3d76463acdcc182889a514d8ca050e374bfb0f494dd95a5c49e194 cached=false
2026/12/04 18:51:31 prepare job=d18feff38d56ff3e5355939d7eb65842 state cache decision task=execute-0 input_kind=image input_id=508313bba0d88ea73148a7928421c765bfb1d0711622da97770181843893c954 task_hash=9b97d2ee5c01a2d275589b95a21229bc912cd6e189722227a2dddc07c588017c output_state=43e6aa655d3d76463acdcc182889a514d8ca050e374bfb0f494dd95a5c49e194 cached=false
2026/12/04 18:51:39 prepare job=d18feff38d56ff3e5355939d7eb65842 task=execute-0 cached output_state=43e6aa655d3d76463acdcc182889a514d8ca050e374bfb0f494dd95a5c49e194
```

Пересечение клиентов 8.486088 с, интервалов выполнения заданий в SQLite 8.435256 с.
Пересечение execute-0 по SQLite 8.318568 с.
Оба первичных решения cached=false. Учитывается последующее использование результата победителя, которое видно по одному завершившемуся снимку и двум рабочим instance.
Есть явное сообщение cached output_state у второго задания.

### Ресурсы после прогона

Engine PID 73348, endpoint http://127.0.0.1:56265, наблюдение 2026-12-04T18:51:43.613686+00:00.
- `b454a38ea95eb28d952f8c2264778148010a96b8166cf7553536b0905dcf7f75` — running, образ `sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9`.
- `485fd4a888c4c48381e26d96a95996ad08dd24f7fbe9e6b1a7fd028671948bb9` — running, образ `sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9`.
Лишние контейнеры с bind mount этого стенда: 0.

Все соответствующие prepare и SQL-команды вернули код 0.
