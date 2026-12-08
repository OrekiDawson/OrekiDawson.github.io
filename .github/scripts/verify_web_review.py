#!/usr/bin/env python3
"""Bind a Pages candidate to its merged, reviewed Web pull request."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys


REPOSITORY = "OrekiDawson/AD-Oreki-Edition-Web"
SHA_PATTERN = re.compile(r"[0-9a-f]{40}")


def api(endpoint: str, paginate: bool = False):
    args = ["gh", "api"]
    if paginate:
        args.extend(["--paginate", "--slurp"])
    args.append(endpoint)
    return json.loads(subprocess.run(args, check=True, capture_output=True).stdout)


def pages(value, key: str):
    if not isinstance(value, list) or any(not isinstance(page, dict) or not isinstance(page.get(key), list)
                                          for page in value):
        raise ValueError("GitHub 分页回执不完整")
    return [item for page in value for item in page[key]]


def verify(source: Path, sha: str) -> dict:
    if not SHA_PATTERN.fullmatch(sha):
        raise ValueError("Web SHA 无效")
    head = subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"],
                          check=True, capture_output=True, text=True).stdout.strip()
    if head != sha:
        raise ValueError("Web 检出与候选 SHA 不一致")
    prefix = f"repos/{REPOSITORY}"
    pull_pages = api(f"{prefix}/commits/{sha}/pulls?per_page=100", paginate=True)
    if not isinstance(pull_pages, list) or any(not isinstance(page, list) for page in pull_pages):
        raise ValueError("无法读取候选关联 PR")
    pulls = [item for page in pull_pages for item in page
             if item.get("merged_at") and item.get("merge_commit_sha") == sha
             and item.get("base", {}).get("ref") == "main"
             and item.get("base", {}).get("repo", {}).get("full_name") == REPOSITORY]
    if len(pulls) != 1:
        raise ValueError("候选无法唯一关联已合并的 Web PR")
    pull = pulls[0]
    reviewed_sha = pull.get("head", {}).get("sha")
    number = pull.get("number")
    if not isinstance(reviewed_sha, str) or not SHA_PATTERN.fullmatch(reviewed_sha) or type(number) is not int or number < 1:
        raise ValueError("受审 PR 身份无效")
    reviewed = api(f"{prefix}/commits/{reviewed_sha}")
    candidate_tree = subprocess.run(["git", "-C", str(source), "rev-parse", f"{sha}^{{tree}}"],
                                    check=True, capture_output=True, text=True).stdout.strip()
    if reviewed.get("sha") != reviewed_sha or reviewed.get("commit", {}).get("tree", {}).get("sha") != candidate_tree:
        raise ValueError("已合并内容与受审 PR HEAD 不一致")
    check_pages = api(f"{prefix}/commits/{reviewed_sha}/check-runs?check_name=Kody%20Review%20Gate&filter=all&per_page=100",
                      paginate=True)
    checks = [item for item in pages(check_pages, "check_runs")
              if type(item.get("id")) is int and item.get("name") == "Kody Review Gate"
              and item.get("head_sha") == reviewed_sha and item.get("app", {}).get("id") == 15368]
    if not checks:
        raise ValueError("缺少受审 HEAD 的可信 Kody Review Gate")
    latest = max(checks, key=lambda item: item["id"])
    if latest.get("status") != "completed" or latest.get("conclusion") != "success":
        raise ValueError("受审 HEAD 的最新 Kody Review Gate 未通过")
    return {"pull_request": number, "reviewed_sha": reviewed_sha, "check_id": latest["id"]}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--sha", required=True)
    args = parser.parse_args()
    try:
        result = verify(args.source, args.sha)
    except (ValueError, subprocess.CalledProcessError, json.JSONDecodeError, KeyError, TypeError) as error:
        print(f"::error::BLOCKED：无法核验 Web 审查：{error}", file=sys.stderr)
        raise SystemExit(1) from error
    print(f"PASS：Web PR #{result['pull_request']} 受审 HEAD {result['reviewed_sha']} 的 Kody 门禁通过")


if __name__ == "__main__":
    main()
