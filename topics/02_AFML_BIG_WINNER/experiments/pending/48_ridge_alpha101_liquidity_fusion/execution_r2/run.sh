#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
py=../../../.venv/bin/python
export OPENBLAS_NUM_THREADS=1
export MPLCONFIGDIR="${TMPDIR:-/tmp}/ep48-mpl"
work=execution_r2
out="$work/results"
mkdir -p "$out/F0"
sha256sum --quiet -c registration.sha256
"$py" code/verify_registration.py
"$py" -m pytest -q -p no:cacheprovider tests | tee "$out/F0/tests.txt"
"$py" "$work/code/f0.py" joint
"$py" "$work/code/validate48.py" features
"$py" "$work/code/f0.py" unit
"$py" "$work/code/f0.py" cny
"$py" "$work/code/legacy48.py"
"$py" "$work/code/run_accounts.py" bridge
"$py" "$work/code/bridge48.py"
"$py" "$work/code/run_accounts.py" registered
"$py" "$work/code/validate48.py" accounts
"$py" "$work/code/evaluate48.py"
"$py" "$work/code/mechanism48.py"
"$py" "$work/code/register48.py"
"$py" "$work/code/report48.py"
"$py" "$work/verify.py" --seal
"$py" "$work/verify.py"
