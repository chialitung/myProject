#!/usr/bin/env bash
cd "$(dirname "$0")/../.." || exit 1
ROOT="$(pwd)"
LOGS="$ROOT/.runtime/m10-logs"
EV="$LOGS/evidence"
mkdir -p "$EV"
SUMMARY_JSON="$LOGS/batch-results.jsonl"
: > "$SUMMARY_JSON"

run_batch() {
  local name="$1"
  shift
  local start end rc
  start="$(date -Iseconds)"
  echo "=== START $name $start ==="
  "$@" > "$LOGS/${name}.log" 2>&1
  rc=$?
  end="$(date -Iseconds)"
  echo "{\"batch\": \"$name\", \"exit_code\": $rc, \"start\": \"$start\", \"end\": \"$end\", \"cmd\": $(printf '%s' "$*" | python3 -c 'import json,sys; print(json.dumps(sys.stdin.read()))')}" >> "$SUMMARY_JSON"
  echo "=== END $name rc=$rc $end ==="
  tail -n 4 "$LOGS/${name}.log"
}

run_batch b01_g01_req bash scripts/test.sh tests/e2e/test_g01_sync_feedback.py tests/e2e/test_requirements_ui.py tests/e2e/test_requirements_drawer_upgrade.py
run_batch b02_g02_matte env TM2_G02_SAVE="$EV/g02" bash scripts/test.sh tests/e2e/test_g02_contrast.py tests/e2e/test_matte_ui.py
run_batch b03_g03_g11 bash scripts/test.sh tests/e2e/test_g03_close_contract.py tests/e2e/test_g11_modal_whitelist.py tests/e2e/test_g11_strict_and_tab.py
run_batch b04_g04_g08 bash scripts/test.sh tests/e2e/test_g04_forms.py tests/e2e/test_g08_drawers.py
run_batch b05_g05_popover env TM2_G05_SAVE="$EV/g05" bash scripts/test.sh tests/e2e/test_g05_popover.py
run_batch b06_g06_shell env TM2_G06_SAVE="$EV/g06" TM2_SHELL_AUDIT_DIR="$EV/shell-audit" bash scripts/test.sh tests/e2e/test_g06_navigation.py tests/e2e/test_shell.py tests/e2e/test_ui_page_shell_audit.py
run_batch b07_g07_reflow env TM2_G07_SAVE="$EV/g07" bash scripts/test.sh tests/e2e/test_g07_reflow.py
run_batch b08_g09_tokens env TM2_G09_SAVE="$EV/g09" bash scripts/test.sh tests/e2e/test_g09_tokens.py
run_batch b09_g10_states bash scripts/test.sh tests/e2e/test_g10_states_gantt.py
run_batch b10_home_restoration bash scripts/test.sh tests/e2e/test_v1_home_restoration.py
run_batch b11_m6_views bash scripts/test.sh tests/e2e/test_m6_views.py
run_batch b12_record_progress bash scripts/test.sh tests/e2e/test_record_progress_actions.py
run_batch b13_field_ai_review bash scripts/test.sh tests/e2e/test_field_ai_review.py
run_batch b14_material_decision env MATERIAL_SHOTS="$EV/material-shots" bash scripts/test.sh tests/e2e/test_material_decision_ui.py
run_batch b15_markdown_fields bash scripts/test.sh tests/e2e/test_markdown_fields.py

echo "ALL_BATCHES_DONE"
