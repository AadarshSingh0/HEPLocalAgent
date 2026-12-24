"""Scoring adapter for the paper-B end-to-end evaluation.

This module is an *adapter only*. It never reimplements scorer logic and
never modifies the HEPToolBench scorer files. The unmodified scorers are
invoked as subprocesses through HEPToolBench's documented CLI
(``runners/evaluate_submission.py --task <id> --submission <file>``).

Three quantities are produced per artifact (frozen in DESIGN.md section 4):

1. ``normalized``: the artifact after the frozen physics-preserving format
   transforms, scored by the same unmodified scorer (PRIMARY strict-pass).
2. ``raw``: the agent artifact exactly as produced, scored by the frozen
   scorer (SECONDARY sensitivity, clearly labelled), always preserved.
3. ``physics_ok``: a diagnostic derived from the RAW scorer JSON - every
   physics-bearing check for the family passes, regardless of format.

The normalization transforms are frozen in ``task_map.json`` and are applied
deterministically and identically to the planner-only and full-agent
artifacts. They never touch process lines, energies, event counts, seeds,
shower/detector/analysis choices, or the model import.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# HEPToolBench root resolution
# ---------------------------------------------------------------------------


def find_heptoolbench_root() -> Path | None:
    """Locate the HEPToolBench repository root.

    Order: HEPTOOLBENCH_ROOT environment variable, then common sibling
    locations of this repository's root.
    """

    env_root = os.environ.get("HEPTOOLBENCH_ROOT")
    if env_root:
        candidate = Path(env_root).expanduser().resolve()
        if _looks_like_heptoolbench(candidate):
            return candidate
        raise FileNotFoundError(
            f"HEPTOOLBENCH_ROOT points to {candidate}, which does not "
            "look like a HEPToolBench repository root."
        )

    # This file: <repo>/evaluation/paper_b_end_to_end/scoring.py
    repo_root = Path(__file__).resolve().parents[2]

    candidates = [
        repo_root.parent / "HEPToolBench",
        repo_root.parent / "standalone_repositories" / "HEPToolBench",
        repo_root.parents[1] / "HEPToolBench",
        repo_root.parents[1] / "standalone_repositories" / "HEPToolBench",
    ]

    for candidate in candidates:
        if _looks_like_heptoolbench(candidate):
            return candidate

    return None


def _looks_like_heptoolbench(path: Path) -> bool:
    if not path.is_dir():
        return False
    return (
        path / "local_llm_benchmark" / "runners" / "evaluate_submission.py"
    ).is_file()


def resolve_heptoolbench_root(provided: str | Path | None = None) -> Path:
    """Return a verified HEPToolBench root, raising if unavailable."""

    if provided is not None:
        candidate = Path(provided).expanduser().resolve()
        if not _looks_like_heptoolbench(candidate):
            raise FileNotFoundError(
                f"{candidate} is not a HEPToolBench repository root."
            )
        return candidate

    found = find_heptoolbench_root()
    if found is None:
        raise FileNotFoundError(
            "Could not locate the HEPToolBench repository. Set "
            "HEPTOOLBENCH_ROOT or pass --heptoolbench-root."
        )
    return found


# ---------------------------------------------------------------------------
# Task map
# ---------------------------------------------------------------------------


def load_task_map() -> dict[str, Any]:
    here = Path(__file__).resolve().parent
    return json.loads(
        (here / "task_map.json").read_text(encoding="utf-8")
    )


def family_for_task(task_id: str) -> str:
    task_map = load_task_map()
    for family, entry in task_map["families"].items():
        if entry["benchmark_task_id"] == task_id:
            return family
    raise KeyError(f"No evaluation family for benchmark task {task_id!r}.")


# ---------------------------------------------------------------------------
# Unmodified scorer invocation
# ---------------------------------------------------------------------------


def scorer_path(heptb_root: Path, task_id: str) -> Path:
    task_map = load_task_map()
    for entry in task_map["families"].values():
        if entry["benchmark_task_id"] == task_id:
            return heptb_root / "local_llm_benchmark" / entry["scorer_relpath"]
    raise KeyError(f"No evaluation family for benchmark task {task_id!r}.")


def score_submission(
    heptb_root: Path,
    task_id: str,
    submission_path: str | Path,
    timeout_seconds: int = 120,
) -> dict[str, Any]:
    """Score one artifact with the unmodified HEPToolBench scorer.

    The scorer is invoked as a subprocess through HEPToolBench's documented
    CLI so the frozen scorer code is used verbatim.
    """

    runner = (
        heptb_root
        / "local_llm_benchmark"
        / "runners"
        / "evaluate_submission.py"
    )

    output_path = Path(submission_path).with_suffix(
        Path(submission_path).suffix + ".scorer.json"
    )

    command = [
        sys.executable,
        str(runner),
        "--task",
        task_id,
        "--submission",
        str(submission_path),
        "--output",
        str(output_path),
    ]

    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
    )

    if completed.returncode != 0:
        raise RuntimeError(
            f"HEPToolBench scorer failed for {task_id} on "
            f"{submission_path}:\n{completed.stderr[-2000:]}"
        )

    result = json.loads(
        output_path.read_text(encoding="utf-8")
    )

    # Make the result immutable-to-us by removing the absolute submission
    # path noise; keep everything else verbatim.
    result.pop("submission", None)

    return result


# ---------------------------------------------------------------------------
# Frozen physics-preserving normalization
# ---------------------------------------------------------------------------

_OUTPUT_RE = re.compile(r"^\s*output\s+\S+", re.IGNORECASE)
_LAUNCH_RE = re.compile(r"^\s*launch\s+\S+", re.IGNORECASE)


def _rename_output(lines: list[str], value: str) -> list[str]:
    """Rename the first ``output <name>`` line (a directory label)."""

    rewritten = False
    for index, line in enumerate(lines):
        if not rewritten and _OUTPUT_RE.match(line):
            lines[index] = f"output {value}"
            rewritten = True
    return lines


def _bare_launch(lines: list[str]) -> list[str]:
    """Replace the first ``launch <name>`` with bare ``launch``."""

    rewritten = False
    for index, line in enumerate(lines):
        if not rewritten and _LAUNCH_RE.match(line):
            lines[index] = "launch"
            rewritten = True
    return lines


def _insert_after(lines: list[str], anchor: str, line: str) -> list[str]:
    """Insert ``line`` after the first line equal to ``anchor`` if absent."""

    if any(existing.strip() == line.strip() for existing in lines):
        return lines

    for index, existing in enumerate(lines):
        if existing.strip() == anchor.strip():
            lines.insert(index + 1, line)
            return lines

    return lines


def normalize_artifact(
    artifact_text: str,
    family: str,
) -> str:
    """Apply the frozen physics-preserving format transforms.

    Only the transforms listed for the family in ``task_map.json`` are
    applied. Every transform is non-physics (directory labels, MG5-standard
    syntax lines, launch argument removal).
    """

    task_map = load_task_map()
    entry = task_map["families"][family]
    lines = artifact_text.splitlines()

    for transform in entry["normalization"]:
        op = transform["op"]
        if op == "rename_output":
            lines = _rename_output(lines, transform["value"])
        elif op == "bare_launch":
            lines = _bare_launch(lines)
        elif op == "insert_after":
            lines = _insert_after(
                lines,
                transform["anchor"],
                transform["line"],
            )
        else:
            raise ValueError(f"Unknown normalization op {op!r}.")

    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Physics-content diagnostic
# ---------------------------------------------------------------------------


def physics_content_ok(
    scorer_json: dict[str, Any],
    family: str,
) -> bool:
    """Whether the artifact's physics-bearing checks all pass.

    Derived only from the RAW scorer JSON check dictionary; no separate
    scoring is performed.
    """

    task_map = load_task_map()
    checks_needed = task_map["families"][family]["physics_checks"]
    checks = scorer_json.get("checks") or {}

    return all(bool(checks.get(name)) for name in checks_needed)


# ---------------------------------------------------------------------------
# Combined scoring of one artifact (raw + normalized + physics)
# ---------------------------------------------------------------------------


def score_artifact_pair(
    artifact_text: str,
    *,
    family: str,
    task_id: str,
    heptb_root: Path,
    directory: str | Path,
    label: str,
) -> dict[str, Any]:
    """Score one artifact in both forms and return full provenance.

    ``label`` is used in file names (e.g. ``initial`` or ``full``). The raw
    artifact is always preserved alongside the normalized artifact.
    """

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)

    raw_path = directory / f"{label}_artifact.mg5"
    normalized_path = directory / f"{label}_artifact_normalized.mg5"

    raw_path.write_text(artifact_text, encoding="utf-8")
    normalized_text = normalize_artifact(artifact_text, family)
    normalized_path.write_text(normalized_text, encoding="utf-8")

    raw_json = score_submission(heptb_root, task_id, raw_path)
    normalized_json = score_submission(
        heptb_root, task_id, normalized_path
    )

    return {
        "raw_artifact_path": str(raw_path),
        "normalized_artifact_path": str(normalized_path),
        "raw_score": float(raw_json["score"]),
        "raw_pass": bool(raw_json["passed"]),
        "raw_scorer_json": raw_json,
        "normalized_score": float(normalized_json["score"]),
        "normalized_pass": bool(normalized_json["passed"]),
        "normalized_scorer_json": normalized_json,
        "physics_ok": physics_content_ok(raw_json, family),
    }
