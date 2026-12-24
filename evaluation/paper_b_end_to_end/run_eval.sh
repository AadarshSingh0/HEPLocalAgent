#!/usr/bin/env bash
# Convenience launcher for the paper-B end-to-end live evaluation.
#
# The live run only starts after explicit user approval (DESIGN.md section
# 12). Before that, the model-free harness tests must pass:
#
#   PYTHONPATH=src python -m unittest \
#     evaluation.paper_b_end_to_end.tests.test_requests \
#     evaluation.paper_b_end_to_end.tests.test_record_replay \
#     evaluation.paper_b_end_to_end.tests.test_metrics \
#     evaluation.paper_b_end_to_end.tests.test_scoring_adapter \
#     evaluation.paper_b_end_to_end.tests.test_mock_end_to_end \
#     evaluation.paper_b_end_to_end.tests.test_run_agent_eval
#
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$HERE/../.." && pwd)"
cd "$REPO_ROOT"

export PYTHONPATH="$REPO_ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

python3 -m evaluation.paper_b_end_to_end.run_agent_eval "$@"
