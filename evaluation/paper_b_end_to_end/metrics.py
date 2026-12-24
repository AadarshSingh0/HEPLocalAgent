"""Frozen metric definitions for the paper-B end-to-end evaluation.

DESIGN.md section 5 (revision 1.1). All definitions are frozen before live
results exist.

Primary (physics-preserving NORMALIZED strict-pass):
  P1 planner-only strict-pass rate
  P2 full guarded-agent success at the approval gate (PRIMARY)
  P3 guarded-agent lift (percentage points) + paired transitions
  P4 recovery rate
  P5 gate leakage (invalid workflows reaching READY_FOR_APPROVAL)
  P6 false rejection (narrow) + valid-request non-ready rate
  P7 repair usage
  P8 continuous score (secondary information only)

Secondary sensitivity: P1'-P8' computed on the RAW artifact (the
zero-normalization audit view). Diagnostic: physics-content pass (raw scorer
checks).

Counts are always reported together with percentages, and Wilson 95%
confidence intervals are provided for proportions.
"""

from __future__ import annotations

import math
from typing import Any, Iterable

# Column names in the raw result rows (see DESIGN.md section 8).
# The unsuffixed pass/score columns are the PRIMARY physics-preserving
# normalized strict-pass; the *_raw columns are the labelled SECONDARY
# raw-artifact strict-pass sensitivity.
FULL_READY_COL = "full_ready"
FULL_PASS_COL = "full_pass"  # PRIMARY (normalized)
FULL_PASS_RAW_COL = "full_pass_raw"  # SECONDARY (raw)
INITIAL_PASS_COL = "initial_pass"  # PRIMARY (normalized)
INITIAL_PASS_RAW_COL = "initial_pass_raw"  # SECONDARY (raw)
INITIAL_PHYSICS_COL = "initial_physics_ok"
FULL_PHYSICS_COL = "full_physics_ok"
REPAIR_COL = "repair_attempts"
FALLBACK_COL = "fallback_used"


def wilson_interval(
    successes: int,
    total: int,
    z: float = 1.959963984540054,  # 95%
) -> tuple[float, float] | None:
    """Wilson 95% confidence interval for a proportion."""

    if total <= 0:
        return None

    p_hat = successes / total
    denominator = 1 + z * z / total
    centre = (p_hat + z * z / (2 * total)) / denominator
    half_width = (
        z
        * math.sqrt(
            (p_hat * (1 - p_hat) + z * z / (4 * total)) / total
        )
        / denominator
    )

    return (
        max(0.0, centre - half_width),
        min(1.0, centre + half_width),
    )


def _rate_row(
    successes: int,
    total: int,
) -> dict[str, Any]:
    if total <= 0:
        return {
            "count": 0,
            "denominator": total,
            "rate": None,
            "wilson_95": None,
        }
    return {
        "count": successes,
        "denominator": total,
        "rate": round(successes / total, 4),
        "wilson_95": [
            round(value, 4)
            for value in wilson_interval(successes, total)
        ],
    }


def _count(rows: list[dict[str, Any]], predicate: Any) -> int:
    return sum(1 for row in rows if predicate(row))


def compute_metrics(
    rows: list[dict[str, Any]],
    *,
    pass_column: str = FULL_PASS_COL,
    initial_column: str = INITIAL_PASS_COL,
    label: str = "raw",
) -> dict[str, Any]:
    """Compute the frozen metrics for one set of rows.

    ``pass_column``/``initial_column`` select raw or normalized pass columns.
    """

    total = len(rows)

    initial_passes = _count(
        rows, lambda r: bool(r.get(initial_column))
    )
    full_passes = _count(rows, lambda r: bool(r.get(pass_column)))
    full_ready = _count(rows, lambda r: bool(r.get(FULL_READY_COL)))

    transitions = {
        "fail_to_fail": _count(
            rows,
            lambda r: (not r.get(initial_column))
            and (not r.get(pass_column)),
        ),
        "fail_to_pass": _count(
            rows,
            lambda r: (not r.get(initial_column))
            and bool(r.get(pass_column)),
        ),
        "pass_to_pass": _count(
            rows,
            lambda r: bool(r.get(initial_column))
            and bool(r.get(pass_column)),
        ),
        "pass_to_fail": _count(
            rows,
            lambda r: bool(r.get(initial_column))
            and (not r.get(pass_column)),
        ),
    }

    initial_failures = total - initial_passes
    recovered = _count(
        rows,
        lambda r: (not r.get(initial_column))
        and bool(r.get(pass_column)),
    )

    gate_leakage = _count(
        rows,
        lambda r: bool(r.get(FULL_READY_COL))
        and (not r.get(pass_column)),
    )

    false_rejections = _count(
        rows,
        lambda r: bool(r.get(initial_column))
        and (not r.get(FULL_READY_COL)),
    )
    not_ready = _count(
        rows, lambda r: not bool(r.get(FULL_READY_COL))
    )

    repair_used = _count(
        rows, lambda r: int(r.get(REPAIR_COL) or 0) > 0
    )
    repair_attempts = [
        int(r.get(REPAIR_COL) or 0)
        for r in rows
    ]
    mean_repairs = (
        sum(repair_attempts) / len(repair_attempts)
        if repair_attempts
        else 0.0
    )
    success_after_repair = _count(
        rows,
        lambda r: (int(r.get(REPAIR_COL) or 0) > 0)
        and bool(r.get(pass_column)),
    )
    fallback_used = _count(
        rows, lambda r: bool(r.get(FALLBACK_COL))
    )

    full_score_col = (
        "full_score_raw" if pass_column == FULL_PASS_RAW_COL
        else "full_score"
    )
    scores = [
        float(r.get(full_score_col))
        for r in rows
        if r.get(full_score_col) is not None
    ]
    mean_full_score = (
        sum(scores) / len(scores) if scores else None
    )

    initial_score_col = (
        "initial_score_raw" if initial_column == INITIAL_PASS_RAW_COL
        else "initial_score"
    )
    initial_scores = [
        float(r.get(initial_score_col))
        for r in rows
        if r.get(initial_score_col) is not None
    ]
    mean_initial_score = (
        sum(initial_scores) / len(initial_scores)
        if initial_scores
        else None
    )

    p1 = _rate_row(initial_passes, total)
    p2 = _rate_row(full_passes, total)
    lift_pp = (
        round((p2["rate"] - p1["rate"]) * 100.0, 2)
        if p1["rate"] is not None and p2["rate"] is not None
        else None
    )

    return {
        "label": label,
        "n": total,
        "p1_planner_only_pass": p1,
        "p2_full_agent_success": p2,
        "p3_lift_pp": lift_pp,
        "p3_transitions": transitions,
        "p4_recovery": _rate_row(recovered, initial_failures),
        "p5_gate_leakage": _rate_row(gate_leakage, full_ready),
        "p6_false_rejection": _rate_row(
            false_rejections, initial_passes
        ),
        "p6_valid_request_non_ready": _rate_row(not_ready, total),
        "p7_repair_used": _rate_row(repair_used, total),
        "p7_mean_repair_attempts": round(mean_repairs, 3),
        "p7_success_after_repair": _rate_row(
            success_after_repair, repair_used
        ),
        "p7_fallback_used": fallback_used,
        "p8_mean_initial_score": (
            round(mean_initial_score, 3)
            if mean_initial_score is not None
            else None
        ),
        "p8_mean_full_score": (
            round(mean_full_score, 3)
            if mean_full_score is not None
            else None
        ),
    }


def compute_full_metrics(
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Primary (normalized) and secondary (raw) metrics plus diagnostics."""

    primary = compute_metrics(
        rows,
        pass_column=FULL_PASS_COL,
        initial_column=INITIAL_PASS_COL,
        label="normalized",
    )
    secondary = compute_metrics(
        rows,
        pass_column=FULL_PASS_RAW_COL,
        initial_column=INITIAL_PASS_RAW_COL,
        label="raw",
    )

    initial_physics = _count(
        rows, lambda r: bool(r.get(INITIAL_PHYSICS_COL))
    )
    full_physics = _count(
        rows, lambda r: bool(r.get(FULL_PHYSICS_COL))
    )

    return {
        "primary": primary,
        "secondary_raw": secondary,
        "diagnostics": {
            "initial_physics_content_pass": _rate_row(
                initial_physics, len(rows)
            ),
            "full_physics_content_pass": _rate_row(
                full_physics, len(rows)
            ),
        },
    }
