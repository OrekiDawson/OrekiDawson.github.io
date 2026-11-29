#!/usr/bin/env python3
"""Static regression contract for Pages CD idempotency and controlled recovery."""
from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/deploy-approved-web.yml"
TEXT = WORKFLOW.read_text(encoding="utf-8")


class PagesDeployIdempotencyTests(unittest.TestCase):
    def test_same_sha_requires_downloaded_pass_receipt(self):
        self.assertIn('actions/artifacts?per_page=100', TEXT)
        self.assertIn('.web_sha == $sha and .web_ci_run_id == $ci', TEXT)
        self.assertIn('.cd_status == "PASS"', TEXT)
        self.assertIn('.steps.publish == "success"', TEXT)
        self.assertIn('.steps.identity == "success"', TEXT)
        self.assertIn('.steps.browser == "success"', TEXT)
        self.assertIn('.steps.evidence == "success"', TEXT)

    def test_deploy_is_skipped_for_verified_same_sha(self):
        self.assertIn("already_verified: ${{ steps.release_order.outputs.already_verified }}", TEXT)
        self.assertIn("force_redeploy: ${{ steps.release_order.outputs.force_redeploy }}", TEXT)
        self.assertIn("needs.gate.outputs.already_verified != 'true'", TEXT)
        self.assertIn("needs.gate.outputs.force_redeploy == 'true'", TEXT)
        self.assertIn('同 SHA 复用已验证回执，未重复部署', TEXT)

    def test_automatic_same_sha_without_receipt_fails_closed(self):
        self.assertIn('同 SHA 缺少可验证的成功 Pages 交付回执', TEXT)
        self.assertIn("echo '::error::BLOCKED", TEXT)
        self.assertIn('自动投递不重复部署', TEXT)

    def test_controlled_recovery_requires_traceable_failed_run(self):
        self.assertIn('force_redeploy:', TEXT)
        self.assertIn('recovery_pages_run_id:', TEXT)
        self.assertIn('recovery_pages_run_attempt:', TEXT)
        self.assertIn('强制重部署须填写原 Pages run ID 与 attempt', TEXT)
        self.assertIn('.conclusion == "failure"', TEXT)
        self.assertIn('恢复来源不是同 SHA 的成功 Pages 发布', TEXT)

    def test_receipt_records_idempotency_and_recovery(self):
        self.assertIn('idempotency:{reused_verified_receipt:', TEXT)
        self.assertIn('force_redeploy:($force_redeploy == "true")', TEXT)

    def test_workflow_never_has_unconditional_same_sha_exit(self):
        self.assertNotIn('if [[ "$SHA" == "$live_sha" ]]; then exit 0; fi', TEXT)


if __name__ == "__main__":
    unittest.main()
