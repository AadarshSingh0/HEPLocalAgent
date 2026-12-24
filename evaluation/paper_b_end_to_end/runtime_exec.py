"""Evaluation-only runtime executor for the frozen 7-case HEP-runtime subset.

Reconstructs each eligible case's execution state EXACTLY from the persisted
run record of the frozen primary matrix (results/20260815T110701Z) and runs it
through the released production execution machinery (execute_prepared) on the
clone-owned managed stack (.hep-stack).

Guarantees:
- ZERO model calls: no Ollama client is constructed; nothing is re-planned.
- The artifact presented to the executor is rebuilt deterministically from the
  persisted WorkflowIntent and verified byte-identical (SHA-256) to the saved
  full-agent artifact that reached the approval gate in the primary matrix.
- Only the production execute_prepared path and managed stack are used.

This is additive evaluation code; production src/hep_agent/ is not modified.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import time
from pathlib import Path
from typing import Any

from hep_agent.builders import build_madgraph_workflow_artifact
from hep_agent.orchestration.approval import (
    ApprovalDecision,
    ApprovalResult,
)
from hep_agent.orchestration.end_to_end import (
    PreparedEndToEnd,
    execute_prepared,
)
from hep_agent.orchestration.preexecution import (
    PreExecutionResult,
    PreExecutionStatus,
)
from hep_agent.orchestration.run_record import (
    PreExecutionRunRecord,
    RecordedPreExecution,
)
from hep_agent.runtime import load_stack_manifest
from hep_agent.schemas import WorkflowIntent

from evaluation.paper_b_end_to_end.infrastructure import classify_row

ELIGIBLE_CASES = [
    ("qwen2.5-coder:7b", "drell_yan_01"),
    ("qwen2.5-coder:7b", "top_pair_01"),
    ("qwen2.5-coder:7b", "higgs_jet_01"),
    ("qwen3-coder-next:Q4_K_M", "drell_yan_01"),
    ("qwen3-coder-next:Q4_K_M", "top_pair_01"),
    ("qwen3-coder-next:Q4_K_M", "higgs_jet_01"),
    ("qwen3-coder-next:Q4_K_M", "ttbar_workflow_01"),
]


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def sha256_file(path: str | Path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def build_approval(approval_dict: dict[str, Any]) -> ApprovalResult:
    decision = ApprovalDecision(approval_dict["decision"])
    reasons = tuple(approval_dict.get("reasons") or ())
    delay = approval_dict.get("auto_confirm_delay_seconds")
    return ApprovalResult(
        decision=decision,
        reasons=reasons,
        auto_confirm_delay_seconds=delay,
    )


def reconstruct_case(
    row: dict[str, Any],
    run_record_path: str | Path,
    saved_artifact_path: str | Path,
) -> tuple[PreparedEndToEnd, str, str]:
    """Rebuild a PreparedEndToEnd from the persisted run record only.

    Returns (prepared, saved_sha256, executed_sha256). Raises RuntimeError if
    the rebuilt artifact is not byte-identical to the saved approved artifact.
    """

    record_dict = json.loads(Path(run_record_path).read_text(encoding="utf-8"))
    record = PreExecutionRunRecord.model_validate(record_dict)

    workflow_dict = record.workflow
    if workflow_dict is None:
        raise RuntimeError("Run record has no persisted workflow.")
    workflow = WorkflowIntent.model_validate(workflow_dict)

    artifact = build_madgraph_workflow_artifact(workflow)

    saved_bytes = Path(saved_artifact_path).read_bytes()
    saved_sha = sha256_bytes(saved_bytes)
    executed_bytes = artifact.text.encode("utf-8")
    executed_sha = sha256_bytes(executed_bytes)

    if saved_bytes != executed_bytes:
        raise RuntimeError(
            "Rebuilt artifact is not byte-identical to the saved approved "
            f"artifact: saved={saved_sha} executed={executed_sha}"
        )

    approval = None
    if record.approval is not None:
        approval = build_approval(record.approval)

    result = PreExecutionResult(
        status=PreExecutionStatus.READY_FOR_APPROVAL,
        user_request=record.user_request,
        workflow=workflow,
        artifact=artifact,
        approval=approval,
    )

    recorded = RecordedPreExecution(
        result=result,
        record=record,
        record_path=Path(run_record_path),
    )

    prepared = PreparedEndToEnd(
        preexecution=recorded,
        preexecution_wall_time_seconds=0.0,
    )
    return prepared, saved_sha, executed_sha


def run_case(
    prepared: PreparedEndToEnd,
    *,
    mg5_executable: str | Path,
    madanalysis_executable: str | Path,
    records_directory: str | Path,
    executions_directory: str | Path,
    analyses_directory: str | Path,
    project_root: str | Path,
    stack_manifest: str | Path,
    analysis_timeout_seconds: float,
) -> dict[str, Any]:
    # CRITICAL: the execution-updated run record must NEVER overwrite the
    # frozen primary run record in the primary runs/ directory. The
    # reconstruction loads the primary record (read-only) and the executor
    # writes the updated record into the SEPARATE runtime_records directory.
    start = time.perf_counter()
    final = execute_prepared(
        prepared,
        approved=True,
        mg5_executable=mg5_executable,
        madanalysis_executable=madanalysis_executable,
        records_directory=records_directory,
        executions_directory=executions_directory,
        analyses_directory=analyses_directory,
        project_root=project_root,
        analysis_timeout_seconds=analysis_timeout_seconds,
        stack_manifest=stack_manifest,
    )
    elapsed = time.perf_counter() - start
    record = final.final_record
    return {
        "execution_status": final.status.value,
        "execution_success": final.success,
        "execution_wall_time_seconds": round(elapsed, 2),
        "record_status": record.status if record else None,
        "record_run_id": record.run_id if record else None,
        "lhe_verified": bool(record and record.primary_lhe_file),
        "hepmc_verified": bool(record and record.showered_hepmc_file),
        "root_verified": bool(record and record.detector_root_file),
        "analysis_success": record.analysis_success if record else None,
        "generated_event_count": record.generated_event_count if record else None,
        "cross_section_pb": record.cross_section_pb if record else None,
        "execution_directory": record.execution_directory if record else None,
        "command_script_path": record.command_script_path if record else None,
        "stdout_path": record.stdout_path if record else None,
        "stderr_path": record.stderr_path if record else None,
        "primary_lhe_file": record.primary_lhe_file if record else None,
        "showered_hepmc_file": record.showered_hepmc_file if record else None,
        "detector_root_file": record.detector_root_file if record else None,
        "missing_requested_outputs": (
            list(record.missing_requested_outputs) if record else []
        ),
        "execution_failure_category": (
            record.execution_failure_category if record else None
        ),
        "execution_returncode": record.execution_returncode if record else None,
        "execution_warnings": list(record.execution_warnings or []),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--results-dir", required=True)
    parser.add_argument("--output", required=True, help="runtime_subset_results.csv")
    parser.add_argument("--cases", default="eligible", choices=["eligible", "smoke"])
    parser.add_argument("--smoke-model", default="qwen2.5-coder:7b")
    parser.add_argument("--smoke-request", default="drell_yan_01")
    parser.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="MODEL|REQUEST_ID",
        help="Run ONLY these case(s) (repeatable). Overrides --cases.",
    )
    parser.add_argument("--analysis-timeout-seconds", type=float, default=600.0)
    parser.add_argument(
        "--min-free-heavy-gb",
        type=float,
        default=None,
        help="Override the heavy-case free-space threshold (GB). Frozen default 25.",
    )
    parser.add_argument(
        "--min-free-light-gb",
        type=float,
        default=None,
        help="Override the light-case free-space threshold (GB). Frozen default 10.",
    )
    args = parser.parse_args(argv)

    results_dir = Path(args.results_dir)
    rows_path = results_dir / "rows.csv"
    rows = list(csv.DictReader(open(rows_path, encoding="utf-8")))

    if args.only:
        cases = [tuple(spec.split("|", 1)) for spec in args.only]
    elif args.cases == "smoke":
        cases = [(args.smoke_model, args.smoke_request)]
    else:
        cases = ELIGIBLE_CASES

    # repo root = evaluation/paper_b_end_to_end/runtime_exec.py -> parents[2]
    project_root = Path(__file__).resolve().parents[2]
    stack_manifest = project_root / ".hep-stack" / "manifest.json"
    manifest = load_stack_manifest(stack_manifest)
    mg5_executable = manifest.executable("madgraph")
    madanalysis_executable = manifest.executable("madanalysis5")
    # CRITICAL: execution-updated run records go to a SEPARATE directory.
    # The frozen primary runs/ directory is read-only for this phase.
    records_directory = results_dir / "runtime_records"
    executions_directory = results_dir / "runtime_executions"
    analyses_directory = results_dir / "runtime_analyses"
    evidence_directory = results_dir / "runtime_evidence"
    records_directory.mkdir(parents=True, exist_ok=True)
    executions_directory.mkdir(parents=True, exist_ok=True)
    analyses_directory.mkdir(parents=True, exist_ok=True)
    evidence_directory.mkdir(parents=True, exist_ok=True)

    from evaluation.paper_b_end_to_end.disk_manage import (
        capture_evidence,
        cleanup_execution_directory,
        require_free_space,
    )

    output_rows: list[dict[str, Any]] = []
    for model, request_id in cases:
        matches = [
            r for r in rows if r["model"] == model and r["request_id"] == request_id
        ]
        if not matches:
            print(f"SKIP (no row): {model} / {request_id}")
            continue
        row = matches[-1]
        if classify_row(row) != "semantic":
            print(f"SKIP (not semantic): {model} / {request_id}")
            continue
        if row.get("full_ready") != "True" or row.get("full_pass") != "True":
            print(f"SKIP (not eligible): {model} / {request_id}")
            continue

        run_record_path = results_dir / row["run_record_path"]
        saved_artifact_path = results_dir / row["full_artifact_path"]
        print(f"\n=== EXECUTING {model} / {request_id} ===")
        prepared, saved_sha, executed_sha = reconstruct_case(
            row, run_record_path, saved_artifact_path
        )
        workflow = prepared.preexecution.result.workflow
        pipeline = workflow.pipeline if workflow.pipeline else {}
        heavy = bool(pipeline.pythia8 or pipeline.delphes)
        nevents = workflow.run.nevents if workflow.run else None

        # Frozen disk-safety guard: one case at a time; require a safe minimum
        # of free space BEFORE starting a Pythia/Delphes case. Thresholds can
        # be overridden per-invocation (used for the 10k-event heavy cases whose
        # real transient need is ~3-5 GB; the 100k case keeps >=30 GB).
        ok, free_gb, required_gb = require_free_space(
            heavy=heavy,
            min_free_gb_heavy=args.min_free_heavy_gb,
            min_free_gb_light=args.min_free_light_gb,
        )
        if not ok:
            print(
                f"  SKIP (insufficient disk): free={free_gb} GB < required={required_gb} GB "
                f"for heavy={heavy} case"
            )
            outcome = {
                "execution_status": "not_attempted_insufficient_disk",
                "execution_success": False,
                "execution_wall_time_seconds": 0.0,
                "record_status": None,
                "record_run_id": None,
                "lhe_verified": False,
                "hepmc_verified": False,
                "root_verified": False,
                "analysis_success": None,
                "generated_event_count": None,
                "cross_section_pb": None,
                "execution_directory": None,
                "command_script_path": None,
                "stdout_path": None,
                "stderr_path": None,
                "primary_lhe_file": None,
                "showered_hepmc_file": None,
                "detector_root_file": None,
                "missing_requested_outputs": [],
                "execution_failure_category": "insufficient_disk",
                "execution_returncode": None,
                "execution_warnings": [f"free={free_gb} GB < required={required_gb} GB"],
            }
        else:
            outcome = run_case(
                prepared,
                mg5_executable=mg5_executable,
                madanalysis_executable=madanalysis_executable,
                records_directory=records_directory,
                executions_directory=executions_directory,
                analyses_directory=analyses_directory,
                project_root=project_root,
                stack_manifest=stack_manifest,
                analysis_timeout_seconds=args.analysis_timeout_seconds,
            )
        outcome.update(
            {
                "model": model,
                "request_id": request_id,
                "workflow_family": row["workflow_family"],
                "saved_full_artifact_path": str(saved_artifact_path),
                "saved_full_artifact_sha256": saved_sha,
                "executed_artifact_sha256": executed_sha,
                "hash_match": saved_sha == executed_sha,
                "pythia_requested": bool(pipeline.pythia8),
                "delphes_requested": bool(pipeline.delphes),
                "madanalysis_requested": bool(pipeline.madanalysis),
                "nevents": nevents,
                "free_gb_before": free_gb,
            }
        )
        output_rows.append(outcome)
        print(
            f"  status={outcome['execution_status']} success={outcome['execution_success']} "
            f"lhe={outcome['lhe_verified']} hepmc={outcome['hepmc_verified']} "
            f"root={outcome['root_verified']} events={outcome['generated_event_count']} "
            f"xs={outcome['cross_section_pb']} secs={outcome['execution_wall_time_seconds']}"
        )
        # Capture small scientific evidence BEFORE any cleanup, then remove
        # large transient working data (PY8 splits, temporary shower files).
        case_key = f"{model.replace(':', '_')}__{request_id}"
        evidence_file = capture_evidence(case_key, outcome, evidence_directory)
        cleanup_summary = cleanup_execution_directory(
            outcome.get("execution_directory")
        )
        print(f"  evidence={evidence_file} cleanup_removed={len(cleanup_summary['removed'])}")

    fieldnames = [
        "model",
        "request_id",
        "workflow_family",
        "saved_full_artifact_path",
        "saved_full_artifact_sha256",
        "executed_artifact_sha256",
        "hash_match",
        "pythia_requested",
        "delphes_requested",
        "madanalysis_requested",
        "nevents",
        "free_gb_before",
        "execution_status",
        "execution_success",
        "execution_wall_time_seconds",
        "record_status",
        "record_run_id",
        "lhe_verified",
        "hepmc_verified",
        "root_verified",
        "analysis_success",
        "generated_event_count",
        "cross_section_pb",
        "execution_directory",
        "command_script_path",
        "stdout_path",
        "stderr_path",
        "primary_lhe_file",
        "showered_hepmc_file",
        "detector_root_file",
        "missing_requested_outputs",
        "execution_failure_category",
        "execution_returncode",
        "execution_warnings",
    ]
    with open(args.output, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in output_rows:
            writer.writerow(row)
    print(f"\nWritten: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
