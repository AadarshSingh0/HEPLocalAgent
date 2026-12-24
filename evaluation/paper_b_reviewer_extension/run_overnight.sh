#!/usr/bin/env bash
# Overnight orchestration for the Paper-B reviewer-response work.
# Runs: (1) reviewer extension (160 units), (2) direct-native baseline (80 units).
# Resume-safe: each stage uses --resume and append-only rows.
# Survives Codex session expiry when launched inside tmux.
set -u

cd "${HEPLOCALAGENT_ROOT:?set HEPLOCALAGENT_ROOT to the repository root}" || exit 1
export PYTHONPATH=src
: "${OLLAMA_HOST:?set OLLAMA_HOST to the Ollama server URL}"
export OLLAMA_HOST

HOST="${OLLAMA_HOST:?set OLLAMA_HOST}"
# Extension run 20260816T075420Z committed 13 rows before a boundary-case
# crash (now fixed in evaluation-only code); resume it to continue the
# remaining 147 units. The native run gets a fresh label.
EXT_LABEL="20260816T075420Z"
NATIVE_LABEL="$(date -u +%Y%m%dT%H%M%SZ)"

mkdir -p evaluation/paper_b_reviewer_extension/logs
EXT_LOG="evaluation/paper_b_reviewer_extension/logs/overnight_extension.log"
NATIVE_LOG="evaluation/paper_b_reviewer_extension/logs/overnight_native.log"
RUN_LOG="evaluation/paper_b_reviewer_extension/logs/overnight_runner.log"

echo "=== $(date -u +%FT%TZ) overnight orchestration start ===" | tee -a "$RUN_LOG"

# ---- Stage 1: reviewer extension (160 initial units; 13 done, resume) ----
echo "=== $(date -u +%FT%TZ) STAGE 1: reviewer extension (resume $EXT_LABEL) ===" | tee -a "$RUN_LOG"
.venv/bin/python -m evaluation.paper_b_reviewer_extension.run_extension \
  --ollama-host "$HOST" --run-label "$EXT_LABEL" --resume \
  > "$EXT_LOG" 2>&1
rc1=$?
echo "=== $(date -u +%FT%TZ) extension exit=$rc1 ===" | tee -a "$RUN_LOG"

# ---- Stage 2: direct-native baseline (80 units) ----
echo "=== $(date -u +%FT%TZ) STAGE 2: native baseline (fresh $NATIVE_LABEL) ===" | tee -a "$RUN_LOG"
.venv/bin/python -m evaluation.paper_b_reviewer_extension.run_native_baseline \
  --ollama-host "$HOST" --run-label "$NATIVE_LABEL" --resume \
  > "$NATIVE_LOG" 2>&1
rc2=$?
echo "=== $(date -u +%FT%TZ) native exit=$rc2 ===" | tee -a "$RUN_LOG"

echo "=== $(date -u +%FT%TZ) overnight orchestration done rc1=$rc1 rc2=$rc2 ===" | tee -a "$RUN_LOG"
exit 0
