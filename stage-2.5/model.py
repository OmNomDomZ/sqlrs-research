"""Deterministic coordination experiment for stage 2.5."""

from collections import Counter, deque
import csv
from dataclasses import dataclass, field, replace
import heapq
from itertools import count
import json
from pathlib import Path
import sys
from typing import NamedTuple


DURATION = {
    "lookup": 1,
    "transform": 4,
    "snapshot": 3,
    "prove": 1,
    "publish": 1,
    "reconcile": 2,
    "discard": 1,
    "clone": 2,
}
OUTAGE = 4
PREPARATION = {"transform", "snapshot", "prove", "publish"}
WORKLOAD = {"A": "S1", "B": "S1", "C": "S2"}
INPUTS = {"S1": ("revision-1", (1,)), "S2": ("revision-2", (2,))}


class Proof(NamedTuple):
    resource_id: str
    owner: str
    target: str
    input_revision: str
    content: tuple[int, ...]


@dataclass(frozen=True)
class Snapshot:
    resource_id: str
    owner: str | None
    target: str
    input_revision: str
    content: tuple[int, ...]
    proof: Proof | None = None

    def reusable(self, owner, target):
        revision, expected = INPUTS[target]
        return (
            self.owner == owner
            and self.target == target
            and self.input_revision == revision
            and self.content == expected
            and self.proof == Proof(self.resource_id, owner, target, revision, expected)
        )


@dataclass
class Job:
    name: str
    target: str
    status: str = "queued"
    wait: int | None = None
    finished: int | None = None
    operations: Counter = field(default_factory=Counter)
    repeats: Counter = field(default_factory=Counter)


class Model:
    def __init__(self, coordination, fault="none", *, lock_recoverable=True):
        if coordination not in ("global", "local"):
            raise ValueError(coordination)
        if fault not in ("none", "after_snapshot", "after_proof", "unknown_owner"):
            raise ValueError(fault)
        self.coordination = coordination
        self.fault = fault
        self.lock_recoverable = lock_recoverable
        self.t = 0
        self.sequence = count()
        self.pending = []
        self.jobs = {name: Job(name, target) for name, target in WORKLOAD.items()}
        self.locks = {}
        self.stale = set()
        self.waiters = {}
        self.drafts = {}
        self.states = {}
        self.publications = Counter()
        self.instances = {}
        self.trace = []
        self.outage_started = None
        self.outage_ended = None
        self.recovered_state_at = None
        self.obstacle = ""

    def log(self, event, job, **details):
        self.trace.append({
            "t": self.t, "event": event, "job": job.name, "state_id": job.target,
            "status": job.status, "details": details,
            "locks": dict(self.locks), "stale_locks": sorted(self.stale),
            "drafts": {key: {"id": value.resource_id, "owner": value.owner,
                             "proof": value.proof is not None}
                       for key, value in self.drafts.items()},
            "states": {key: value.resource_id for key, value in self.states.items()},
            "state_contents": {key: list(value.content) for key, value in self.states.items()},
            "instances": {key: value["uid"] for key, value in self.instances.items()},
        })

    def schedule(self, delay, worker):
        heapq.heappush(self.pending, (self.t + delay, next(self.sequence), worker))

    def drain(self):
        while self.pending:
            self.t, _, worker = heapq.heappop(self.pending)
            delay = next(worker, None)
            if delay is not None:
                self.schedule(delay, worker)

    def lock_key(self, job):
        return "all" if self.coordination == "global" else job.target

    def dispatch(self, key):
        queue = self.waiters[key]
        if key in self.locks or not queue:
            return
        job = queue.popleft()
        self.locks[key] = job.name
        job.wait = self.t  # All submissions occur at t=0.
        job.status = "running"
        self.log("lock_acquired", job, key=key, waited=job.wait)
        self.schedule(0, self.prepare(job))

    def operation(self, job, operation):
        repeated = operation in PREPARATION and job.operations[operation] > 0
        job.operations[operation] += 1
        if repeated:
            job.repeats[operation] += 1
        self.log("operation_start", job, operation=operation, repeated=repeated)
        yield DURATION[operation]
        self.log("operation_end", job, operation=operation)

    def run(self):
        for job in self.jobs.values():
            key = self.lock_key(job)
            self.waiters.setdefault(key, deque()).append(job)
            self.log("submitted", job, key=key)
        for key in self.waiters:
            self.dispatch(key)
        for queue in self.waiters.values():
            for job in queue:
                self.log("lock_wait", job, key=self.lock_key(job))
        self.drain()
        for job in self.jobs.values():
            if job.wait is None:
                self.log("still_waiting", job, key=self.lock_key(job), observed_until=self.t)
        return self

    def prepare(self, job):
        yield from self.operation(job, "lookup")
        if job.target in self.states:
            self.log("cache_hit", job)
            yield from self.finish(job)
        else:
            self.log("cache_miss", job)
            yield from self.build(job, initial=True)

    def build(self, job, *, initial=False):
        revision, content = INPUTS[job.target]
        yield from self.operation(job, "transform")
        yield from self.operation(job, "snapshot")
        draft = Snapshot(f"{job.name}:{job.operations['snapshot']}", job.name,
                         job.target, revision, content)
        self.drafts[job.target] = draft
        self.log("snapshot_saved", job, resource=draft.resource_id)
        can_fail = initial and job.name == "A"
        if can_fail and self.fault in ("after_snapshot", "unknown_owner"):
            if self.fault == "unknown_owner":
                self.drafts[job.target] = replace(draft, owner=None)
            self.interrupt(job)
            return
        yield from self.operation(job, "prove")
        self.drafts[job.target] = replace(
            draft, proof=Proof(draft.resource_id, job.name, job.target, revision, content))
        self.log("proof_saved", job, resource=draft.resource_id)
        if can_fail and self.fault == "after_proof":
            self.interrupt(job)
            return
        yield from self.publish(job)

    def interrupt(self, job):
        self.outage_started = self.t
        job.status = "interrupted"
        self.stale.add(self.lock_key(job))
        self.log("interrupted", job)
        self.schedule(OUTAGE, self.recover(job))

    def reconcile(self, job):
        yield from self.operation(job, "reconcile")
        if job.target in self.states:
            self.log("published_preserved", job)
            return "published"

        key = self.lock_key(job)
        draft = self.drafts[job.target]
        if not self.lock_recoverable or key not in self.stale or self.locks.get(key) != job.name:
            self.obstacle = "lock_authority_unavailable"
        elif draft.owner != job.name or draft.target != job.target:
            self.obstacle = "resource_authority_unavailable"
        if self.obstacle:
            job.status = "recovery_required"
            self.log("recovery_blocked", job, reason=self.obstacle)
            return "blocked"

        self.stale.remove(key)
        self.log("lock_recovered", job, key=key)
        if draft.reusable(job.name, job.target):
            self.log("snapshot_reused", job, resource=draft.resource_id)
            return "reuse"
        yield from self.operation(job, "discard")
        draft = self.owned_draft(job)
        del self.drafts[job.target]
        self.log("snapshot_discarded", job, resource=draft.resource_id, owner=draft.owner)
        return "rebuild"

    def recover(self, job):
        self.outage_ended = self.t
        job.status = "recovering"
        self.log("outage_ended", job)
        decision = yield from self.reconcile(job)
        if decision == "rebuild":
            yield from self.build(job)
        elif decision == "reuse":
            yield from self.publish(job)

    def owned_draft(self, job):
        draft = self.drafts[job.target]
        if draft.owner != job.name or draft.target != job.target:
            raise RuntimeError("draft authority mismatch")
        if self.locks.get(self.lock_key(job)) != job.name:
            raise RuntimeError("job has no lock authority")
        return draft

    def publish(self, job):
        yield from self.operation(job, "publish")
        if job.target in self.states or not self.drafts[job.target].reusable(job.name, job.target):
            raise RuntimeError("conflicting or unverified publication")
        draft = self.owned_draft(job)
        del self.drafts[job.target]
        self.states[job.target] = replace(draft, owner="catalog")
        self.publications[job.target] += 1
        self.log("state_published", job, resource=draft.resource_id,
                 previous_owner=draft.owner, owner="catalog")
        if job.status == "recovering":
            self.recovered_state_at = self.t
        yield from self.finish(job)

    def finish(self, job):
        state = self.states[job.target]
        key = self.lock_key(job)
        if self.locks.get(key) != job.name or key in self.stale:
            raise RuntimeError("invalid release")
        del self.locks[key]
        self.log("lock_released", job, key=key)
        self.dispatch(key)
        yield from self.operation(job, "clone")
        instance = {"uid": f"instance-{job.name}", "owner": job.name,
                    "state_id": job.target, "content": list(state.content)}
        self.instances[job.name] = instance
        self.log("instance_created", job, instance=instance["uid"], owner=instance["owner"])
        instance["content"].append(42)
        self.log("instance_probe", job, instance_content=list(instance["content"]),
                 state_content=list(state.content))
        job.status = "succeeded"
        job.finished = self.t
        self.log("job_finished", job)

    def metrics(self):
        row = {"scenario": self.fault, "coordination": self.coordination}
        for job in self.jobs.values():
            row[f"wait_{job.name}"] = job.wait
            row[f"active_{job.name}"] = sum(DURATION[op] * times
                                           for op, times in job.operations.items())
            row[f"finished_{job.name}"] = job.finished
            row[f"status_{job.name}"] = job.status
        row["wait_total"] = sum(job.wait or 0 for job in self.jobs.values()) if all(
            job.wait is not None for job in self.jobs.values()) else None
        row["makespan"] = max(job.finished for job in self.jobs.values()) if all(
            job.finished is not None for job in self.jobs.values()) else None
        recovery = self.outage_ended
        row["outage"] = recovery - self.outage_started if recovery is not None else None
        row["recovery_to_publication"] = (self.recovered_state_at - recovery
                                          if self.recovered_state_at is not None else None)
        row["recovery_to_job_finish"] = (self.jobs["A"].finished - recovery
                                         if recovery is not None
                                         and self.jobs["A"].finished is not None else None)
        for op in DURATION:
            row[op] = sum(job.operations[op] for job in self.jobs.values())
            if op in PREPARATION:
                row[f"repeat_{op}"] = sum(job.repeats[op] for job in self.jobs.values())
        row["preparation_operations"] = sum(row[op] for op in PREPARATION)
        row["repeat_operations"] = sum(row[f"repeat_{op}"] for op in PREPARATION)
        row["publications_S1"] = self.publications["S1"]
        row["publications_S2"] = self.publications["S2"]
        row["catalog_rows"] = len(self.states)
        row["remaining_drafts"] = len(self.drafts)
        row["remaining_locks"] = len(self.locks)
        row["instances"] = len(self.instances)
        row["obstacle"] = self.obstacle
        return row


def main(destination):
    destination.mkdir()
    rows = []
    for fault in ("none", "after_snapshot"):
        for coordination in ("global", "local"):
            model = Model(coordination, fault).run()
            (destination / f"trace-{fault}-{coordination}.json").write_text(
                json.dumps(model.trace, indent=2) + "\n", encoding="utf-8")
            rows.append(model.metrics())
    with (destination / "results.tsv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
