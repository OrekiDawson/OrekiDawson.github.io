#!/usr/bin/env python3
"""Require the approved Web commit's five gameplay gates for every Pages deployment."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit


GATES = ("gameplayLegality", "pacing", "endgame", "postEndgame", "saveCompatibility")
DEPLOYED_INPUTS = (
    "index.html", "src", "modules", "public", ".nojekyll", "LICENSE", "MOD-LICENSE", "NOTICE.md",
    "crates/oreki-core", "scripts/prepare_tauri_assets.py", ".github/workflows/oreki-core-ci.yml",
)


def git(source: Path, *arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(source), *arguments], capture_output=True, check=False)


def verify(source: Path, sha: str, expected_version: str = "") -> dict:
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Web 源码 SHA 无效")
    head = git(source, "rev-parse", "HEAD")
    if head.returncode != 0 or head.stdout.decode("ascii").strip() != sha:
        raise ValueError("检出源码与已批准的 Web SHA 不一致")
    for arguments in (("diff", "--quiet"), ("diff", "--cached", "--quiet")):
        if git(source, *arguments).returncode != 0:
            raise ValueError("Web 检出存在未提交改动")
    receipt_data = git(source, "show", f"{sha}:.github/web-release.json")
    if receipt_data.returncode != 0 or len(receipt_data.stdout) > 1024 * 1024:
        raise ValueError("缺少受控的 Web 游戏验收回执")
    try:
        receipt = json.loads(receipt_data.stdout)
        tested_sha = receipt["tested_sha"]
        version = receipt["mod_version"]
        gates = receipt["gates"]
        if (not isinstance(tested_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", tested_sha)
                or not isinstance(version, str) or not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z.+_-]{0,63}", version)
                or not isinstance(gates, dict)):
            raise ValueError("回执字段无效")
        if expected_version and version != expected_version:
            raise ValueError("回执版本与发布请求不一致")
        for name in GATES:
            gate = gates[name]
            evidence = gate["evidence"]
            if (gate["status"] != "PASS" or not isinstance(evidence, str)
                    or not re.fullmatch(r"https://[^\s]+", evidence)
                    or not urlsplit(evidence).hostname):
                raise ValueError(f"游戏验收 {name} 未通过或缺少证据")
    except (KeyError, TypeError, json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ValueError("Web 游戏验收回执无效") from error
    if git(source, "merge-base", "--is-ancestor", tested_sha, sha).returncode != 0:
        raise ValueError("验收源码不是候选版本的祖先")
    if git(source, "diff", "--quiet", tested_sha, sha, "--", *DEPLOYED_INPUTS).returncode != 0:
        raise ValueError("候选部署内容与五项验收所测版本不同")
    return {"tested_sha": tested_sha, "version": version}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--version", default="")
    args = parser.parse_args()
    try:
        result = verify(args.source, args.sha, args.version)
    except ValueError as error:
        print(f"::error::BLOCKED：{error}", file=sys.stderr)
        raise SystemExit(1) from error
    print(f"PASS：五项游戏验收绑定受测源码 {result['tested_sha']} 与版本 {result['version']}")


if __name__ == "__main__":
    main()
