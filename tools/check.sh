#!/bin/sh
# Every check of AGENTS.md "Checking changes" that runs without a person: run before each commit.
# Runs all steps, then lists the failed ones; exit 1 if any failed.
cd "$(dirname "$0")/.." || exit 1
failed=""
step() {
    name=$1; shift
    echo "== $name"
    "$@" || failed="$failed $name"
}
step syntax python3 -m compileall -q skills shared tools tests hooks
step shared python3 tools/sync_shared.py --check
step lint python3 tools/lint_skills.py
step tests sh -c 'cd tests && python3 -m unittest -q'
if command -v claude >/dev/null 2>&1; then
    step plugin claude plugin validate .
else
    echo "== plugin: skipped, no claude in PATH"
fi
if [ -n "$failed" ]; then
    echo "FAILED:$failed"
    exit 1
fi
echo "OK"
