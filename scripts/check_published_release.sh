#!/usr/bin/env bash
set -euo pipefail

cache_key="$SHA-$BUILD_RUN-$BUILD_ATTEMPT-$(date +%s%N)"
curl --fail --silent --show-error --connect-timeout 5 --max-time 15 -H 'Cache-Control: no-cache' \
  "https://oreki.net/release.json?$cache_key" |
  jq -e --arg sha "$SHA" --arg version "$VERSION" --arg digest "$WASM_DIGEST" \
    --arg build "$BUILD_RUN" --arg attempt "$BUILD_ATTEMPT" '
      .source_sha == $sha and .version == $version and .wasm_sha256 == $digest and
      .build_run_id == $build and .build_run_attempt == $attempt
    ' >/dev/null
curl --fail --silent --show-error --connect-timeout 5 --max-time 15 -H 'Cache-Control: no-cache' \
  "https://oreki.net/public/oreki-core.wasm?$cache_key" |
  sha256sum --check --status <(printf '%s  -\n' "$WASM_DIGEST")
