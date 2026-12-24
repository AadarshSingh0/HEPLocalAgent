# Provenance of the Paper B evaluation

This note records which code produced the published Paper B results in
`evaluation/results/published/`, and how far that can be verified.

## Agent code

All four suites ran on 15 to 17 August 2026 against HEPLocalAgent commit
`feeccfb10fb424beaac3c6da4530128fc9cff585` with an unmodified
`src/hep_agent/` tree. The primary manifest records
`heplocalagent_git_dirty: true` because the evaluation harness was present
as untracked files. A later local edit to `src/hep_agent/models/ollama.py`
dates from 20 August, after every suite had finished, and was never
committed.

Release v1.0.2 contains the same agent code. `git diff feeccfb v1.0.2 --
src` shows only the version string.

## Benchmark scorers

Correctness was scored with HEPToolBench commit
`509205cd117136662d1ab82488f1ca280c838619` (release v1.2). The SHA-256
hashes of the four scorers recorded in
`results/published/primary_end_to_end/manifest.json` match
`local_llm_benchmark/tasks/*/tests/score.py` at that commit. The benchmark
checkout was also flagged dirty, which notes from the time attribute to
leftover `.scorer.json` test outputs. The shared runner
`evaluate_submission.py` was not hashed.

## Harnesses

`paper_b_end_to_end/` (primary study) and `paper_b_reviewer_extension/`
(challenge set and direct-native baseline) were recovered from a backup of
the evaluation checkout. Every recovered file matches the backup's hash
manifest. They were never committed during the evaluation, so their
history is reconstructed from file modification times.

- Primary study. `run_agent_eval.py`, `infrastructure.py`, `DESIGN.md`,
  `README.md` and `tests/test_infrastructure_retry.py` were last saved at
  18:34 to 18:38 IST on 15 August, after 52 of the 69 logged attempts. The
  change added an infrastructure retry policy. The earlier version was not
  preserved, so the published files are the final version and not
  necessarily the exact code behind every logged attempt.
  `analyze_results.py`, `make_table_tex.py`, `plot_results.py`,
  `disk_manage.py` and `runtime_exec.py` were saved on 16 August and only
  read the recorded rows. The `requests_sha256` value in the manifest is
  computed over the sorted request list, not over the file bytes. It
  matches when recomputed that way.
- Challenge set. `run_extension.py` was edited after the first 13 of 160
  rows (all `qwen2.5-coder:7b`), following a crash on a boundary case. The
  run resumed with the edited script for the remaining 147 rows.
  `hashes.sha256` records the pre-edit hash of `run_extension.py`
  (`223fa7d1…`), but that version was not preserved. Requests, labels,
  design, model selection, profiles and source map are the versions used.
  Their hashes match the run manifest.
- Direct-native baseline. Runner, prompt, design and profiles were all
  last saved before the run started. Its results folder is named
  `20260816T080835Z` (start of the overnight script), and its manifest
  timestamp is `20260816T103828Z`.
- `hashes.sha256` predates the edits above, so `sha256sum -c` reports
  mismatches for `run_extension.py`, `run_native_baseline.py` and
  `LABEL_PROVENANCE.md`.

## Redactions

`paper_b_reviewer_extension/REDACTIONS.json` lists the two publication
copies in which a private Ollama host or local path was replaced, with
the original and published SHA-256 of each.

## Running the harness tests

    HEPTOOLBENCH_ROOT=/path/to/HEPToolBench@509205c \
    PYTHONPATH=src:. python -m pytest evaluation/paper_b_end_to_end/tests \
        evaluation/paper_b_reviewer_extension/tests
