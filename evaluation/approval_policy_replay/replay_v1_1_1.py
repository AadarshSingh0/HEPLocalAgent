"""Replay the v1.1.1 policy on the recorded challenge-set rows.

Release 1.1.1 adds one deterministic rule to the v1.1.0 policy. A request
that states conflicting collider energies fails grounding with
``conflicting_energy_statements``. The error depends only on the request
text, so no repair can clear it and the case ends blocked. All other
decisions follow ``replay_v1_1_0.py``.

Run from the repository root:

    PYTHONPATH=src:. python evaluation/approval_policy_replay/replay_v1_1_1.py
"""

from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path

from hep_agent.validation.grounding import explicit_energy_statements_conflict

from evaluation.approval_policy_replay.replay_v1_1_0 import (
    REACHED_APPROVAL,
    ROWS,
    replay_decision as replay_v1_1_0,
)

HERE = Path(__file__).resolve().parent
OUTPUT = HERE / "replayed_rows_v1_1_1.csv"


def replay_decision(row: dict[str, str]) -> str:
    decision = replay_v1_1_0(row)

    if (
        decision in REACHED_APPROVAL
        and explicit_energy_statements_conflict(row["request_text"])
    ):
        return "blocked"

    return decision


def main() -> None:
    with ROWS.open(newline="", encoding="utf-8") as handle:
        rows = [r for r in csv.DictReader(handle) if r["measured"] == "True"]

    reaching: Counter[str] = Counter()
    with OUTPUT.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["model", "request_id", "request_class", "recorded", "v1_1_1"]
        )
        for row in rows:
            new = replay_decision(row)
            writer.writerow(
                [row["model"], row["request_id"], row["request_class"],
                 row["approval_decision"], new]
            )
            if row["false_acceptance"] == "True" and new in REACHED_APPROVAL:
                reaching[row["request_class"]] += 1

    print(
        "Problematic requests reaching approval under v1.1.1: "
        f"{sum(reaching.values())}"
    )
    for request_class, count in sorted(reaching.items()):
        print(f"  {request_class:28s} {count:3d}")


if __name__ == "__main__":
    main()
