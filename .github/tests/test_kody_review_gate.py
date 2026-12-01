#!/usr/bin/env python3
"""Static contract for the shared Kody Gate caller."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / "workflows" / "kody-review-gate.yml"
TEXT = WORKFLOW.read_text(encoding="utf-8")
WEB_SHA = "b9da020ebb0c0af484fdb7411d3eab87c7551066"
SCRIPT_SHA256 = "f29ceb9761ecf88edb965f55b80fe8c8b88d39c330084a5a97f0ec136134413f"


class KodyReviewGateContractTests(unittest.TestCase):
    def test_uses_only_hosted_runner(self):
        self.assertIn("runs-on: ubuntu-latest", TEXT)
        self.assertNotRegex(TEXT, r"(?m)^\s*runs-on:\s*self-hosted\b")
        self.assertNotIn("avd", TEXT.lower())

    def test_never_executes_pull_request_code(self):
        self.assertNotIn("actions/checkout", TEXT)
        self.assertNotIn("${{ secrets.", TEXT)
        self.assertNotIn("github.event.pull_request.head.repo", TEXT)
        self.assertNotIn("github.event.pull_request.head.ref", TEXT)
        # The implementation checks out nothing and reads all state through APIs.
        self.assertNotRegex(TEXT, r"(?m)^\s*-\s+name:.*checkout", re.IGNORECASE)

    def test_shared_checker_is_immutable_and_checksum_verified(self):
        self.assertIn(f"WEB_SHA: {WEB_SHA}", TEXT)
        self.assertIn(f"WEB_SCRIPT_SHA256: {SCRIPT_SHA256}", TEXT)
        self.assertIn("scripts/check_kody_review.sh?ref=$WEB_SHA", TEXT)
        self.assertIn('sha256sum --check --status', TEXT)
        self.assertIn('wc -c < "$checker"', TEXT)

    def test_official_receipt_and_head_are_required_by_shared_checker(self):
        self.assertIn("github.event.check_run.app.id == 413034", TEXT)
        self.assertIn("github.event.check_run.name == 'Kody Code Review'", TEXT)
        self.assertIn('"$checker" "$sha" "$number"', TEXT)
        self.assertIn("result=failure", TEXT)
        self.assertIn("result=success", TEXT)
        self.assertIn('[[ "$current" == "$sha" ]]', TEXT)

    def test_contract_is_run_by_integrity_ci(self):
        ci = (WORKFLOW.parent / "site-integrity.yml").read_text(encoding="utf-8")
        self.assertIn("test_kody_review_gate.py", ci)

    def test_gate_name_and_permissions_are_exact(self):
        self.assertIn("checks: write", TEXT)
        self.assertIn("contents: read", TEXT)
        self.assertIn("issues: read", TEXT)
        self.assertIn("pull-requests: read", TEXT)
        self.assertNotIn("contents: write", TEXT)
        self.assertNotIn("id-token: write", TEXT)
        self.assertEqual(TEXT.count("name='Kody Review Gate'"), 1)
        self.assertEqual(TEXT.count("name: 核验 Kody 审查"), 1)

    def test_no_paid_trigger_or_environment_mutation(self):
        lowered = TEXT.lower()
        for forbidden in ("@kody start-review", "kody-trigger", "environment:",
                          "git push", "gh pr create", "gh pr merge", "gh release"):
            self.assertNotIn(forbidden, lowered)

    def test_duplicate_workflow_triggers_are_rejected(self):
        for field in ("pr_number", "check_run_id", "inputs."):
            self.assertNotIn(field, TEXT)

    def test_trusted_events_are_bounded(self):
        for event in ("pull_request_target", "check_run", "issue_comment",
                      "pull_request_review", "pull_request_review_comment",
                      "schedule", "workflow_dispatch"):
            self.assertIn(f"{event}:", TEXT)
        self.assertIn("author_association == 'OWNER'", TEXT)
        self.assertIn("github.event.comment.user.login == 'kody-ai[bot]'", TEXT)


if __name__ == "__main__":
    unittest.main()
