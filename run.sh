#!/usr/bin/env bash
# Fetches Onyx at the pinned commit and runs the checks without and with the fix.
# usage: ./run.sh [output-directory]   (default: a new temporary directory)
# Needs git, bash, uv and network access. The checkout and the uv cache go under $TMPDIR
# and are removed on exit. KEEP=1 keeps them.
set -uo pipefail

COMMIT=2394452a696047b90366832ff437d616643e994a
HERE=$(cd "$(dirname "$0")" && pwd)
OUT=${1:-$(mktemp -d "${TMPDIR:-/tmp}/results.XXXXXX")}
mkdir -p "$OUT" && OUT=$(cd "$OUT" && pwd) || exit 1
command -v uv >/dev/null || { echo "uv is required: https://docs.astral.sh/uv/"; exit 1; }
WORK=$(mktemp -d "${TMPDIR:-/tmp}/repro.XXXXXX") || exit 1
WORK=$(cd "$WORK" && pwd -P) || exit 1
# tests get a short temporary directory: some bind unix sockets, whose paths are limited
SHORT=$(mktemp -d /tmp/t.XXXXXX) || exit 1
cleanup() {
	if [ -n "${KEEP:-}" ]; then echo "Kept $WORK and $SHORT"; else rm -rf "$WORK" "$SHORT"; fi
}
trap cleanup EXIT
mkdir "$WORK/home" "$WORK/upstream"

# upstream code runs below: give it an empty HOME and none of the caller's environment
run() { env -i PATH="$PATH" HOME="$WORK/home" TMPDIR="$SHORT" UV_CACHE_DIR="$WORK/uv-cache" GIT_TERMINAL_PROMPT=0 LOG_LEVEL=error PYTHONPATH=. "$@"; }

# step <log> <command...>: appends the command, its output and its exit code
step() {
	local log=$1
	shift
	echo "\$ $*" >>"$log"
	run "$@" 2>&1 | sed -e "s|$WORK|<work>|g" -e "s|pytest-of-[^/ ]*|pytest-of-<user>|g" >>"$log"
	local code=${PIPESTATUS[0]}
	echo "exit $code" >>"$log"
	return "$code"
}

cd "$WORK/upstream" || exit 1
run git init -q &&
	run git fetch -q --depth 1 https://github.com/onyx-dot-app/onyx "$COMMIT" &&
	run git checkout -q FETCH_HEAD || exit 1

BEFORE=$OUT/before.txt
AFTER=$OUT/after.txt
for log in "$BEFORE" "$AFTER"; do
	{ echo "upstream commit: $(run git rev-parse HEAD)"; run uv --version; } >"$log"
done

echo "== installing dependencies"
cd "$WORK/upstream/backend" || exit 1
run uv sync -q --frozen --no-group model_server --python 3.13 || exit 1
NEW=tests/unit/onyx/llm/test_empty_stream_retry.py
EXISTING="tests/unit/onyx/llm/test_multi_llm.py tests/unit/onyx/llm/test_generation_stream.py"
PYTEST="../.venv/bin/python -m pytest -q -p no:cacheprovider"

echo "== without the fix: existing tests (should pass)"
step "$BEFORE" $PYTEST $EXISTING || { echo "baseline failed, see $BEFORE"; exit 1; }

echo "== without the fix: the new tests (should fail)"
cp "$HERE/tests/$(basename "$NEW")" "$NEW"
step "$BEFORE" $PYTEST "$NEW" && { echo "new tests passed without the fix, see $BEFORE"; exit 1; }
grep -q "^FAILED .*$(basename "$NEW")" "$BEFORE" || { echo "tests did not run, see $BEFORE"; exit 1; }

echo "== with the fix"
run git -C "$WORK/upstream" apply "$HERE/patch/fix.patch" || exit 1
step "$AFTER" $PYTEST "$NEW" || { echo "failed, see $AFTER"; exit 1; }
step "$AFTER" $PYTEST $EXISTING || { echo "failed, see $AFTER"; exit 1; }

echo "OK: fails without the fix, passes with it. Output in $OUT"
