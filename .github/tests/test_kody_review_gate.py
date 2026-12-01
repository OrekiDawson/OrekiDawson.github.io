import os
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".github/scripts/kody-review-gate.sh"
GATE = (ROOT / ".github/workflows/kody-review-gate.yml").read_text()
RELAY = (ROOT / ".github/workflows/kody-review-events.yml").read_text()

GH = """#!/usr/bin/env python3
import json, os, sys
args=sys.argv[1:]
case=os.environ['CASE']
count_file=os.environ['COUNT']
def pr(n,sha):
 return {'state':'open','base':{'ref':'main'},'head':{'sha':sha*40},'number':n}
if '/pulls?' in ' '.join(args):
 try: count=int(open(count_file).read())+1
 except FileNotFoundError: count=1
 open(count_file,'w').write(str(count))
 if case=='changed':
  records=[pr(1,'a' if count==1 else 'c'),pr(2,'b')]
 elif case=='added' and count>1: records=[pr(1,'a'),pr(2,'a'),pr(3,'a')]
 elif case=='orphan': records=[pr(2,'b')]
 else: records=[pr(1,'a'),pr(2,'a')]
 print(json.dumps([records]))
elif '/commits/' in ' '.join(args):
 checks=[]
 if case=='unchanged':
  checks=[{'id':123,'app':{'slug':'github-actions'},'name':'Kody Review Gate','status':'completed','conclusion':'success','output':{'title':'Kody Review Gate','summary':'所有关联 PR 的官方审查与线程已核验'}}]
 print(json.dumps([{'check_runs':checks}]))
elif '-X' in args:
 with open(os.environ['CALLS'],'a') as f: f.write(' '.join(args)+'\\n')
 if case=='write_failure': sys.exit(1)
 print('{}')
else: sys.exit(1)
"""

class GateTests(unittest.TestCase):
    def run_case(self, case):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d)
            gh = path / "gh"
            gh.write_text(GH)
            gh.chmod(0o755)
            checker = path / "checker"
            checker.write_text('if [[ "$CASE" == mixed && "$2" == 2 ]]; then exit 1; fi\nexit 0\n')
            env = os.environ | {"PATH": d + ":" + os.environ["PATH"], "CALLS": str(path / "calls"),
                                "COUNT": str(path / "count"), "CASE": case, "GITHUB_REPOSITORY": "owner/repo"}
            if case == "orphan":
                env["EVENT_BEFORE"] = "a" * 40
            result = subprocess.run(["bash", str(SCRIPT), str(checker)], env=env, capture_output=True, text=True)
            calls = (path / "calls").read_text() if (path / "calls").exists() else ""
            return result, calls

    def test_trusted_event_relay_and_global_serialization(self):
        self.assertNotIn("  pull_request_review:\n", GATE)
        self.assertIn("  workflow_run:\n", GATE)
        self.assertIn("group: kody-review-gate\n", GATE)
        self.assertIn("ref: refs/heads/main", GATE)
        self.assertIn("permissions: {}", RELAY)
        self.assertIn("  pull_request_review:\n", RELAY)

    def test_shared_sha_any_failure_blocks(self):
        result, calls = self.run_case("mixed")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("conclusion=failure", calls)
        self.assertNotIn("conclusion=success", calls)

    def test_shared_sha_all_pass(self):
        result, calls = self.run_case("success")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls.count("conclusion=success"), 1)

    def test_unchanged_check_is_not_updated(self):
        result, calls = self.run_case("unchanged")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, "")

    def test_changed_head_does_not_stop_other_sha(self):
        result, calls = self.run_case("changed")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("head_sha=" + "a" * 40, calls)
        self.assertIn("conclusion=failure", calls)
        self.assertIn("head_sha=" + "b" * 40, calls)
        self.assertIn("conclusion=success", calls)

    def test_old_sha_with_no_remaining_pr_is_invalidated(self):
        result, calls = self.run_case("orphan")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("head_sha=" + "a" * 40, calls)
        self.assertIn("conclusion=failure", calls)
        self.assertIn("head_sha=" + "b" * 40, calls)

    def test_new_same_sha_pr_forces_failure(self):
        result, calls = self.run_case("added")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("conclusion=failure", calls)
        self.assertNotIn("conclusion=success", calls)

    def test_check_write_failure_fails_job(self):
        result, calls = self.run_case("write_failure")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("conclusion=success", calls)

if __name__ == "__main__":
    unittest.main()
