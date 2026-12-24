"""Evaluation-only disk management for the HEP-runtime subset.

Frozen requirement (2026-08-16): the runtime phase must not fill the
filesystem. For each runtime case:

- BEFORE execution: record available free space; require a safe minimum.
- DURING: execute the exact frozen saved artifact (unchanged).
- AFTER execution or failure: capture small scientific/provenance evidence
  (status, hashes, sizes, logs, output paths) BEFORE any cleanup, then remove
  large transient working data (MG5 PY8_parallelization split directories,
  temporary shower files, duplicated event data, build/run scratch).

This module is additive evaluation code; production src/hep_agent/ is never
modified. Cleanup targets live only under the runtime execution/analysis
directories of the evaluation results tree.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from pathlib import Path
from typing import Any

# Conservative free-space thresholds (GB).
# One observed Pythia8 case (qwen2.5 top_pair_01, 100k events) needed ~16 GB
# transiently; require 25 GB before any Pythia/Delphes case.
MIN_FREE_GB_HEAVY = 25
MIN_FREE_GB_LIGHT = 10

# Remove these transient paths inside an execution directory after evidence
# has been captured. Only files/dirs under the evaluation results tree are
# ever touched.
TRANSIENT_PATTERNS = (
    "PY8_parallelization",          # MG5 Pythia parallel splits (multi-GB)
    "run_shower.sh",                # per-run shower scratch script
    "tag_1_pythia8.cmd",
    "run_01_tag_1_banner.txt",
)

# Large final outputs are hashed+sized, then deleted, when above this size (MB).
LARGE_OUTPUT_KEEP_MB = 200


def free_gb() -> float:
    """Return available space on the filesystem of the results tree (GB)."""

    stats = shutil.disk_usage(Path(__file__).resolve().parents[2])
    return stats.free / (1024 ** 3)


def require_free_space(
    *,
    heavy: bool,
    min_free_gb_heavy: float | None = None,
    min_free_gb_light: float | None = None,
) -> tuple[bool, float, float]:
    """Check free space against the threshold.

    Defaults to the frozen thresholds (25 GB heavy / 10 GB light). Explicit
    overrides are permitted for evaluation-only invocations (e.g. 10k-event
    heavy cases whose real transient need is ~3-5 GB).

    Returns (ok, free_gb, required_gb).
    """

    free = free_gb()
    required = (
        (min_free_gb_heavy if min_free_gb_heavy is not None else MIN_FREE_GB_HEAVY)
        if heavy
        else (min_free_gb_light if min_free_gb_light is not None else MIN_FREE_GB_LIGHT)
    )
    return free >= required, round(free, 2), required


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def describe_output(path: str | Path | None) -> dict[str, Any] | None:
    """Record path, size, and SHA-256 of one (possibly large) output file."""

    if not path:
        return None
    p = Path(path)
    if not p.is_file():
        return {"path": str(path), "size_bytes": None, "sha256": None, "exists": False}
    size = p.stat().st_size
    return {
        "path": str(path),
        "size_bytes": size,
        "size_mb": round(size / (1024 ** 2), 2),
        "sha256": sha256_file(p),
        "exists": True,
    }


def capture_evidence(
    case_key: str,
    outcome: dict[str, Any],
    evidence_dir: str | Path,
) -> Path:
    """Persist a small evidence record for one runtime case before cleanup."""

    evidence = {
        "case_key": case_key,
        "captured_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "free_gb_before": outcome.get("free_gb_before"),
        "requested_stages": {
            "pythia8": outcome.get("pythia_requested"),
            "delphes": outcome.get("delphes_requested"),
            "madanalysis": outcome.get("madanalysis_requested"),
            "nevents": outcome.get("nevents"),
        },
        "artifact": {
            "saved_sha256": outcome.get("saved_full_artifact_sha256"),
            "executed_sha256": outcome.get("executed_artifact_sha256"),
            "hash_match": outcome.get("hash_match"),
        },
        "execution": {
            "status": outcome.get("execution_status"),
            "success": outcome.get("execution_success"),
            "record_status": outcome.get("record_status"),
            "failure_category": outcome.get("execution_failure_category"),
            "returncode": outcome.get("execution_returncode"),
            "wall_time_seconds": outcome.get("execution_wall_time_seconds"),
            "generated_event_count": outcome.get("generated_event_count"),
            "cross_section_pb": outcome.get("cross_section_pb"),
        },
        "outputs": {
            "lhe": describe_output(outcome.get("primary_lhe_file")),
            "hepmc": describe_output(outcome.get("showered_hepmc_file")),
            "root": describe_output(outcome.get("detector_root_file")),
            "missing_requested_outputs": outcome.get("missing_requested_outputs"),
            "execution_warnings": outcome.get("execution_warnings"),
        },
        "logs": {
            "stdout": str(outcome.get("stdout_path")) if outcome.get("stdout_path") else None,
            "stderr": str(outcome.get("stderr_path")) if outcome.get("stderr_path") else None,
            "command_script": str(outcome.get("command_script_path")) if outcome.get("command_script_path") else None,
        },
    }

    out_dir = Path(evidence_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{case_key}.json"
    target.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return target


def cleanup_execution_directory(
    execution_directory: str | Path | None,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Remove large transient working data inside one execution directory.

    Evidence must already have been captured (capture_evidence) before this is
    called. Only paths under the evaluation results tree are touched.

    Returns a summary of what was removed/kept.
    """

    if not execution_directory:
        return {"removed": [], "kept_large_outputs": [], "note": "no execution directory"}
    base = Path(execution_directory)
    if not base.is_dir():
        return {"removed": [], "kept_large_outputs": [], "note": f"missing {base}"}

    removed: list[str] = []
    kept: list[str] = []

    for pattern in TRANSIENT_PATTERNS:
        for match in base.rglob(pattern):
            if dry_run:
                removed.append(f"(dry-run) {match}")
                continue
            if match.is_dir():
                shutil.rmtree(match, ignore_errors=True)
            else:
                match.unlink(missing_ok=True)
            removed.append(str(match))

    # Large final outputs (HepMC/ROOT beyond the keep threshold) are removed
    # only after their evidence (path/size/SHA-256) has been recorded.
    for name in ("tag_1_pythia8_events.hepmc", "tag_1_delphes_events.root",
                 "tag_1_pythia8_events.hepmc.gz", "tag_1_delphes_events.root.gz"):
        for match in base.rglob(name):
            if not match.is_file():
                continue
            size_mb = match.stat().st_size / (1024 ** 2)
            if size_mb > LARGE_OUTPUT_KEEP_MB:
                if not dry_run:
                    match.unlink(missing_ok=True)
                removed.append(f"{match} ({size_mb:.1f} MB)")
            else:
                kept.append(f"{match} ({size_mb:.1f} MB)")

    return {"removed": removed, "kept_large_outputs": kept, "note": "ok"}
