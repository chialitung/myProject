#!/usr/bin/env bash
# tm-board 2.0 Linux entrypoint (LF line endings).
set -eu
umask 077
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
export TM_BOARD2_ROOT="$SCRIPT_DIR"
export TM_BOARD2_PORT="${TM_BOARD2_PORT:-18765}"

export XDG_STATE_HOME="$SCRIPT_DIR/.runtime/xdg/state"
export XDG_CONFIG_HOME="$SCRIPT_DIR/.runtime/xdg/config"
export XDG_CACHE_HOME="$SCRIPT_DIR/.runtime/xdg/cache"
export TMPDIR="$SCRIPT_DIR/.runtime/tmp"
export TMP="$TMPDIR"
export TEMP="$TMPDIR"
mkdir -p "$XDG_STATE_HOME" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$TMPDIR"

unset TM_BOARD_DB TM_BOARD_TIMEZONE TM_BOARD_REPORT_DIR TM_BOARD_DEEPSEEK_ENABLED       DEEPSEEK_API_KEY TM_BOARD_VECTOR_PYTHON TM_BOARD_VECTOR_INSTALL       TM_BOARD_VECTOR_WHEELHOUSE TM_BOARD_KNOWLEDGE_SEMANTIC 2>/dev/null || true
for _var in $(env | grep -E '^(TM_SMTP_|TM_BOARD_)' | grep -v '^TM_BOARD2_' | cut -d= -f1 || true); do
  unset "$_var"
done
unset _var
export TM_BOARD2_UPDATE_ENABLED=false

PY=""
if [ -n "${TM_BOARD2_VENV:-}" ] && [ -x "$TM_BOARD2_VENV/bin/python" ]; then
  PY="$TM_BOARD2_VENV/bin/python"
elif [ -x "/home/chialitung/.local/share/tm-board2-dev/venv/bin/python" ]; then
  PY="/home/chialitung/.local/share/tm-board2-dev/venv/bin/python"
elif [ -x "$SCRIPT_DIR/.venv/bin/python" ]; then
  PY="$SCRIPT_DIR/.venv/bin/python"
elif command -v python3.12 >/dev/null 2>&1; then
  PY="$(command -v python3.12)"
elif command -v python3 >/dev/null 2>&1; then
  PY="$(command -v python3)"
fi
if [ -z "$PY" ]; then
  echo '需要 Python 3.12+ 虚拟环境，或设置 TM_BOARD2_VENV 指向 venv 目录。' >&2
  exit 1
fi

cd "$SCRIPT_DIR"
exec "$PY" -B "$SCRIPT_DIR/start_board2.py" --python "$PY" "$@"
