import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/verify_web_acceptance.py"
spec = importlib.util.spec_from_file_location("verify_web_acceptance", SCRIPT)
approval = importlib.util.module_from_spec(spec)
spec.loader.exec_module(approval)


class VerifyWebAcceptanceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.git("init", "-q")
        self.write("index.html", "game\n")
        (self.root / "VERSION").write_bytes(b"1.2.3\n")
        self.write("crates/oreki-core/src/lib.rs", "core\n")
        self.git("add", ".")
        self.git("commit", "-qm", "tested")
        self.tested = self.git("rev-parse", "HEAD")
        self.receipt = {"tested_sha": self.tested, "mod_version": "1.2.3",
                        "gates": {name: {"status": "PASS", "evidence": "https://example.invalid/evidence"}
                                  for name in approval.GATES}}

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Fixture",
                               "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false", *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    def write(self, path, content):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")

    def commit_receipt(self):
        self.write(".github/web-release.json", json.dumps(self.receipt))
        self.git("add", ".github/web-release.json")
        self.git("commit", "-qm", "receipt")
        return self.git("rev-parse", "HEAD")

    def test_missing_receipt_is_blocked(self):
        with self.assertRaisesRegex(ValueError, "缺少.*验收回执"):
            approval.verify(self.root, self.tested)

    def test_all_gates_and_unchanged_inputs_pass(self):
        sha = self.commit_receipt()
        self.assertEqual(approval.verify(self.root, sha, "1.2.3"),
                         {"tested_sha": self.tested, "version": "1.2.3"})
        with self.assertRaisesRegex(ValueError, "版本.*不一致"):
            approval.verify(self.root, sha, "1.2.4")

    def test_each_failed_gate_and_invalid_evidence_are_blocked(self):
        for name in approval.GATES:
            with self.subTest(gate=name):
                self.receipt["gates"][name]["status"] = "NOT RUN"
                sha = self.commit_receipt()
                with self.assertRaisesRegex(ValueError, name):
                    approval.verify(self.root, sha)
                self.receipt["gates"][name]["status"] = "PASS"
        self.receipt["gates"]["pacing"]["evidence"] = "https://"
        sha = self.commit_receipt()
        with self.assertRaisesRegex(ValueError, "pacing"):
            approval.verify(self.root, sha)

    def test_receipt_cannot_use_a_version_other_than_candidate(self):
        self.receipt["mod_version"] = "1.2.4"
        sha = self.commit_receipt()
        with self.assertRaisesRegex(ValueError, "与候选 VERSION 不一致"):
            approval.verify(self.root, sha, "1.2.4")

    def test_new_version_cannot_reuse_old_acceptance(self):
        (self.root / "VERSION").write_bytes(b"1.2.4\n")
        self.git("add", "VERSION")
        self.git("commit", "-qm", "new version")
        self.receipt["mod_version"] = "1.2.4"
        sha = self.commit_receipt()
        with self.assertRaisesRegex(ValueError, "候选部署内容"):
            approval.verify(self.root, sha, "1.2.4")

    def test_changed_rust_and_packaging_inputs_are_blocked(self):
        self.commit_receipt()
        for name in ("crates/oreki-core/src/lib.rs", "scripts/prepare_tauri_assets.py",
                     ".github/workflows/oreki-core-ci.yml"):
            with self.subTest(path=name):
                self.write(name, "changed\n")
                self.git("add", name)
                self.git("commit", "-qm", "changed")
                with self.assertRaisesRegex(ValueError, "候选部署内容"):
                    approval.verify(self.root, self.git("rev-parse", "HEAD"))
                self.git("revert", "--no-edit", "HEAD")
                self.assertEqual(approval.verify(self.root, self.git("rev-parse", "HEAD"))["tested_sha"], self.tested)

    def test_invalid_ancestor_and_dirty_checkout_are_blocked(self):
        self.receipt["tested_sha"] = "0" * 40
        sha = self.commit_receipt()
        with self.assertRaisesRegex(ValueError, "祖先"):
            approval.verify(self.root, sha)
        self.write("index.html", "dirty\n")
        with self.assertRaisesRegex(ValueError, "未提交"):
            approval.verify(self.root, sha)


if __name__ == "__main__":
    unittest.main()
