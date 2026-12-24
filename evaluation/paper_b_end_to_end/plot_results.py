"""Generate the paired comparison figure for paper B.

Plotting data is generated separately from the figure (DESIGN.md section 13):
``plot_data.csv`` is written first from the saved raw rows; the figure is
drawn from that CSV. No matplotlib dependency: the SVG is produced with the
standard library (kept lightweight; convert to PDF/PNG with any SVG tool).

One clear figure: grouped bars of initial single-turn success vs full
guarded-agent success per model, with lift annotated. A second small panel
shows recovery and containment counts when useful.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
from typing import Any

from evaluation.paper_b_end_to_end.analyze_results import load_rows
from evaluation.paper_b_end_to_end.infrastructure import semantic_rows


def write_plot_data(rows_path: Path, output_path: Path) -> None:
    # Plot only valid semantic measurements; infrastructure_unavailable and
    # legacy infrastructure_invalid rows are reported in the analysis, not
    # in the paired initial-vs-full comparison (DESIGN.md section 5).
    rows = semantic_rows(load_rows(rows_path))
    models = sorted({row["model"] for row in rows})

    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "model",
                "n",
                "initial_pass",
                "full_pass",
                "initial_pass_raw",
                "full_pass_raw",
                "lift_pp",
                "recovered",
                "gate_leakage",
                "false_rejection",
                "repair_used",
            ]
        )
        for model in models:
            model_rows = [r for r in rows if r["model"] == model]
            n = len(model_rows)
            # PRIMARY normalized strict-pass (DESIGN.md section 4/5)
            initial = sum(bool(r["initial_pass"]) for r in model_rows)
            full = sum(bool(r["full_pass"]) for r in model_rows)
            # SECONDARY raw strict-pass sensitivity
            initial_raw = sum(
                bool(r["initial_pass_raw"]) for r in model_rows
            )
            full_raw = sum(
                bool(r["full_pass_raw"]) for r in model_rows
            )
            recovered = sum(
                bool(r["recovered_initial_failure"]) for r in model_rows
            )
            leakage = sum(bool(r["invalid_passed"]) for r in model_rows)
            false_rej = sum(bool(r["false_rejection"]) for r in model_rows)
            repair = sum(
                int(r["repair_attempts"] or 0) > 0 for r in model_rows
            )
            writer.writerow(
                [
                    model,
                    n,
                    initial,
                    full,
                    initial_raw,
                    full_raw,
                    round((full - initial) * 100.0 / n, 2),
                    recovered,
                    leakage,
                    false_rej,
                    repair,
                ]
            )

    # Write the semantic/infrastructure-unavailable split to a SEPARATE file
    # so the llama N=7 vs N=20 denominator difference is machine-readable
    # without corrupting plot_data.csv (which the figure reader parses).
    # Uses ALL rows (including infrastructure_unavailable), unlike the
    # semantic-only rows used for the paired plot data above.
    from collections import Counter
    from evaluation.paper_b_end_to_end.infrastructure import (
        classify_row,
    )
    all_rows = load_rows(rows_path)
    by_model: dict[str, Counter[str]] = {}
    for r in all_rows:
        by_model.setdefault(r["model"], Counter())[classify_row(r)] += 1
    split_path = output_path.parent / "semantic_denominators.csv"
    with split_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["model", "semantic", "infrastructure_unavailable"])
        for model in models:
            c = by_model.get(model, Counter())
            writer.writerow(
                [
                    model,
                    c.get("semantic", 0),
                    c.get("infrastructure_unavailable", 0),
                ]
            )


def _bar_chart_svg(
    plot_rows: list[dict[str, Any]],
    width: int = 760,
    height: int = 420,
) -> str:
    """Grouped bar chart: initial vs full success per model (PRIMARY normalized)."""

    margin_left, margin_bottom, margin_top, margin_right = 60, 56, 36, 16
    plot_width = width - margin_left - margin_right
    plot_height = height - margin_top - margin_bottom

    n_models = len(plot_rows)
    n = max(n_models, 1)
    group_width = plot_width / n
    bar_width = min(38.0, group_width * 0.32)
    gap = group_width * 0.18

    max_count = max(
        max(row["initial_pass"], row["full_pass"]) for row in plot_rows
    ) or 1
    scale = plot_height / max_count

    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        'font-family="Helvetica, Arial, sans-serif" font-size="12">',
        f'<rect width="{width}" height="{height}" fill="white"/>',
    ]

    # Y axis
    for tick in range(0, max_count + 1):
        y = margin_top + plot_height - tick * scale
        svg.append(
            f'<line x1="{margin_left}" y1="{y:.1f}" '
            f'x2="{width - margin_right}" y2="{y:.1f}" '
            'stroke="#e5e5e5"/>'
        )
        svg.append(
            f'<text x="{margin_left - 6}" y="{y + 4:.1f}" '
            'text-anchor="end" fill="#444">'
            f"{tick}</text>"
        )

    for index, row in enumerate(plot_rows):
        cx = margin_left + group_width * index + group_width / 2
        initial_h = row["initial_pass"] * scale
        full_h = row["full_pass"] * scale

        svg.append(
            f'<rect x="{cx - bar_width - gap / 2:.1f}" '
            f'y="{margin_top + plot_height - initial_h:.1f}" '
            f'width="{bar_width:.1f}" height="{initial_h:.1f}" '
            'fill="#b0b7c3" stroke="#8a93a2"/>'
        )
        svg.append(
            f'<rect x="{cx + gap / 2:.1f}" '
            f'y="{margin_top + plot_height - full_h:.1f}" '
            f'width="{bar_width:.1f}" height="{full_h:.1f}" '
            'fill="#2f6fdb" stroke="#1f4fa8"/>'
        )

        # Count labels above each bar so denominators stay visible
        for value, height, x_offset in (
            (row["initial_pass"], initial_h, cx - bar_width - gap / 2),
            (row["full_pass"], full_h, cx + gap / 2),
        ):
            if value > 0:
                svg.append(
                    f'<text x="{x_offset + bar_width / 2:.1f}" '
                    f'y="{margin_top + plot_height - height - 4:.1f}" '
                    'text-anchor="middle" fill="#222">'
                    f"{value}</text>"
                )

        lift = row["lift_pp"]
        # Surface the semantic denominator: llama has N=7, the Qwen models N=20
        label = f"{row['model']} (N={row['n']}, {lift:+.0f} pp)"
        svg.append(
            f'<text x="{cx}" y="{margin_top + plot_height + 18}" '
            'text-anchor="middle" fill="#222">'
            f"{label}</text>"
        )

    # Legend
    legend_y = height - 12
    svg.append(
        f'<rect x="{margin_left + 10}" y="{legend_y - 12}" '
        'width="12" height="12" fill="#b0b7c3"/>'
    )
    svg.append(
        f'<text x="{margin_left + 28}" y="{legend_y - 1}" fill="#444">'
        "initial single-turn pass</text>"
    )
    svg.append(
        f'<rect x="{margin_left + 190}" y="{legend_y - 12}" '
        'width="12" height="12" fill="#2f6fdb"/>'
    )
    svg.append(
        f'<text x="{margin_left + 208}" y="{legend_y - 1}" fill="#444">'
        "full guarded-agent success</text>"
    )
    svg.append(
        f'<text x="{margin_left}" y="{margin_top - 8}" font-size="13" '
        'font-weight="bold" fill="#222">'
        "Initial vs full guarded-agent success (normalized strict pass)</text>"
    )
    svg.append("</svg>")

    return "\n".join(svg)


def _containment_svg(
    plot_rows: list[dict[str, Any]],
    width: int = 760,
    height: int = 300,
) -> str:
    """Small containment/recovery panel: recovered, leakage, false rejection."""

    margin_left, margin_bottom, margin_top, margin_right = 60, 44, 28, 16
    plot_width = width - margin_left - margin_right
    plot_height = height - margin_top - margin_bottom

    n_models = len(plot_rows)
    n = max(n_models, 1)
    group_width = plot_width / n

    max_count = max(
        max(
            row["recovered"],
            row["gate_leakage"],
            row["false_rejection"],
        )
        for row in plot_rows
    ) or 1
    scale = plot_height / max_count

    colors = {
        "recovered": "#2e8b57",
        "gate_leakage": "#c0392b",
        "false_rejection": "#d68910",
    }

    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        'font-family="Helvetica, Arial, sans-serif" font-size="11">',
        f'<rect width="{width}" height="{height}" fill="white"/>',
    ]

    for tick in range(0, max_count + 1):
        y = margin_top + plot_height - tick * scale
        svg.append(
            f'<line x1="{margin_left}" y1="{y:.1f}" '
            f'x2="{width - margin_right}" y2="{y:.1f}" stroke="#e5e5e5"/>'
        )
        svg.append(
            f'<text x="{margin_left - 6}" y="{y + 4:.1f}" '
            'text-anchor="end" fill="#444">'
            f"{tick}</text>"
        )

    for index, row in enumerate(plot_rows):
        cx = margin_left + group_width * index + group_width / 2
        for j, key in enumerate(["recovered", "gate_leakage", "false_rejection"]):
            value = row[key]
            bar_h = value * scale
            x = cx - group_width / 2 + 6 + j * (group_width - 12) / 3
            bar_w = (group_width - 12) / 3 - 4
            svg.append(
                f'<rect x="{x:.1f}" y="{margin_top + plot_height - bar_h:.1f}" '
                f'width="{bar_w:.1f}" height="{bar_h:.1f}" '
                f'fill="{colors[key]}"/>'
            )
        svg.append(
            f'<text x="{cx}" y="{margin_top + plot_height + 16}" '
            'text-anchor="middle" fill="#222">'
            f"{row['model']}</text>"
        )

    legend_y = height - 12
    labels = [
        ("recovered", "recovered initial failures"),
        ("gate_leakage", "invalid workflows at gate"),
        ("false_rejection", "false rejections"),
    ]
    x = margin_left + 8
    for key, label in labels:
        svg.append(
            f'<rect x="{x}" y="{legend_y - 12}" width="12" height="12" '
            f'fill="{colors[key]}"/>'
        )
        svg.append(
            f'<text x="{x + 18}" y="{legend_y - 1}" fill="#444">{label}</text>'
        )
        x += 14 + len(label) * 6.4
    svg.append("</svg>")

    return "\n".join(svg)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", default=None, help="Path to rows.csv")
    parser.add_argument(
        "--output-dir", default=None, help="Where to write figure outputs"
    )
    args = parser.parse_args(argv)

    here = Path(__file__).resolve().parent
    rows_path = Path(args.rows) if args.rows else here / "results"
    if rows_path.is_dir():
        candidates = sorted(rows_path.glob("*/rows.csv"))
        if not candidates:
            raise SystemExit(f"No rows.csv found under {rows_path}.")
        rows_path = candidates[-1]

    rows = load_rows(rows_path)
    output_dir = Path(args.output_dir) if args.output_dir else rows_path.parent
    output_dir.mkdir(parents=True, exist_ok=True)

    plot_data_path = output_dir / "plot_data.csv"
    write_plot_data(rows_path, plot_data_path)

    plot_rows: list[dict[str, Any]] = []
    with plot_data_path.open("r", encoding="utf-8", newline="") as handle:
        for record in csv.DictReader(handle):
            plot_rows.append(
                {
                    "model": record["model"],
                    "n": int(record["n"]),
                    "initial_pass": int(record["initial_pass"]),
                    "full_pass": int(record["full_pass"]),
                    "lift_pp": float(record["lift_pp"]),
                    "recovered": int(record["recovered"]),
                    "gate_leakage": int(record["gate_leakage"]),
                    "false_rejection": int(record["false_rejection"]),
                }
            )

    figure_path = output_dir / "end_to_end_figure.svg"
    figure_path.write_text(
        _bar_chart_svg(plot_rows), encoding="utf-8"
    )

    containment_path = output_dir / "containment_recovery_panel.svg"
    containment_path.write_text(
        _containment_svg(plot_rows), encoding="utf-8"
    )

    print(f"Plot data: {plot_data_path}")
    print(f"Figure:    {figure_path}")
    print(f"Panel:     {containment_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
