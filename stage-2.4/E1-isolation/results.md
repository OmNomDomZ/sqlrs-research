# E1-isolation

Время в UTC. Запуск клиента отмечается непосредственно перед созданием процесса. Принятие и начало работы engine дополнительно фиксируются по SQLite. Задержка клиентская и включает запуск CLI, ожидание engine и получение ответа.

| Клиент | Запуск UTC | Завершение UTC | Секунды | Код | job_id | instance_id | state_id |
|---|---|---|---:|---:|---|---|---|
| A | 2026-12-04T18:50:24.681677+00:00 | 2026-12-04T18:50:34.580182+00:00 | 9.898489 | 0 | `76a2035c093dbd3f6d94e6d6b44852ec` | `6abc1181a3d4191c3ca67c9f99e84bf9` | `47669b2aa6709bb2db8d6d0bcd9d8105d17d6f87cff28a3f1d8a07d8d256ac41` |
| B | 2026-12-04T18:51:11.320897+00:00 | 2026-12-04T18:51:14.802822+00:00 | 3.481901 | 0 | `d7bab3595e1463b232dc69fa620422f6` | `b495588639acb340fa95b1a58f744602` | `47669b2aa6709bb2db8d6d0bcd9d8105d17d6f87cff28a3f1d8a07d8d256ac41` |
| C | 2026-12-04T18:51:15.126990+00:00 | 2026-12-04T18:51:18.427106+00:00 | 3.300105 | 0 | `9031cf5c566c71682422659f968e8bfc` | `9dd41e6a29822301a965695b5ec0eb1c` | `47669b2aa6709bb2db8d6d0bcd9d8105d17d6f87cff28a3f1d8a07d8d256ac41` |

| job_id | Статус | Принят | Начало | Конец |
|---|---|---|---|---|
| `d7bab3595e1463b232dc69fa620422f6` | succeeded | 2026-12-04T18:51:11.340022Z | 2026-12-04T18:51:11.341419Z | 2026-12-04T18:51:14.734192Z |
| `9031cf5c566c71682422659f968e8bfc` | succeeded | 2026-12-04T18:51:15.132974Z | 2026-12-04T18:51:15.133901Z | 2026-12-04T18:51:18.368895Z |

| job_id | Шаг | Статус | cached | Начало UTC | Конец UTC |
|---|---|---|---|---|---|
| `9031cf5c566c71682422659f968e8bfc` | plan | succeeded | None | 2026-12-04T18:51:15.136779Z | 2026-12-04T18:51:15.137538Z |
| `9031cf5c566c71682422659f968e8bfc` | execute-0 | succeeded | 1 | None | 2026-12-04T18:51:15.138488Z |
| `9031cf5c566c71682422659f968e8bfc` | prepare-instance | succeeded | None | 2026-12-04T18:51:15.139301Z | 2026-12-04T18:51:18.367753Z |
| `d7bab3595e1463b232dc69fa620422f6` | plan | succeeded | None | 2026-12-04T18:51:11.345056Z | 2026-12-04T18:51:11.346044Z |
| `d7bab3595e1463b232dc69fa620422f6` | execute-0 | succeeded | 1 | None | 2026-12-04T18:51:11.346877Z |
| `d7bab3595e1463b232dc69fa620422f6` | prepare-instance | succeeded | None | 2026-12-04T18:51:11.347619Z | 2026-12-04T18:51:14.733021Z |

| SQL | Ответ | Код | Секунды |
|---|---|---:|---:|
| update-a | `UPDATE 1` | 0 | 0.117397 |
| select-a | `43` | 0 | 0.103207 |
| select-b | `42` | 0 | 0.096618 |
| select-c | `42` | 0 | 0.089861 |

Один start и один complete по engine.log. События A в SQLite уже очищены штатным лимитом истории.

SQLite: state `47669b2aa6709bb2db8d6d0bcd9d8105d17d6f87cff28a3f1d8a07d8d256ac41`, строк 1, размер по каталогу метаданных 40503761 байт, use_count=3.
Файлы: `/historical/stage-2.4/E1-isolation/store/engines/postgres/sha256_97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9/states/47669b2aa6709bb2db8d6d0bcd9d8105d17d6f87cff28a3f1d8a07d8d256ac41`. Верхний уровень .build.ok, pgdata. PG_VERSION=17, pg_control=True, base=True, .build.ok содержит `ok`, .build.lock присутствует=False.

### Признаки попадания в кэш

```text
2026/12/04 18:50:24 prepare job=76a2035c093dbd3f6d94e6d6b44852ec state cache decision task=execute-0 input_kind=image input_id=9cea3ca037564bed0fb867052d55c31743bd9ac9aeff5ad2ba41cb9db6f963ce task_hash=9b97d2ee5c01a2d275589b95a21229bc912cd6e189722227a2dddc07c588017c output_state=47669b2aa6709bb2db8d6d0bcd9d8105d17d6f87cff28a3f1d8a07d8d256ac41 cached=false
```

Сборщик сначала ожидал JSON. Он получил вывод DSN, скрыл его и завершил сбор с ошибкой парсинга после успешного A. Продолжение использовало тот же A. После C engine автоматически удалил историю A по лимиту maxIdentical=2. Ручных операций удаления не было. Повтор с полным сохранением трёх job в retained-history.

### Ресурсы после прогона

Engine PID 73042, endpoint http://127.0.0.1:56038, наблюдение 2026-12-04T18:51:18.607380+00:00.
- `da0e9ee88ed2593fb1e726c7821d18d609369deaeda577fc45f3155ae1056e32` — running, образ `sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9`.
- `1d962e072fb983d7ae632c951b9ee1964cf5e6f668eb60bad1f80cae7e54c35c` — running, образ `sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9`.
- `1d1d981b872ab79e924ab46f98b6582452fb8848b5bff7bd2da49874a8605d0a` — running, образ `sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9`.
Лишние контейнеры с bind mount этого стенда: 0.

Все соответствующие prepare и SQL-команды вернули код 0.
