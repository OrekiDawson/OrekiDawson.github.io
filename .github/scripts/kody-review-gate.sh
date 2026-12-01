#!/usr/bin/env bash
set -euo pipefail
checker="$1"
name='Kody Review Gate'
snapshot() {
  gh api --paginate --slurp "repos/$GITHUB_REPOSITORY/pulls?state=open&base=main&per_page=100" |
    jq -c '[.[][] | select(.state == "open" and .base.ref == "main") |
      {number, sha: .head.sha}] | unique | sort_by(.sha, .number)'
}
candidates="$(snapshot)"
shas="$(jq -r --arg head "${EVENT_HEAD:-}" --arg before "${EVENT_BEFORE:-}" '
  ([.[].sha] + [$head, $before] | map(select(test("^[0-9a-f]{40}$"))) | unique)[]' <<< "$candidates")"
while IFS= read -r sha; do
  [[ -n "$sha" ]] || continue
  numbers="$(jq -c --arg sha "$sha" '[.[] | select(.sha == $sha) | .number] | sort' <<< "$candidates")"
  blocked=()
  while IFS= read -r number; do
    [[ -n "$number" ]] || continue
    if ! bash "$checker" "$sha" "$number"; then
      blocked+=("$number")
    fi
  done < <(jq -r '.[]' <<< "$numbers")
  latest="$(snapshot)"
  current="$(jq -c --arg sha "$sha" '[.[] | select(.sha == $sha) | .number] | sort' <<< "$latest")"
  result=success
  summary="所有关联 PR 的官方审查与线程已核验"
  if [[ "$current" != "$numbers" || "$current" == '[]' ]]; then
    echo "::warning::PR association changed or absent during verification for $sha"
    result=failure
    summary="关联 PR 已变化或不存在，等待重新核验"
  elif (( ${#blocked[@]} )); then
    result=failure
    summary="关联 PR 未通过官方审查核验: ${blocked[*]}"
  fi
  existing="$(gh api --paginate --slurp "repos/$GITHUB_REPOSITORY/commits/$sha/check-runs?check_name=Kody%20Review%20Gate&per_page=100" |
    jq -c '[.[].check_runs[] | select(.app.slug == "github-actions" and .name == "Kody Review Gate")] | max_by(.id) // null')"
  if jq -e --arg result "$result" --arg name "$name" --arg summary "$summary" '
    . != null and .status == "completed" and .conclusion == $result and
    .output.title == $name and .output.summary == $summary' <<< "$existing" >/dev/null; then
    continue
  fi
  id="$(jq -r '.id // empty' <<< "$existing")"
  if [[ -n "$id" ]]; then
    gh api -X PATCH "repos/$GITHUB_REPOSITORY/check-runs/$id" \
      -f status=completed -f "conclusion=$result" -f "output[title]=$name" -f "output[summary]=$summary" >/dev/null
  else
    gh api -X POST "repos/$GITHUB_REPOSITORY/check-runs" \
      -f "name=$name" -f "head_sha=$sha" -f status=completed -f "conclusion=$result" \
      -f "output[title]=$name" -f "output[summary]=$summary" >/dev/null
  fi
done <<< "$shas"
