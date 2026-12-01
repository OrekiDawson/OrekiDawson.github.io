"""GitHub API adapter for Gate prototype; --dry-run cannot write checks."""
import json
import os
import subprocess
import sys
from gate_decision import reconcile

REPO = os.environ["GITHUB_REPOSITORY"]
CHECKER = os.environ["CHECKER_PATH"]

def gh(*args):
    result = subprocess.run(["gh", "api", *args], text=True, capture_output=True, check=True)
    return json.loads(result.stdout)

def candidates():
    pages = gh("--paginate", "--slurp", f"repos/{REPO}/pulls?state=open&base=main&per_page=100")
    return [{"number": p["number"], "sha": p["head"]["sha"], "base": p["base"]["ref"],
             "state": p["state"]} for page in pages for p in page]

def verify(sha, number):
    run = subprocess.run(["bash", CHECKER, sha, str(number)], text=True, capture_output=True)
    return run.returncode == 0

def current_check(sha):
    data = gh(f"repos/{REPO}/commits/{sha}/check-runs?check_name=Kody%20Review%20Gate&per_page=100")
    checks = [c for c in data["check_runs"] if c["name"] == "Kody Review Gate"
              and c["app"]["slug"] == "github-actions"]
    if not checks:
        return None
    check = max(checks, key=lambda c: c["id"])
    return (check["status"], check["conclusion"], check["output"]["title"], check["output"]["summary"])

def main():
    if sys.argv[1:] != ["--dry-run"]:
        raise SystemExit("read-only integration prototype: --dry-run required")
    intended = []
    outcomes = reconcile(candidates(), verify, candidates, current_check,
                         lambda sha, desired: intended.append({"sha": sha, "desired": desired}))
    print(json.dumps({"outcomes": outcomes, "intended": intended}, ensure_ascii=False))

if __name__ == "__main__":
    main()
