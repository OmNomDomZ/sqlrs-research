import json
from datetime import datetime
import pathlib
import re
import subprocess

root = pathlib.Path(__file__).resolve().parent
trials = [root/'E1-isolation',root/'E1-isolation/retained-history',
          *(root/f'E2-concurrency/run-0{i}' for i in range(1,4))]
summary=[]
counts={}
container_rows=[]
def stamp(iso):
    return datetime.fromisoformat(iso)
def hms(iso):
    return stamp(iso).strftime('%H:%M:%S.%f')
def overlap(rows):
    if len(rows) != 2 or not all(a.get('started_at') and a.get('finished_at') for a in rows):
        return None
    return max(0,(min(stamp(a['finished_at']) for a in rows)-max(stamp(a['started_at']) for a in rows)).total_seconds())

for d in trials:
    x=json.loads((d/'trace.json').read_text())
    lines=['# '+str(d.relative_to(root)),'','Время в UTC. Запуск клиента отмечается непосредственно перед созданием процесса. Принятие и начало работы engine дополнительно фиксируются по SQLite. Задержка клиентская и включает запуск CLI, ожидание engine и получение ответа.','']
    if x.get('error'):
        lines += ['Ошибка сбора: '+x['error'],'']
    lines += ['| Клиент | Запуск UTC | Завершение UTC | Секунды | Код | job_id | instance_id | state_id |',
              '|---|---|---|---:|---:|---|---|---|']
    for p in x['prepares']:
        lines.append(f"| {p['label']} | {p['client_start']} | {p['client_end']} | {p['elapsed_s']:.6f} | {p['exit_code']} | `{p['job_id']}` | `{p['instance_id']}` | `{p['state_id']}` |")
    lines += ['','| job_id | Статус | Принят | Начало | Конец |',
              '|---|---|---|---|---|']
    for j in x.get('jobs',[]):
        lines.append(f"| `{j['job_id']}` | {j['status']} | {j['created_at']} | {j['started_at']} | {j['finished_at']} |")
    lines += ['','| job_id | Шаг | Статус | cached | Начало UTC | Конец UTC |',
              '|---|---|---|---|---|---|']
    for t in x.get('tasks',[]):
        lines.append(f"| `{t['job_id']}` | {t['task_id']} | {t['status']} | {t['cached']} | {t['started_at']} | {t['finished_at']} |")
    lines += ['','| SQL | Ответ | Код | Секунды |','|---|---|---:|---:|']
    for q in x['sql']:
        if 'elapsed_s' in q:
            lines.append(f"| {q['label']} | `{q['stdout'].strip()}` | {q['exit_code']} | {q['elapsed_s']:.6f} |")
        else:
            lines.append(f"| {q['label']} | {q['skipped']} | | |")
    events=x.get('events',[])
    starts=[e for e in events if e['message']=='snapshot: start']
    completed=[e for e in events if e['message']=='snapshot: complete']
    log=(d/'engine.log').read_text()
    if not starts and d == trials[0]:
        assert log.count(' snapshot start dir=')==1 and log.count(' snapshot complete dir=')==1
        snapshot_text='Один start и один complete по engine.log. События A в SQLite уже очищены штатным лимитом истории.'
    else:
        snapshot_text=f'Событий snapshot start/complete: {len(starts)}/{len(completed)}.'
        for e in starts+completed:
            snapshot_text+=f" {e['message']} у `{e['job_id']}` в {e['ts']}."
    lines += ['',snapshot_text,'']
    for row in x['state_rows']:
        lines.append(f"SQLite: state `{row['state_id']}`, строк {row['records']}, размер по каталогу метаданных {row['size_bytes']} байт, use_count={row['use_count']}.")
    for snap in x.get('snapshots',[]):
        data=pathlib.Path(snap['path'])/'pgdata'
        control=(data/'global'/'pg_control').is_file()
        base=(data/'base').is_dir()
        lines.append(f"Файлы: `{snap['path']}`. Верхний уровень {', '.join(snap['entries'])}. PG_VERSION={snap['pg_version'].get('pgdata/PG_VERSION')}, pg_control={control}, base={base}, .build.ok содержит `{snap['marker']}`, .build.lock присутствует={snap['lock_exists']}.")
    lines += ['','### Признаки попадания в кэш','']
    branch=[line for line in log.splitlines() if 'state cache decision' in line or 'cached output_state' in line]
    lines += ['```text',*branch,'```',''] if branch else ['Первый этап строил снимок. Повторные запросы проверялись по полю tasks.cached.','']
    if d == trials[0]:
        lines.append('Сборщик сначала ожидал JSON. Он получил вывод DSN, скрыл его и завершил сбор с ошибкой парсинга после успешного A. Продолжение использовало тот же A. После C engine автоматически удалил историю A по лимиту maxIdentical=2. Ручных операций удаления не было. Повтор с полным сохранением трёх job в retained-history.')
    elif d == trials[1]:
        lines.append('Штатный лимит сохранения истории в отдельном повторе поднят до 3. Все три строки job и их задачи присутствуют.')
    else:
        job_overlap=overlap(x['jobs'])
        task_overlap=overlap([a for a in x['tasks'] if a['task_id']=='execute-0'])
        cli_overlap=max(0,(min(stamp(a['client_end']) for a in x['prepares'])-max(stamp(a['client_start']) for a in x['prepares'])).total_seconds())
        lines += [
            f'Пересечение клиентов {cli_overlap:.6f} с, интервалов выполнения заданий в SQLite {job_overlap:.6f} с.',
            f"Пересечение execute-0 по SQLite {task_overlap:.6f} с." if task_overlap is not None else 'Для поэтапного пересечения отсутствуют времена.',
            'Оба первичных решения cached=false. Учитывается последующее использование результата победителя, которое видно по одному завершившемуся снимку и двум рабочим instance.',
        ]
        lines.append('Есть явное сообщение cached output_state у второго задания.' if any('cached output_state' in l for l in branch)
                     else 'Отдельной строки cached output_state у второго задания в этом прогоне нет. Ветка выхода из ожидания по одному маркеру остаётся объяснением из кода, которое журнал напрямую не доказывает.')
        worker=next(a['label'] for a in x['prepares'] if a['job_id']==completed[0]['job_id'])
        pa,pb=x['prepares']
        sa,sb=x['sql']
        summary.append(f"| {d.name} | {pa['elapsed_s']:.3f} | {pb['elapsed_s']:.3f} | {job_overlap:.3f} | {sa['elapsed_s']:.3f} | {sb['elapsed_s']:.3f} | {worker} |")
    lines += ['','### Ресурсы после прогона','',
              f"Engine PID {x['engine_pid']}, endpoint {x['endpoint']}, наблюдение {x['completed_at']}."]
    for container in x['containers']:
        lines.append(f"- `{container['container_id']}` — {container['status']}, образ `{container['image_id']}`.")
        container_rows.append((str(d.relative_to(root)),container['container_id'],container['status']))
    runtime_ids={a['runtime_id'] for a in x['instance_rows']}
    extra=[a['container_id'] for a in x['containers'] if a['container_id'] not in runtime_ids]
    lines += [f"Лишние контейнеры с bind mount этого стенда: {len(extra)}.",'']
    if x.get('error') or any(a['exit_code'] for a in x['prepares']) or any(a.get('exit_code',0) for a in x['sql']):
        lines.append('Есть ошибки. См. client-*.log, engine.log и trace.json.')
    else:
        lines.append('Все соответствующие prepare и SQL-команды вернули код 0.')
    (d/'results.md').write_text('\n'.join(lines)+'\n')

cases=('snapshot','prepare-retry','queue-retry','instanceaccess-retry')
unit_lines=[]
for case in cases:
    t=(root/'unit-tests'/f'{case}.log').read_text()
    pass_fail_skip=[len(re.findall(r'^--- '+label+r':',t,re.M)) for label in ('PASS','FAIL','SKIP')]
    sub_pass=len(re.findall(r'^ +--- PASS:',t,re.M))
    elapsed=float(re.search(r'^elapsed_s=(.*)$',t,re.M).group(1))
    rc=int(re.search(r'^exit_code=(.*)$',t,re.M).group(1))
    unit_lines.append(f"| {case.removesuffix('-retry')} | {' / '.join(map(str,pass_fail_skip))} | {sub_pass} | {rc} | {elapsed:.3f} | [лог](unit-tests/{case}.log) |")

(root/'E2-concurrency/results.md').write_text(
    '# Конкурентный prepare: три холодных прогона\n\n'+
    '| Прогон | Prepare A, с | Prepare B, с | Пересечение jobs, с | SELECT A, с | SELECT B, с | Снимок создал |\n'+
    '|---|---:|---:|---:|---:|---:|---|\n'+'\n'.join(summary)+'\n\n'+
    '\n'.join(f'- [{d.name}]({d.name}/results.md)' for d in trials[2:])+'\n')
(root/'unit-tests/results.md').write_text(
    '# Результаты тестов\n\n| Группа | PASS / FAIL / SKIP | PASS подтестов | Exit | Время команды, с | Журнал |\n'+
    '|---|---|---:|---:|---:|---|\n'+'\n'.join(unit_lines)+'\n\n'+
    'Группа prepare при первом запуске не дошла до тестов из-за unexpected EOF при загрузке модулей. '+
    'В первоначальном запуске snapshot, queue и instanceaccess завершились успешно. Все первые журналы сохранены. '+
    'В таблице для групп 2–4 указан воспроизводимый повтор с локальным источником Go-модулей.\n\n'+
    '[Инварианты, подмены и границы тестов](coverage.md).\n')
