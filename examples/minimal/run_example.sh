#!/usr/bin/env sh
# 最小可运行示意脚本（在临时目录执行 inspect -> build -> check，不修改源目录文件）
# 本示例仅用于演示接口契约与完整工作流，不代表正式评测案例或成绩。
set -eu

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
SKILL_ROOT="$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)"
LITQA="$SKILL_ROOT/scripts/litqa.py"
if command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN=python3
else
  PYTHON_BIN=python
fi

WORKDIR="${TMPDIR:-/tmp}/litqa_minimal_example"
mkdir -p "$WORKDIR"

echo "=== [1/3] inspect ==="
"$PYTHON_BIN" "$LITQA" inspect \
  --case "$SCRIPT_DIR/case.json" \
  --draft "$WORKDIR/skeleton.json" \
  --state "$WORKDIR/state.json"

echo "=== [2/3] build ==="
"$PYTHON_BIN" "$LITQA" build \
  --case "$SCRIPT_DIR/case.json" \
  --draft "$SCRIPT_DIR/draft.json" \
  --out "$WORKDIR/result.json" \
  --state "$WORKDIR/state.json"

echo "=== [3/3] check ==="
"$PYTHON_BIN" "$LITQA" check \
  --case "$SCRIPT_DIR/case.json" \
  --result "$WORKDIR/result.json"

echo "Minimal illustrative example passed. Output saved to: $WORKDIR/result.json"
