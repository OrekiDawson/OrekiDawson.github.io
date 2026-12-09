#!/usr/bin/env python3
"""Static regression contract for Pages CD idempotency and controlled recovery."""
from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/deploy-approved-web.yml"
TEXT = WORKFLOW.read_text(encoding="utf-8")


class PagesDeployIdempotencyTests(unittest.TestCase):
    def test_live_identity_binds_exact_pages_attempt(self):
        for field in ("pages_run_id", "pages_run_attempt", "site_manifest_sha256"):
            self.assertIn(field, TEXT)
        self.assertIn('/attempts/$live_attempt', TEXT)
        self.assertIn('actions/runs/$live_run/artifacts?per_page=100', TEXT)
        self.assertIn('pages-delivery-receipt-$live_attempt', TEXT)
        self.assertNotIn('pages-delivery-receipt-1&per_page=100', TEXT)
        self.assertNotIn('display_title == ("Web release " + $sha)', TEXT)
        self.assertIn('(.event == "workflow_dispatch" or .event == "repository_dispatch")', TEXT)

    def test_new_sha_can_replace_legacy_online_identity(self):
        compare_index = TEXT.index('if [[ "$SHA" != "$live_sha" ]]')
        require_attempt_index = TEXT.index('(.pages_run_attempt | tostring | test(')
        self.assertLess(compare_index, require_attempt_index)
        self.assertIn('线上身份缺少可绑定的部署 run/attempt', TEXT)

    def test_receipt_must_match_live_identity(self):
        receipt_filter = TEXT.split('--arg site "$live_site" \'\n', 1)[1].split("\n          '", 1)[0]
        arguments = ["--arg", "sha", "source", "--arg", "ci", "12",
                     "--arg", "run", "34", "--arg", "attempt", "2",
                     "--arg", "site", "manifest", "--arg", "live_version", "1.2.3"]
        receipt = {"web_sha": "source", "web_ci_run_id": "12", "pages_run_id": "34",
                   "pages_run_attempt": "2", "site_manifest_sha256": "manifest"}
        for attempt, version, expected in [("2", "1.2.3", 0), (2, "1.2.3", 0), ("3", "1.2.3", 1), ("2", "1.2.4", 1)]:
            with self.subTest(attempt=attempt, version=version):
                result = subprocess.run(
                    ["jq", "-e", *arguments, receipt_filter],
                    input=json.dumps({**receipt, "pages_run_attempt": attempt, "version": version}),
                    text=True, capture_output=True, check=False,
                )
                self.assertEqual(result.returncode, expected, result.stderr)
        self.assertIn('线上 deployment.json 与精确 Pages 回执不一致', TEXT)

    def test_success_receipt_reuses_without_deploy(self):
        self.assertIn('already_verified=true', TEXT)
        self.assertIn("needs.gate.outputs.already_verified != 'true'", TEXT)
        self.assertIn('同 SHA 的线上成功部署可复用', TEXT)
        self.assertIn('同 SHA 复用已验证回执，未重复部署', TEXT)
        self.assertIn('.version // ""', TEXT)

    def test_failure_receipt_permits_only_explicit_controlled_recovery(self):
        self.assertIn('force_redeploy:', TEXT)
        self.assertIn('.cd_status == "FAIL"', TEXT)
        self.assertIn('线上部署失败，须手工 force_redeploy 恢复', TEXT)
        recovery = TEXT.index('"$EVENT" == workflow_dispatch && "$FORCE_REDEPLOY" == true')
        verify = TEXT.index('id: verify')
        read_live = TEXT.index('if ! live="$(curl')
        self.assertLess(verify, recovery)
        self.assertLess(recovery, read_live)
        self.assertIn("echo 'force_redeploy=true'", TEXT[recovery:read_live])
        self.assertIn('exit 0', TEXT[recovery:read_live])

    def test_lint_and_rerun_evidence_regressions_are_closed(self):
        self.assertNotIn('case failure in', TEXT)
        self.assertIn('pages-live-mobile-success-${{ github.run_attempt }}', TEXT)
        self.assertIn('pages-live-mobile-failure-${{ github.run_attempt }}', TEXT)
        self.assertIn('"$DEPLOY" == cancelled || "$DEPLOY" == timed_out', TEXT)
        self.assertIn('"$GATE" == cancelled || "$GATE" == timed_out', TEXT)
        self.assertIn('Pages 已发布，但后续线上验证或证据步骤失败', TEXT)

    def test_receipt_records_idempotency_and_recovery(self):
        self.assertIn('idempotency:{reused_verified_receipt:', TEXT)
        self.assertIn('force_redeploy:($force_redeploy == "true")', TEXT)
        self.assertIn('pages_run_id:($pages_run|tonumber)', TEXT)
        self.assertIn('pages_run_attempt:($pages_attempt|tonumber)', TEXT)

    def test_old_unbound_behavior_is_gone(self):
        self.assertNotIn('if [[ "$SHA" == "$live_sha" ]]; then exit 0; fi', TEXT)
        self.assertNotIn('recovery_pages_run_id:', TEXT)
        self.assertNotIn('recovery_pages_run_attempt:', TEXT)

    def test_live_identity_retries_bypass_pages_cdn_cache(self):
        live_identity = TEXT.split("id: live_identity", 1)[1].split(
            "id: live_smoke", 1
        )[0]
        self.assertIn(
            "deployment.json?run=$GITHUB_RUN_ID&attempt=$GITHUB_RUN_ATTEMPT&probe=$attempt",
            live_identity,
        )
        self.assertIn(
            "src/main.js?run=$GITHUB_RUN_ID&attempt=$GITHUB_RUN_ATTEMPT&probe=$attempt",
            live_identity,
        )

    def test_wasm_candidate_is_tested_after_assembly_and_before_publish(self):
        staged = TEXT.index("id: staged_wasm_smoke")
        published = TEXT.index("id: publish\n")
        self.assertLess(TEXT.index("id: stage\n"), staged)
        self.assertLess(staged, published)
        self.assertIn("if: steps.stage.outputs.core_wasm_sha != ''", TEXT[staged:published])
        self.assertIn("await inspectWasmHosting(", TEXT[staged:published])
        publish_step = TEXT[published:].split("\n      - name:", 1)[0]
        self.assertNotIn("always()", publish_step)
        self.assertIn("staged_wasm:($staged_wasm|nullable)", TEXT)


if __name__ == "__main__":
    unittest.main()
