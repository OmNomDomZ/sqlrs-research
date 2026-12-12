"""Run three independent E6C trials and preserve each process transcript."""

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time


PHASES = (("prepare", 71), ("recover-interrupt", 72), ("recover-resume", 0))
EVENTS = (
    "published_before_initial_exit",
    "opened_after_initial_exit",
    "first_recovery_before_checkpoint",
    "checkpoint_before_second_exit",
    "reopened_after_second_exit",
    "after_resumed_recovery",
    "after_terminal_recover",
)


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def verify(rows):
    require(tuple(row["event"] for row in rows) == EVENTS, "unexpected event sequence")
    require(len({row["pid"] for row in rows}) == 3, "expected three process identities")
    state_id = rows[0]["state_id"]
    snapshot = rows[0]["snapshot_file_sha256"]
    probe = hashlib.sha256(b"E6C fixture payload\n").hexdigest()
    require(bool(state_id) and snapshot.get("probe") == probe and "PG_VERSION" in snapshot,
            "initial fixture snapshot incomplete")

    for index, row in enumerate(rows):
        done = index >= 5
        checkpoint = index >= 3
        require(row["job_id"] == "job-1" and row["task_id"] == "execute-0"
                and row["instance_task_id"] == "prepare-instance"
                and row["state_id"] == state_id and row["attempt_id"] is None,
                "saved identifiers changed")
        require(row["job_status"] == ("succeeded" if done else "running")
                and row["saved_stage"] == ("succeeded" if checkpoint else "running")
                and row["task_finished_at"]["Valid"] == checkpoint
                and row["instance_task_status"] == ("succeeded" if done else "queued"),
                "unexpected durable task or job stage")
        require(row["execute_success_events"] == 0,
                "an execute success event unexpectedly exists with this exit point")
        require(row["states_for_target"] == row["states_total"] == 1
                and row["instances_for_target"] == row["instances_total"]
                == row["use_count"] == int(done),
                "unexpected state or instance rows")
        require(row["marker_valid"] and row["snapshot_file_sha256"] == snapshot
                and row["working_probe_sha256"] == probe,
                "snapshot, marker, or working probe changed")

        expected = {
            "create_state_calls": 1, "create_state_ok": 1,
            "snapshot_calls": 1, "snapshot_ok": 1, "psql_calls": 1,
            "execute_success_writes": int(checkpoint), "runtime_starts": 1 + int(done),
            "create_instance_calls": int(done), "create_instance_ok": int(done),
        }
        require(row["operations"] == expected, f'{row["event"]}: operations {row["operations"]}')
        require(all(count == 0 for count in row["repeated_operations"].values()),
                "an operation was repeated")

        if done:
            require(bool(row["instance_id"]) and row["result_instance_id"] == row["instance_id"]
                    and row["result_state_id"] == state_id
                    and row["instance_runtime_id"] == "runtime-recover-resume"
                    and Path(row["instance_runtime_dir"]).name == "runtime",
                    "unexpected final instance binding")
        else:
            require(not any(row[key] for key in ("instance_id", "result_instance_id",
                         "result_state_id", "instance_runtime_id", "instance_runtime_dir")),
                    "an instance or result was published ahead of recovery")

    ignored = {"event", "phase", "pid"}
    saved = [{key: value for key, value in row.items() if key not in ignored} for row in rows]
    require(saved[0] == saved[1], "initial publication changed across process exit")
    require(saved[3] == saved[4], "checkpoint changed across second process exit")
    require(saved[5] == saved[6], "terminal Recover changed the result")
    require(rows[5]["task_finished_at"] == rows[4]["task_finished_at"],
            "resumed Recover changed checkpoint time")


def run(binary, destination):
    destination.mkdir()
    logs = destination / "logs"
    logs.mkdir()
    fixtures = destination / "fixtures"
    fixtures.mkdir()
    trials = []
    try:
        for index in range(1, 4):
            name = f"run-{index:02}"
            root = fixtures / name
            root.mkdir()
            rows = []
            trial = {"run": name, "phases": [], "events": rows, "verified": False}
            trials.append(trial)
            for phase, expected_exit in PHASES:
                env = {**os.environ, "SQLRS_E6C_ROOT": str(root), "SQLRS_E6C_PHASE": phase}
                command = [str(binary), "-test.v", "-test.count=1", "-test.timeout=30s",
                           "-test.run=^TestFaultModelE6CRecoveryInterruption$"]
                with (logs / f"{name}-{phase}.log").open("xb") as log:
                    header = (f"SQLRS_E6C_ROOT={shlex.quote(str(root))} "
                              f"SQLRS_E6C_PHASE={phase} {shlex.join(command)}\n"
                              f"started={datetime.now().astimezone().isoformat()}\n")
                    log.write(header.encode())
                    log.flush()
                    start = time.monotonic()
                    result = subprocess.run(command, env=env, stdout=subprocess.PIPE,
                                            stderr=subprocess.STDOUT, timeout=40)
                    elapsed = time.monotonic() - start
                    log.write(result.stdout)
                    log.write(f"finished={datetime.now().astimezone().isoformat()}\n"
                              f"exit_code={result.returncode}\nelapsed_s={elapsed:.6f}\n".encode())
                trial["phases"].append({"phase": phase, "exit_code": result.returncode,
                                        "elapsed_s": round(elapsed, 6)})
                for line in result.stdout.splitlines():
                    if line.startswith(b"E6C_TRACE "):
                        rows.append(json.loads(line.removeprefix(b"E6C_TRACE ")))
                require(result.returncode == expected_exit,
                        f"{name}/{phase}: exit {result.returncode}, expected {expected_exit}")
            verify(rows)
            trial["verified"] = True
            print(f"{name}: verified")
    finally:
        (destination / "trace.json").write_text(json.dumps(trials, indent=2) + "\n")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve())
