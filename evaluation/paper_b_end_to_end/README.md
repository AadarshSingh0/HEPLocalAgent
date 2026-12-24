# Paper B — End-to-end guarded-agent evaluation

Controlled, reproducible evaluation measuring what HEPLocalAgent's
deterministic grounding, validation, approval gate, and bounded repair add
over the model's initial single-turn proposal, for the final revision of the
HEPLocalAgent software paper.

**This is not a feature-development task.** The frozen scientific
specification is [`DESIGN.md`](DESIGN.md) (version 1.0, frozen 2026-08-15
before any live model result). Nothing in it may be changed after live
results are collected; disagreements are recorded and analysed.

## Status

- [x] Repository audit (HEPLocalAgent `feeccfb`, HEPToolBench `509205c`)
- [x] Frozen design (`DESIGN.md`) and frozen request set (`requests.json`, 20 requests)
- [x] Harness implementation (scoring adapter, record/replay clients, baseline, metrics, runner, analysis, plotting)
- [x] Model-free harness tests — **44/44 pass** (no Ollama contact)
- [ ] **STOP GATE: user approval for the live run** (models not yet installed)
- [ ] Live smoke run (1 request x 1 model)
- [ ] Live matrix (20 requests x 3 models)
- [ ] Analysis + paper outputs

## Layout

| File | Purpose |
|---|---|
| `DESIGN.md` | Frozen experimental specification (scientific question, conditions, metrics, scoring policy) |
| `requests.json` | Frozen 20-request set with structured ground truth |
| `task_map.json` | Family → benchmark task, scorer, frozen normalization transforms, physics checks |
| `profiles.json` | Evaluation-only agent profiles for the 3 target models |
| `scoring.py` | Adapter that invokes the **unmodified** HEPToolBench scorers (normalized PRIMARY + raw SECONDARY + physics diagnostic) |
| `baseline.py` | Planner-only baseline derivation (one recorded first response, no rescue) |
| `replay.py` | Evaluation-only `RecordingClient` / `ReplayClient` / `MockClient` (paired-sample design) |
| `run_agent_eval.py` | Live runner (recording → baseline → replayed full agent → scoring → row + manifest) |
| `analyze_results.py` | Frozen metrics per model/overall/per-family + publication table |
| `plot_results.py` | Plot data + lightweight paired SVG figure (stdlib only) |
| `run_eval.sh` | Convenience launcher |
| `tests/` | Model-free tests (requests, scoring adapter, record/replay, metrics, mock end-to-end, row assembly) |
| `fixtures/` | Controlled mock model outputs |
| `results/` | Generated live outputs (gitignored) |
| `paper_outputs/` | Generated paper artifacts (gitignored) |

## Model-free test command

From the HEPLocalAgent repository root:

```bash
PYTHONPATH=src python -m unittest \
  evaluation.paper_b_end_to_end.tests.test_requests \
  evaluation.paper_b_end_to_end.tests.test_record_replay \
  evaluation.paper_b_end_to_end.tests.test_metrics \
  evaluation.paper_b_end_to_end.tests.test_scoring_adapter \
  evaluation.paper_b_end_to_end.tests.test_mock_end_to_end \
  evaluation.paper_b_end_to_end.tests.test_run_agent_eval
```

The scoring-adapter and row tests require the HEPToolBench repository; set
`HEPTOOLBENCH_ROOT` if it is not found in the default sibling locations.

## Planned live matrix

- 20 requests × 3 models = 60 paired evaluations.
- Target labels (must be installed exactly; no substitution):
  `qwen2.5-coder:7b`, `qwen3-coder-next:Q4_K_M`, `llama3.3:70b`.
- Model calls ≥ 60: one recorded planner call per unit plus full-agent repair
  calls. The runner counts and reports actual calls.
- `OLLAMA_HOST` is honoured (same as HEPLocalAgent).

## Dry-run

```bash
PYTHONPATH=src python -m evaluation.paper_b_end_to_end.run_agent_eval --dry-run
```

## Live run (only after approval)

```bash
PYTHONPATH=src python -m evaluation.paper_b_end_to_end.run_agent_eval \
  --heptoolbench-root /path/to/HEPToolBench
```

Add `--smoke` for the 1×1 plumbing smoke run, `--resume` to skip completed

**Infrastructure-failure policy (frozen, DESIGN.md §5b):** a unit becomes a
valid semantic measurement only when a usable first planner response is
obtained. A transport/server/Ollama timeout before any usable first response
is an `infrastructure_invalid_attempt`, never a semantic failure: it stays
out of the semantic denominators and is retried up to 3 total first-call
attempts with identical settings (300 s timeout unchanged). Every attempt is
preserved verbatim in `results/<run>/infrastructure_attempts.jsonl` and as
`initial_attempt_<n>.json` in the case dir; legacy timeout rows are
backfilled (idempotently) with the original row embedded under
`preserved_row`. Units still unavailable after 3 attempts are marked
`infrastructure_unavailable` and reported explicitly (secondary operational
metric: first-attempt completion rate).
rows, `--execute` to (optionally) run READY workflows through the managed
stack. Completed rows are never overwritten; a reproducibility manifest is
written per run.

## Notes on expected repair usage (from source, pre-live)

The frozen request set keeps the explicit process expression in every
paraphrase (as the benchmark prompts do), so all 20 requests take the full
structured route, where the deterministic grounding layer restores
explicitly stated facts (process, energy, beams, event count, stages).
Repair usage in the live matrix may therefore be low; that is an honest
measured result, not a target. The model-free tests prove the bounded-repair
machinery works when it is needed (invalid particle tokens and missing
analysis plans, which deterministic grounding cannot restore).
