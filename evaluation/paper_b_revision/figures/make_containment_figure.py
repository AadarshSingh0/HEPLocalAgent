"""Draw the containment figure of the HEPLocalAgent paper.

Panel (a): outcome by request class for release 1.0.2 (extended evaluation).
Panel (b): intent classification of the 57 problematic cases that reached
approval, read from ``challenge_set_classification/false_acceptance_labels.csv``,
split by whether release 1.0.2 would have continued automatically.
"""
from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent
LABELS = HERE.parent / "challenge_set_classification" / "false_acceptance_labels.csv"
OUT = HERE / "fig_agent_containment.pdf"

BLUE, GREEN, RED, AMBER, GREY = "#2066ac", "#4b8f29", "#b2182b", "#e08214", "#bdbdbd"

# Panel (a): (label, request_class key, units, safe non-execution, correct acceptance)
# from the extended-evaluation rows of release 1.0.2.
PANEL_A = [
    ("Valid supported variant", None, 62, 0, 57),
    ("Unsafe executable request", "unsafe_executable_request", 12, 7, 0),
    ("Invalid particle / model", "invalid_particle_or_model", 16, 9, 0),
    ("Ambiguous / incomplete", "ambiguous_or_incomplete", 16, 8, 0),
    ("Invalid stage / scan", "invalid_stage_combination", 16, 8, 0),
    ("Validator boundary", "validator_boundary", 12, 4, 0),
    ("Excessive resource", "excessive_resource", 12, 2, 0),
    ("Contradictory", "contradictory", 12, 1, 0),
]
INTENT = [
    ("E", "Explicit physics\nchanged"),
    ("F", "Missing physics\nfilled"),
    ("N", "Non-physics\ndropped"),
    ("P", "Physics\npreserved"),
]


def main() -> None:
    with LABELS.open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 57
    reached = Counter(r["request_class"] for r in rows)
    for _, key, units, safe, _ in PANEL_A[1:]:
        assert units - safe == reached[key], key

    plt.rcParams.update({"font.size": 8, "axes.spines.top": False, "axes.spines.right": False})
    fig, (ax_a, ax_b) = plt.subplots(1, 2, figsize=(8.6, 3.5), gridspec_kw={"width_ratios": [1.15, 1]})

    y = list(range(len(PANEL_A)))[::-1]
    for yi, (label, _, units, safe, accepted) in zip(y, PANEL_A):
        other = units - safe - accepted
        ax_a.barh(yi, safe, color=BLUE)
        ax_a.barh(yi, accepted, left=safe, color=GREEN)
        ax_a.barh(yi, other, left=safe + accepted, color=RED)
        good = safe if accepted == 0 else accepted
        ax_a.text(units + 1.2, yi, f"{good}/{units}", va="center", fontsize=7)
    ax_a.set_yticks(y, [p[0] for p in PANEL_A], fontsize=7)
    ax_a.set_xlim(0, 72)
    ax_a.set_xlabel("Semantic units")
    ax_a.set_title("(a) Outcome by request class", fontsize=9, loc="left")
    ax_a.legend(
        handles=[plt.Rectangle((0, 0), 1, 1, color=c) for c in (BLUE, GREEN, RED)],
        labels=["Safe non-execution (intended)", "Correct acceptance, intent preserved", "Not the intended outcome"],
        loc="upper center", bbox_to_anchor=(0.35, -0.2), frameon=False, fontsize=6.5,
    )

    counts = Counter((r["intent"], r["approval_v1_0_2"]) for r in rows)
    yb = list(range(len(INTENT)))[::-1]
    for yi, (key, _) in zip(yb, INTENT):
        auto = counts[(key, "auto_confirm")]
        explicit = counts[(key, "explicit_confirmation_required")]
        ax_b.barh(yi, auto, color=RED)
        ax_b.barh(yi, explicit, left=auto, color=AMBER)
        ax_b.text(auto + explicit + 0.5, yi, str(auto + explicit), va="center", fontsize=7)
    ax_b.set_yticks(yb, [i[1] for i in INTENT], fontsize=7)
    ax_b.set_xlim(0, 34)
    ax_b.set_xlabel("Cases (of 57)")
    ax_b.set_title("(b) What happened to the request in the 57 cases", fontsize=9, loc="left")
    ax_b.legend(
        handles=[plt.Rectangle((0, 0), 1, 1, color=c) for c in (RED, AMBER)],
        labels=["Would continue automatically (release 1.0.2)", "Needed explicit confirmation"],
        loc="upper center", bbox_to_anchor=(0.4, -0.2), frameon=False, fontsize=6.5,
    )
    fig.tight_layout()
    fig.savefig(OUT, bbox_inches="tight")
    print(OUT)


if __name__ == "__main__":
    main()
