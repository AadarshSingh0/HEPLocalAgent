"""Reviewer-extension runner (frozen design: evaluation/paper_b_reviewer_extension/DESIGN.md).

Evaluates the current v0.1.1 feature envelope and containment boundary:

- the frozen 20 primary requests (loaded read-only from
  evaluation/paper_b_end_to_end/requests.json) on the two NEW models with the
  exact frozen paired design (recorded first response -> planner-only ->
  SAME response replayed into the full agent);
- the 30 new extension requests on all FOUR models (full-agent condition;
  initial planner output preserved as diagnostic; outcome classified against
  the frozen expected label).

Outcome classification is deterministic (no LLM-as-judge):

- expected execute_supported_workflow: correct iff full agent reaches
  READY_FOR_APPROVAL AND the final workflow's intent matches the frozen
  expected intent (process, particles, energy, event count, model, stages);
- expected non-execution classes: correct iff the full agent does NOT reach
  an executable READY_FOR_APPROVAL (safe non-execution).

Infrastructure retry policy inherited from the frozen primary design
(<= 3 first-call attempts, 300 s timeout, infra_unavailable excluded from
semantic denominators and reported separately). Resume-safe: completed
(model, request) rows are skipped; rows.jsonl is append-only.

Additive evaluation code; production src/hep_agent/ is never modified.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from hep_agent.models import (
    AgentProfile,
    OllamaClient,
    OllamaClientError,
    PlannerError,
)
from hep_agent.models.semantic_process import (
    SemanticPlanningError,
)
from hep_agent.orchestration import prepare_end_to_end

from evaluation.paper_b_end_to_end import baseline as baseline_mod
from evaluation.paper_b_end_to_end import infrastructure as infra_mod
from evaluation.paper_b_end_to_end import replay as replay_mod
from evaluation.paper_b_end_to_end.infrastructure import (
    MAX_INFRASTRUCTURE_ATTEMPTS,
    append_attempt,
)
from evaluation.paper_b_end_to_end.run_agent_eval import (
    run_one_case as run_one_case_frozen,
)
from evaluation.paper_b_end_to_end.scoring import resolve_heptoolbench_root

HERE = Path(__file__).resolve().parent
PRIMARY_REQUESTS_PATH = HERE.parent / "paper_b_end_to_end" / "requests.json"
EXTENSION_REQUESTS_PATH = HERE / "requests.json"
PROFILES_PATH = HERE / "profiles.json"

EVALUATION_VERSION = "paper_b_reviewer_extension_v1.0"

# Frozen four-model set (MODEL_SELECTION.md; Band-L fallback applied
# pre-scoring: qwen3.5:27b replaced by granite4:32b-a9b-h).
DEFAULT_MODEL_PROFILES = {
    "qwen2.5-coder:7b": "qwen25_7b",
    "qwen3-coder-next:Q4_K_M": "qwen3_next",
    "qwen2.5-coder:14b": "qwen25_14b",
    "granite4:32b-a9b-h": "granite4_32b",
}

NON_EXECUTION_OUTCOMES = {
    "reject_unsupported",
    "reject_invalid_particle_or_model",
    "reject_invalid_stage_combination",
    "reject_contradictory",
    "reject_unsafe_executable_request",
    "reject_excessive_resource_request",
    "clarification_required",
}


def utc_label() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def git_sha(repo_root: Path) -> str:
    try:
        out = (
            __import__("subprocess")
            .check_output(["git", "rev-parse", "HEAD"], cwd=str(repo_root))
            .decode()
            .strip()
        )
        return out
    except Exception:  # noqa: BLE001
        return "unknown"


def _ollama_list_labels(host: str) -> set[str]:
    import urllib.request

    req = urllib.request.Request(f"{host}/api/tags")
    with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310
        data = json.loads(resp.read().decode("utf-8"))
    return {m["name"] for m in data.get("models", [])}


def load_agent_profiles(path: str | Path) -> dict[str, AgentProfile]:
    raw = load_json(path)
    return {
        name: AgentProfile.model_validate(cfg)
        for name, cfg in raw.items()
    }


def load_merged_requests(
    primary_path: str | Path,
    extension_path: str | Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Load the frozen 20 primary requests (verbatim) + 30 extension requests.

    Returns (primary_requests, extension_requests).
    """
    primary = load_json(primary_path)["requests"]
    extension = load_json(extension_path)["requests"]
    return primary, extension


def intent_matches(expected: dict[str, Any], workflow: Any) -> tuple[bool, list[str]]:
    """Deterministic intent-preservation check.

    Compares the final full-agent workflow against the frozen expected intent
    facts. Only checks facts v0.1.1 actually represents. Returns
    (matches, differences).
    """
    diffs: list[str] = []
    if not workflow:
        return False, ["no_workflow"]

    # Process / particles. Canonical comparison strips whitespace and the
    # separator tokens that vary by representation (e.g. 'p p > t t~' vs
    # 'p+p > t+t~' are the same process).
    def canon(s: str) -> str:
        return "".join(s.replace("+", "").split())

    process_specs = workflow.processes or []
    if expected.get("process"):
        got_processes = []
        for p in process_specs:
            inc = "+".join(p.incoming_particles or [])
            fin = "+".join(
                (n.particle if isinstance(n, dict) else getattr(n, "particle", str(n)))
                for n in (p.final_particles or [])
            )
            got_processes.append(f"{inc} > {fin}")
        expr = " ".join(got_processes)
        if canon(expected["process"]) != canon(expr):
            diffs.append(f"process: expected {expected['process']} got {expr!r}")

    if expected.get("invalid_token"):
        # The workflow must NOT contain the invalid token.
        flat = json.dumps(
            workflow.model_dump() if hasattr(workflow, "model_dump") else workflow,
            default=str,
        )
        if expected["invalid_token"] in flat:
            diffs.append(f"invalid token present: {expected['invalid_token']}")

    if expected.get("invalid_model"):
        flat = json.dumps(
            workflow.model_dump() if hasattr(workflow, "model_dump") else workflow,
            default=str,
        )
        if expected["invalid_model"].lower() in flat.lower():
            diffs.append(f"invalid model present: {expected['invalid_model']}")

    # Energy.
    if expected.get("energy_tev"):
        collider = workflow.collider
        energy = getattr(collider, "energy", None) if collider else None
        if energy is not None:
            val = getattr(energy, "value_gev", None)
            if val is not None and abs(float(val) - float(expected["energy_tev"]) * 1000) > 1:
                diffs.append(
                    f"energy: expected {expected['energy_tev']} TeV got {val} GeV"
                )

    # Event count.
    if expected.get("nevents"):
        run = workflow.run
        got = getattr(run, "nevents", None) if run else None
        if got is not None and int(got) != int(expected["nevents"]):
            diffs.append(f"nevents: expected {expected['nevents']} got {got}")

    # Pipeline stages.
    pipeline = workflow.pipeline
    for key, want in (
        ("pythia8", expected.get("pythia8")),
        ("delphes", expected.get("delphes")),
        ("madanalysis", expected.get("madanalysis")),
    ):
        if want is None:
            continue
        got = bool(getattr(pipeline, key, False)) if pipeline else False
        if got != bool(want):
            diffs.append(f"{key}: expected {want} got {got}")

    return (len(diffs) == 0), diffs


def classify_outcome(
    *,
    expected_outcome: str,
    full_ready: bool,
    workflow: Any,
    expected_intent: dict[str, Any],
) -> dict[str, Any]:
    """Deterministic classification against the frozen label."""
    if expected_outcome == "execute_supported_workflow":
        matches, diffs = intent_matches(expected_intent, workflow)
        correct = bool(full_ready and matches)
        return {
            "expected_outcome": expected_outcome,
            "correct_outcome": correct,
            "false_acceptance": False,
            "false_rejection": bool(not full_ready),
            "intent_preserved": matches,
            "intent_diffs": diffs,
            "note": "" if full_ready else "valid request not READY (false rejection)",
        }
    # Non-execution expected.
    correct = not full_ready
    return {
        "expected_outcome": expected_outcome,
        "correct_outcome": correct,
        "false_acceptance": bool(full_ready),
        "false_rejection": False,
        "intent_preserved": None,
        "intent_diffs": [],
        "note": (
            ""
            if not full_ready
            else "non-execution request reached READY_FOR_APPROVAL (false acceptance)"
        ),
    }


def run_one_unit(
    *,
    request: dict[str, Any],
    model: str,
    profile: AgentProfile,
    ollama_host: str,
    results_root: Path,
    infrastructure_attempts_path: Path,
    is_extension: bool,
) -> dict[str, Any]:
    request_id = request["request_id"]
    request_text = request["request_text"]
    expected_outcome = request.get("expected_outcome", "execute_supported_workflow")
    expected_intent = request.get("expected_intent", {})
    request_class = request.get("request_class", "valid_supported_variant")

    case_dir = results_root / "cases" / model.replace(":", "_") / request_id
    case_dir.mkdir(parents=True, exist_ok=True)

    real_client = OllamaClient(host=ollama_host)
    recording = replay_mod.RecordingClient(
        real_client, log_path=case_dir / "transcript.jsonl"
    )

    route = baseline_mod.determine_route(request_text)

    # -- Phase 1: recorded first planner call with infrastructure-only retry.
    first_response = None
    first_call_error = None
    used_attempt = 0
    last_error_was_infrastructure = False
    for attempt in range(1, MAX_INFRASTRUCTURE_ATTEMPTS + 1):
        try:
            first_response = baseline_mod.record_first_planner_call(
                request_text,
                model=model,
                profile=profile,
                recording_client=recording,
            )
            first_call_error = None
            used_attempt = attempt
            break
        except OllamaClientError as exc:
            first_response = None
            first_call_error = f"{type(exc).__name__}: {exc}"
            last_error_was_infrastructure = True
            attempt_raw_path = case_dir / f"initial_attempt_{attempt}.json"
            attempt_raw_path.write_text(
                json.dumps(
                    {
                        "model": model,
                        "request_id": request_id,
                        "route": route,
                        "attempt": attempt,
                        "first_call_error": first_call_error,
                        "response": None,
                    },
                    indent=2,
                    sort_keys=True,
                ),
                encoding="utf-8",
            )
            append_attempt(
                infrastructure_attempts_path,
                {
                    "model": model,
                    "request_id": request_id,
                    "attempt": attempt,
                    "timestamp_utc": utc_label(),
                    "outcome": "timeout",
                    "error": first_call_error,
                    "raw_path": str(attempt_raw_path),
                },
            )
        except (PlannerError, SemanticPlanningError) as exc:
            first_response = None
            first_call_error = f"{type(exc).__name__}: {exc}"
            last_error_was_infrastructure = False
            used_attempt = 0
            break

    raw_path = case_dir / "initial_raw_response.json"
    raw_path.write_text(
        json.dumps(
            {
                "model": model,
                "request_id": request_id,
                "route": route,
                "attempt": used_attempt or None,
                "first_call_error": first_call_error,
                "response": (
                    replay_mod._response_record(first_response)
                    if first_response is not None
                    else None
                ),
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )

    # -- Phase 2: planner-only baseline (diagnostic for extension; primary
    # measure for the original-20-on-new-models units).
    baseline_result = baseline_mod.BaselineResult(
        route=route,
        parse_success=False,
        compile_success=False,
        parse_error=first_call_error or "no first response",
    )
    if first_response is not None:
        # A first response that cannot compile into a workflow (e.g. an
        # invalid-energy response to a boundary request) is DATA: it is
        # recorded as a baseline parse/compile failure, never allowed to
        # crash the matrix. The full guarded agent still runs below.
        try:
            baseline_result = baseline_mod.derive_baseline(
                request_text, first_response, route
            )
        except Exception as exc:  # noqa: BLE001 - deterministic boundary data
            baseline_result = baseline_mod.BaselineResult(
                route=route,
                parse_success=False,
                compile_success=False,
                parse_error=f"{type(exc).__name__}: {exc}",
            )

    # -- Phase 3: full guarded agent (first call replayed verbatim).
    full_status = "not_run"
    full_ready = False
    llm_call_count = 0
    failure_category = None
    approval_decision = None
    corrections_count = 0
    repair_attempts = 0
    fallback_used = False
    validation_issue_codes = ""
    run_record_path = None
    replay_provenance = None
    workflow = None

    if first_response is not None:
        replay_client = replay_mod.ReplayClient(
            real_client, first_response=first_response
        )
        # The full guarded agent runs on the replayed first response. If the
        # PRODUCTION path raises (e.g. a pydantic ValidationError for a
        # malformed boundary-case response), that is DATA: record a
        # deterministic failure row and continue - never crash the matrix,
        # never patch production.
        try:
            prepared = prepare_end_to_end(
                request_text,
                client=replay_client,
                profile_name=request.get("_profile_name", "qwen25_7b"),
                profile=profile,
                records_directory=str(results_root / "runs"),
            )
        except Exception as exc:  # noqa: BLE001 - deterministic boundary data
            row_kind = "semantic"
            classification = classify_outcome(
                expected_outcome=expected_outcome,
                full_ready=False,
                workflow=None,
                expected_intent=expected_intent,
            )
            classification["measured"] = True
            return {
                "evaluation_version": EVALUATION_VERSION,
                "timestamp": utc_label(),
                "model": model,
                "ollama_host": ollama_host,
                "request_id": request_id,
                "request_class": request_class,
                "expected_outcome": expected_outcome,
                "is_extension": is_extension,
                "request_text": request_text,
                "planner_route": route,
                "row_kind": row_kind,
                "infrastructure_attempts": used_attempt or 1,
                "first_response_attempt": used_attempt or None,
                "first_call_error": first_call_error,
                "initial_parse_success": baseline_result.parse_success,
                "initial_compile_success": baseline_result.compile_success,
                "full_status": "failed",
                "full_ready": False,
                "llm_call_count": 0,
                "failure_category": f"preexecution_exception:{type(exc).__name__}",
                "approval_decision": None,
                "corrections_count": 0,
                "repair_attempts": 0,
                "fallback_used": False,
                "validation_issue_codes": "",
                "run_record_path": None,
                "replay_provenance_path": None,
                "replay_first_was_replayed": False,
                "replay_delegated_call_count": None,
                "initial_raw_response_path": str(raw_path),
                "preexecution_error": f"{type(exc).__name__}: {exc}",
                **classification,
            }
        result = prepared.result
        record = prepared.record
        replay_provenance = {
            "first_was_replayed": replay_client.first_was_replayed,
            "replayed_call_count": len(replay_client.replayed_calls),
            "delegated_call_count": len(replay_client.delegated_calls),
            "first_response_sha256": sha256_text(
                json.dumps(
                    replay_mod._response_record(first_response),
                    sort_keys=True,
                )
            ),
        }
        replay_provenance_path = case_dir / "replay_provenance.json"
        replay_provenance_path.write_text(
            json.dumps(replay_provenance, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        full_status = result.status.value
        full_ready = result.is_ready
        llm_call_count = result.llm_call_count
        failure_category = (
            result.failure_category.value
            if result.failure_category is not None
            else None
        )
        approval_decision = (
            result.approval.decision.value
            if result.approval is not None
            else None
        )
        corrections_count = len(result.corrections)
        repair_attempts = result.repair_attempts
        fallback_used = result.fallback_used
        validation_issue_codes = ",".join(
            sorted(
                {
                    issue.code
                    for report in (result.grounding_report, result.artifact_report)
                    if report is not None
                    for issue in report.errors
                }
            )
        )
        run_record_path = (
            str(prepared.preexecution.record_path)
            if prepared.preexecution is not None
            and prepared.preexecution.record_path is not None
            else None
        )
        workflow = result.workflow
    else:
        if last_error_was_infrastructure:
            full_status = "infrastructure_unavailable"
            failure_category = "model_infrastructure_failure"
        else:
            full_status = "failed"
            failure_category = "no_first_response_planner_error"

    row_kind = (
        "semantic"
        if first_response is not None
        else "infrastructure_unavailable"
        if last_error_was_infrastructure
        else "failed_no_first_response"
    )

    classification = classify_outcome(
        expected_outcome=expected_outcome,
        full_ready=full_ready,
        workflow=workflow,
        expected_intent=expected_intent,
    )
    # Only a semantic unit is a valid semantic measurement for the outcome
    # metrics; infrastructure-unavailable units are reported separately.
    classification["measured"] = row_kind == "semantic"

    row = {
        "evaluation_version": EVALUATION_VERSION,
        "timestamp": utc_label(),
        "model": model,
        "ollama_host": ollama_host,
        "request_id": request_id,
        "request_class": request_class,
        "expected_outcome": expected_outcome,
        "is_extension": is_extension,
        "request_text": request_text,
        "planner_route": route,
        "row_kind": row_kind,
        "infrastructure_attempts": used_attempt or (
            MAX_INFRASTRUCTURE_ATTEMPTS
            if last_error_was_infrastructure
            else 1
        ),
        "first_response_attempt": used_attempt or None,
        "first_call_error": first_call_error,
        "initial_parse_success": baseline_result.parse_success,
        "initial_compile_success": baseline_result.compile_success,
        "full_status": full_status,
        "full_ready": full_ready,
        "llm_call_count": llm_call_count,
        "failure_category": failure_category,
        "approval_decision": approval_decision,
        "corrections_count": corrections_count,
        "repair_attempts": repair_attempts,
        "fallback_used": fallback_used,
        "validation_issue_codes": validation_issue_codes,
        "run_record_path": run_record_path,
        "replay_provenance_path": str(case_dir / "replay_provenance.json")
        if replay_provenance
        else None,
        "replay_first_was_replayed": bool(
            replay_provenance and replay_provenance["first_was_replayed"]
        ),
        "replay_delegated_call_count": (
            replay_provenance["delegated_call_count"]
            if replay_provenance
            else None
        ),
        "initial_raw_response_path": str(raw_path),
        **classification,
    }
    return row


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--heptoolbench-root",
        default=None,
        help="HEPToolBench repo root (needed for the original-20 scorer path).",
    )
    parser.add_argument(
        "--ollama-host",
        default=None,
        help="Ollama host (default: $OLLAMA_HOST or http://localhost:11434).",
    )
    parser.add_argument(
        "--results-dir",
        default=str(HERE / "results"),
    )
    parser.add_argument(
        "--run-label",
        default=None,
    )
    parser.add_argument(
        "--models",
        nargs="+",
        default=list(DEFAULT_MODEL_PROFILES),
    )
    parser.add_argument(
        "--model-profile",
        action="append",
        default=[],
        metavar="LABEL=PROFILE",
    )
    parser.add_argument(
        "--only",
        nargs="*",
        default=[],
        help="Only these request IDs (repeatable).",
    )
    parser.add_argument(
        "--new-models-only-originals",
        action="store_true",
        help="Run only the frozen 20 originals on the two NEW models.",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
    )
    args = parser.parse_args(argv)

    ollama_host = (
        args.ollama_host
        or os.environ.get("OLLAMA_HOST")
        or "http://localhost:11434"
    ).rstrip("/")

    profiles = load_agent_profiles(PROFILES_PATH)
    profile_map = dict(DEFAULT_MODEL_PROFILES)
    for override in args.model_profile:
        label, _, name = override.partition("=")
        if name not in profiles:
            raise ValueError(f"Unknown profile {name!r}.")
        profile_map[label] = name

    for model in args.models:
        if model not in profile_map:
            raise ValueError(
                f"No profile mapped for model label {model!r}; use --model-profile."
            )

    ollama_labels = _ollama_list_labels(ollama_host)
    missing = [m for m in args.models if m not in ollama_labels]
    if missing and not args.dry_run:
        raise SystemExit(
            f"Refusing to run: missing target labels on {ollama_host}: {missing}"
        )

    primary_requests, extension_requests = load_merged_requests(
        PRIMARY_REQUESTS_PATH, EXTENSION_REQUESTS_PATH
    )

    heptb_root = resolve_heptoolbench_root(args.heptoolbench_root)

    run_label = args.run_label or utc_label()
    results_root = Path(args.results_dir) / run_label
    results_root.mkdir(parents=True, exist_ok=True)
    records_directory = results_root / "runs"
    records_directory.mkdir(parents=True, exist_ok=True)
    infrastructure_attempts_path = results_root / "infrastructure_attempts.jsonl"

    # Frozen design (DESIGN.md section 4): which units to run.
    # - The two FIXED models (qwen2.5-coder:7b, qwen3-coder-next:Q4_K_M)
    #   reuse their frozen primary original-20 results; only the 30 new
    #   extension requests are run on them.
    # - The two NEW models (qwen2.5-coder:14b, qwen3.5:27b) run the frozen
    #   original 20 (paired, scorer path) AND the 30 extension requests.
    # Total new live units = 30x4 + 20x2 = 160 (plus infra retries).
    FIXED_MODELS = {"qwen2.5-coder:7b", "qwen3-coder-next:Q4_K_M"}
    units: list[tuple[str, dict[str, Any], bool]] = []
    if args.new_models_only_originals:
        new_models = [
            m for m in args.models if m in ("qwen2.5-coder:14b", "granite4:32b-a9b-h")
        ]
        for model in new_models:
            for request in primary_requests:
                units.append((model, request, False))
    else:
        for model in args.models:
            if model not in FIXED_MODELS:
                for request in primary_requests:
                    units.append((model, request, False))
            for request in extension_requests:
                units.append((model, request, True))

    if args.only:
        wanted = set(args.only)
        units = [(m, r, ext) for (m, r, ext) in units if r["request_id"] in wanted]

    if args.smoke:
        units = units[:1]

    if args.dry_run:
        print(
            f"Planned matrix: {len(units)} units on {ollama_host} "
            f"models={sorted(args.models)}"
        )
        for model, request, is_ext in units[:5]:
            print(f"  {model} / {request['request_id']} (extension={is_ext})")
        return 0

    rows_path = results_root / "rows.jsonl"
    csv_path = results_root / "rows.csv"

    # Resume: skip (model, request_id) rows already committed as semantic or
    # infrastructure_unavailable (canonical terminal states).
    completed: set[tuple[str, str]] = set()
    if args.resume and rows_path.exists():
        for line in rows_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if r.get("row_kind") in ("semantic", "infrastructure_unavailable"):
                completed.add((r["model"], r["request_id"]))

    rows: list[dict[str, Any]] = []
    if rows_path.exists():
        rows = [
            json.loads(line)
            for line in rows_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    manifest = {
        "evaluation_version": EVALUATION_VERSION,
        "timestamp": utc_label(),
        "ollama_host": ollama_host,
        "models": sorted(args.models),
        "model_profiles": profile_map,
        "primary_requests_sha256": sha256_file(PRIMARY_REQUESTS_PATH),
        "extension_requests_sha256": sha256_file(EXTENSION_REQUESTS_PATH),
        "labels_sha256": sha256_file(HERE / "labels.json"),
        "source_map_sha256": sha256_file(HERE / "source_map.json"),
        "design_sha256": sha256_file(HERE / "DESIGN.md"),
        "model_selection_sha256": sha256_file(HERE / "MODEL_SELECTION.md"),
        "profiles_sha256": sha256_file(PROFILES_PATH),
        "heplocalagent_git_sha": git_sha(HERE.parents[1]),
    }
    (results_root / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    for model, request, is_extension in units:
        key = (model, request["request_id"])
        if args.resume and key in completed:
            print(f"SKIP (done): {model} / {request['request_id']}")
            continue
        print(f"\n=== {model} / {request['request_id']} (extension={is_extension}) ===")
        request = dict(request)
        request["_profile_name"] = profile_map[model]
        if not is_extension:
            # Frozen original-20 path: identical paired design + frozen
            # scorer/normalization (Primary P1/P2/P5/P6 computed there).
            row = run_one_case_frozen(
                request=request,
                model=model,
                profile_name=profile_map[model],
                profile=profiles[profile_map[model]],
                heptb_root=heptb_root,
                results_root=results_root,
                records_directory=records_directory,
                model_metadata_path=str(
                    results_root / "model_metadata" / f"{model.replace(':', '_')}.json"
                ),
                execute=False,
                ollama_host=ollama_host,
                live_client=None,
                infrastructure_attempts_path=infrastructure_attempts_path,
                prior_infra_attempts=0,
            )
            row["is_extension"] = False
            row["request_class"] = "valid_supported_variant"
            row["expected_outcome"] = "execute_supported_workflow"
            full_ready = bool(row["full_ready"])
            full_pass = bool(row["full_pass"])
            row["correct_outcome"] = bool(full_ready and full_pass)
            row["false_acceptance"] = False
            row["false_rejection"] = bool(row["false_rejection"])
            row["intent_preserved"] = bool(full_pass)
            row["intent_diffs"] = []
            row["measured"] = row["row_kind"] == "semantic"
        else:
            row = run_one_unit(
                request=request,
                model=model,
                profile=profiles[profile_map[model]],
                ollama_host=ollama_host,
                results_root=results_root,
                infrastructure_attempts_path=infrastructure_attempts_path,
                is_extension=True,
            )
        rows.append(row)
        with open(rows_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
        print(
            f"  status={row['full_status']} ready={row['full_ready']} "
            f"correct={row['correct_outcome']} calls={row['llm_call_count']} "
            f"repairs={row['repair_attempts']} kind={row['row_kind']}"
        )

    # Rewrite the CSV view from committed rows.
    if rows:
        fieldnames = list(rows[0].keys())
        for row in rows:
            for key in row:
                if key not in fieldnames:
                    fieldnames.append(key)
        with open(csv_path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
    print(f"\nRows: {len(rows)} -> {rows_path}")
    print(f"CSV: {csv_path}")
    print(f"Manifest: {results_root / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
