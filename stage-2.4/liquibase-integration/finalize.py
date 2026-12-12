from collections import Counter
import json
from pathlib import Path
import re
import subprocess

root=Path(__file__).resolve().parent
repo=Path('/historical/sqlrs-source')
tests=['TestPlanningDBHandoffDocker','TestMainPathLiquibasePrepareDocker','TestWorkingInstanceHandoffDockerOwnership']
rows=['| Тест | Статус | Exit code | Длительность команды |','|---|---|---:|---:|']
results={}
for test in tests:
    log=root/(test+'.log')
    data=log.read_text()
    result=re.search(r'^result=(.*)$',data,re.M)
    if not result:
        raise SystemExit(f'Пока выполняется {test}')
    rc=re.search(r'^exit_code=(\d+)$',data,re.M)[1]
    elapsed=float(re.search(r'^elapsed_s=([\d.]+)$',data,re.M)[1])
    results[test]=(result[1],int(rc),elapsed)
    rows.append(f'| {test} | {result[1]} | {rc} | [{elapsed:.3f} с]({log.name}) |')

def output(cmd):
    return subprocess.check_output(cmd,cwd=repo,text=True)

inventory={
    'containers': ('tsv',['docker','ps','-a','--no-trunc','--format','{{.ID}}\t{{.Image}}\t{{.State}}\t{{.Names}}']),
    'images': ('tsv',['docker','image','ls','--all','--no-trunc','--format','{{.ID}}\t{{.Repository}}:{{.Tag}}']),
    'volumes': ('txt',['docker','volume','ls','--format','{{.Name}}']),
    'networks': ('tsv',['docker','network','ls','--no-trunc','--format','{{.ID}}\t{{.Name}}']),
}
diff=[]
for category,(ext,cmd) in inventory.items():
    data=output(cmd)
    (root/f'{category}-after.{ext}').write_text(data)
    before=(root/f'{category}-before.{ext}').read_text()
    b={line.split('\t',1)[0] for line in before.splitlines()}
    a={line.split('\t',1)[0] for line in data.splitlines()}
    details={}
    if category=='containers':
        initial={line.split('\t',1)[0]:line.split('\t')[2] for line in before.splitlines()}
        final_states={line.split('\t',1)[0]:line.split('\t')[2] for line in data.splitlines()}
        details['changed_existing_state']={cid:[initial[cid],final_states[cid]] for cid in a&b if initial[cid]!=final_states[cid]}
    diff.append({'resource':category,'before':len(b),'after':len(a),'added':sorted(a-b),'removed':sorted(b-a),**details})
(root/'resource-diff.json').write_text(json.dumps(diff,indent=2,ensure_ascii=False)+'\n')

events=[]
for test in tests:
    listing=root/(test+'-docker-events.tsv')
    lines=[line.split('\t') for line in listing.read_text().splitlines() if not line.startswith('#')]
    created={entry[2]:entry[3] for entry in lines if entry[1]=='create'}
    destroyed={entry[2] for entry in lines if entry[1]=='destroy'}
    missing=sorted(set(created)-destroyed)
    events.append(dict(test=test,created=dict(Counter(created.values())),unmatched_created=missing))
(root/'native-events-summary.json').write_text(json.dumps(events,indent=2,ensure_ascii=False)+'\n')
all_refs=sorted({image for event in events for image in event['created']})
with (root/'environment.txt').open('a') as f:
    f.write('\nФактические ссылки образов в событиях Docker create:\n')
    f.write('\n'.join(all_refs)+'\n')

for log in root.glob('*.log'):
    data=log.read_text()
    assert not re.search(r'(?i)postgres(?:ql)?://[^\s"<>\']*@',data), log.name

status=output(['git','status','--porcelain=v1','-b','--untracked-files=all'])
rev=output(['git','rev-parse','HEAD'])
(root/'git-final.txt').write_text(status+rev)
resource_rows=['| Ресурс | До | После | Добавлено | Убыло |','|---|---:|---:|---:|---:|']
for row in diff:
    resource_rows.append(f"| {row['resource']} | {row['before']} | {row['after']} | {len(row['added'])} | {len(row['removed'])} |")
container_diff=next(item for item in diff if item['resource']=='containers')
if not container_diff['added'] and not container_diff['removed'] and not container_diff['changed_existing_state']:
    resource_rows+=['','Идентификаторы и состояния исходных контейнеров совпали до и после. Новых контейнеров в итоговой инвентаризации нет.']
if all(not e['unmatched_created'] for e in events):
    resource_rows+=['','Для всех наблюдённых create в окнах тестов зарегистрированы соответствующие destroy.']
resource_rows+=['','Фактические ссылки образов, зарегистрированные в Docker create: '+', '.join(f'`{ref}`' for ref in all_refs)+'.','',
                '[Сравнение инвентаризации](resource-diff.json) · [Сводка событий](native-events-summary.json) · [Git](git-final.txt)']
summary=root/'summary-liquibase.md'
summary.write_text(summary.read_text().replace('<!-- TEST_RESULTS -->','\n'.join(rows)).replace('<!-- RESOURCE_RESULTS -->','\n'.join(resource_rows)))

terminal=['| Интеграционный тест | Итог | Exit | Время команды |','|---|---|---:|---:|']
for test,(state,rc,elapsed) in results.items():
    terminal.append(f'| {test} | {state} | {rc} | [{elapsed:.3f} с](liquibase-integration/{test}.log) |')
if all(state=='PASS' and rc==0 for state,rc,_ in results.values()):
    terminal += ['', 
      'Нативный Liquibase подтвердил переход одной живой БД от планировщика к выполнению и далее к instance, штатный полный hit и повторное использование префикса с выполнением только последнего changeset.',
      '',
      '**Промежуточные снимки действительно восстановились после штатной очистки.** MainPath открыл два отдельных PostgreSQL и подтвердил пары «строки DATABASECHANGELOG / строки контрольной таблицы» 1/0 и 2/1. Тест WorkingInstance дополнительно удалил историю своего job, сохранил доступ к тому же живому instance и его каталогу, затем освободил их явным удалением instance.',
      '',
      'Все три интеграционные команды завершились с первой попытки, без пропусков.']
else:
    terminal+=['','Выводы по assertions применимы только к тестам со статусом PASS. Причины остальных исходов сохранены в журналах.']
terminal += ['', '[Assertions, границы проверок и инвентаризация](liquibase-integration/summary-liquibase.md)']
final=root.parent/'final-summary-stage-2.4.md'
final.write_text(final.read_text().replace('<!-- NATIVE_RESULTS -->','\n'.join(terminal))+
                 '\nОсновной репозиторий после серии: `'+status.strip()+'`, HEAD `'+rev.strip()+'`.\n')
print('\n'.join(rows))
print(json.dumps(diff,ensure_ascii=False))
print(json.dumps(events,ensure_ascii=False))
print(status+rev)
