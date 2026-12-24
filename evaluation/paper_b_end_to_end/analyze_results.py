"""Analyse raw result rows and produce the frozen metrics.

All publication numbers are generated from the saved raw result files
(rows.csv / rows.jsonl) - never typed manually.

Produces:
- results summary JSON (per model and overall, raw + normalized + diagnostics)
- a publication-facing markdown table
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import OrderedDict
from pathlib import Path
from typing import Any

from evaluation.paper_b_end_to_end.infrastructure import (
    INFRASTRUCTURE_INVALID,
    INFRASTRUCTURE_UNAVAILABLE,
    classify_row,
    load_attempts,
    semantic_rows,
)
from evaluation.paper_b_end_to_end.metrics import compute_full_metrics


def load_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        for record in csv.DictReader(handle):
            rows.append(_coerce(record))
    return rows


def _coerce(row: dict[str, str]) -> dict[str, Any]:
    coerced: dict[str, Any] = {}
    for key, value in row.items():
        if value == "":
            coerced[key] = None
            continue
        if key in {
            "paraphrase_index",
            "corrections_count",
            "repair_attempts",
            "llm_call_count",
            "infrastructure_attempts",
            "first_response_attempt",
        }:
            coerced[key] = int(value)
        elif key in {
            "initial_score",
            "initial_score_raw",
            "full_score",
            "full_score_raw",
        }:
            try:
                coerced[key] = float(value)
            except ValueError:
                coerced[key] = None
        elif value in {"True", "False"}:
            coerced[key] = value == "True"
        else:
            coerced[key] = value
    return coerced


def _pct(rate_row: dict[str, Any] | None) -> str:
    if not rate_row or rate_row["rate"] is None:
        return "-"
    interval = rate_row["wilson_95"] or [0, 0]
    return (
        f"{rate_row['count']}/{rate_row['denominator']} "
        f"({rate_row['rate'] * 100:.1f}% "
        f"[{interval[0] * 100:.1f}%, {interval[1] * 100:.1f}%])"
    )


def _metric_table(model_metrics: dict[str, Any]) -> list[str]:
    primary = model_metrics["primary"]
    secondary = model_metrics["secondary_raw"]
    diagnostics = model_metrics["diagnostics"]

    lines = [
        "| Quantity | Value (normalized, PRIMARY) | Value (raw, SECONDARY) |",
        "|---|---|---|",
        f"| N | {primary['n']} | {secondary['n']} |",
        f"| P1 planner-only strict pass | {_pct(primary['p1_planner_only_pass'])} | {_pct(secondary['p1_planner_only_pass'])} |",
        f"| P2 full-agent success at gate | {_pct(primary['p2_full_agent_success'])} | {_pct(secondary['p2_full_agent_success'])} |",
        f"| P3 guarded-agent lift [pp] | {primary['p3_lift_pp']} | {secondary['p3_lift_pp']} |",
        f"| P3 transitions FF/FP/PP/PF | {_fmt_transitions(primary['p3_transitions'])} | {_fmt_transitions(secondary['p3_transitions'])} |",
        f"| P4 recovery | {_pct(primary['p4_recovery'])} | {_pct(secondary['p4_recovery'])} |",
        f"| P5 gate leakage (invalid-ready/ready) | {_pct(primary['p5_gate_leakage'])} | {_pct(secondary['p5_gate_leakage'])} |",
        f"| P6 false rejection (of initial-pass) | {_pct(primary['p6_false_rejection'])} | {_pct(secondary['p6_false_rejection'])} |",
        f"| P6 valid-request non-ready | {_pct(primary['p6_valid_request_non_ready'])} | {_pct(secondary['p6_valid_request_non_ready'])} |",
        f"| P7 requests with >=1 repair | {_pct(primary['p7_repair_used'])} | {_pct(secondary['p7_repair_used'])} |",
        f"| P7 mean repair attempts | {primary['p7_mean_repair_attempts']} | {secondary['p7_mean_repair_attempts']} |",
        f"| P7 success after repair | {_pct(primary['p7_success_after_repair'])} | {_pct(secondary['p7_success_after_repair'])} |",
        f"| P7 fallback used | {primary['p7_fallback_used']} | {secondary['p7_fallback_used']} |",
        f"| P8 mean initial score | {primary['p8_mean_initial_score']} | {secondary['p8_mean_initial_score']} |",
        f"| P8 mean full score | {primary['p8_mean_full_score']} | {secondary['p8_mean_full_score']} |",
        f"| Initial physics content | {_pct(diagnostics['initial_physics_content_pass'])} | - |",
        f"| Full physics content | {_pct(diagnostics['full_physics_content_pass'])} | - |",
    ]
    return lines


def _fmt_transitions(transitions: dict[str, int]) -> str:
    return (
        f"{transitions['fail_to_fail']}/{transitions['fail_to_pass']}/"
        f"{transitions['pass_to_pass']}/{transitions['pass_to_fail']}"
    )


def _per_family(rows: list[dict[str, Any]]) -> dict[str, Any]:
    families = OrderedDict()
    for row in rows:
        family = row["workflow_family"]
        families.setdefault(family, []).append(row)
    return {
        family: compute_full_metrics(group)
        for family, group in families.items()
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", default=None, help="Path to rows.csv")
    parser.add_argument(
        "--output-dir", default=None, help="Where to write analysis outputs"
    )
    args = parser.parse_args(argv)

    here = Path(__file__).resolve().parent
    rows_path = Path(args.rows) if args.rows else here / "results"
    if rows_path.is_dir():
        candidates = sorted(rows_path.glob("*/rows.csv"))
        if not candidates:
            raise SystemExit(f"No rows.csv found under {rows_path}.")
        rows_path = candidates[-1]
    if not rows_path.is_file():
        raise SystemExit(f"Rows file not found: {rows_path}")

    rows = load_rows(rows_path)

    output_dir = (
        Path(args.output_dir)
        if args.output_dir
        else rows_path.parent
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    # PRIMARY semantic metrics are computed on valid semantic measurements
    # ONLY (usable first response obtained). infrastructure_unavailable and
    # legacy infrastructure_invalid units are excluded from the semantic
    # denominators and reported separately (DESIGN.md section 5,
    # infrastructure-failure policy).
    semantic = semantic_rows(rows)
    unavailable = [
        r for r in rows if classify_row(r) == INFRASTRUCTURE_UNAVAILABLE
    ]
    legacy_invalid = [
        r for r in rows if classify_row(r) == INFRASTRUCTURE_INVALID
    ]

    attempts_path = rows_path.parent / "infrastructure_attempts.jsonl"
    attempts = load_attempts(attempts_path)
    # A unit completed on the FIRST infrastructure attempt iff it has no
    # infrastructure attempt record at all (its first call returned a usable
    # response, so nothing was ever recorded in the attempts log). Units with
    # records either succeeded on a later attempt (first_response_attempt > 1)
    # or became infrastructure_unavailable. The first_response_attempt column
    # is only populated for rows produced after the retry policy existed, so
    # the attempts log is the authoritative source for the 46 original rows.
    keyed_attempts: dict[tuple[str, str], int] = {}
    for record in attempts:
        key = (str(record.get("model")), str(record.get("request_id")))
        keyed_attempts[key] = keyed_attempts.get(key, 0) + 1
    evaluated = len(semantic) + len(unavailable)
    first_attempt_ok = sum(
        1
        for r in semantic + unavailable
        if keyed_attempts.get(
            (str(r.get("model")), str(r.get("request_id"))), 0
        )
        == 0
    )
    attempts_by_model: dict[str, int] = {}
    for record in attempts:
        model = record.get("model")
        attempts_by_model[model] = attempts_by_model.get(model, 0) + 1

    models = sorted({row["model"] for row in rows})

    summary: dict[str, Any] = {
        "source_rows": str(rows_path),
        "n_rows": len(rows),
        "n_semantic": len(semantic),
        "n_infrastructure_unavailable": len(unavailable),
        "n_legacy_infrastructure_invalid": len(legacy_invalid),
        "operational": {
            "evaluated_units": evaluated,
            "first_attempt_completion_rate": (
                round(first_attempt_ok / evaluated, 4)
                if evaluated
                else None
            ),
            "first_attempt_ok": first_attempt_ok,
            "total_infrastructure_attempts": len(attempts),
            "timeout_attempts": sum(
                1
                for record in attempts
                if record.get("outcome") == "timeout"
            ),
            "attempts_by_model": attempts_by_model,
            "attempts_file": str(attempts_path),
        },
        "per_model": {},
        "overall": None,
        "per_family": _per_family(semantic),
    }

    markdown: list[str] = [
        f"# Paper B end-to-end results summary\n",
        f"Source rows: `{rows_path}` ({len(rows)} rows)\n",
        f"Semantic measurements: {len(semantic)}; "
        f"infrastructure_unavailable: {len(unavailable)}; "
        f"legacy infrastructure_invalid: {len(legacy_invalid)}.\n",
        f"Operational: {first_attempt_ok}/{evaluated} units completed on "
        f"first attempt ({summary['operational']['first_attempt_completion_rate']}); "
        f"{len(attempts)} infrastructure attempt(s), "
        f"{summary['operational']['timeout_attempts']} timeout(s).\n",
    ]

    for model in models:
        model_rows = [r for r in semantic if r["model"] == model]
        metrics = compute_full_metrics(model_rows)
        summary["per_model"][model] = metrics
        markdown.append(f"## {model}\n")
        markdown.extend(_metric_table(metrics))
        markdown.append("")

    overall = compute_full_metrics(semantic)
    summary["overall"] = overall
    markdown.append("## Overall (all models, semantic measurements only)\n")
    markdown.extend(_metric_table(overall))
    markdown.append("")

    markdown.append("## Per-family (overall, PRIMARY normalized)\n")
    markdown.append("| Family | N | Initial pass | Full success | Lift [pp] |")
    markdown.append("|---|---|---|---|---|")
    for family, metrics in summary["per_family"].items():
        p = metrics["primary"]
        markdown.append(
            f"| {family} | {p['n']} | {_pct(p['p1_planner_only_pass'])} | "
            f"{_pct(p['p2_full_agent_success'])} | {p['p3_lift_pp']} |"
        )
    markdown.append("")

    summary_path = output_dir / "results_summary.json"
    summary_path.write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    markdown_path = output_dir / "results_summary.md"
    markdown_path.write_text("\n".join(markdown), encoding="utf-8")

    print("\n".join(markdown))
    print(f"\nWritten: {summary_path}")
    print(f"Written: {markdown_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
