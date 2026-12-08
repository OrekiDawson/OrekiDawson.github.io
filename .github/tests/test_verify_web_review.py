import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/verify_web_review.py"
spec = importlib.util.spec_from_file_location("verify_web_review", SCRIPT)
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)


class VerifyWebReviewTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.git("init", "-q")
        (self.root / "game.txt").write_text("game", encoding="utf-8")
        self.git("add", "game.txt")
        self.git("commit", "-qm", "candidate")
        self.sha = self.git("rev-parse", "HEAD")
        self.tree = self.git("rev-parse", "HEAD^{tree}")
        self.reviewed_sha = "a" * 40
        self.pull = {"number": 7, "merged_at": "2026-12-01T00:00:00Z", "merge_commit_sha": self.sha,
                     "base": {"ref": "main", "repo": {"full_name": review.REPOSITORY}},
                     "head": {"sha": self.reviewed_sha}}
        self.commit = {"sha": self.reviewed_sha, "commit": {"tree": {"sha": self.tree}}}
        self.check = {"id": 55, "name": "Kody Review Gate", "head_sha": self.reviewed_sha,
                      "app": {"id": 15368}, "status": "completed", "conclusion": "success"}
        self.checks = [self.check]
        self.official = {"id": 30, "name": "Kody Code Review", "head_sha": self.reviewed_sha,
                         "app": {"id": 413034, "slug": "kody-ai"}, "status": "completed",
                         "conclusion": "success", "pull_requests": [], "output": {}}
        self.official_checks = [self.official]
        self.annotations = []
        self.files = [{"filename": "AGENTS.md", "status": "modified"}]
        self.comments = []
        self.threads = [{"data": {"repository": {"pullRequest": {
            "headRefOid": self.reviewed_sha, "reviewDecision": None,
            "reviewThreads": {"nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}},
        }}}}]

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Fixture",
                               "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false", *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    def api(self, endpoint, paginate=False):
        if "/pulls?" in endpoint:
            return [[self.pull]]
        if "/files?" in endpoint:
            return [self.files]
        if "/comments?" in endpoint:
            return [self.comments]
        if "/annotations?" in endpoint:
            return [self.annotations]
        if "Kody%20Code%20Review" in endpoint:
            return [{"check_runs": self.official_checks}]
        if "/check-runs?" in endpoint:
            return [{"check_runs": self.checks}]
        if endpoint.endswith(self.reviewed_sha):
            return self.commit
        raise AssertionError(endpoint)

    def invoke(self):
        with patch.object(review, "api", side_effect=self.api), \
             patch.object(review, "review_threads", return_value=self.threads):
            return review.verify(self.root, self.sha)

    def test_exact_reviewed_tree_and_successful_gate(self):
        self.assertEqual(self.invoke(), {"pull_request": 7, "reviewed_sha": self.reviewed_sha, "check_id": 55,
                                         "official_check_id": 30})

    def test_different_reviewed_tree_is_blocked(self):
        self.commit["commit"]["tree"]["sha"] = "b" * 40
        with self.assertRaisesRegex(ValueError, "内容与受审"):
            self.invoke()

    def test_absent_wrong_app_and_failed_or_pending_latest_gate_are_blocked(self):
        self.checks = []
        with self.assertRaisesRegex(ValueError, "缺少.*门禁|缺少.*Gate"):
            self.invoke()
        self.checks = [{**self.check, "app": {"id": 1}}]
        with self.assertRaisesRegex(ValueError, "缺少.*Gate"):
            self.invoke()
        for status, conclusion in (("completed", "failure"), ("in_progress", None)):
            self.checks = [self.check, {**self.check, "id": 56, "status": status, "conclusion": conclusion}]
            with self.subTest(status=status):
                with self.assertRaisesRegex(ValueError, "最新.*未通过"):
                    self.invoke()

    def test_unmerged_or_ambiguous_candidate_is_blocked(self):
        self.pull["merged_at"] = None
        with self.assertRaisesRegex(ValueError, "唯一关联"):
            self.invoke()
        self.pull["merged_at"] = "2026-12-01T00:00:00Z"
        with patch.object(review, "api", side_effect=lambda endpoint, paginate=False:
                          [[self.pull, self.pull]] if "/pulls?" in endpoint else self.api(endpoint, paginate)):
            with self.assertRaisesRegex(ValueError, "唯一关联"):
                review.verify(self.root, self.sha)

    def test_official_review_requires_success_and_no_blocking_annotations(self):
        self.official_checks = []
        with self.assertRaisesRegex(ValueError, "官方 Kody 回执"):
            self.invoke()
        self.official_checks = [{**self.official, "id": 31, "status": "in_progress", "conclusion": None}]
        with self.assertRaisesRegex(ValueError, "尚未完成"):
            self.invoke()
        self.official_checks = [self.official, {**self.official, "id": 31, "conclusion": "failure"}]
        with self.assertRaisesRegex(ValueError, "审查未通过"):
            self.invoke()
        self.official_checks = [self.official]
        self.annotations = [{"annotation_level": "failure"}]
        with self.assertRaisesRegex(ValueError, "阻断注释"):
            self.invoke()

    def test_only_official_pure_agents_skip_is_allowed(self):
        self.official_checks = [{**self.official, "conclusion": "skipped", "output": {
            "title": "Code Review Skipped", "summary": "All Files Ignored — x (Ignored: AGENTS.md)"}}]
        self.assertEqual(self.invoke()["official_check_id"], 30)
        self.files.append({"filename": "docs/readme.md", "status": "modified"})
        with self.assertRaisesRegex(ValueError, "纯规则文件例外"):
            self.invoke()

    def test_no_change_skip_does_not_hide_existing_official_success(self):
        skip = {**self.official, "id": 31, "conclusion": "skipped", "output": {
            "title": "Code Review Skipped", "summary": "No changed files in this pull request."}}
        self.official_checks = [self.official, skip]
        self.assertEqual(self.invoke()["official_check_id"], 30)
        self.official_checks = [skip]
        with self.assertRaisesRegex(ValueError, "纯规则文件例外"):
            self.invoke()

    def test_official_check_cannot_be_associated_with_another_pr(self):
        self.official["pull_requests"] = [{"number": 8, "head": {"sha": self.reviewed_sha},
                                            "base": {"ref": "main"}}]
        with self.assertRaisesRegex(ValueError, "PR 不一致"):
            self.invoke()

    def test_unresolved_threads_and_unattributed_findings_are_blocked(self):
        current = self.threads[0]["data"]["repository"]["pullRequest"]
        current["reviewThreads"]["nodes"] = [{"isResolved": False}]
        with self.assertRaisesRegex(ValueError, "未解决线程"):
            self.invoke()
        current["reviewThreads"]["nodes"] = [{"isResolved": True}]
        self.comments = [{"id": 12, "user": {"login": "kody-ai[bot]"},
                          "body": "![high](severity_level-high-x)\n发现问题"}]
        with self.assertRaisesRegex(ValueError, "未处置"):
            self.invoke()
        self.comments.append({"author_association": "OWNER",
                              "body": f"Kody disposition 12 {self.reviewed_sha}\n已修复"})
        self.assertEqual(self.invoke()["official_check_id"], 30)

    def test_incomplete_thread_pagination_and_changed_head_are_blocked(self):
        current = self.threads[0]["data"]["repository"]["pullRequest"]
        current["reviewThreads"]["pageInfo"]["hasNextPage"] = True
        with self.assertRaisesRegex(ValueError, "线程"):
            self.invoke()
        current["reviewThreads"]["pageInfo"]["hasNextPage"] = False
        current["headRefOid"] = "b" * 40
        with self.assertRaisesRegex(ValueError, "HEAD 已变化"):
            self.invoke()

    def test_invalid_checkout_and_api_failure_are_blocked(self):
        with self.assertRaisesRegex(ValueError, "检出"):
            review.verify(self.root, "b" * 40)
        with patch.object(review, "api", side_effect=subprocess.CalledProcessError(1, "gh")):
            with self.assertRaises(subprocess.CalledProcessError):
                review.verify(self.root, self.sha)


if __name__ == "__main__":
    unittest.main()
