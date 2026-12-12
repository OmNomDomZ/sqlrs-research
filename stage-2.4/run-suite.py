import os, shlex, subprocess, sys, time
from datetime import datetime
from pathlib import Path

root = Path(__file__).resolve().parent
retry = len(sys.argv) > 2 and sys.argv[2] == 'retry'
repo = Path('/historical/sqlrs-source')
env = dict(os.environ, GOCACHE=str(root/'go-build'), GOMODCACHE=str(root/'go-mod'),
           GOTMPDIR=str(root/'go-tmp'), TMPDIR=str(root/'tmp'), GOTELEMETRY='off',
           GOFLAGS='-mod=readonly')
if retry:
    env['GOMODCACHE'] = str(root/'go-mod-retry')
    env['GOPROXY'] = 'file:///historical/home/go/pkg/mod/cache/download,https://proxy.golang.org,direct'
tests = {
    'snapshot': ('snapshot', 'TestCopyManagerCloneSnapshotDestroy'),
    'prepare': ('prepare', 'TestExecuteStateTaskWaitsForStateBuild|TestExecuteStateTaskRebuildsWhenMarkerStale|TestExecuteStateTaskMapsNoSpaceFromSnapshotHooksAndMetadataCommit|TestExecuteStateTaskCreatesBuildMarker|TestRecoverQueuedJob|TestManagedActivationFailureDoesNotPublish'),
    'queue': ('prepare/queue', 'TestPlanningDBHandoffPublishedHistory|TestMainPathCapturePruneRollback|TestWorkingInstanceHandoffOwnership|TestWorkingInstanceHandoffCommitReply'),
    'instanceaccess': ('instanceaccess', 'TestPublicationRecoveryRefusesLostEvidence|TestPublicationRecoveryRetainsExactIntent|TestActivationCancellationAfterProofAndMissingSecret')
}
mode = sys.argv[1]
if mode == 'test':
    jobs = [(root/'unit-tests'/f'{name}.log', ['go', 'test', './backend/local-engine-go/internal/'+pkg, '-count=1', '-v', '-run', '^('+cases+')$' if '|' in cases else '^'+cases+'$']) for name, (pkg, cases) in tests.items()]
else:
    jobs = [(root/f'build-{name}.log', ['go', 'build', '-o', str(root/('bin-retry' if retry else 'bin')/name), pkg]) for name,pkg in (
        ('sqlrs-engine', './backend/local-engine-go/cmd/sqlrs-engine'), ('sqlrs', './frontend/cli-go/cmd/sqlrs'))]
for out, cmd in jobs:
    if retry:
        out = out.with_stem(out.stem + '-retry')
        if mode == 'test' and out.stem == 'snapshot-retry':
            continue
    if out.exists():
        raise SystemExit(f'log already exists: {out}')
    with out.open('x') as log:
        log.write(f'cwd={repo}\ncommand={shlex.join(cmd)}\nstarted={datetime.now().astimezone().isoformat()}\n')
        log.flush()
        start = time.monotonic()
        result = subprocess.run(cmd, env=env, cwd=repo, stdout=log, stderr=subprocess.STDOUT)
        elapsed = time.monotonic()-start
        log.write(f'finished={datetime.now().astimezone().isoformat()}\nexit_code={result.returncode}\nelapsed_s={elapsed:.6f}\n')
    print(f'{out.name} exit={result.returncode} elapsed={elapsed:.3f}s', flush=True)
