import unittest
from gate_decision import group_candidates, reconcile

def pr(number, sha="a" * 40, state="open", base="main"):
    return {"number": number, "sha": sha, "state": state, "base": base}

class GateTests(unittest.TestCase):
    def run_case(self, prs, results, fresh=None, existing=None):
        writes, calls = [], []
        def verify(sha, number):
            calls.append((sha, number))
            return results[number]
        result = reconcile(prs, verify, lambda: fresh if fresh is not None else prs,
                           lambda sha: existing, lambda sha, value: writes.append((sha, value)))
        return result, writes, calls

    def test_shared_sha_any_failure_blocks(self):
        result, writes, calls = self.run_case([pr(1), pr(2)], {1: True, 2: False})
        self.assertEqual(result["a" * 40], "failure")
        self.assertEqual(writes[0][1][1], "failure")
        self.assertEqual([n for _, n in calls], [1, 2])

    def test_shared_sha_all_must_pass(self):
        result, writes, _ = self.run_case([pr(1), pr(2)], {1: True, 2: True})
        self.assertEqual(result["a" * 40], "success")
        self.assertEqual(writes[0][1][1], "success")

    def test_new_association_invalidates_snapshot(self):
        result, writes, _ = self.run_case([pr(1)], {1: True}, [pr(1), pr(2)])
        self.assertEqual(result["a" * 40], "stale")
        self.assertEqual(writes, [])

    def test_moved_head_does_not_stop_other_sha(self):
        result, writes, _ = self.run_case([pr(1), pr(2, "b" * 40)], {1: True, 2: True},
                                           [pr(1, "c" * 40), pr(2, "b" * 40)])
        self.assertEqual(result, {"a" * 40: "stale", "b" * 40: "success"})
        self.assertEqual([sha for sha, _ in writes], ["b" * 40])

    def test_unchanged_check_does_not_write(self):
        existing = ("completed", "success", "Kody Review Gate", "all associated PRs verified")
        _, writes, _ = self.run_case([pr(1)], {1: True}, existing=existing)
        self.assertEqual(writes, [])

    def test_only_open_main_and_no_duplicates(self):
        self.assertEqual(group_candidates([pr(1), pr(1), pr(2, state="closed"), pr(3, base="other")]),
                         {"a" * 40: (1,)})

    def test_verification_error_never_becomes_success(self):
        writes = []
        def broken(sha, number):
            raise RuntimeError("unavailable")
        with self.assertRaises(RuntimeError):
            reconcile([pr(1)], broken, lambda: [pr(1)], lambda sha: None,
                      lambda sha, value: writes.append((sha, value)))
        self.assertEqual(writes, [])

if __name__ == "__main__":
    unittest.main()
