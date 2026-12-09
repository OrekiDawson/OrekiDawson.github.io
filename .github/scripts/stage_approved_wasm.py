#!/usr/bin/env python3
"""Stage the exact core artifact produced by successful CI for an approved Web SHA."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import zipfile

from verify_web_acceptance import source_version


REPOSITORY = "OrekiDawson/AD-Oreki-Edition-Web"
REPOSITORY_ID = 1437323812
WORKFLOW = ".github/workflows/oreki-core-ci.yml"
APPROVED_WORKFLOW_SHA256 = "c1b0841ceceab1fc1c50949cf5875d25dd8bf1deef454ce66c94565b38df73b1"
JOB = "原生与 WASM 托管节拍验证"
MAX_ARCHIVE_BYTES = 4 * 1024 * 1024
MAX_WASM_BYTES = 4 * 1024 * 1024
MAX_MANIFEST_BYTES = 64 * 1024
# 必须覆盖 Web 共享核心 CI 的全部路径；非这些输入的变更可复用同一祖先版本的有效 CI。
CORE_INPUTS = (
    "VERSION", "crates/oreki-core", "src", "index.html", "modules", "public", "LICENSE", "MOD-LICENSE",
    "NOTICE.md", "src-tauri/tauri.conf.json", "src-tauri/Cargo.toml", "src-tauri/Cargo.lock",
    "scripts/check_mod_version.py", "scripts/tests/test_mod_version.py", "scripts/prepare_tauri_assets.py",
    "scripts/tests/test_prepare_tauri_assets.py", "scripts/test-hosting-clock-wasm-parity.mjs",
    "scripts/test-hosting-clock-wasm-adapter.mjs", "scripts/hosting-clock-playwright.config.mjs",
    "scripts/tests/hosting-clock-browser.spec.mjs", "package.json", "package-lock.json", "serve.mjs",
    ".github/workflows/oreki-core-ci.yml",
)


def gh_api(path: str) -> bytes:
    result = subprocess.run(["gh", "api", path], check=True, capture_output=True)
    return result.stdout


def api_json(path: str) -> dict:
    value = json.loads(gh_api(path))
    if not isinstance(value, dict):
        raise ValueError("GitHub API 返回值不是对象")
    return value


def checked_head(source: Path, expected_sha: str) -> None:
    if not re.fullmatch(r"[0-9a-f]{40}", expected_sha):
        raise ValueError("Web SHA 格式无效")
    actual = subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"],
                            check=True, capture_output=True, text=True).stdout.strip()
    if actual != expected_sha:
        raise ValueError("Web 检出版本与已批准 SHA 不一致")
    for args in (("diff", "--quiet"), ("diff", "--cached", "--quiet")):
        subprocess.run(["git", "-C", str(source), *args], check=True)


def same_core_inputs(source: Path, tested_sha: str, requested_sha: str) -> bool:
    if not re.fullmatch(r"[0-9a-f]{40}", tested_sha):
        return False
    ancestor = subprocess.run(["git", "-C", str(source), "merge-base", "--is-ancestor",
                               tested_sha, requested_sha], capture_output=True)
    if ancestor.returncode == 1:
        return False
    ancestor.check_returncode()
    difference = subprocess.run(["git", "-C", str(source), "diff", "--quiet", tested_sha,
                                 requested_sha, "--", *CORE_INPUTS], capture_output=True)
    if difference.returncode == 1:
        return False
    difference.check_returncode()
    return True


def read_artifact(archive: bytes, sha: str, run_id: int, attempt: int, version: str) -> tuple[bytes, dict]:
    if len(archive) > MAX_ARCHIVE_BYTES:
        raise ValueError("WASM 制品压缩包过大")
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        entries = bundle.infolist()
        if len(entries) != 2 or {item.filename for item in entries} != {"oreki-core.wasm", "manifest.json"}:
            raise ValueError("WASM 制品条目不符合预期")
        for item in entries:
            mode = item.external_attr >> 16
            limit = MAX_WASM_BYTES if item.filename == "oreki-core.wasm" else MAX_MANIFEST_BYTES
            if item.is_dir() or stat.S_ISLNK(mode) or item.file_size > limit:
                raise ValueError("WASM 制品包含不安全或过大的条目")
        wasm = bundle.read("oreki-core.wasm")
        manifest = json.loads(bundle.read("manifest.json"))
    digest = hashlib.sha256(wasm).hexdigest()
    expected = {"source_sha": sha, "wasm_sha256": digest, "mod_version": version, "run_id": run_id,
                "run_attempt": attempt, "rust_toolchain": "1.92.0", "target": "wasm32-unknown-unknown"}
    if manifest != expected or type(manifest.get("run_id")) is not int or type(manifest.get("run_attempt")) is not int:
        raise ValueError("WASM 制品身份或摘要与已验证的 CI 运行不一致")
    if not wasm.startswith(b"\x00asm\x01\x00\x00\x00"):
        raise ValueError("WASM 制品文件头无效")
    return wasm, manifest


def stage(source: Path, site: Path, sha: str) -> dict:
    checked_head(source, sha)
    core = source / "crates/oreki-core/Cargo.toml"
    adapter = source / "src/core/oreki-hosting-clock-wasm.js"
    main = source / "src/main.js"
    if not core.exists():
        if core.is_symlink() or adapter.exists() or "oreki-hosting-clock" in main.read_text(encoding="utf-8"):
            raise ValueError("Web 源码包含不完整的 WASM 接入")
        return {"wasm_sha256": None, "core_ci_run_id": None, "core_ci_run_attempt": None,
                "core_ci_source_sha": None}
    if core.is_symlink() or not core.is_file() or adapter.is_symlink() or not adapter.is_file():
        raise ValueError("共享核心或适配器缺失，或是符号链接")
    version = source_version(source, sha, required=True)
    workflow = source / WORKFLOW
    if (workflow.is_symlink() or not workflow.is_file()
            or hashlib.sha256(workflow.read_bytes()).hexdigest() != APPROVED_WORKFLOW_SHA256):
        raise ValueError("共享核心 CI 配置未经 Pages 策略核验")

    prefix = f"repos/{REPOSITORY}"
    runs = api_json(f"{prefix}/actions/workflows/oreki-core-ci.yml/runs?event=push&branch=main&per_page=100")
    matching = [run for run in runs.get("workflow_runs", []) if type(run.get("id")) is int
                and run.get("head_branch") == "main" and run.get("event") == "push"
                and run.get("path") == WORKFLOW and run.get("head_repository", {}).get("full_name") == REPOSITORY]
    run = next((item for item in sorted(matching, key=lambda item: item["id"], reverse=True)
                if same_core_inputs(source, item.get("head_sha", ""), sha)), None)
    if run is None:
        raise ValueError("当前 Web SHA 缺少同等输入的共享核心 CI 运行")
    tested_sha = run["head_sha"]
    run_id, attempt = run.get("id"), run.get("run_attempt")
    if (type(run_id) is not int or type(attempt) is not int or run_id < 1 or attempt < 1
            or run.get("status") != "completed" or run.get("conclusion") != "success"):
        raise ValueError("最新共享核心 CI 未成功完成")
    jobs = api_json(f"{prefix}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100").get("jobs", [])
    matching_jobs = [job for job in jobs if job.get("name") == JOB and job.get("run_id") == run_id
                     and job.get("run_attempt") == attempt]
    if len(matching_jobs) != 1 or matching_jobs[0].get("status") != "completed" or matching_jobs[0].get("conclusion") != "success":
        raise ValueError("共享核心 CI 作业未成功完成")
    artifacts = api_json(f"{prefix}/actions/runs/{run_id}/artifacts?per_page=100").get("artifacts", [])
    artifact_name = f"oreki-core-wasm-{tested_sha}-{attempt}"
    matching_artifacts = [item for item in artifacts if item.get("name") == artifact_name]
    if len(matching_artifacts) != 1:
        raise ValueError("共享核心 CI 制品不存在或不唯一")
    artifact = matching_artifacts[0]
    identity = artifact.get("workflow_run", {})
    artifact_id, size = artifact.get("id"), artifact.get("size_in_bytes")
    if (artifact.get("expired") is not False or type(artifact_id) is not int or artifact_id < 1
            or type(size) is not int or size < 1 or size > MAX_ARCHIVE_BYTES
            or identity.get("id") != run_id or identity.get("head_sha") != tested_sha
            or identity.get("head_branch") != "main" or identity.get("repository_id") != REPOSITORY_ID
            or identity.get("head_repository_id") != REPOSITORY_ID):
        raise ValueError("共享核心 CI 制品已过期、过大或身份不符")
    wasm, manifest = read_artifact(
        gh_api(f"{prefix}/actions/artifacts/{artifact_id}/zip"), tested_sha, run_id, attempt, version,
    )
    public = site / "public"
    if public.is_symlink() or not public.is_dir():
        raise ValueError("Pages public 目录缺失或不安全")
    target = public / "oreki-core.wasm"
    if target.exists() or target.is_symlink():
        raise ValueError("Pages 资源已包含同名 WASM，拒绝覆盖")
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=public, prefix=".oreki-core-", delete=False) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(wasm)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, target)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    return {"wasm_sha256": manifest["wasm_sha256"], "core_ci_run_id": run_id, "core_ci_run_attempt": attempt,
            "core_ci_source_sha": tested_sha}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--site", type=Path, required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--metadata", type=Path, required=True)
    args = parser.parse_args()
    result = stage(args.source, args.site, args.sha)
    args.metadata.write_text(json.dumps(result, ensure_ascii=False) + "\n", encoding="utf-8")
    print("PASS：旧版无需 WASM" if result["wasm_sha256"] is None else
          f"PASS：WASM 绑定 Web {args.sha}、CI {result['core_ci_run_id']} 和实际摘要")


if __name__ == "__main__":
    main()
