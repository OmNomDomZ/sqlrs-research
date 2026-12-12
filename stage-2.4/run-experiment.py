import concurrent.futures
from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
BIN = ROOT / 'bin-retry'
case = sys.argv[1]
resume = len(sys.argv) > 2 and sys.argv[2] == 'resume'
if case == 'E1':
    trial = ROOT / 'E1-isolation'
elif case == 'E1-retained':
    trial = ROOT / 'E1-isolation' / 'retained-history'
else:
    trial = ROOT / 'E2-concurrency' / case
trial.mkdir(exist_ok=True)
workspace = trial / 'workspace'
workspace.mkdir(exist_ok=resume)
store = trial / 'store'
store.mkdir(exist_ok=resume)
control = trial / 'engine'
control.mkdir(exist_ok=resume)
db = store / 'state.db'
descriptor = control / 'engine.json'
recipe = 'CREATE TABLE probe (\n    id integer PRIMARY KEY,\n    v integer\n);\n\nINSERT INTO probe VALUES (1, 42);\n'
if not resume:
    (workspace / 'init.sql').write_text(recipe)
    (trial / 'init.sql').write_text(recipe)
token = ''
cmd_lock = threading.Lock()
env = {k: v for k,v in os.environ.items() if not k.startswith('SQLRS') and not k.startswith('PG')}
env.update(SQLRS_STATE_STORE=str(store), SQLRS_STATE_DB=str(db), TMPDIR=str(ROOT/'tmp'),
           SQLRS_DAEMON_PATH=str(BIN/'sqlrs-engine'), NO_PROXY='localhost,127.0.0.1',
           no_proxy='localhost,127.0.0.1')
env['PATH'] = str(BIN) + os.pathsep + os.environ['PATH']

def now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')

def scrub(text):
    if token:
        text = text.replace(token, '[REDACTED]')
    text = re.sub(r'(?i)postgres(?:ql)?://[^\s"\'<>]+', '[DSN REDACTED]', text)
    return re.sub(r'(?i)(\b(?:password|authToken|secret|access_token)\s*[:=]\s*["\']?)[^\s"\',;]+',
                  r'\1[REDACTED]', text)

def log_command(cmd, cwd=workspace, prefix=''):
    with cmd_lock, (trial/'commands.txt').open('a') as log:
        log.write(f'{now()} cwd={cwd}\n{prefix}{shlex.join(str(x) for x in cmd)}\n')

def run(cmd, label, barrier=None, client_env=None):
    cmd = [str(x) for x in cmd]
    log_command(cmd, prefix='STAGE24_ENGINE_BEARER=<из engine.json, только в памяти> ' if client_env else '')
    if barrier:
        barrier.wait()
    sent = now()
    start = time.monotonic_ns()
    proc = subprocess.run(cmd, cwd=workspace, env=client_env or env, capture_output=True, text=True)
    elapsed = (time.monotonic_ns()-start)/1e9
    ended = now()
    stdout = scrub(proc.stdout)
    stderr = scrub(proc.stderr)
    d = dict(client_start=sent, client_end=ended, elapsed_s=round(elapsed,6), exit_code=proc.returncode,
             stdout=stdout, stderr=stderr)
    (trial/f'{label}.log').write_text(f'command={shlex.join(cmd)}\n' + json.dumps(d, ensure_ascii=False, indent=2)+'\n')
    return d

def query(sql, *args):
    with sqlite3.connect(db.as_uri()+'?mode=ro', uri=True) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(sql,args).fetchall()]

def header(label, obj):
    with (trial/'sqlite-observations.txt').open('a') as out:
        out.write(label+'\n'+scrub(json.dumps(obj, indent=2, ensure_ascii=False))+'\n\n')

def request(path):
    parsed = urlsplit(endpoint)
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=3)
    try:
        conn.request('GET', path, headers={'Authorization': 'Bearer '+token})
        response = conn.getresponse()
        data = response.read()
        if response.status != 200:
            raise RuntimeError(f'GET {path} HTTP {response.status}: {scrub(data.decode(errors="replace"))}')
        return json.loads(data)
    finally:
        conn.close()

def docker_snapshot():
    cmd = ['docker','ps','--all','--no-trunc','--format','{{.ID}}']
    log_command(cmd)
    ids = subprocess.check_output(cmd, env=env, text=True).split()
    if not ids:
        return []
    cmd = ['docker','inspect','--type','container','--format','{{.Id}}\t{{.Image}}\t{{.State.Status}}\t{{json .Mounts}}',*ids]
    log_command(cmd)
    out = subprocess.run(cmd,env=env,text=True,capture_output=True)
    found = []
    for line in out.stdout.splitlines():
        cid, image, status, mounts = line.split('\t',3)
        mounts = json.loads(mounts)
        if any(m.get('Source','').startswith(str(trial)+'/') or
               m.get('Source','').startswith('/host_mnt'+str(trial)+'/') for m in mounts):
            found.append(dict(container_id=cid,image_id=image,status=status,mounts=mounts))
    return found

def parse_prepare(label, data):
    ids = re.findall(r'waiting for prepare job ([a-f0-9]+)', data['stderr'])
    job_id = ids[-1] if ids else None
    rows = query("""SELECT json_extract(result_json,'$.instance_id') instance_id,
                           json_extract(result_json,'$.state_id') state_id
                    FROM prepare_jobs WHERE job_id=?""",job_id) if job_id else []
    result = rows[0] if rows else {}
    return dict(label=label, job_id=job_id, instance_id=result.get('instance_id'),
                state_id=result.get('state_id'), **data)

def prep(label, barrier=None):
    data = run(cli+['--output','json','prepare:psql','--image',image,'--','-f','./init.sql'],
               'client-'+label.lower(), barrier, client_env)
    return parse_prepare(label, data)

def sql(label, instance, statement):
    if not instance:
        return {'label':label,'skipped':'Нет instance после prepare'}
    return dict(label=label, **run(cli+['run:psql','--instance',instance,'--','-X','-At','-v',
                                        'ON_ERROR_STOP=1','-c',statement], label, client_env=client_env))

os.umask(0o077)
if not resume:
    (trial/'commands.txt').write_text(
    'Экспериментальный процесс, использующий только перечисленные ниже пути.\n'
    f'SQLRS_STATE_STORE={store}\nSQLRS_STATE_DB={db}\nTMPDIR={env["TMPDIR"]}\n'
    'SQLite: Python sqlite3 URI mode=ro. SQL и результаты в sqlite-observations.txt.\n')
report = dict(case=case, directory=str(trial), prepares=[], sql=[])
try:
    image = subprocess.check_output(['docker','image','inspect','postgres:17','--format','{{index .RepoDigests 0}}'],
                                    env=env,text=True).strip()
    if not re.fullmatch(r'(?:docker.io/library/)?postgres@sha256:[a-f0-9]{64}',image):
        raise RuntimeError('No verified immutable postgres:17 reference')
    report['image'] = image
    if resume:
        first_trace = trial/'trace.json'
        (trial/'collector-first-attempt.json').write_text(first_trace.read_text())
        info = json.loads(descriptor.read_text())
        proof = json.loads((trial/'isolation.json').read_text())
        token = info['authToken']
        endpoint = proof['endpoint']
        health = request('/v1/health')
        if health.get('pid') != info['pid'] or health != proof['health']:
            raise RuntimeError('The retained E1 process differs from the verified engine')
        report.update(engine_pid=info['pid'],endpoint=endpoint,health=health)
        with (trial/'commands.txt').open('a') as f:
            f.write('Продолжение того же опыта E1 с уже созданным A. CLI выводит DSN даже при --output json. ID читаются из результатных полей SQLite без DSN.\n')
    else:
        setup = run([BIN/'sqlrs','init','local','--workspace',workspace,'--snapshot','copy','--store','dir',store,
                     '--engine',BIN/'sqlrs-engine'], 'init')
        if setup['exit_code'] != 0:
            raise RuntimeError('sqlrs init failed: '+setup['stderr'])
        # The manually started engine reads its own store/config.json. This is separate
        # from the CLI workspace config that init generated.
        overrides = {'snapshot': {'backend':'copy'}, 'container': {'runtime':'docker'}, 'log': {'level':'debug'}}
        if case == 'E1-retained':
            overrides['orchestrator'] = {'jobs': {'maxIdentical': 3}}
        (store/'config.json').write_text(json.dumps(overrides,indent=2)+'\n')
        config = workspace/'.sqlrs'/'config.yaml'
        content = config.read_text()
        if '\nprofiles:\n' not in content:
            raise RuntimeError('Expected profiles mapping in generated workspace config')
        config.write_text(content.replace('\nprofiles:\n',
            '\nprofiles:\n    stage24:\n        mode: remote\n        autostart: false\n'
            '        auth:\n            tokenEnv: STAGE24_ENGINE_BEARER\n'
            '        sourceSync:\n            mode: "off"\n',1))
        with (trial/'commands.txt').open('a') as f:
            f.write(f'Конфигурация engine {store/"config.json"}: {json.dumps(overrides)}\n')
            f.write(f'Конфигурация CLI {config}: профиль stage24, явный loopback, autostart=false, sourceSync=off.\n')
        if db.exists() or descriptor.exists() or any(store.glob('engines/*')):
            raise RuntimeError('Experiment store is not fresh')
        launch = [BIN/'sqlrs-engine','--listen','127.0.0.1:0','--run-dir',control/'run',
                  '--write-engine-json',descriptor,'--idle-timeout','20m']
        log_command(launch, prefix=f'SQLRS_STATE_STORE={shlex.quote(str(store))} SQLRS_STATE_DB={shlex.quote(str(db))} ')
        with (trial/'engine-launch.log').open('w') as err:
            engine = subprocess.Popen([str(x) for x in launch],cwd=workspace,env=env,stdin=subprocess.DEVNULL,
                                      stdout=err,stderr=err,start_new_session=True)
        report['engine_pid'] = engine.pid
        for _ in range(120):
            if engine.poll() is not None:
                raise RuntimeError(f'Engine startup exit {engine.returncode}: '+scrub((trial/'engine-launch.log').read_text()))
            if descriptor.exists():
                info = json.loads(descriptor.read_text())
                token = info['authToken']
                if int(info['pid']) != engine.pid or not re.fullmatch(r'127\.0\.0\.1:[0-9]+',info['endpoint']):
                    raise RuntimeError('The engine descriptor does not match the isolated process')
                endpoint = 'http://'+info['endpoint']
                try:
                    health = request('/v1/health')
                    if health.get('ok') and health.get('pid') == engine.pid:
                        break
                except OSError:
                    pass
            time.sleep(0.1)
        else:
            raise RuntimeError('Engine health check did not confirm the isolated process')
        report['endpoint'] = endpoint
        report['health'] = health
        lsof_cmd = ['/usr/sbin/lsof','-a','-p',str(engine.pid),'-Fn']
        log_command(lsof_cmd)
        opened = subprocess.check_output(lsof_cmd,env=env,text=True).splitlines()
        db_open = [line[1:] for line in opened if line.startswith('n') and 'state.db' in Path(line[1:]).name]
        if str(db) not in db_open or any(not p.startswith(str(store)+'/') for p in db_open):
            raise RuntimeError('Unable to verify engine SQLite isolation using lsof')
        config_checks = {}
        for key in ('snapshot.backend','container.runtime','log.level','orchestrator.jobs.maxIdentical'):
            path = f'/v1/config?path={key}&effective=true'
            with (trial/'commands.txt').open('a') as f:
                f.write(f'GET {endpoint+path} с токеном в памяти\n')
            config_checks[key] = request(path)['value']
        if config_checks['snapshot.backend'] != 'copy' or config_checks['container.runtime'] != 'docker':
            raise RuntimeError('Effective engine config differs from the intended backend')
        before = query('SELECT (SELECT count(*) FROM states) AS states,(SELECT count(*) FROM instances) AS instances,(SELECT count(*) FROM prepare_jobs) AS jobs')[0]
        if any(before.values()):
            raise RuntimeError('Experimental database is not cold')
        (trial/'isolation.json').write_text(json.dumps(dict(health=health,engine_pid=engine.pid,endpoint=endpoint,
                                                           store=str(store),database_paths=db_open,config=config_checks,
                                                           db_before=before),indent=2)+'\n')
        header('До отправки: SELECT (SELECT count(*) FROM states), (SELECT count(*) FROM instances), (SELECT count(*) FROM prepare_jobs)',before)
    client_env = dict(env,STAGE24_ENGINE_BEARER=token)
    cli = [BIN/'sqlrs','--workspace',workspace,'--profile','stage24','--mode','remote','--endpoint',endpoint,
           '--timeout','4m','--verbose']
    if case.startswith('E1'):
        if resume:
            first = (trial/'client-a.log').read_text().split('\n',1)[1]
            a = parse_prepare('A',json.loads(first))
        else:
            a = prep('A')
        report['prepares'].append(a)
        if a['exit_code'] == 0:
            b = prep('B')
            report['prepares'].append(b)
            if b['exit_code'] == 0:
                report['sql'] += [
                    sql('update-a',a['instance_id'],'UPDATE probe SET v=43 WHERE id=1'),
                    sql('select-a',a['instance_id'],'SELECT v FROM probe WHERE id=1'),
                    sql('select-b',b['instance_id'],'SELECT v FROM probe WHERE id=1')]
                c = prep('C')
                report['prepares'].append(c)
                report['sql'].append(sql('select-c',c['instance_id'],'SELECT v FROM probe WHERE id=1'))
    else:
        barrier = threading.Barrier(2)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as threads:
            futures = [threads.submit(prep,label,barrier) for label in ('A','B')]
            report['prepares'] = [f.result() for f in futures]
        report['sql'] = [sql('select-'+d['label'].lower(),d['instance_id'],'SELECT v FROM probe WHERE id=1')
                         for d in report['prepares']]
    observations = {
        'jobs': """SELECT job_id,status,created_at,started_at,finished_at,resolved_image_id,
                   json_extract(result_json,'$.instance_id') instance_id,
                   json_extract(result_json,'$.state_id') state_id,error_json
                   FROM prepare_jobs ORDER BY created_at,job_id""",
        'tasks': """SELECT job_id,task_id,position,status,input_kind,output_state_id,cached,started_at,finished_at,error_json
                    FROM prepare_tasks ORDER BY job_id,position""",
        'state_rows': """SELECT state_id,count(*) AS records, image_id, size_bytes, use_count FROM states GROUP BY state_id""",
        'instance_rows': """SELECT instance_id,state_id,status,runtime_id,runtime_dir FROM instances ORDER BY created_at""",
        'ops': """SELECT operation_ref,source_ref,stage,target_path,runtime_ref FROM managed_runtime_operations ORDER BY target_path""",
        'events': """SELECT job_id,seq,ts,type,status,task_id,message FROM prepare_events
                     WHERE type IN ('status','task') OR message LIKE '%snapshot%' OR message LIKE '%cached%'
                     OR message LIKE '%cache decision%' ORDER BY seq""",
    }
    for key, statement in observations.items():
        report[key] = query(statement)
        header(statement,report[key])
    job_ids = {d['job_id']:d for d in report['prepares'] if d['job_id']}
    for row in report['jobs']:
        if row['job_id'] not in job_ids and row['instance_id']:
            for data in report['prepares']:
                if data['instance_id'] == row['instance_id']:
                    data['job_id'] = row['job_id']
    report['snapshots'] = []
    for row in report['state_rows']:
        for snapshot in store.glob('engines/**/states/'+row['state_id']):
            files = [str(p.relative_to(snapshot)) for p in sorted(snapshot.iterdir())]
            versions = {str(p.relative_to(snapshot)):p.read_text().strip() for p in snapshot.rglob('PG_VERSION')
                        if p.is_file() and (len(p.relative_to(snapshot).parts)<=2)}
            marker = snapshot / '.build.ok'
            report['snapshots'].append(dict(path=str(snapshot), state_id=row['state_id'], entries=files,
                                             pg_version=versions, marker=marker.read_text() if marker.is_file() else None,
                                             lock_exists=(snapshot/'.build.lock').exists()))
    header('Физические каталоги state и содержимое маркера',report['snapshots'])
    report['containers'] = docker_snapshot()
    report['completed_at'] = now()
except Exception as exc:
    report['error'] = scrub(f'{type(exc).__name__}: {exc}')
finally:
    logfile = control/'logs'/'engine.log'
    if logfile.exists():
        (trial/'engine.log').write_text(scrub(logfile.read_text(errors='replace')))
    (trial/'trace.json').write_text(scrub(json.dumps(report,indent=2,ensure_ascii=False))+'\n')
    print(case, report.get('error','trace recorded'), 'prepare exits:', [d['exit_code'] for d in report['prepares']],flush=True)
