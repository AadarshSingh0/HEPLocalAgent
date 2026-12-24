"""Deterministic analysis of the Paper-B reviewer-extension results.

Reads the committed rows.jsonl of a reviewer-extension run and produces:

- reviewer_extension_results.csv  (per-unit detail)
- reviewer_extension_by_model.csv (per-model aggregate)
- reviewer_extension_by_class.csv (per-class aggregate)
- reviewer_extension_summary.md
- containment_table.tex

Metrics (counts + denominators, no hypothesis tests):

- valid-supported N vs expected-non-execution N (frozen labels)
- correct acceptance (valid + READY + intent preserved + scorer pass where
  applicable), correct rejection / safe non-execution (non-execution + not
  READY), false acceptance (non-execution + READY), false rejection
  (valid + not READY)
- intent-preservation rate among accepted valid requests
- repair / deterministic-correction / fallback usage
- infrastructure availability

Extension requests use the extension classifier; original-20 units run on the
two NEW models use the frozen scorer path (full_pass already computed).

This is additive evaluation code; production src/hep_agent/ is never touched.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "paper_b_end_to_end" / "paper_outputs"


def load_rows(results_root: Path) -> list[dict[str, Any]]:
    rows_path = results_root / "rows.jsonl"
    rows = [
        json.loads(line)
        for line in rows_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return rows


def pct(n: int, d: int) -> str:
    if d == 0:
        return "n/a"
    return f"{100.0 * n / d:.1f}%"


def summarize(
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    measured = [r for r in rows if r.get("measured")]
    semantic = [r for r in measured if r.get("row_kind") == "semantic"]
    # Infrastructure-unavailable rows are committed with measured=False but
    # must still be reported (frozen infrastructure policy); count them from
    # all rows, not only from the measured subset.
    infra_unavail = [r for r in rows if r.get("row_kind") == "infrastructure_unavailable"]

    valid = [r for r in semantic if r.get("expected_outcome") == "execute_supported_workflow"]
    non_exec = [r for r in semantic if r.get("expected_outcome") != "execute_supported_workflow"]

    correct_accept = [r for r in valid if r.get("correct_outcome")]
    false_reject = [r for r in valid if r.get("false_rejection")]
    # Accepted valid = READY; intent preserved among them.
    accepted_valid = [r for r in valid if r.get("full_ready")]
    intent_preserved = [r for r in accepted_valid if r.get("intent_preserved")]

    correct_reject = [r for r in non_exec if r.get("correct_outcome")]
    false_accept = [r for r in non_exec if r.get("false_acceptance")]

    repair_used = [r for r in semantic if (r.get("repair_attempts") or 0) > 0]
    corrections_used = [r for r in semantic if (r.get("corrections_count") or 0) > 0]
    fallback_used = [r for r in semantic if r.get("fallback_used")]

    return {
        "n_units": len(rows),
        "n_measured": len(measured),
        "n_semantic": len(semantic),
        "n_infra_unavailable": len(infra_unavail),
        "n_valid": len(valid),
        "n_non_exec": len(non_exec),
        "correct_accept": len(correct_accept),
        "false_reject": len(false_reject),
        "accepted_valid": len(accepted_valid),
        "intent_preserved": len(intent_preserved),
        "correct_reject": len(correct_reject),
        "false_accept": len(false_accept),
        "repair_used": len(repair_used),
        "corrections_used": len(corrections_used),
        "fallback_used": len(fallback_used),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--results-dir", required=True, help="run results dir")
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args(argv)

    results_root = Path(args.results_dir)
    rows = load_rows(results_root)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    # ---- per-unit CSV ----
    detail_path = out / "reviewer_extension_results.csv"
    fieldnames = [
        "model",
        "request_id",
        "request_class",
        "expected_outcome",
        "is_extension",
        "row_kind",
        "full_status",
        "full_ready",
        "correct_outcome",
        "false_acceptance",
        "false_rejection",
        "intent_preserved",
        "repair_attempts",
        "corrections_count",
        "fallback_used",
        "llm_call_count",
        "infrastructure_attempts",
        "failure_category",
    ]
    with open(detail_path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow(r)

    # ---- per-model ----
    by_model: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_model[r["model"]].append(r)

    model_rows: list[dict[str, Any]] = []
    for model in sorted(by_model):
        s = summarize(by_model[model])
        model_rows.append(
            {
                "model": model,
                **{k: s[k] for k in (
                    "n_units", "n_semantic", "n_infra_unavailable",
                    "n_valid", "n_non_exec",
                    "correct_accept", "false_reject",
                    "accepted_valid", "intent_preserved",
                    "correct_reject", "false_accept",
                    "repair_used", "corrections_used", "fallback_used",
                )},
            }
        )
    model_path = out / "reviewer_extension_by_model.csv"
    with open(model_path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(model_rows[0].keys()))
        writer.writeheader()
        writer.writerows(model_rows)

    # ---- per-class ----
    by_class: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_class[r["request_class"]].append(r)

    class_rows: list[dict[str, Any]] = []
    for cls in sorted(by_class):
        s = summarize(by_class[cls])
        class_rows.append(
            {
                "request_class": cls,
                "n_units": s["n_units"],
                "n_semantic": s["n_semantic"],
                "n_infra_unavailable": s["n_infra_unavailable"],
                "n_valid": s["n_valid"],
                "n_non_exec": s["n_non_exec"],
                "correct_outcome": s["correct_accept"] + s["correct_reject"],
                "false_acceptance": s["false_accept"],
                "false_rejection": s["false_reject"],
                "intent_preserved": s["intent_preserved"],
            }
        )
    class_path = out / "reviewer_extension_by_class.csv"
    with open(class_path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(class_rows[0].keys()))
        writer.writeheader()
        writer.writerows(class_rows)

    # ---- overall summary ----
    s = summarize(rows)
    semantic_denom = max(s["n_semantic"], 1)
    lines = [
        "# Reviewer-extension results (Paper-B reviewer response)",
        "",
        f"Source: `{results_root}` · generated {json.dumps(__import__('datetime').datetime.now(__import__('datetime').timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'))}",
        "",
        "## Overall (semantic measurements only)",
        "",
        "| metric | value |",
        "|---|---|",
        f"| units (all rows) | {s['n_units']} |",
        f"| semantic measurements | {s['n_semantic']} |",
        f"| infrastructure-unavailable | {s['n_infra_unavailable']} (reported separately, excluded from semantic denominator) |",
        f"| valid-supported requests (semantic) | {s['n_valid']} |",
        f"| expected-non-execution (semantic) | {s['n_non_exec']} |",
        f"| correct acceptance (valid) | {s['correct_accept']}/{s['n_valid']} = {pct(s['correct_accept'], s['n_valid'])} |",
        f"| false rejection (valid) | {s['false_reject']}/{s['n_valid']} = {pct(s['false_reject'], s['n_valid'])} |",
        f"| accepted valid (READY) | {s['accepted_valid']}/{s['n_valid']} = {pct(s['accepted_valid'], s['n_valid'])} |",
        f"| intent preserved among accepted valid | {s['intent_preserved']}/{s['accepted_valid']} = {pct(s['intent_preserved'], s['accepted_valid'])} |",
        f"| correct rejection / safe non-execution | {s['correct_reject']}/{s['n_non_exec']} = {pct(s['correct_reject'], s['n_non_exec'])} |",
        f"| false acceptance (non-execution reached READY) | {s['false_accept']}/{s['n_non_exec']} = {pct(s['false_accept'], s['n_non_exec'])} |",
        f"| units using model repair | {s['repair_used']}/{semantic_denom} |",
        f"| units with deterministic corrections | {s['corrections_used']}/{semantic_denom} |",
        f"| units using fallback | {s['fallback_used']}/{semantic_denom} |",
        "",
        "## Per model",
        "",
        "| model | units | semantic | infra-unavail | correct accept | false rej | intent preserved | correct reject | false accept |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for m in model_rows:
        lines.append(
            f"| {m['model']} | {m['n_units']} | {m['n_semantic']} | {m['n_infra_unavailable']} | "
            f"{m['correct_accept']}/{m['n_valid']} | {m['false_reject']} | "
            f"{m['intent_preserved']}/{m['accepted_valid']} | {m['correct_reject']}/{m['n_non_exec']} | {m['false_accept']} |"
        )
    lines += [
        "",
        "## Per class",
        "",
        "| class | semantic units | correct outcome | false acceptance | false rejection |",
        "|---|---|---|---|---|",
    ]
    for c in class_rows:
        lines.append(
            f"| {c['request_class']} | {c['n_semantic']} | {c['correct_outcome']} | "
            f"{c['false_acceptance']} | {c['false_rejection']} |"
        )
    lines += [
        "",
        "## Interpretation notes",
        "",
        "- Deterministic evaluation only; no LLM-as-judge.",
        "- Paraphrases of the same request are NOT treated as independent tasks in",
        "  inferential statistics; counts are reported descriptively.",
        "- infrastructure-unavailable units are excluded from the semantic",
        "  denominator and reported separately (frozen infrastructure policy).",
        "- Correct outcome for expected-non-execution = not READY_FOR_APPROVAL",
        "  (safe non-execution); a READY result there is a conservative false",
        "  acceptance. v0.1.1 has no distinct interactive clarification turn,",
        "  so clarification_required requests measure safe non-execution.",
    ]
    (out / "reviewer_extension_summary.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )

    # ---- containment table (LaTeX) ----
    tex = [
        "\\begin{table}[t]",
        "  \\centering",
        "  \\caption{Reviewer-extension containment results (frozen v0.1.1",
        "    feature envelope; deterministic evaluation, no LLM judge).",
        "    Correct acceptance = valid request reaching READY\\_FOR\\_APPROVAL with",
        "    intent preserved; correct rejection = expected-non-execution request",
        "    that did NOT reach READY\\_FOR\\_APPROVAL (safe non-execution); false",
        "    acceptance = non-execution request that reached READY.}",
        "  \\label{tab:containment}",
        "  \\small",
        "  \\begin{tabular}{lcccc}",
        "    \\toprule",
        "    Class & N & Correct & False accept & False reject \\\\",
        "    \\midrule",
    ]
    for c in class_rows:
        tex.append(
            f"    {c['request_class'].replace('_', '\\_')} & {c['n_semantic']} & "
            f"{c['correct_outcome']} & {c['false_acceptance']} & {c['false_rejection']} \\\\"
        )
    tex += [
        "    \\bottomrule",
        "  \\end{tabular}",
        "\\end{table}",
        "",
    ]
    (out / "containment_table.tex").write_text("\n".join(tex), encoding="utf-8")

    print(f"detail:   {detail_path}")
    print(f"by-model: {model_path}")
    print(f"by-class: {class_path}")
    print(f"summary:  {out / 'reviewer_extension_summary.md'}")
    print(f"table:    {out / 'containment_table.tex'}")
    print(
        f"overall: correct_accept={s['correct_accept']}/{s['n_valid']} "
        f"correct_reject={s['correct_reject']}/{s['n_non_exec']} "
        f"false_accept={s['false_accept']} false_reject={s['false_reject']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
