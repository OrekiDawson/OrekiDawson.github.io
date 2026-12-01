import os
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".github/scripts/kody-review-gate.sh"
GATE = (ROOT / ".github/workflows/kody-review-gate.yml").read_text()
RELAY = (ROOT / ".github/workflows/kody-review-events.yml").read_text()

class GateTests(unittest.TestCase):
    def test_trusted_event_relay_and_global_serialization(self):
        self.assertNotIn("  pull_request_review:\n", GATE)
        self.assertIn("  workflow_run:\n", GATE)
        self.assertIn("group: kody-review-gate\n", GATE)
        self.assertIn("ref: refs/heads/main", GATE)
        self.assertIn("permissions: {}", RELAY)
        self.assertIn("  pull_request_review:\n", RELAY)

    def test_shared_sha_failure_and_unchanged_check(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d)
            gh = path / "gh"
            gh.write_text("""#!/usr/bin/env python3
import json, os, sys
args=sys.argv[1:]
if '/pulls?' in ' '.join(args):
 print(json.dumps([[{'state':'open','base':{'ref':'main'},'head':{'sha':'a'*40},'number':1},{'state':'open','base':{'ref':'main'},'head':{'sha':'a'*40},'number':2}]]))
elif '/commits/' in ' '.join(args):
 print(json.dumps([{'check_runs':[]}]))
elif '-X' in args:
 with open(os.environ['CALLS'],'a') as f: f.write(' '.join(args)+'\\n')
 print('{}')
else: sys.exit(1)
""")
            gh.chmod(0o755)
            checker = path / "checker"
            checker.write_text('exit "$(( $2 == 2 ))"\n')
            env = os.environ | {"PATH": d + ":" + os.environ["PATH"], "CALLS": str(path / "calls"),
                                "GITHUB_REPOSITORY": "owner/repo"}
            subprocess.run(["bash", str(SCRIPT), str(checker)], env=env, check=True)
            calls = (path / "calls").read_text()
            self.assertIn("conclusion=failure", calls)
            self.assertNotIn("conclusion=success", calls)

if __name__ == "__main__":
    unittest.main()
