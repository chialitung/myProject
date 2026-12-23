#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=env.sh
source "$HERE/env.sh"

cd "$TM_BOARD2_ROOT"
PYTHON="$TM_BOARD2_VENV/bin/python"

if [[ $# -gt 0 ]]; then
  TEST_ARGS=("$@")
  "$PYTHON" -m pytest --basetemp="$TMPDIR/pytest" "${TEST_ARGS[@]}"
else
  # Playwright sync API leaves an event loop on the main thread; run E2E in a separate process.
  "$PYTHON" -m pytest --basetemp="$TMPDIR/pytest" tests --ignore=tests/e2e
  if compgen -G "$TM_BOARD2_ROOT/tests/e2e/test_*.py" > /dev/null; then
    "$PYTHON" -m pytest --basetemp="$TMPDIR/pytest-e2e" tests/e2e
  fi
fi

"$PYTHON" "$TM_BOARD2_ROOT/scripts/check_boundaries.py"
