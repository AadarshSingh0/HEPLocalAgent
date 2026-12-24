"""Deterministic three-way baseline analysis for Paper B.

Baseline A (native): rows from run_native_baseline results (task_pass).
Baseline B (structured intent -> deterministic builder / planner-only):
  primary frozen rows (initial_pass) + new-model original-20 rows from the
  extension run (initial_pass, computed by the frozen scorer path).
Condition C (full guarded agent): primary frozen rows (full_pass) +
  new-model original-20 rows (full_pass).

Produces baseline_three_way_results.csv, baseline_three_way_table.tex,
baseline_three_way_plot (pdf/png), baseline_three_way_summary.md.

This is additive evaluation code; production src/hep_agent/ is never touched.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "paper_b_end_to_end" / "paper_outputs"

FOUR_MODELS = [
    "qwen2.5-coder:7b",
    "qwen3-coder-next:Q4_K_M",
    "qwen2.5-coder:14b",
    "granite4:32b-a9b-h",
]


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _primary_semantic(row: dict[str, Any]) -> bool:
    """Primary rows.csv uses row_kind with legacy '' = semantic completed
    before the retry policy existed; 'semantic' is the explicit marker.
    infrastructure_unavailable is excluded."""
    return row.get("row_kind") in ("", "semantic")


def _as_bool(value: Any) -> bool:
    """CSV rows carry booleans as the strings 'True'/'False'; JSONL rows use
    real booleans. Coerce both without bool('False') == True pitfalls."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes")
    return bool(value)


def load_primary_csv(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    import csv as _csv

    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(_csv.DictReader(handle))


def pct(n: int, d: int) -> str:
    if d == 0:
        return "n/a"
    return f"{100.0 * n / d:.1f}%"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--primary-results",
        required=True,
        help="frozen primary run dir (results/20260815T110701Z)",
    )
    parser.add_argument(
        "--extension-results",
        required=True,
        help="reviewer-extension run dir (original-20 on new models)",
    )
    parser.add_argument(
        "--native-results",
        required=True,
        help="native-baseline run dir",
    )
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    primary_csv = Path(args.primary_results) / "rows.csv"
    primary_rows = load_primary_csv(primary_csv)
    ext_rows = load_jsonl(Path(args.extension_results) / "rows.jsonl")
    native_rows = load_jsonl(Path(args.native_results) / "rows.jsonl")

    # ---- Build per (model, request) task-pass for B and C ----
    # B: initial_pass (planner-only / structured-builder artifact).
    # C: full_pass (full guarded agent).
    b_pass: dict[tuple[str, str], bool] = {}
    c_pass: dict[tuple[str, str], bool] = {}
    for r in primary_rows:
        if not _primary_semantic(r):
            continue
        key = (r["model"], r["request_id"])
        b_pass[key] = _as_bool(r.get("initial_pass"))
        c_pass[key] = _as_bool(r.get("full_pass"))
    # Original-20 on the two new models come from the extension run's frozen
    # scorer path (is_extension=False rows).
    for r in ext_rows:
        if r.get("is_extension") or r.get("row_kind") != "semantic":
            continue
        key = (r["model"], r["request_id"])
        if key not in b_pass:
            b_pass[key] = bool(r.get("initial_pass"))
            c_pass[key] = bool(r.get("full_pass"))

    # A: native task pass.
    a_pass: dict[tuple[str, str], bool] = {}
    for r in native_rows:
        if r.get("row_kind") != "semantic":
            continue
        a_pass[(r["model"], r["request_id"])] = bool(r.get("task_pass"))

    # ---- Matched three-way comparison per model ----
    per_model: list[dict[str, Any]] = []
    overall = {
        "A_native_pass": 0,
        "B_builder_pass": 0,
        "C_full_pass": 0,
        "matched_n": 0,
        "A_to_B_improve": 0,
        "B_to_C_improve": 0,
        "A_to_C_improve": 0,
        "A_fail_B_pass": 0,
        "B_fail_C_pass": 0,
        "A_pass_C_fail": 0,
        "B_pass_C_fail": 0,
        "A_fail_B_fail_C_pass": 0,
        "fail_fail_fail": 0,
    }

    for model in FOUR_MODELS:
        keys = sorted(
            {
                k
                for k in b_pass
                if k[0] == model and k in c_pass and k in a_pass
            }
        )
        a_ok = sum(1 for k in keys if a_pass[k])
        b_ok = sum(1 for k in keys if b_pass[k])
        c_ok = sum(1 for k in keys if c_pass[k])
        ab = sum(1 for k in keys if not a_pass[k] and b_pass[k])
        bc = sum(1 for k in keys if not b_pass[k] and c_pass[k])
        ac = sum(1 for k in keys if not a_pass[k] and c_pass[k])
        af_cf = sum(1 for k in keys if a_pass[k] and not c_pass[k])
        bf_cf = sum(1 for k in keys if b_pass[k] and not c_pass[k])
        abf_c = sum(1 for k in keys if not a_pass[k] and not b_pass[k] and c_pass[k])
        fff = sum(1 for k in keys if not a_pass[k] and not b_pass[k] and not c_pass[k])
        per_model.append(
            {
                "model": model,
                "matched_n": len(keys),
                "A_native_pass": a_ok,
                "B_builder_pass": b_ok,
                "C_full_pass": c_ok,
                "A_pass_rate": pct(a_ok, len(keys)),
                "B_pass_rate": pct(b_ok, len(keys)),
                "C_pass_rate": pct(c_ok, len(keys)),
                "A_to_B_improve": ab,
                "B_to_C_improve": bc,
                "A_to_C_improve": ac,
                "A_pass_C_fail": af_cf,
                "B_pass_C_fail": bf_cf,
                "A_fail_B_fail_C_pass": abf_c,
                "fail_fail_fail": fff,
            }
        )
        overall["matched_n"] += len(keys)
        overall["A_native_pass"] += a_ok
        overall["B_builder_pass"] += b_ok
        overall["C_full_pass"] += c_ok
        overall["A_to_B_improve"] += ab
        overall["B_to_C_improve"] += bc
        overall["A_to_C_improve"] += ac
        overall["A_pass_C_fail"] += af_cf
        overall["B_pass_C_fail"] += bf_cf
        overall["A_fail_B_pass"] += ab
        overall["A_fail_B_pass"] = overall["A_fail_B_pass"]  # same as A_to_B
        overall["A_fail_B_fail_C_pass"] += abf_c
        overall["fail_fail_fail"] += fff

    # ---- CSV ----
    csv_path = out / "baseline_three_way_results.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(per_model[0].keys()))
        writer.writeheader()
        writer.writerows(per_model)

    # ---- LaTeX table ----
    tex = [
        "\\begin{table}[t]",
        "  \\centering",
        "  \\caption{Three-way matched baseline comparison on the frozen 20",
        "    primary requests (semantic measurements only). A: LLM $\\rightarrow$",
        "    native HEP commands directly (HEPToolBench scorer); B: LLM",
        "    $\\rightarrow$ structured intent $\\rightarrow$ deterministic builder",
        "    (planner-only); C: full HEPLocalAgent guarded pipeline. Matched",
        "    pairs only; counts, no hypothesis tests.}",
        "  \\label{tab:baseline-three-way}",
        "  \\small",
        "  \\begin{tabular}{lcccccc}",
        "    \\toprule",
        "    Model & N & A pass & B pass & C pass & A$\\rightarrow$B & B$\\rightarrow$C \\\\",
        "    \\midrule",
    ]
    for m in per_model:
        tex.append(
            f"    {m['model'].replace('_', '\\_')} & {m['matched_n']} & "
            f"{m['A_native_pass']}/{m['matched_n']} & {m['B_builder_pass']}/{m['matched_n']} & "
            f"{m['C_full_pass']}/{m['matched_n']} & +{m['A_to_B_improve']} & +{m['B_to_C_improve']} \\\\"
        )
    tex += [
        "    \\bottomrule",
        "  \\end{tabular}",
        "\\end{table}",
        "",
    ]
    (out / "baseline_three_way_table.tex").write_text(
        "\n".join(tex), encoding="utf-8"
    )

    # ---- Plot ----
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        models = [m["model"].replace(":", "\n") for m in per_model]
        a_rates = [100.0 * m["A_native_pass"] / m["matched_n"] for m in per_model]
        b_rates = [100.0 * m["B_builder_pass"] / m["matched_n"] for m in per_model]
        c_rates = [100.0 * m["C_full_pass"] / m["matched_n"] for m in per_model]
        import numpy as np

        x = np.arange(len(models))
        w = 0.25
        fig, ax = plt.subplots(figsize=(7, 4.5))
        ax.bar(x - w, a_rates, w, label="A: native", color="#c44e52")
        ax.bar(x, b_rates, w, label="B: structured builder", color="#dd8452")
        ax.bar(x + w, c_rates, w, label="C: full guarded agent", color="#55a868")
        ax.set_ylabel("Task-pass rate (%)")
        ax.set_xticks(x)
        ax.set_xticklabels(models)
        ax.legend()
        ax.set_ylim(0, 105)
        fig.tight_layout()
        fig.savefig(out / "baseline_three_way_plot.pdf")
        fig.savefig(out / "baseline_three_way_plot.png", dpi=150)
    except Exception as exc:  # noqa: BLE001
        print(f"plot skipped: {exc}")

    # ---- Summary ----
    n = overall["matched_n"]
    lines = [
        "# Three-way baseline comparison (Paper B)",
        "",
        f"Source: primary `{args.primary_results}`, extension `{args.extension_results}`, native `{args.native_results}`.",
        "",
        f"Matched semantic units: **{n}** (20 requests x 4 models; infrastructure-unavailable units excluded).",
        "",
        "| condition | pass | rate |",
        "|---|---|---|",
        f"| A: native HEP commands | {overall['A_native_pass']} | {pct(overall['A_native_pass'], n)} |",
        f"| B: structured intent -> deterministic builder | {overall['B_builder_pass']} | {pct(overall['B_builder_pass'], n)} |",
        f"| C: full guarded HEPLocalAgent | {overall['C_full_pass']} | {pct(overall['C_full_pass'], n)} |",
        "",
        "| transition | count |",
        "|---|---|",
        f"| A fail -> B pass | {overall['A_to_B_improve']} |",
        f"| B fail -> C pass | {overall['B_to_C_improve']} |",
        f"| A fail -> C pass | {overall['A_to_C_improve']} |",
        f"| A pass -> C fail | {overall['A_pass_C_fail']} |",
        f"| B pass -> C fail | {overall['B_pass_C_fail']} |",
        f"| A fail, B fail, C pass (rescued only by the full pipeline) | {overall['A_fail_B_fail_C_pass']} |",
        f"| fail in all three | {overall['fail_fail_fail']} |",
        "",
        "## Limitations (stated explicitly)",
        "",
        "- B $\\rightarrow$ C is the guarded-pipeline improvement; it is NOT",
        "  'repair lift' (0 model-repair calls in the primary experiment).",
        "- The evaluation uses the existing automatic approval mechanism; human",
        "  approval quality is not experimentally isolated.",
        "- Matched pairs only; requests with infrastructure-unavailable rows are",
        "  excluded from the semantic denominator and reported separately.",
        "",
    ]
    (out / "baseline_three_way_summary.md").write_text(
        "\n".join(lines), encoding="utf-8"
    )

    print(f"csv:     {csv_path}")
    print(f"table:   {out / 'baseline_three_way_table.tex'}")
    print(f"summary: {out / 'baseline_three_way_summary.md'}")
    print(
        f"overall matched={n} A={overall['A_native_pass']} "
        f"B={overall['B_builder_pass']} C={overall['C_full_pass']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
