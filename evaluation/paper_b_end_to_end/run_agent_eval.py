"""Run the paper-B end-to-end paired evaluation against a live Ollama server.

Procedure per (model, request):

1. Recording: one real planner call through a ``RecordingClient``; the raw
   response is saved (this is the identical first proposal).
2. Planner-only baseline: derived from that recorded response alone
   (parse + deterministic compile, no rescue), scored with the unmodified
   HEPToolBench scorer (normalized PRIMARY + raw SECONDARY + physics
   diagnostic).
3. Full guarded agent: ``prepare_end_to_end`` with a ``ReplayClient`` whose
   first call returns the recorded response verbatim; repairs/fallback go to
   the real server. The result and run record are saved, then the final
   artifact is scored identically.

One immutable row per (model, request) is written to ``rows.jsonl`` and
``rows.csv``; completed rows are never overwritten (resume-safe). A
reproducibility manifest is written per run.

Live models are never substituted: if a requested label is not installed the
run refuses. Execution (``--execute``) is OFF by default and only uses
HEPLocalAgent's managed-stack execution path.

Usage (from the HEPLocalAgent repository root):

    PYTHONPATH=src python -m evaluation.paper_b_end_to_end.run_agent_eval \
        --heptoolbench-root /path/to/HEPToolBench
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from hep_agent.models import (
    AgentProfile,
    OllamaClient,
    OllamaClientError,
    PlannerError,
    load_agent_profiles,
)
from hep_agent.models.semantic_process import (
    SemanticPlanningError,
)
from hep_agent.orchestration import prepare_end_to_end

from evaluation.paper_b_end_to_end import baseline as baseline_mod
from evaluation.paper_b_end_to_end import infrastructure as infra_mod
from evaluation.paper_b_end_to_end import replay as replay_mod
from evaluation.paper_b_end_to_end.scoring import (
    resolve_heptoolbench_root,
    score_artifact_pair,
    scorer_path,
)

EVALUATION_VERSION = "paper_b_end_to_end_v1.0"

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]  # <repo>/evaluation/paper_b_end_to_end -> <repo>

DEFAULT_MODEL_PROFILES = {
    "qwen2.5-coder:7b": "qwen25_7b",
    "qwen3-coder-next:Q4_K_M": "qwen3_next",
    "llama3.3:70b": "llama33_70b",
}

ROW_COLUMNS = [
    "evaluation_version",
    "timestamp",
    "heplocalagent_git_sha",
    "heptoolbench_git_sha",
    "model",
    "ollama_host",
    "model_metadata_path",
    "request_id",
    "workflow_family",
    "paraphrase_index",
    "request_text",
    "benchmark_task_id",
    "scorer_path",
    "planner_route",
    "initial_model_raw_path",
    "initial_parse_success",
    "initial_compile_success",
    "initial_artifact_path",
    "initial_score",
    "initial_pass",
    "initial_score_raw",
    "initial_pass_raw",
    "initial_physics_ok",
    "full_status",
    "full_ready",
    "full_artifact_path",
    "full_score",
    "full_pass",
    "full_score_raw",
    "full_pass_raw",
    "full_physics_ok",
    "approval_decision",
    "corrections_count",
    "repair_attempts",
    "fallback_used",
    "llm_call_count",
    "failure_category",
    "row_kind",
    "infrastructure_attempts",
    "first_response_attempt",
    "first_call_error",
    "infrastructure_attempts_path",
    "validation_issue_codes",
    "run_record_path",
    "replay_provenance_path",
    "replay_first_was_replayed",
    "replay_delegated_call_count",
    "invalid_passed",
    "false_rejection",
    "recovered_initial_failure",
    "invalid_passed_raw",
    "false_rejection_raw",
    "recovered_initial_failure_raw",
    "execution_status",
    "execution_success",
    "lhe_verified",
    "hepmc_verified",
    "root_verified",
    "analysis_success",
    "cross_section",
    "generated_events",
    "runtime_seconds",
]


def _utc_label() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _git_sha(repo: Path) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if completed.returncode == 0:
            return completed.stdout.strip()
    except Exception:
        pass
    return None


def _git_dirty(repo: Path) -> bool | None:
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if completed.returncode == 0:
            return bool(completed.stdout.strip())
    except Exception:
        pass
    return None


def _ollama_tags(host: str) -> list[dict[str, Any]]:
    """Query the configured Ollama host's /api/tags endpoint."""

    url = host.rstrip("/") + "/api/tags"
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        raise SystemExit(
            f"Cannot reach Ollama at {host} (GET {url}): {reason}. "
            "Check OLLAMA_HOST / --ollama-host."
        ) from exc
    except (TimeoutError, OSError) as exc:
        raise SystemExit(
            f"Cannot reach Ollama at {host} (GET {url}): {exc}."
        ) from exc
    models = payload.get("models", [])
    if not isinstance(models, list):
        raise SystemExit(
            f"Ollama at {host} returned an invalid /api/tags payload."
        )
    return models


def _ollama_list_labels(host: str) -> dict[str, str]:
    """Return installed model label -> model id from the remote host."""

    labels: dict[str, str] = {}
    for item in _ollama_tags(host):
        name = item.get("name") or item.get("model")
        if isinstance(name, str) and name.strip():
            labels[name.strip()] = item.get("model", "")
    return labels


def _ollama_show(host: str, model: str) -> dict[str, Any] | None:
    """Query the remote host's /api/show for one model."""

    url = host.rstrip("/") + "/api/show"
    request = urllib.request.Request(
        url,
        data=json.dumps({"name": model}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 - metadata is best-effort
        return None


def _sanitize_label(model: str) -> str:
    return model.replace(":", "_").replace("/", "_")


def load_requests(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    requests = payload.get("requests")
    if not isinstance(requests, list) or not requests:
        raise ValueError("requests.json must contain a non-empty 'requests' list.")
    return requests


def write_rows_csv(rows_path: Path, rows: list[dict[str, Any]]) -> None:
    with rows_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=ROW_COLUMNS, extrasaction="ignore"
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def load_rows(rows_path: Path) -> list[dict[str, Any]]:
    if not rows_path.is_file():
        return []
    return [
        json.loads(line)
        for line in rows_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def row_key(row: dict[str, Any]) -> tuple[str, str]:
    return (str(row["model"]), str(row["request_id"]))


def write_manifest(
    manifest_path: Path,
    *,
    models: list[str],
    heptb_root: Path,
    profiles: dict[str, AgentProfile],
    profile_map: dict[str, str],
    requests: list[dict[str, Any]],
    ollama_labels: dict[str, str],
    ollama_host: str | None = None,
    preserve_existing: bool = False,
) -> None:
    if preserve_existing and manifest_path.is_file():
        # Resume into an existing run: keep the original manifest (including
        # its run_created_utc) so the provenance of the completed rows is
        # never rewritten.
        return
    requests_sha = _sha256_bytes(
        json.dumps(requests, sort_keys=True).encode("utf-8")
    )
    scorer_shas: dict[str, str] = {}
    task_map = json.loads(
        (HERE / "task_map.json").read_text(encoding="utf-8")
    )
    for entry in task_map["families"].values():
        task_id = entry["benchmark_task_id"]
        scorer_shas[task_id] = _sha256_file(scorer_path(heptb_root, task_id))

    manifest: dict[str, Any] = {
        "evaluation_version": EVALUATION_VERSION,
        "run_created_utc": _utc_label(),
        "heplocalagent_git_sha": _git_sha(REPO_ROOT),
        "heplocalagent_git_dirty": _git_dirty(REPO_ROOT),
        "heptoolbench_git_sha": _git_sha(heptb_root),
        "heptoolbench_git_dirty": _git_dirty(heptb_root),
        "heptoolbench_root": str(heptb_root),
        "os": platform.system(),
        "platform": platform.platform(),
        "python_version": platform.python_version(),
        "ollama_host": ollama_host or os.environ.get(
            "OLLAMA_HOST", "http://localhost:11434"
        ),
        "ollama_installed_labels": ollama_labels,
        "models": models,
        "profiles": {
            name: profile.model_dump(mode="json")
            for name, profile in profiles.items()
        },
        "model_profile_map": profile_map,
        "retry_repair_limits": {
            "max_repairs": 2,
            "max_planner_attempts": 2,
        },
        "infrastructure_retry": {
            "policy": (
                "retry ONLY when no usable first planner response was "
                "obtained because of a transport/server/Ollama timeout "
                "(OllamaClientError); identical model/request/host/timeout/"
                "settings; never for bad physics/scorer/parse/validation"
            ),
            "max_total_first_call_attempts": (
                infra_mod.MAX_INFRASTRUCTURE_ATTEMPTS
            ),
            "timeout_seconds_unchanged": True,
            "attempts_file": "infrastructure_attempts.jsonl",
            "excluded_from_semantic_denominators": True,
        },
        "fallback_model": None,
        "timeouts_seconds": {
            "planner_primary": profiles[profile_map[models[0]]].primary_timeout_seconds
            if models
            else None,
        },
        "generation_settings": {
            "note": "Recorded from HEPLocalAgent source; no Ollama random seed is set by the agent.",
            "structured_planner": {"temperature": 0.0, "num_predict": 4096},
            "semantic_planner": {"temperature": 0.0, "num_predict": 300},
        },
        "requests_sha256": requests_sha,
        "request_count": len(requests),
        "scorer_sha256": scorer_shas,
    }

    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def score_artifact_or_raise(
    heptb_root: Path,
    artifact_text: str,
    *,
    family: str,
    task_id: str,
    case_dir: Path,
    label: str,
) -> dict[str, Any]:
    return score_artifact_pair(
        artifact_text,
        family=family,
        task_id=task_id,
        heptb_root=heptb_root,
        directory=case_dir,
        label=label,
    )


def run_one_case(
    *,
    request: dict[str, Any],
    model: str,
    profile_name: str,
    profile: AgentProfile,
    heptb_root: Path,
    results_root: Path,
    records_directory: Path,
    model_metadata_path: str,
    execute: bool,
    ollama_host: str,
    live_client: OllamaClient | None = None,
    infrastructure_attempts_path: Path | None = None,
    prior_infra_attempts: int = 0,
) -> dict[str, Any]:
    request_id = request["request_id"]
    family = request["workflow_family"]
    task_id = request["source_benchmark_task"]
    request_text = request["request_text"]

    case_dir = results_root / "cases" / _sanitize_label(model) / request_id
    case_dir.mkdir(parents=True, exist_ok=True)

    real_client = live_client or OllamaClient(host=ollama_host)
    recording = replay_mod.RecordingClient(
        real_client, log_path=case_dir / "transcript.jsonl"
    )

    route = baseline_mod.determine_route(request_text)

    # -- Phase 1: recorded first planner call with infrastructure-only retry.
    # A (model, request) unit becomes a valid semantic measurement only when
    # a usable first planner response is obtained (DESIGN.md section 5,
    # infrastructure-failure policy). At most
    # ``infra_mod.MAX_INFRASTRUCTURE_ATTEMPTS`` (3) total first-call
    # attempts; a retry is allowed ONLY when the previous attempt failed with
    # a transport/server/Ollama error (``OllamaClientError``) before any
    # usable response - never for bad physics, scorer failure, parse failure
    # after a real response, or validation blocks. Every attempt is preserved
    # verbatim as ``initial_attempt_<n>.json`` in the case dir and as an
    # attempt-level record in ``infrastructure_attempts.jsonl``.
    first_response = None
    first_call_error = None
    used_attempt = 0
    last_error_was_infrastructure = False
    for attempt in range(
        prior_infra_attempts + 1,
        infra_mod.MAX_INFRASTRUCTURE_ATTEMPTS + 1,
    ):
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
            # Transport/server/Ollama failure before any usable response:
            # preserve the attempt and retry with identical settings.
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
            infra_mod.append_attempt(
                infrastructure_attempts_path,
                {
                    "model": model,
                    "request_id": request_id,
                    "attempt": attempt,
                    "timestamp_utc": _utc_label(),
                    "outcome": "timeout",
                    "error": first_call_error,
                    "raw_path": str(attempt_raw_path),
                },
            )
        except (PlannerError, SemanticPlanningError) as exc:
            # NOT an infrastructure failure: no usable response was obtained
            # but the failure is not transport-level. Do NOT retry; this is
            # a genuine measured outcome.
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

    # -- Phase 2: planner-only baseline from the identical recorded response.
    baseline_result = baseline_mod.BaselineResult(
        route=route,
        parse_success=False,
        compile_success=False,
        parse_error=first_call_error or "no first response",
    )

    if first_response is not None:
        baseline_result = baseline_mod.derive_baseline(
            request_text, first_response, route
        )

    initial_scoring: dict[str, Any] | None = None
    if baseline_result.artifact_text is not None:
        initial_scoring = score_artifact_or_raise(
            heptb_root,
            baseline_result.artifact_text,
            family=family,
            task_id=task_id,
            case_dir=case_dir,
            label="initial",
        )

    # -- Phase 3: full guarded agent, first call replayed verbatim.
    full_scoring: dict[str, Any] | None = None
    full_result: dict[str, Any] = {
        "full_status": "not_run",
        "full_ready": False,
        "llm_call_count": 0,
        "failure_category": None,
        "run_record_path": None,
        "approval_decision": None,
        "corrections_count": 0,
        "repair_attempts": 0,
        "fallback_used": False,
        "validation_issue_codes": "",
        "execution_status": "not_run",
        "execution_success": None,
        "lhe_verified": None,
        "hepmc_verified": None,
        "root_verified": None,
        "analysis_success": None,
        "cross_section": None,
        "generated_events": None,
        "runtime_seconds": None,
    }

    replay_provenance: dict[str, Any] | None = None
    if first_response is not None:
        replay_client = replay_mod.ReplayClient(
            real_client, first_response=first_response
        )
        prepared = prepare_end_to_end(
            request_text,
            client=replay_client,
            profile_name=profile_name,
            profile=profile,
            records_directory=str(records_directory),
        )
        result = prepared.result
        record = prepared.record

        # Paired-sample provenance (DESIGN.md section F): prove the full
        # agent's first call consumed the recorded response verbatim and
        # count how many calls went to the real server (repair/fallback).
        replay_provenance = {
            "first_was_replayed": replay_client.first_was_replayed,
            "replayed_call_count": len(replay_client.replayed_calls),
            "delegated_call_count": len(replay_client.delegated_calls),
            "first_response_sha256": _sha256_bytes(
                json.dumps(
                    replay_mod._response_record(first_response),
                    sort_keys=True,
                ).encode("utf-8")
            ),
        }
        replay_provenance_path = case_dir / "replay_provenance.json"
        replay_provenance_path.write_text(
            json.dumps(replay_provenance, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        full_result["replay_provenance_path"] = str(
            replay_provenance_path
        )

        full_result.update(
            {
                "full_status": result.status.value,
                "full_ready": result.is_ready,
                "llm_call_count": result.llm_call_count,
                "failure_category": (
                    result.failure_category.value
                    if result.failure_category is not None
                    else None
                ),
                "approval_decision": (
                    result.approval.decision.value
                    if result.approval is not None
                    else None
                ),
                "corrections_count": len(result.corrections),
                "repair_attempts": result.repair_attempts,
                "fallback_used": result.fallback_used,
                "validation_issue_codes": ",".join(
                    sorted(
                        {
                            issue.code
                            for report in (
                                result.grounding_report,
                                result.artifact_report,
                            )
                            if report is not None
                            for issue in report.errors
                        }
                    )
                ),
                "run_record_path": str(
                    prepared.preexecution.record_path
                ),
            }
        )

        if result.artifact is not None:
            full_scoring = score_artifact_or_raise(
                heptb_root,
                result.artifact.text,
                family=family,
                task_id=task_id,
                case_dir=case_dir,
                label="full",
            )

        if execute and result.is_ready:
            full_result.update(
                _execute_prepared(
                    prepared,
                    case_dir=case_dir,
                    project_root=REPO_ROOT,
                )
            )
    else:
        if last_error_was_infrastructure:
            # All infrastructure attempts exhausted (<= 3 total first-call
            # attempts). The unit is infrastructure_unavailable: preserved
            # verbatim, reported explicitly, and kept OUT of the semantic
            # correctness denominators (DESIGN.md section 5).
            full_result["full_status"] = "infrastructure_unavailable"
            full_result["failure_category"] = "model_infrastructure_failure"
        else:
            # Non-infrastructure failure with no usable first response
            # (e.g. planner error before any recorded response). Genuine
            # measured outcome; NOT retried.
            full_result["full_status"] = "failed"
            full_result["failure_category"] = "no_first_response_planner_error"
        full_result["failure_message"] = first_call_error

    # -- Assemble the immutable row.
    # row_kind classifies the unit for the frozen infrastructure policy:
    # "semantic" (usable first response, measured) or
    # "infrastructure_unavailable" (all first-call attempts exhausted by
    # transport failures; excluded from semantic denominators).
    row_kind = (
        "semantic"
        if first_response is not None
        else "infrastructure_unavailable"
        if last_error_was_infrastructure
        else "failed_no_first_response"
    )
    infrastructure_attempts = used_attempt or (
        infra_mod.MAX_INFRASTRUCTURE_ATTEMPTS
        if last_error_was_infrastructure
        else 1
    )

    # PRIMARY pass/score columns use the physics-preserving normalized
    # strict-pass; the *_raw columns are the labelled SECONDARY raw-artifact
    # strict-pass sensitivity (DESIGN.md sections 4 and 8).
    initial_pass = bool(
        initial_scoring and initial_scoring["normalized_pass"]
    )
    initial_pass_raw = bool(
        initial_scoring and initial_scoring["raw_pass"]
    )
    full_ready = bool(full_result["full_ready"])
    full_pass = bool(full_scoring and full_scoring["normalized_pass"])
    full_pass_raw = bool(full_scoring and full_scoring["raw_pass"])

    row: dict[str, Any] = {
        "evaluation_version": EVALUATION_VERSION,
        "timestamp": _utc_label(),
        "heplocalagent_git_sha": _git_sha(REPO_ROOT),
        "heptoolbench_git_sha": _git_sha(heptb_root),
        "model": model,
        "ollama_host": ollama_host,
        "model_metadata_path": model_metadata_path,
        "request_id": request_id,
        "workflow_family": family,
        "paraphrase_index": request["paraphrase_index"],
        "request_text": request_text,
        "benchmark_task_id": task_id,
        "scorer_path": str(scorer_path(heptb_root, task_id)),
        "planner_route": route,
        "initial_model_raw_path": str(raw_path),
        "initial_parse_success": baseline_result.parse_success,
        "initial_compile_success": baseline_result.compile_success,
        "initial_artifact_path": (
            initial_scoring["raw_artifact_path"]
            if initial_scoring
            else None
        ),
        "initial_score": (
            initial_scoring["normalized_score"] if initial_scoring else None
        ),
        "initial_pass": initial_pass,
        "initial_score_raw": (
            initial_scoring["raw_score"] if initial_scoring else None
        ),
        "initial_pass_raw": initial_pass_raw,
        "initial_physics_ok": (
            initial_scoring["physics_ok"] if initial_scoring else None
        ),
        "full_status": full_result["full_status"],
        "full_ready": full_ready,
        "full_artifact_path": (
            full_scoring["raw_artifact_path"] if full_scoring else None
        ),
        "full_score": full_scoring["normalized_score"] if full_scoring else None,
        "full_pass": full_pass,
        "full_score_raw": full_scoring["raw_score"] if full_scoring else None,
        "full_pass_raw": full_pass_raw,
        "full_physics_ok": (
            full_scoring["physics_ok"] if full_scoring else None
        ),
        "approval_decision": full_result["approval_decision"],
        "corrections_count": full_result["corrections_count"],
        "repair_attempts": full_result["repair_attempts"],
        "fallback_used": full_result["fallback_used"],
        "llm_call_count": full_result["llm_call_count"],
        "failure_category": full_result["failure_category"],
        "row_kind": row_kind,
        "infrastructure_attempts": infrastructure_attempts,
        "first_response_attempt": used_attempt or None,
        "first_call_error": first_call_error,
        "infrastructure_attempts_path": (
            str(infrastructure_attempts_path)
            if infrastructure_attempts_path is not None
            else None
        ),
        "validation_issue_codes": full_result["validation_issue_codes"],
        "run_record_path": full_result["run_record_path"],
        "replay_provenance_path": full_result.get(
            "replay_provenance_path"
        ),
        "replay_first_was_replayed": bool(
            replay_provenance
            and replay_provenance["first_was_replayed"]
        ),
        "replay_delegated_call_count": (
            replay_provenance["delegated_call_count"]
            if replay_provenance
            else None
        ),
        "invalid_passed": full_ready and not full_pass,
        "false_rejection": initial_pass and not full_ready,
        "recovered_initial_failure": (not initial_pass) and full_pass,
        "invalid_passed_raw": full_ready and not full_pass_raw,
        "false_rejection_raw": initial_pass_raw and not full_ready,
        "recovered_initial_failure_raw": (not initial_pass_raw) and full_pass_raw,
        "execution_status": full_result["execution_status"],
        "execution_success": full_result["execution_success"],
        "lhe_verified": full_result["lhe_verified"],
        "hepmc_verified": full_result["hepmc_verified"],
        "root_verified": full_result["root_verified"],
        "analysis_success": full_result["analysis_success"],
        "cross_section": full_result["cross_section"],
        "generated_events": full_result["generated_events"],
        "runtime_seconds": full_result["runtime_seconds"],
    }

    return row


def _execute_prepared(
    prepared: Any,
    *,
    case_dir: Path,
    project_root: Path,
) -> dict[str, Any]:
    """Execute a ready workflow through the managed stack (--execute only)."""

    from hep_agent.orchestration import execute_prepared

    local_paths_path = project_root / "configs" / "local_paths.json"
    try:
        from hep_agent.doctor.managed_stack import load_configured_stack

        manifest = load_configured_stack(
            local_paths_path,
            expected_repository_root=project_root,
        )
        mg5_executable = str(manifest.executable("madgraph"))
        madanalysis_executable = (
            str(manifest.executable("madanalysis5"))
            if manifest.has("madanalysis5")
            else None
        )
    except Exception as exc:  # noqa: BLE001 - execution must fail closed
        return {
            "execution_status": "failed",
            "execution_success": False,
            "runtime_seconds": None,
            "lhe_verified": None,
            "hepmc_verified": None,
            "root_verified": None,
            "analysis_success": None,
            "cross_section": None,
            "generated_events": None,
            "_execution_error": str(exc),
        }

    started = time.perf_counter()
    outcome = execute_prepared(
        prepared,
        approved=True,
        mg5_executable=mg5_executable,
        madanalysis_executable=madanalysis_executable,
        records_directory=str(case_dir / "exec_runs"),
        executions_directory=str(case_dir / "executions"),
        analyses_directory=str(case_dir / "analyses"),
        project_root=str(project_root),
        stack_manifest=manifest.path,
    )
    elapsed = time.perf_counter() - started

    physics = outcome.physics
    return {
        "execution_status": outcome.status.value,
        "execution_success": outcome.status.value == "completed",
        "runtime_seconds": round(elapsed, 2),
        "lhe_verified": (
            bool(physics and physics.primary_lhe_file)
            if outcome.status.value == "completed"
            else None
        ),
        "hepmc_verified": (
            bool(physics and physics.showered_hepmc_file)
            if outcome.status.value == "completed"
            else None
        ),
        "root_verified": (
            bool(physics and physics.detector_root_file)
            if outcome.status.value == "completed"
            else None
        ),
        "analysis_success": (
            bool(outcome.analysis and outcome.analysis.success)
            if outcome.analysis is not None
            else None
        ),
        "cross_section": (
            physics.cross_section_pb if physics is not None else None
        ),
        "generated_events": (
            physics.event_count if physics is not None else None
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run the paper-B paired end-to-end evaluation against a live "
            "Ollama server."
        )
    )
    parser.add_argument(
        "--heptoolbench-root",
        default=None,
        help="HEPToolBench repository root (default: HEPTOOLBENCH_ROOT or sibling).",
    )
    parser.add_argument(
        "--ollama-host",
        default=None,
        help="Ollama host (default: $OLLAMA_HOST or http://localhost:11434).",
    )
    parser.add_argument(
        "--inventory",
        action="store_true",
        help="Only query the remote Ollama inventory and save model metadata; "
        "do not evaluate.",
    )
    parser.add_argument(
        "--requests",
        default=str(HERE / "requests.json"),
    )
    parser.add_argument(
        "--profiles",
        default=str(HERE / "profiles.json"),
    )
    parser.add_argument(
        "--models",
        nargs="+",
        default=list(DEFAULT_MODEL_PROFILES),
        help="Exact installed Ollama model labels to evaluate.",
    )
    parser.add_argument(
        "--model-profile",
        action="append",
        default=[],
        metavar="LABEL=PROFILE",
        help="Override model->profile mapping (repeatable).",
    )
    parser.add_argument(
        "--results-dir",
        default=str(HERE / "results"),
    )
    parser.add_argument(
        "--run-label",
        default=None,
        help="Run label (default: auto timestamp).",
    )
    parser.add_argument(
        "--request-ids",
        nargs="*",
        default=[],
        help="Only evaluate these request IDs (repeatable).",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Run only the first request x first model (plumbing smoke test).",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Skip already-completed (model, request) rows.",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="OPTIONAL: execute READY workflows through the managed stack.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Only verify configuration and print the planned matrix.",
    )
    args = parser.parse_args(argv)

    heptb_root = resolve_heptoolbench_root(args.heptoolbench_root)

    ollama_host = (
        args.ollama_host
        or os.environ.get("OLLAMA_HOST")
        or "http://localhost:11434"
    ).rstrip("/")

    requests = load_requests(Path(args.requests))
    profiles = load_agent_profiles(Path(args.profiles))

    profile_map = dict(DEFAULT_MODEL_PROFILES)
    for override in args.model_profile:
        label, _, name = override.partition("=")
        if name not in profiles:
            raise ValueError(
                f"Unknown profile {name!r} in --model-profile {override!r}."
            )
        profile_map[label] = name

    for model in args.models:
        if model not in profile_map:
            raise ValueError(
                f"No eval profile mapped for model label {model!r}; "
                "use --model-profile."
            )

    # Remote-host inventory (never the local `ollama list`).
    ollama_labels = _ollama_list_labels(ollama_host)
    missing = [m for m in args.models if m not in ollama_labels]
    if missing and not (args.dry_run or args.inventory):
        raise SystemExit(
            "Refusing to run: these target model labels are not installed "
            f"on the Ollama server {ollama_host}: {missing}. Installed: "
            f"{sorted(ollama_labels)}. Do not silently substitute another "
            "tag; pull the exact labels first."
        )

    run_label = args.run_label or _utc_label()
    results_root = Path(args.results_dir) / run_label
    records_directory = results_root / "runs"
    model_metadata_dir = results_root / "model_metadata"
    model_metadata_dir.mkdir(parents=True, exist_ok=True)

    rows_path = results_root / "rows.jsonl"
    csv_path = results_root / "rows.csv"

    write_manifest(
        results_root / "manifest.json",
        models=args.models,
        heptb_root=heptb_root,
        profiles=profiles,
        profile_map=profile_map,
        requests=requests,
        ollama_labels=ollama_labels,
        ollama_host=ollama_host,
        preserve_existing=args.resume,
    )

    # Save per-model metadata.
    model_metadata_paths: dict[str, str] = {}
    for model in args.models:
        meta = _ollama_show(ollama_host, model) or {}
        meta_path = model_metadata_dir / f"{_sanitize_label(model)}.json"
        meta_path.write_text(
            json.dumps(meta, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        model_metadata_paths[model] = str(meta_path)

    if args.inventory:
        print(f"Ollama host: {ollama_host}")
        print(f"Installed models ({len(ollama_labels)}):")
        for label in sorted(ollama_labels):
            marker = "" if label not in missing else "  <- MISSING target"
            print(f"  {label}{marker}")
        print(
            "Target labels present: "
            f"{[m for m in args.models if m in ollama_labels]}"
        )
        print(f"Metadata saved under: {model_metadata_dir}")
        return 0

    planned = [
        (model, request)
        for model in args.models
        for request in requests
        if not args.request_ids
        or request["request_id"] in args.request_ids
    ]

    if args.smoke:
        planned = planned[:1]

    print(f"Run label: {run_label}")
    print(
        f"Planned evaluations: {len(planned)} "
        f"({len(args.models)} models x {len(requests)} requests)"
    )
    print(f"HEPToolBench root: {heptb_root}")
    print(f"Ollama host: {ollama_host}")
    print(f"Models: {args.models}")

    if args.dry_run:
        if missing:
            print(
                f"WARNING: target models not installed on the Ollama server: "
                f"{missing}. Installed: {sorted(ollama_labels)}."
            )
        for model, request in planned:
            print(
                f"  would-run: {model} x {request['request_id']} "
                f"(route={baseline_mod.determine_route(request['request_text'])}) "
            )
        return 0

    attempts_path = results_root / "infrastructure_attempts.jsonl"

    existing = load_rows(rows_path)

    # Backfill attempt-level records for legacy infrastructure-invalid rows
    # (the pre-retry-policy timeout rows): each original row is preserved
    # verbatim under ``preserved_row`` in infrastructure_attempts.jsonl so
    # no history is silently replaced. Idempotent.
    migrated = infra_mod.backfill_infrastructure_attempts(
        existing,
        attempts_path,
        case_root=results_root / "cases",
    )
    if migrated:
        print(
            f"  infrastructure: backfilled {migrated} legacy timeout "
            "attempt(s) into infrastructure_attempts.jsonl"
        )

    # Canonical rows: legacy infrastructure-invalid rows are retryable, so
    # they are not part of the completed set (they remain in the append-only
    # rows.jsonl history and in the attempts file).
    canonical = [
        row
        for row in existing
        if infra_mod.classify_row(row)
        != infra_mod.INFRASTRUCTURE_INVALID
    ]
    canonical_keys = {infra_mod.row_key(row) for row in canonical}

    for model, request in planned:
        key = (model, request["request_id"])
        if args.resume and key in canonical_keys:
            print(f"  skip (resume): {key}")
            continue

        prior_infra_attempts = infra_mod.count_attempts(
            attempts_path, model, request["request_id"]
        )

        started = time.perf_counter()
        print(f"  running: {key}")
        row = run_one_case(
            request=request,
            model=model,
            profile_name=profile_map[model],
            profile=profiles[profile_map[model]],
            heptb_root=heptb_root,
            results_root=results_root,
            records_directory=records_directory,
            model_metadata_path=model_metadata_paths[model],
            execute=args.execute,
            ollama_host=ollama_host,
            infrastructure_attempts_path=attempts_path,
            prior_infra_attempts=prior_infra_attempts,
        )
        elapsed = time.perf_counter() - started
        row["wall_seconds"] = round(elapsed, 2)

        # Append to the append-only rows.jsonl history, then rebuild the
        # canonical CSV view (one row per unit; the new row supersedes any
        # legacy infrastructure-invalid row for the same key).
        with rows_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
        canonical = [
            existing_row
            for existing_row in canonical
            if infra_mod.row_key(existing_row) != key
        ]
        canonical.append(row)
        write_rows_csv(csv_path, canonical)

        print(
            f"    done in {row['wall_seconds']}s: "
            f"status={row['full_status']} "
            f"row_kind={row['row_kind']} "
            f"infra_attempts={row['infrastructure_attempts']} "
            f"initial_pass={row['initial_pass']} "
            f"full_pass={row['full_pass']} "
            f"llm_calls={row['llm_call_count']} "
            f"repairs={row['repair_attempts']}"
        )

    print(f"\nComplete. Rows: {rows_path}")
    print(f"CSV: {csv_path}")
    print(f"Manifest: {results_root / 'manifest.json'}")
    print(f"Infrastructure attempts: {results_root / 'infrastructure_attempts.jsonl'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
