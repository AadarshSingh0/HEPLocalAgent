"""Baseline A runner: LLM -> native HEP commands directly (frozen design).

NATIVE_BASELINE_DESIGN.md. For each (model, frozen primary request) unit the
model is asked in ONE call to produce the native MadGraph artifact directly
(frozen prompt template). The raw output is adapted to the benchmark
submission file and scored with the ORIGINAL HEPToolBench scorer through the
same frozen scoring adapter (normalized = PRIMARY, raw = SECONDARY).

No agent machinery is applied. Infrastructure retry policy inherited
(<= 3 first-call attempts for transport failures only; 300 s timeout).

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

from hep_agent.models import OllamaClient, OllamaClientError

from evaluation.paper_b_end_to_end import infrastructure as infra_mod
from evaluation.paper_b_end_to_end.infrastructure import (
    MAX_INFRASTRUCTURE_ATTEMPTS,
    append_attempt,
)
from evaluation.paper_b_end_to_end.scoring import (
    resolve_heptoolbench_root,
    score_artifact_pair,
)

HERE = Path(__file__).resolve().parent
PRIMARY_REQUESTS_PATH = HERE.parent / "paper_b_end_to_end" / "requests.json"
PROMPT_PATH = HERE / "native_baseline_prompt.txt"
PROFILES_PATH = HERE / "profiles.json"

EVALUATION_VERSION = "paper_b_reviewer_extension_native_baseline_v1.0"

DEFAULT_MODEL_PROFILES = {
    "qwen2.5-coder:7b": "qwen25_7b",
    "qwen3-coder-next:Q4_K_M": "qwen3_next",
    "qwen2.5-coder:14b": "qwen25_14b",
    "granite4:32b-a9b-h": "granite4_32b",
}

# Benchmark submission file names per family (same convention as the primary
# harness).
ARTIFACT_FILE_NAMES = {
    "drell_yan": "proc_card.dat",
    "top_pair": "proc_card.dat",
    "higgs_jet": "proc_card.dat",
    "ttbar_workflow": "mg5_script.txt",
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


def call_native(
    client: OllamaClient,
    prompt: str,
    *,
    model: str,
    num_predict: int = 4096,
    timeout_seconds: int = 300,
) -> str:
    """One native-generation call; returns the raw model text."""
    resp = client.chat(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.0,
        num_predict=num_predict,
        timeout_seconds=timeout_seconds,
    )
    return resp.content


def run_one_unit(
    *,
    request: dict[str, Any],
    model: str,
    ollama_host: str,
    heptb_root: Path,
    results_root: Path,
    infrastructure_attempts_path: Path,
    prompt_template: str,
) -> dict[str, Any]:
    request_id = request["request_id"]
    family = request["workflow_family"]
    task_id = request["source_benchmark_task"]
    request_text = request["request_text"]

    case_dir = results_root / "cases" / model.replace(":", "_") / request_id
    case_dir.mkdir(parents=True, exist_ok=True)

    prompt = prompt_template.format(request_text=request_text)

    client = OllamaClient(host=ollama_host)
    raw_text = None
    first_call_error = None
    used_attempt = 0
    last_error_was_infrastructure = False
    for attempt in range(1, MAX_INFRASTRUCTURE_ATTEMPTS + 1):
        try:
            raw_text = call_native(client, prompt, model=model)
            first_call_error = None
            used_attempt = attempt
            break
        except OllamaClientError as exc:
            raw_text = None
            first_call_error = f"{type(exc).__name__}: {exc}"
            last_error_was_infrastructure = True
            attempt_raw_path = case_dir / f"attempt_{attempt}.json"
            attempt_raw_path.write_text(
                json.dumps(
                    {
                        "model": model,
                        "request_id": request_id,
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

    raw_path = case_dir / "raw_output.txt"
    raw_path.write_text(raw_text or "", encoding="utf-8")

    row_kind = (
        "semantic"
        if raw_text is not None
        else "infrastructure_unavailable"
        if last_error_was_infrastructure
        else "failed_no_first_response"
    )

    scoring = None
    if raw_text is not None:
        scoring = score_artifact_pair(
            raw_text,
            family=family,
            task_id=task_id,
            heptb_root=heptb_root,
            directory=case_dir,
            label="native",
        )
        # Persist the raw + normalized scorer JSONs next to the artifact
        # (score_artifact_pair embeds them in the dict; keep a copy on disk).
        for key, name in (
            ("raw_scorer_json", "scorer_raw.json"),
            ("normalized_scorer_json", "scorer_normalized.json"),
        ):
            (case_dir / name).write_text(
                json.dumps(scoring[key], indent=2, sort_keys=True),
                encoding="utf-8",
            )

    return {
        "evaluation_version": EVALUATION_VERSION,
        "timestamp": utc_label(),
        "model": model,
        "ollama_host": ollama_host,
        "request_id": request_id,
        "workflow_family": family,
        "benchmark_task_id": task_id,
        "request_text": request_text,
        "row_kind": row_kind,
        "infrastructure_attempts": used_attempt or (
            MAX_INFRASTRUCTURE_ATTEMPTS
            if last_error_was_infrastructure
            else 1
        ),
        "first_call_error": first_call_error,
        "raw_output_path": str(raw_path),
        "task_pass": bool(scoring and scoring["normalized_pass"]),
        "task_pass_raw": bool(scoring and scoring["raw_pass"]),
        "normalized_score": scoring["normalized_score"] if scoring else None,
        "raw_score": scoring["raw_score"] if scoring else None,
        "normalized_artifact_path": (
            scoring["normalized_artifact_path"] if scoring else None
        ),
        "raw_artifact_path": scoring["raw_artifact_path"] if scoring else None,
        "raw_scorer_json_path": str(case_dir / "scorer_raw.json")
        if scoring
        else None,
        "normalized_scorer_json_path": str(case_dir / "scorer_normalized.json")
        if scoring
        else None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--heptoolbench-root", default=None)
    parser.add_argument(
        "--ollama-host",
        default=None,
        help="Ollama host (default: $OLLAMA_HOST or http://localhost:11434).",
    )
    parser.add_argument("--results-dir", default=str(HERE / "results"))
    parser.add_argument("--run-label", default=None)
    parser.add_argument("--models", nargs="+", default=list(DEFAULT_MODEL_PROFILES))
    parser.add_argument("--request-ids", nargs="*", default=[])
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    ollama_host = (
        args.ollama_host
        or os.environ.get("OLLAMA_HOST")
        or "http://localhost:11434"
    ).rstrip("/")

    heptb_root = resolve_heptoolbench_root(args.heptoolbench_root)

    ollama_labels = _ollama_list_labels(ollama_host)
    missing = [m for m in args.models if m not in ollama_labels]
    if missing and not args.dry_run:
        raise SystemExit(
            f"Refusing to run: missing target labels on {ollama_host}: {missing}"
        )

    primary_requests = load_json(PRIMARY_REQUESTS_PATH)["requests"]
    if args.request_ids:
        wanted = set(args.request_ids)
        primary_requests = [
            r for r in primary_requests if r["request_id"] in wanted
        ]

    prompt_template = Path(PROMPT_PATH).read_text(encoding="utf-8")

    run_label = args.run_label or utc_label()
    results_root = Path(args.results_dir) / run_label
    results_root.mkdir(parents=True, exist_ok=True)
    infrastructure_attempts_path = results_root / "infrastructure_attempts.jsonl"
    rows_path = results_root / "rows.jsonl"
    csv_path = results_root / "rows.csv"

    units = [
        (model, request)
        for model in args.models
        for request in primary_requests
    ]
    if args.smoke:
        units = units[:1]

    if args.dry_run:
        print(
            f"Planned native-baseline matrix: {len(units)} units on {ollama_host} "
            f"models={sorted(args.models)}"
        )
        return 0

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
        "primary_requests_sha256": sha256_file(PRIMARY_REQUESTS_PATH),
        "prompt_sha256": sha256_file(PROMPT_PATH),
        "design_sha256": sha256_file(HERE / "NATIVE_BASELINE_DESIGN.md"),
        "heplocalagent_git_sha": git_sha(HERE.parents[1]),
    }
    (results_root / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    for model, request in units:
        key = (model, request["request_id"])
        if args.resume and key in completed:
            print(f"SKIP (done): {model} / {request['request_id']}")
            continue
        print(f"\n=== NATIVE {model} / {request['request_id']} ===")
        row = run_one_unit(
            request=request,
            model=model,
            ollama_host=ollama_host,
            heptb_root=heptb_root,
            results_root=results_root,
            infrastructure_attempts_path=infrastructure_attempts_path,
            prompt_template=prompt_template,
        )
        rows.append(row)
        with open(rows_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
        print(
            f"  kind={row['row_kind']} pass={row['task_pass']} "
            f"pass_raw={row['task_pass_raw']} score={row['normalized_score']}"
        )

    if rows:
        fieldnames = list(rows[0].keys())
        with open(csv_path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
    print(f"\nRows: {len(rows)} -> {rows_path}")
    print(f"CSV: {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
