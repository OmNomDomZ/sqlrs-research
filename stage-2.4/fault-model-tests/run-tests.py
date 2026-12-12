from datetime import datetime
import os, pathlib, shlex, subprocess, sys, time

root = pathlib.Path(__file__).resolve().parent
env = dict(os.environ, GOFLAGS="-mod=readonly", TMPDIR=str(root/"fixtures"))
prepare = "./backend/local-engine-go/internal/prepare"
new = {
    "E3": (prepare, "TestFaultModelE3StateRegistration"),
    "E4": (prepare, "TestFaultModelE4MissingMarker"),
    "E5": (prepare+"/queue", "TestFaultModelE5LiquibasePublicationRollback"),
    "E6": (prepare, "TestFaultModelE6RepeatedRecover"),
    "E7": (prepare, "TestFaultModelE7ActivationIntent"),
    "E8": (prepare, "TestFaultModelE8CleanupPreservesSnapshot"),
}
regression = {
    "snapshot": ("./backend/local-engine-go/internal/snapshot","TestCopyManagerCloneSnapshotDestroy"),
    "prepare": (prepare, "TestExecuteStateTaskWaitsForStateBuild|TestExecuteStateTaskRebuildsWhenMarkerStale|TestExecuteStateTaskMapsNoSpaceFromSnapshotHooksAndMetadataCommit|TestExecuteStateTaskCreatesBuildMarker|TestRecoverQueuedJob|TestManagedActivationFailureDoesNotPublish"),
    "queue": (prepare+"/queue","TestPlanningDBHandoffPublishedHistory|TestMainPathCapturePruneRollback|TestWorkingInstanceHandoffOwnership|TestWorkingInstanceHandoffCommitReply"),
    "instanceaccess": ("./backend/local-engine-go/internal/instanceaccess","TestPublicationRecoveryRetainsExactIntent|TestPublicationRecoveryRefusesLostEvidence|TestActivationCancellationAfterProofAndMissingSecret"),
}

phase, selected = sys.argv[1:3]
if selected == "regression":
    suite = regression
elif selected == "new":
    suite = new
else:
    suite = {selected:new[selected]}

for name,(pkg,tests) in suite.items():
    regex = "^("+tests+")$" if "|" in tests else "^"+tests+"$"
    cmd=["go","test",pkg,"-count=1","-timeout=90s","-v","-run",regex]
    with (root/"logs"/f"{phase}-{name}.log").open("x") as log:
        log.write(f"cwd={root/'source'}\ncommand={shlex.join(cmd)}\nstarted={datetime.now().astimezone().isoformat()}\n")
        log.flush()
        tick=time.monotonic()
        result=subprocess.run(cmd,cwd=root/"source",env=env,stdout=log,stderr=subprocess.STDOUT)
        elapsed=time.monotonic()-tick
        log.write(f"finished={datetime.now().astimezone().isoformat()}\nexit_code={result.returncode}\nelapsed_s={elapsed:.6f}\n")
    print(f"{phase}-{name} exit={result.returncode} elapsed={elapsed:.3f}s",flush=True)
