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
THREAD_QUERY = """query($owner:String!, $repo:String!, $number:Int!, $endCursor:String) {
  repository(owner:$owner,name:$repo) { pullRequest(number:$number) {
    headRefOid reviewDecision
    reviewThreads(first:100,after:$endCursor) {
      nodes { isResolved }
      pageInfo { hasNextPage endCursor }
    }
  } }
}"""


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


def array_pages(value):
    if not isinstance(value, list) or not value or any(not isinstance(page, list) for page in value):
        raise ValueError("GitHub 分页回执不完整")
    return [item for page in value for item in page]


def review_threads(number: int):
    args = ["gh", "api", "graphql", "--paginate", "--slurp", "-f", f"query={THREAD_QUERY}",
            "-f", "owner=OrekiDawson", "-f", "repo=AD-Oreki-Edition-Web", "-F", f"number={number}"]
    return json.loads(subprocess.run(args, check=True, capture_output=True).stdout)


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

    official_pages = api(f"{prefix}/commits/{reviewed_sha}/check-runs?check_name=Kody%20Code%20Review&filter=all&per_page=100",
                         paginate=True)
    official = [item for item in pages(official_pages, "check_runs")
                if type(item.get("id")) is int and item.get("name") == "Kody Code Review"
                and item.get("head_sha") == reviewed_sha and item.get("app", {}).get("id") == 413034
                and item.get("app", {}).get("slug") == "kody-ai"]
    meaningful = [item for item in official if not (item.get("status") == "completed"
                  and item.get("conclusion") == "skipped" and item.get("output", {}).get("title") == "Code Review Skipped"
                  and item.get("output", {}).get("summary") == "No changed files in this pull request.")]
    if not official:
        raise ValueError("缺少受审 HEAD 的官方 Kody 回执")
    receipt = max(meaningful or official, key=lambda item: item["id"])
    if receipt.get("status") != "completed":
        raise ValueError("最新官方 Kody 审查尚未完成")
    associations = receipt.get("pull_requests")
    if not isinstance(associations, list) or (associations and (
            {item.get("number") for item in associations} != {number} or
            any(item.get("head", {}).get("sha") != reviewed_sha or item.get("base", {}).get("ref") != "main"
                for item in associations))):
        raise ValueError("官方 Kody 回执与受审 PR 不一致")
    if receipt.get("conclusion") == "skipped":
        output = receipt.get("output") or {}
        files = array_pages(api(f"{prefix}/pulls/{number}/files?per_page=100", paginate=True))
        if (output.get("title") != "Code Review Skipped" or not isinstance(output.get("summary"), str)
                or not output["summary"].startswith("All Files Ignored — ")
                or not output["summary"].endswith("(Ignored: AGENTS.md)")
                or len(files) != 1 or files[0].get("filename") != "AGENTS.md"
                or files[0].get("status") not in ("modified", "added")):
            raise ValueError("官方 Kody 跳过回执不满足纯规则文件例外")
    elif receipt.get("conclusion") != "success":
        raise ValueError("最新官方 Kody 审查未通过")
    annotations = array_pages(api(f"{prefix}/check-runs/{receipt['id']}/annotations?per_page=100", paginate=True))
    if any(item.get("annotation_level") == "failure" for item in annotations):
        raise ValueError("官方 Kody 回执包含阻断注释")

    thread_pages = review_threads(number)
    if not isinstance(thread_pages, list) or not thread_pages:
        raise ValueError("无法读取 PR 审查线程")
    for index, page in enumerate(thread_pages):
        if not isinstance(page, dict) or page.get("errors"):
            raise ValueError("PR 审查线程回执无效")
        try:
            current = page["data"]["repository"]["pullRequest"]
            threads = current["reviewThreads"]
            nodes, page_info = threads["nodes"], threads["pageInfo"]
            if (current["headRefOid"] != reviewed_sha or current["reviewDecision"] == "CHANGES_REQUESTED"
                    or not isinstance(nodes, list) or any(node.get("isResolved") is not True for node in nodes)
                    or type(page_info["hasNextPage"]) is not bool
                    or page_info["hasNextPage"] != (index < len(thread_pages) - 1)):
                raise ValueError("PR HEAD 已变化、存在未解决线程或审查请求")
        except (KeyError, TypeError) as error:
            raise ValueError("PR 审查线程回执不完整") from error

    comments = array_pages(api(f"{prefix}/issues/{number}/comments?per_page=100", paginate=True))
    for comment in comments:
        body = comment.get("body") or ""
        if comment.get("user", {}).get("login") != "kody-ai[bot]" or not re.search(
                r"severity_level-(critical|high|medium|blocker)-", body.split("\n", 1)[0], re.IGNORECASE):
            continue
        comment_id = comment.get("id")
        disposition = f"Kody disposition {comment_id} {reviewed_sha}"
        if type(comment_id) is not int or not any(item.get("author_association") == "OWNER"
                and disposition in (item.get("body") or "").split("\n") for item in comments):
            raise ValueError("Kody 主评论存在未处置的阻断发现")
    return {"pull_request": number, "reviewed_sha": reviewed_sha, "check_id": latest["id"],
            "official_check_id": receipt["id"]}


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
