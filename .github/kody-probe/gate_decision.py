"""Gate decision logic; official verification and I/O are injected by caller."""
from collections import defaultdict

def group_candidates(prs):
    groups = defaultdict(set)
    for pr in prs:
        if pr["state"] == "open" and pr["base"] == "main":
            groups[pr["sha"]].add(pr["number"])
    return {sha: tuple(sorted(nums)) for sha, nums in groups.items()}

def reconcile(prs, verify, refresh, current_check, write):
    """Caller must serialize all entry points and process subsequent events."""
    outcomes = {}
    for sha, numbers in group_candidates(prs).items():
        try:
            results = [(n, verify(sha, n)) for n in numbers]
            fresh = group_candidates(refresh()).get(sha)
            if fresh != numbers:
                conclusion, summary = "failure", "PR association changed during verification"
            else:
                failed = tuple(n for n, ok in results if not ok)
                conclusion = "failure" if failed else "success"
                summary = "blocked PRs: " + ", ".join(map(str, failed)) if failed else "all associated PRs verified"
        except Exception:
            conclusion, summary = "failure", "verification or association read failed"
        desired = ("completed", conclusion, "Kody Review Gate", summary)
        if current_check(sha) != desired:
            write(sha, desired)
        outcomes[sha] = conclusion
    return outcomes
