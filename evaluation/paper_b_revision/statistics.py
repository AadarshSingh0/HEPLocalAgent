"""Wilson intervals and family-resampled intervals for the revised paper.

Reads only committed result files. Run from the repository root:

    python evaluation/paper_b_revision/statistics.py
"""

from __future__ import annotations

import csv
import math
import random
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PUB = ROOT / "evaluation" / "results" / "published"
CONV = ROOT / "evaluation" / "paper_b_conversational" / "results"
DROWS = ROOT / "evaluation" / "paper_b_revision" / "condition_d" / "results" / "rows.csv"


def truthy(value) -> bool:
    return value in ("True", True)


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, 100 * (centre - half)), min(100.0, 100 * (centre + half))


def family(request_id: str) -> str:
    return request_id.rsplit("_", 1)[0]


def resample(rows, score, n_boot=20000, seed=1):
    groups = defaultdict(list)
    for row in rows:
        groups[family(row["request_id"])].append(row)
    clusters = list(groups.values())
    rng = random.Random(seed)
    values = []
    for _ in range(n_boot):
        sample = [r for c in (rng.choice(clusters) for _ in clusters) for r in c]
        values.append(score(sample))
    values.sort()
    return values[int(0.025 * n_boot)], values[int(0.975 * n_boot)]


def main() -> None:
    d = {r["request_id"]: r for r in csv.DictReader(DROWS.open())}
    primary = [
        r for r in csv.DictReader((PUB / "primary_end_to_end" / "rows.csv").open())
        if r["row_kind"] != "infrastructure_unavailable" and r["full_pass"] != ""
    ]
    for r in primary:
        r["D"] = d[r["request_id"]]["norm_pass"]

    n = len(primary)
    for label, key in (("B", "initial_pass"), ("C", "full_pass"), ("D", "D")):
        k = sum(truthy(r[key]) for r in primary)
        lo, hi = wilson(k, n)
        print(f"primary {label}: {k}/{n} [{lo:.0f}, {hi:.0f}]")

    for a, b in (("full_pass", "initial_pass"), ("full_pass", "D")):
        lo, hi = resample(
            primary,
            lambda s: 100 * (sum(truthy(r[a]) for r in s) - sum(truthy(r[b]) for r in s)) / len(s),
        )
        print(f"primary {a} - {b}: family-resampled 95% [{lo:.0f}, {hi:.0f}] pp")

    conv = list(csv.DictReader((CONV / "replay_v1_1_2" / "rows.csv").open()))
    k = sum(truthy(r["C_norm"]) for r in conv)
    lo, hi = wilson(k, len(conv))
    rlo, rhi = resample(conv, lambda s: 100 * sum(truthy(r["C_norm"]) for r in s) / len(s))
    print(f"conversational C: {k}/{len(conv)} [{lo:.0f}, {hi:.0f}], family-resampled [{rlo:.1f}, {rhi:.1f}]")
    for label, k, n in (("conversational A", 0, 49), ("conversational D", 0, 20),
                        ("panel A", 2, 61), ("panel B", 8, 61), ("panel C", 52, 61), ("panel D", 45, 61)):
        lo, hi = wilson(k, n)
        print(f"{label}: {k}/{n} [{lo:.0f}, {hi:.0f}]")


if __name__ == "__main__":
    main()
