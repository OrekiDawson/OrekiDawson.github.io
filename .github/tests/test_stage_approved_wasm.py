import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/stage_approved_wasm.py"
spec = importlib.util.spec_from_file_location("stage_approved_wasm", SCRIPT)
stage_wasm = importlib.util.module_from_spec(spec)
with patch.object(sys, "path", [str(SCRIPT.parent), *sys.path]):
    spec.loader.exec_module(stage_wasm)


class StageApprovedWasmTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "web"
        self.site = self.root / "site"
        self.source.mkdir()
        (self.site / "public").mkdir(parents=True)
        for name, content in {
            "src/main.js": "const mode = 'oreki-hosting-clock';\n",
            "VERSION": "1.2.3\n",
            "src/core/oreki-hosting-clock-wasm.js": "export {};\n",
            "crates/oreki-core/Cargo.toml": "[package]\nname = 'oreki-core'\n",
            ".github/workflows/oreki-core-ci.yml": "trusted workflow fixture\n",
        }.items():
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")
        self.sha = self.git("rev-parse", "HEAD")
        self.workflow_patch = patch.object(
            stage_wasm, "APPROVED_WORKFLOW_SHA256",
            hashlib.sha256((self.source / stage_wasm.WORKFLOW).read_bytes()).hexdigest(),
        )
        self.workflow_patch.start()
        self.addCleanup(self.workflow_patch.stop)
        self.run_id = 17
        self.attempt = 2
        self.wasm = b"\x00asm\x01\x00\x00\x00"
        self.digest = hashlib.sha256(self.wasm).hexdigest()
        self.manifest = {"source_sha": self.sha, "wasm_sha256": self.digest, "mod_version": "1.2.3", "run_id": self.run_id,
                         "run_attempt": self.attempt, "rust_toolchain": "1.92.0", "target": "wasm32-unknown-unknown"}
        self.run = {"id": self.run_id, "run_attempt": self.attempt, "head_sha": self.sha,
                    "head_branch": "main", "event": "push", "path": stage_wasm.WORKFLOW,
                    "head_repository": {"full_name": stage_wasm.REPOSITORY},
                    "status": "completed", "conclusion": "success"}
        self.runs = [self.run]
        self.job = {"name": stage_wasm.JOB, "run_id": self.run_id, "run_attempt": self.attempt,
                    "status": "completed", "conclusion": "success"}
        self.artifact = {"name": f"oreki-core-wasm-{self.sha}-{self.attempt}", "id": 42,
                         "expired": False, "size_in_bytes": 1024,
                         "workflow_run": {"id": self.run_id, "head_sha": self.sha, "head_branch": "main",
                                          "repository_id": stage_wasm.REPOSITORY_ID,
                                          "head_repository_id": stage_wasm.REPOSITORY_ID}}

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.source), "-c", "user.name=Fixture",
                               "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false", *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    def archive(self, manifest=None, name="oreki-core.wasm"):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr(name, self.wasm)
            bundle.writestr("manifest.json", json.dumps(self.manifest if manifest is None else manifest))
        return out.getvalue()

    def api(self, path):
        if "/workflows/" in path:
            return {"workflow_runs": self.runs}
        if "/jobs?" in path:
            return {"jobs": [self.job]}
        if "/artifacts?" in path:
            return {"artifacts": [self.artifact]}
        raise AssertionError(path)

    def invoke(self, archive=None):
        with patch.object(stage_wasm, "api_json", side_effect=self.api), \
             patch.object(stage_wasm, "gh_api", return_value=self.archive() if archive is None else archive):
            return stage_wasm.stage(self.source, self.site, self.sha)

    def test_exact_successful_ci_artifact_is_staged(self):
        result = self.invoke()
        self.assertEqual(result, {"wasm_sha256": self.digest, "core_ci_run_id": 17, "core_ci_run_attempt": 2,
                                  "core_ci_source_sha": self.sha})
        self.assertEqual((self.site / "public/oreki-core.wasm").read_bytes(), self.wasm)

    def test_unrelated_descendant_reuses_only_identical_core_inputs(self):
        (self.source / "docs").mkdir()
        (self.source / "docs/readme.md").write_text("document\n", encoding="utf-8")
        self.git("add", "docs/readme.md")
        self.git("commit", "-qm", "documentation")
        requested_sha = self.git("rev-parse", "HEAD")
        with patch.object(stage_wasm, "api_json", side_effect=self.api), \
             patch.object(stage_wasm, "gh_api", return_value=self.archive()):
            result = stage_wasm.stage(self.source, self.site, requested_sha)
        self.assertEqual(result["core_ci_source_sha"], self.sha)
        self.assertEqual((self.site / "public/oreki-core.wasm").read_bytes(), self.wasm)

    def test_changed_core_input_does_not_reuse_previous_ci(self):
        (self.source / "crates/oreki-core/Cargo.toml").write_text("changed\n", encoding="utf-8")
        self.git("add", "crates/oreki-core/Cargo.toml")
        self.git("commit", "-qm", "core changed")
        with patch.object(stage_wasm, "api_json", side_effect=self.api), \
             patch.object(stage_wasm, "gh_api", return_value=self.archive()):
            with self.assertRaisesRegex(ValueError, "缺少同等输入"):
                stage_wasm.stage(self.source, self.site, self.git("rev-parse", "HEAD"))
        self.assertFalse((self.site / "public/oreki-core.wasm").exists())

    def test_unreviewed_core_ci_configuration_is_rejected(self):
        (self.source / ".github/workflows/oreki-core-ci.yml").write_text("changed workflow\n", encoding="utf-8")
        self.git("add", ".github/workflows/oreki-core-ci.yml")
        self.git("commit", "-qm", "workflow changed")
        with self.assertRaisesRegex(ValueError, "配置未经 Pages 策略核验"):
            stage_wasm.stage(self.source, self.site, self.git("rev-parse", "HEAD"))

    def test_failed_or_pending_latest_run_cannot_release(self):
        for status, conclusion in (("completed", "failure"), ("in_progress", None)):
            with self.subTest(status=status):
                self.run.update(status=status, conclusion=conclusion)
                with self.assertRaises(ValueError):
                    self.invoke()
                self.assertFalse((self.site / "public/oreki-core.wasm").exists())

    def test_later_failure_for_same_inputs_cannot_reuse_older_success(self):
        self.runs.append({**self.run, "id": self.run_id + 1, "conclusion": "failure"})
        with self.assertRaisesRegex(ValueError, "最新共享核心 CI 未成功"):
            self.invoke()
        self.assertFalse((self.site / "public/oreki-core.wasm").exists())

    def test_wrong_attempt_and_expired_artifact_are_rejected(self):
        self.job["run_attempt"] = 1
        with self.assertRaises(ValueError):
            self.invoke()
        self.job["run_attempt"] = self.attempt
        self.artifact["expired"] = True
        with self.assertRaises(ValueError):
            self.invoke()
        self.assertFalse((self.site / "public/oreki-core.wasm").exists())

    def test_mismatched_manifest_and_unsafe_zip_are_rejected(self):
        with self.assertRaises(ValueError):
            self.invoke(self.archive({**self.manifest, "wasm_sha256": "0" * 64}))
        with self.assertRaises(ValueError):
            self.invoke(self.archive(name="../oreki-core.wasm"))
        self.assertFalse((self.site / "public/oreki-core.wasm").exists())

    def test_wrong_release_version_cannot_stage_successful_artifact(self):
        with self.assertRaisesRegex(ValueError, "WASM 制品身份"):
            self.invoke(self.archive({**self.manifest, "mod_version": "1.2.4"}))
        self.assertFalse((self.site / "public/oreki-core.wasm").exists())

    def test_existing_asset_and_dirty_source_are_not_overwritten(self):
        target = self.site / "public/oreki-core.wasm"
        target.write_bytes(b"keep")
        with self.assertRaises(ValueError):
            self.invoke()
        self.assertEqual(target.read_bytes(), b"keep")
        (self.source / "src/main.js").write_text("changed\n", encoding="utf-8")
        with self.assertRaises(subprocess.CalledProcessError):
            self.invoke()
        self.assertEqual(target.read_bytes(), b"keep")

    def test_legacy_source_needs_no_core_but_partial_migration_is_blocked(self):
        self.git("rm", "-q", "crates/oreki-core/Cargo.toml", "src/core/oreki-hosting-clock-wasm.js")
        (self.source / "src/main.js").write_text("legacy\n", encoding="utf-8")
        self.git("add", "src/main.js")
        self.git("commit", "-qm", "legacy")
        sha = self.git("rev-parse", "HEAD")
        self.assertIsNone(stage_wasm.stage(self.source, self.site, sha)["wasm_sha256"])
        (self.source / "src/main.js").write_text("oreki-hosting-clock\n", encoding="utf-8")
        self.git("add", "src/main.js")
        self.git("commit", "-qm", "partial")
        with self.assertRaises(ValueError):
            stage_wasm.stage(self.source, self.site, self.git("rev-parse", "HEAD"))


if __name__ == "__main__":
    unittest.main()
