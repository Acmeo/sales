#!/usr/bin/env bash
# Resolve the project version for image tagging and OCI labels.
#
# Order of precedence:
#   1. GITHUB_REF_NAME (set in release workflows): when it matches `vX.Y...`,
#      strip the leading `v` and use as-is. This is what publishes to ghcr.io
#      as the canonical version tag.
#   2. `git describe --tags --always --dirty`: for local builds and for CI
#      runs that aren't a release. Output is self-describing:
#        - `1.2.3`                              -> HEAD is exactly on tag v1.2.3
#        - `v1.2.3-5-gabc1234`                  -> 5 commits past v1.2.3
#        - `v1.2.3-5-gabc1234-dirty`            -> ... with uncommitted changes
#        - `abc1234` or `abc1234-dirty`         -> no tags in history yet
#   3. `unknown` if no git is available (shouldn't happen in any normal env).
set -euo pipefail

if [[ -n "${GITHUB_REF_NAME:-}" && "${GITHUB_REF_NAME}" == v[0-9]* ]]; then
  printf '%s' "${GITHUB_REF_NAME#v}"
elif command -v git >/dev/null 2>&1; then
  printf '%s' "$(git describe --tags --always --dirty 2>/dev/null || git rev-parse --short HEAD 2>/dev/null || echo unknown)"
else
  printf '%s' "unknown"
fi
