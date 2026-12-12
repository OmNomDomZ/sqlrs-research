from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import time

root = Path(__file__).resolve().parent
repo = Path('/historical/sqlrs-source')
jar = Path('/historical/home/.m2/repository/org/postgresql/postgresql/42.7.13/postgresql-42.7.13.jar')

def output(cmd):
    return subprocess.check_output(cmd,cwd=repo,text=True).strip()

env = {k:v for k,v in os.environ.items() if not k.startswith(('SQLRS_','PG'))}
env.update(SQLRS_LIQUIBASE_DOCKER_E2E='1', SQLRS_JDBC_JAR_PATH=str(jar), SQLRS_PREPARE_COST='0',
           GOFLAGS='-mod=readonly', TMPDIR=str(root/'fixtures'))

def scrub(s):
    s=re.sub(r'(?i)(?:jdbc:)?postgres(?:ql)?://[^\s"<>\']+', '[DSN REDACTED]',s)
    s=re.sub(r'(?i)\bBearer\s+\S+', 'Bearer [REDACTED]',s)
    s=re.sub(r'(?i)(\b(?:password|passwd|PGPASSWORD|POSTGRES_PASSWORD|authToken|access_token|secret)\s*["\']?\s*[:=]\s*)(?:"[^"]*"|\x27[^\x27]*\x27|[^\s;,]+)',r'\1[REDACTED]',s)
    s=re.sub(r'SCRAM-SHA-256\$[^\s"<>\']+', '[SCRAM REDACTED]', s)
    return s

head=output(['git','rev-parse','HEAD'])
status=output(['git','status','--porcelain=v1','-b','--untracked-files=all'])
assert head=='45e281ee987b5e591583b66cb64ec52b3d81dfc0' and status=='## main...origin/main'
recorded=hashlib.sha256(jar.read_bytes()).hexdigest()
expected=re.search(r'jdbc-postgresql-42\.7\.13:.*?sha256: ([0-9a-f]{64})',
                   (repo/'scripts/external/manifest.yaml').read_text(),re.S)[1]
assert recorded == expected
assert root.resolve()==root and (root/'fixtures').resolve()==root/'fixtures'
pg=output(['docker','image','inspect','postgres:17','--format','{{.Id}} {{json .RepoDigests}} {{.Os}}/{{.Architecture}}'])
lb=output(['docker','image','inspect','liquibase/liquibase:5.0.4','--format','{{.Id}} {{json .RepoDigests}} {{.Os}}/{{.Architecture}}'])
assert pg.endswith('linux/arm64') and 'postgres@sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9' in pg
assert lb.endswith('linux/arm64')
pull_log=(root/'docker-pull.log').read_text()
assert 'exit_code=0' in pull_log
with (root/'environment.txt').open('a') as f:
    f.write(f'Проверка непосредственно перед тестами: {datetime.now().astimezone().isoformat()}\n'
            f'PostgreSQL: {pg}\nLiquibase: {lb}\nJDBC sha256 (манифест и файл): {recorded}\n'
            f'Go: {output(["go","version"])}\n')
tests=['TestPlanningDBHandoffDocker','TestMainPathLiquibasePrepareDocker','TestWorkingInstanceHandoffDockerOwnership']
prefix=os.environ.get('STAGE24_LB_LOG_PREFIX','')
selected=os.environ.get('STAGE24_LB_TEST')
if selected:
    assert selected in tests
    tests=[selected]
for test in tests:
    logfile=root/(prefix+test+'.log')
    cmd=['go','test','./backend/local-engine-go/internal/prepare','-count=1','-v','-timeout=20m','-run','^'+test+'$']
    assignment={k:env[k] for k in ('SQLRS_LIQUIBASE_DOCKER_E2E','SQLRS_JDBC_JAR_PATH','SQLRS_PREPARE_COST','GOFLAGS','TMPDIR')}
    with (root/'commands.txt').open('a') as ledger:
        ledger.write(f'\n{datetime.now().astimezone().isoformat()} cwd={repo}\n'+
                     ' '.join(f'{k}={shlex.quote(v)}' for k,v in assignment.items())+' '+shlex.join(cmd)+'\n')
    with logfile.open('x') as log:
        begin=datetime.now().astimezone()
        log.write(f'cwd={repo}\ncommand={shlex.join(cmd)}\nstarted={begin.isoformat()}\n')
        tick=time.monotonic()
        proc=subprocess.Popen(cmd,cwd=repo,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                              text=True,errors='replace',bufsize=1)
        states=[]
        for line in proc.stdout:
            safe=scrub(line)
            log.write(safe)
            log.flush()
            m=re.match(r'^--- (PASS|FAIL|SKIP): '+re.escape(test)+r'\b',safe)
            if m:
                states.append(m[1])
        rc=proc.wait()
        elapsed=time.monotonic()-tick
        state=states[-1] if states else ('FAIL' if rc else 'NOT_RUN')
        if rc and state=='PASS':
            state='FAIL'
        end=datetime.now().astimezone()
        log.write(f'finished={end.isoformat()}\nexit_code={rc}\nelapsed_s={elapsed:.6f}\nresult={state}\n')
    print(f'{test} result={state} exit={rc} time={elapsed:.3f}s',flush=True)
    # Inspect only lifecycle metadata. Never dump container config or environment.
    lifecycle=['docker','events','--since',begin.isoformat(),'--until',end.isoformat(),'--filter','type=container',
               '--format','{{.TimeNano}}\t{{.Action}}\t{{.Actor.ID}}\t{{index .Actor.Attributes "image"}}\t{{index .Actor.Attributes "name"}}']
    with (root/'commands.txt').open('a') as ledger:
        ledger.write(shlex.join(lifecycle)+'\n')
    audit=subprocess.run(lifecycle,cwd=repo,capture_output=True,text=True)
    with (root/(prefix+test+'-docker-events.tsv')).open('x') as event_file:
        for line in audit.stdout.splitlines():
            fields=line.split('\t')
            if len(fields)==5 and fields[1] in {'create','start','die','stop','destroy','kill','oom'} and re.search(r'(?:^|/)(?:postgres|liquibase)(?:[:@]|$)',fields[3]):
                event_file.write(scrub(line)+'\n')
        if audit.returncode:
            event_file.write('# '+scrub(audit.stderr))
