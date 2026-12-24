#!/usr/bin/env bash
# Optional recovery of missing files only. Ordinary builds stay offline.
set -euo pipefail
cd "$(dirname "$0")/.."
pin=$(python3 -c 'import json; print(json.load(open("verif/secworks.lock.json"))["commit"])')
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
git -C "$tmp" init --quiet
git -C "$tmp" fetch --quiet --depth=1 https://github.com/secworks/aes.git "$pin"
git -C "$tmp" -c core.autocrlf=false checkout --quiet --detach FETCH_HEAD
test "$(git -C "$tmp" rev-parse HEAD)" = "$pin"
python3 scripts/golden.py check --restore-missing "$tmp"
