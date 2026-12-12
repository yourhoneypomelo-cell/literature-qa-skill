#!/usr/bin/env bash
# Offline reproducible minimal demo for literature-qa v5.1.2 (synthetic case, not official benchmark).
# Usage: bash examples/minimal/run_example.sh [optional_output_dir]
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

if [ -n "${1:-}" ]; then
  OUT="$1"
  mkdir -p "$OUT"
  KEEP_NOTE="retained at $OUT"
else
  OUT="$WORK/output"
  KEEP_NOTE="verified in temporary dir (pass an output dir argument to keep files)"
fi

python3 "$ROOT/scripts/litqa.py" prep --input "$HERE" --case "$HERE/case.json" --work "$WORK/work" --out "$OUT"
python3 "$ROOT/scripts/litqa.py" read 1 --work "$WORK/work"
python3 "$ROOT/scripts/litqa.py" grep -i "72\\s*h|72-hour|seventy-two|industrial\\s+effluent" --work "$WORK/work"

cp "$HERE/ans_1.json" "$HERE/ans_2.json" "$HERE/ans_3.json" "$WORK/work/litqa/"
python3 "$ROOT/scripts/litqa.py" final --work "$WORK/work" --out "$OUT" --strict
python3 "$ROOT/scripts/litqa.py" check --work "$WORK/work" --out "$OUT"

echo "DEMO OK: result.json & companion deliverables $KEEP_NOTE."
