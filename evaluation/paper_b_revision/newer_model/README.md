# Newer-model check (Qwen3.5 27B, thinking disabled)

Qwen3.5 27B was selected by the frozen rule in
`paper_b_reviewer_extension/MODEL_SELECTION.md` but could not be served
in August 2026, because its thinking-mode template returned empty
content. Release 1.1.3 can disable thinking through
`HEP_AGENT_OLLAMA_THINK=false`. These commands repeat conditions A, B
and C with that model on both request sets, unchanged. Run from the
repository root at v1.1.3, writing results to the vol drive.

    export OLLAMA_HOST=http://<server>:11434
    export HEPTOOLBENCH_ROOT=/path/to/HEPToolBench   # at 509205c
    export HEP_AGENT_OLLAMA_THINK=false
    OUT=/media/as/vol/heplocalagent_newer_model

    # smoke test: confirms non-empty content and latency
    PYTHONPATH=src:. python evaluation/paper_b_end_to_end/run_agent_eval.py \
        --requests evaluation/paper_b_conversational/requests.json \
        --profiles evaluation/paper_b_revision/newer_model/profiles.json \
        --models qwen3.5:27b --model-profile qwen3.5:27b=qwen35_27b \
        --smoke --results-dir $OUT/smoke

    for SET in paper_b_end_to_end paper_b_conversational; do
      PYTHONPATH=src:. python evaluation/paper_b_end_to_end/run_agent_eval.py \
          --requests evaluation/$SET/requests.json \
          --profiles evaluation/paper_b_revision/newer_model/profiles.json \
          --models qwen3.5:27b --model-profile qwen3.5:27b=qwen35_27b \
          --results-dir $OUT/agent_$SET
    done

    PYTHONPATH=src:. python evaluation/paper_b_reviewer_extension/run_native_baseline.py \
        --models qwen3.5:27b --results-dir $OUT/native_paper_b_end_to_end
    PYTHONPATH=src:. python evaluation/paper_b_conversational/run_native_baseline_conversational.py \
        --models qwen3.5:27b --results-dir $OUT/native_paper_b_conversational
