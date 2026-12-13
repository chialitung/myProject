#!/usr/bin/env bash
# Launch from any working directory, including paths with Chinese characters/spaces.
set -eu
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if [[ -n "${TM_BOARD_PYTHON:-}" ]]; then
  candidates=("$TM_BOARD_PYTHON")
else
  candidates=(python3.13 python3.12 python3 python)
fi
for candidate in "${candidates[@]}"; do
  if command -v "$candidate" >/dev/null 2>&1 &&
     "$candidate" -I -B -c 'import sys; sys.exit(sys.version_info[:2] not in ((3,12),(3,13)))' 2>/dev/null; then
    exec "$candidate" -I -B -X utf8 start_board.py
  fi
done
echo '需要 Python 3.12 或 3.13。请先安装，或将 TM_BOARD_PYTHON 指向解释器。' >&2
exit 1
