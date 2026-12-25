# Conversational request set

`requests.json` restates the 20 primary requests of
`paper_b_end_to_end/requests.json` with every process in words and no
MadGraph syntax. Physics, settings, benchmark tasks and scorers are
unchanged. The set was fixed on 2026-12-25 before any run
(SHA-256 `e6cf2063a4cbbad8fe480b5f99513346be70cc29c130cbc8d4ed5f6aac4636b7`).

All 20 requests take the agent's semantic route. The grounding parser
recovers a final state for only 2 of them, and condition D (no model)
passes 0 of 20.

## Running conditions A, B and C (release 1.1.1)

From the repository root, with the four extension models on the Ollama
server and HEPToolBench checked out at `509205c`:

    export OLLAMA_HOST=http://<server>:11434
    export HEPTOOLBENCH_ROOT=/path/to/HEPToolBench   # at 509205c
    MODELS="qwen2.5-coder:7b qwen3-coder-next:Q4_K_M qwen2.5-coder:14b granite4:32b-a9b-h"

    # B and C (same first response replayed through both paths)
    PYTHONPATH=src:. python evaluation/paper_b_end_to_end/run_agent_eval.py \
        --requests evaluation/paper_b_conversational/requests.json \
        --profiles evaluation/paper_b_reviewer_extension/profiles.json \
        --models $MODELS \
        --model-profile qwen2.5-coder:7b=qwen25_7b \
        --model-profile qwen3-coder-next:Q4_K_M=qwen3_next \
        --model-profile qwen2.5-coder:14b=qwen25_14b \
        --model-profile granite4:32b-a9b-h=granite4_32b \
        --results-dir evaluation/paper_b_conversational/results/agent

    # A (direct native generation)
    PYTHONPATH=src:. python evaluation/paper_b_conversational/run_native_baseline_conversational.py \
        --models $MODELS \
        --results-dir evaluation/paper_b_conversational/results/native

    # D (no model)
    PYTHONPATH=src:. python evaluation/paper_b_revision/condition_d/run_condition_d.py \
        evaluation/paper_b_conversational/results/condition_d \
        evaluation/paper_b_conversational/requests.json

Both live runners support `--dry-run`, `--smoke` and `--resume`.

## Release 1.1.2 and the replay

Under v1.1.1 the semantic route blocked any request without an event
count and dropped stated seeds, so B and C could not pass even with a
correct model answer. Release 1.1.2 closes both gaps. Because the
semantic route makes no further model call, B and C under v1.1.2 follow
from the recorded first responses of the v1.1.1 run:

    git checkout v1.1.2
    HEPTOOLBENCH_ROOT=/path/to/HEPToolBench@509205c PYTHONPATH=src:. \
        python evaluation/paper_b_conversational/replay_first_responses.py \
        evaluation/paper_b_conversational/results/agent/<run> OUT
