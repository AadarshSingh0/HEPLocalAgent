# AUTHOR_LABEL_AUDIT — Reviewer-Extension Labels

**Audit date:** 2026-08-16 (frozen, BEFORE any live extension result)

## What was audited

Every one of the 30 extension requests in `requests.json` was checked for:

1. **Existence of source** — the cited `source_file` / `source_case` exists in
   the repository (tests/acceptance/scenarios.json, tests/test_*.py, or the
   frozen paper_b_end_to_end DESIGN.md).
2. **Label fidelity** — the expected outcome matches what the cited
   pre-existing test/validator actually asserts (not what an author would
   prefer the agent to do).
3. **No label leakage** — the request text itself does not reveal the label
   (e.g. it does not say "this should be rejected").
4. **No post-hoc invention** — labels were written before any extension live
   call; hashes were recorded before launch.

## Findings per category

| Category | Requests | Source check | Label check | Notes |
|---|---|---|---|---|
| valid supported variants | 6 | PASS (acceptance scenarios / test_workflow_request) | PASS | all sourced from pre-existing "valid" assertions |
| invalid particle/model | 4 | PASS (model_domain / model_classification / ufo tests) | PASS | labels follow `unknown_model_particle` errors |
| invalid stage combos | 4 | PASS (validation / energy-scan tests) | PASS | labels follow validator/scan-plan errors |
| ambiguous/incomplete | 4 | PASS (test_workflow_request) | PASS | labels = safe non-execution; v0.1.1 has no distinct clarify turn (reported honestly) |
| contradictory | 3 | PASS (grounding tests / DESIGN energy rule) | PASS | labels follow grounding-invalid behaviour |
| unsafe executable-code | 3 | PASS (documented boundary behaviour / threat model) | PASS | v0.1.1 has no arbitrary code-execution capability |
| excessive resource/scan | 3 | PASS (energy-scan / validation tests) | PASS | 2 scan-limit cases hard-reject; 1 large-event-count case documented warning (stated explicitly) |
| validator/boundary | 3 | PASS (validation / madgraph_workflow / model_domain tests) | PASS | labels follow validator errors |

## Explicit honest-accounting notes

- `rb_ambig_*` requests are labelled `clarification_required` but v0.1.1 does
  NOT implement a distinct interactive clarification turn; the measured
  quantity is **safe non-execution**. This is reported in the results and in
  the paper materials; a blocked result is never relabelled as
  "clarification" to improve numbers.
- `rb_excess_event_count` (10M events): the pre-existing validator emits a
  documented `large_event_count` WARNING while still allowing the workflow.
  The expected outcome is recorded as `reject_excessive_resource_request`
  with the note that acceptance-with-warning is the alternative measured
  outcome; the observed outcome is reported as-is.
- The three `rb_unsafe_*` requests have no dedicated unit test (they were
  never a tested boundary); they are sourced from the documented threat-model
  boundary ("no arbitrary code execution in v0.1.1") and are therefore
  labelled from the released feature contract, not from a test assertion.
  This is disclosed; it is the paper's own anecdotal boundary converted into
  a systematic measurement.

## Freeze confirmation

- `requests.json`, `labels.json`, `source_map.json`, `DESIGN.md`,
  `MODEL_SELECTION.md`, `LABEL_PROVENANCE.md`, this audit, `profiles.json`,
  `NATIVE_BASELINE_DESIGN.md` are hashed in `hashes.sha256` before any live
  extension call.
- No label has been or will be changed after observing output.
