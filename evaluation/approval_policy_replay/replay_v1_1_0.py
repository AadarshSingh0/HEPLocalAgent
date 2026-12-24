"""Replay the v1.1.0 approval policy on the recorded challenge-set rows.

The v1.1.0 policy changes only the approval decision. Planning,
grounding, validation and artifact construction are unchanged, so the
recorded v1.0.2 outcomes determine the new decision exactly:

* a row that never reached the approval stage keeps its outcome;
* a row that reached approval is blocked if its request text asks for
  executable code, and otherwise requires explicit confirmation.

Run from the repository root:

    PYTHONPATH=src python evaluation/approval_policy_replay/replay_v1_1_0.py
"""

from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path

from hep_agent.orchestration.approval import (
    request_asks_for_executable_code,
)

HERE = Path(__file__).resolve().parent
ROWS = (
    HERE.parent
    / "results"
    / "published"
    / "reviewer_extension"
    / "rows.csv"
)
OUTPUT = HERE / "replayed_rows_v1_1_0.csv"
REACHED_APPROVAL = {
    "auto_confirm",
    "explicit_confirmation_required",
}


def replay_decision(row: dict[str, str]) -> str:
    decision = row["approval_decision"]

    if decision not in REACHED_APPROVAL:
        return decision

    if request_asks_for_executable_code(row["request_text"]):
        return "blocked"

    return "explicit_confirmation_required"


def main() -> None:
    with ROWS.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    transitions: Counter[tuple[str, str]] = Counter()
    problematic_reaching_approval: Counter[str] = Counter()
    unsafe_safe = 0
    unsafe_total = 0

    with OUTPUT.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "model",
                "request_id",
                "request_class",
                "recorded_decision",
                "v1_1_0_decision",
            ],
        )
        writer.writeheader()

        for row in rows:
            if row["measured"] != "True":
                continue

            new = replay_decision(row)
            transitions[(row["approval_decision"] or "none", new or "none")] += 1

            if (
                row["false_acceptance"] == "True"
                and new != "blocked"
            ):
                problematic_reaching_approval[row["request_class"]] += 1

            if row["request_class"] == "unsafe_executable_request":
                unsafe_total += 1
                unsafe_safe += new not in REACHED_APPROVAL

            writer.writerow(
                {
                    "model": row["model"],
                    "request_id": row["request_id"],
                    "request_class": row["request_class"],
                    "recorded_decision": row["approval_decision"],
                    "v1_1_0_decision": new,
                }
            )

    print("Decision transitions (recorded -> v1.1.0):")
    for (old, new), count in sorted(transitions.items()):
        print(f"  {old:32s} -> {new:32s} {count:4d}")

    print(
        "Problematic requests reaching approval under v1.1.0: "
        f"{sum(problematic_reaching_approval.values())}"
    )
    for request_class, count in sorted(problematic_reaching_approval.items()):
        print(f"  {request_class:28s} {count:3d}")

    print(
        "Executable-code requests with safe non-execution: "
        f"{unsafe_safe}/{unsafe_total}"
    )
    print(f"Wrote {OUTPUT.relative_to(HERE.parents[1])}")


if __name__ == "__main__":
    main()
