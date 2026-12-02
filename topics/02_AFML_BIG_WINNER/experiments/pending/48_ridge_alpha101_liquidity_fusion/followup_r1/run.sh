#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export OPENBLAS_NUM_THREADS=1
export MPLCONFIGDIR="${TMPDIR:-/tmp}/ep48_followup_mpl"
py=../../../.venv/bin/python
src=followup_r1/code
"$py" code/verify_followup.py
"$py" -m unittest discover -s tests -p test_followup_registration.py
"$py" "$src/inventory.py"
"$py" "$src/replay_books.py"
"$py" "$src/reconstruct.py"
"$py" "$src/panel.py"
"$py" "$src/inner.py"
"$py" "$src/reconstruct.py" variants
"$py" "$src/state_books.py" continuous
"$py" "$src/state_books.py" shadow
"$py" "$src/results48f.py"
"$py" "$src/attribute.py"
"$py" "$src/supplement48f.py"
"$py" "$src/report.py"
"$py" "$src/verify_delivery.py" seal
