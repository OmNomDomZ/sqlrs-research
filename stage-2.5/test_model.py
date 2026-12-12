from collections import Counter
from dataclasses import replace
import unittest

from model import Model, Proof, Snapshot


class CoordinationTest(unittest.TestCase):
    def test_wait_and_completion(self):
        cases = {
            ("global", "none"): ((0, 10, 11), (12, 13, 23), 21, 23),
            ("local", "none"): ((0, 10, 0), (12, 13, 12), 10, 13),
            ("global", "after_snapshot"): ((0, 24, 25), (26, 27, 37), 49, 37),
            ("local", "after_snapshot"): ((0, 24, 0), (26, 27, 12), 24, 27),
        }
        for (coordination, fault), expected in cases.items():
            with self.subTest(coordination=coordination, fault=fault):
                model = Model(coordination, fault).run()
                row = model.metrics()
                actual = (tuple(row[f"wait_{j}"] for j in "ABC"),
                          tuple(row[f"finished_{j}"] for j in "ABC"),
                          row["wait_total"], row["makespan"])
                self.assertEqual(actual, expected)
                for job in "ABC":
                    outage = 4 if fault == "after_snapshot" and job == "A" else 0
                    self.assertEqual(row[f"finished_{job}"],
                                     row[f"wait_{job}"] + row[f"active_{job}"] + outage)

    def test_both_policies_do_equal_work(self):
        for fault, expected in (("none", (8, 0, None, None)), ("after_snapshot", (10, 2, 12, 14))):
            for coordination in ("global", "local"):
                with self.subTest(fault=fault, coordination=coordination):
                    row = Model(coordination, fault).run().metrics()
                    keys = ("preparation_operations", "repeat_operations",
                            "recovery_to_publication", "recovery_to_job_finish")
                    self.assertEqual(tuple(row[key] for key in keys), expected)
                    self.assertEqual(row["repeat_transform"], int(fault != "none"))
                    self.assertEqual(row["repeat_snapshot"], int(fault != "none"))
                    self.assertEqual(row["repeat_publish"], 0)

    def test_unpublished_is_not_returned_and_each_target_is_published_once(self):
        for coordination in ("global", "local"):
            with self.subTest(coordination=coordination):
                model = Model(coordination, "after_snapshot").run()
                crash = next(row for row in model.trace if row["event"] == "interrupted")
                self.assertEqual(crash["drafts"]["S1"], {"id": "A:1", "owner": "A", "proof": False})
                self.assertNotIn("S1", crash["states"])
                for row in model.trace:
                    if row["event"] in ("instance_created", "cache_hit", "job_finished"):
                        self.assertIn(row["state_id"], row["states"])
                self.assertEqual(model.publications, Counter(S1=1, S2=1))
                self.assertEqual(model.states["S1"].resource_id, "A:2")
                self.assertEqual(model.states["S2"].resource_id, "C:1")
                discarded = next(row for row in model.trace if row["event"] == "snapshot_discarded")
                self.assertEqual(discarded["details"], {"resource": "A:1", "owner": "A"})
                publish = next(row for row in model.trace if row["event"] == "state_published"
                               and row["state_id"] == "S1")
                self.assertEqual(publish["details"],
                                 {"resource": "A:2", "previous_owner": "A", "owner": "catalog"})
                if coordination == "local":
                    c_published = next(index for index, row in enumerate(model.trace)
                                       if row["event"] == "state_published" and row["state_id"] == "S2")
                    for row in model.trace[c_published:]:
                        self.assertEqual(row["states"]["S2"], "C:1")
                        self.assertEqual(row["state_contents"]["S2"], [2])
                self.assertFalse(model.locks)
                self.assertFalse(model.drafts)
                self.assertTrue(all(j.status == "succeeded" for j in model.jobs.values()))

    def test_writes_in_instances_do_not_change_state_or_other_instances(self):
        model = Model("local", "after_snapshot").run()
        model.instances["A"]["content"].append(99)
        self.assertEqual(model.instances["B"]["content"], [1, 42])
        self.assertEqual(model.instances["C"]["content"], [2, 42])
        self.assertEqual(model.states["S1"].content, (1,))
        self.assertEqual(model.states["S2"].content, (2,))

    def test_reconciliation_of_published_state_is_read_only(self):
        model = Model("local", "after_snapshot").run()
        published = dict(model.states)
        instances = dict(model.instances)
        operations = model.publications.copy()
        for _ in range(2):
            model.schedule(0, model.reconcile(model.jobs["A"]))
            model.drain()
        self.assertEqual(model.states, published)
        self.assertEqual(model.publications, operations)
        self.assertEqual(model.instances, instances)
        self.assertEqual(sum(row["event"] == "published_preserved" for row in model.trace), 2)

    def test_owned_proven_snapshot_can_be_resumed(self):
        for coordination in ("global", "local"):
            with self.subTest(coordination=coordination):
                model = Model(coordination, "after_proof").run()
                self.assertEqual(model.states["S1"].resource_id, "A:1")
                self.assertEqual(model.metrics()["repeat_operations"], 0)
                self.assertEqual(model.metrics()["discard"], 0)
                self.assertEqual(model.metrics()["recovery_to_publication"], 3)
                self.assertEqual(model.jobs["A"].status, "succeeded")

    def test_proof_must_bind_owner_target_input_resource_and_bytes(self):
        snapshot = Snapshot("A:1", "A", "S1", "revision-1", (1,),
                            Proof("A:1", "A", "S1", "revision-1", (1,)))
        self.assertTrue(snapshot.reusable("A", "S1"))
        for changes in ({"resource_id": "different"}, {"owner": "B"}, {"target": "S2"},
                        {"input_revision": "different"}, {"content": (9,)}, {"proof": None}):
            with self.subTest(changes=changes):
                self.assertFalse(replace(snapshot, **changes).reusable("A", "S1"))

    def test_unknown_owner_or_unrecoverable_lock_blocks_safe_progress(self):
        for coordination in ("global", "local"):
            for fault, lock, reason in (
                ("unknown_owner", True, "resource_authority_unavailable"),
                ("after_snapshot", False, "lock_authority_unavailable"),
            ):
                with self.subTest(coordination=coordination, fault=fault):
                    model = Model(coordination, fault, lock_recoverable=lock).run()
                    self.assertEqual(model.metrics()["obstacle"], reason)
                    self.assertEqual(model.jobs["A"].status, "recovery_required")
                    self.assertEqual(model.jobs["B"].status, "queued")
                    self.assertEqual(model.jobs["C"].status,
                                     "queued" if coordination == "global" else "succeeded")
                    self.assertIsNone(model.metrics()["makespan"])
                    self.assertEqual(model.drafts["S1"].resource_id, "A:1")
                    self.assertEqual(model.publications["S1"], 0)
                    self.assertEqual(model.metrics()["discard"], 0)
                    self.assertTrue(model.stale)

    def test_saved_trace_is_deterministic_and_time_ordered(self):
        first = Model("local", "after_snapshot").run().trace
        self.assertEqual(first, Model("local", "after_snapshot").run().trace)
        times = [row["t"] for row in first]
        self.assertEqual(times, sorted(times))


if __name__ == "__main__":
    unittest.main()
