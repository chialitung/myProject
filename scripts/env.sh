#!/usr/bin/env bash
# Source this file before running any 2.0 backend/test/dev command.
export TM_BOARD2_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export TM_BOARD2_VENV="${TM_BOARD2_VENV:-/home/chialitung/.local/share/tm-board2-dev/venv}"
export PATH="/home/chialitung/.workbuddy/binaries/node/versions/22.22.2/bin:$TM_BOARD2_VENV/bin:$PATH"

# Keep all runtime state, XDG dirs and temp files inside the project .runtime.
export XDG_STATE_HOME="$TM_BOARD2_ROOT/.runtime/xdg/state"
export XDG_CONFIG_HOME="$TM_BOARD2_ROOT/.runtime/xdg/config"
export XDG_CACHE_HOME="$TM_BOARD2_ROOT/.runtime/xdg/cache"
export TMPDIR="$TM_BOARD2_ROOT/.runtime/tmp"
export TMP="$TMPDIR"
export TEMP="$TMPDIR"
mkdir -p "$XDG_STATE_HOME" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$TMPDIR"

# Strip 1.0 environment variables so child processes never inherit 1.0 DB or credentials.
unset TM_BOARD_DB TM_BOARD_TIMEZONE TM_BOARD_REPORT_DIR TM_BOARD_DEEPSEEK_ENABLED \
      DEEPSEEK_API_KEY TM_BOARD_VECTOR_PYTHON TM_BOARD_VECTOR_INSTALL \
      TM_BOARD_VECTOR_WHEELHOUSE TM_BOARD_KNOWLEDGE_SEMANTIC 2>/dev/null || true
for _var in $(env | grep -E '^TM_SMTP_' | cut -d= -f1); do
  unset "$_var"
done
unset _var

export TM_BOARD2_PORT="${TM_BOARD2_PORT:-18765}"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$TM_BOARD2_ROOT"
