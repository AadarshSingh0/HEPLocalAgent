"""Replay the v1.1.2 policy on the recorded challenge-set rows.

Release 1.1.2 changes only the semantic route: an unstated event count
takes the validated default, and stated seeds and output names are
carried over. Among the 30 challenge requests, the only semantic-route
request without an event count is ``rb_ambig_vague_collider``. Its four
recorded first responses are in ``semantic_route_v1_1_2/responses/`` and
are replayed through the checked-out release. The semantic route makes no
further model call, so the replay is exact. Every other row keeps its
v1.1.1 decision (``replay_v1_1_1.py``).

    PYTHONPATH=src:. python evaluation/approval_policy_replay/replay_v1_1_2.py
"""

from __future__ import annotations

import csv
import json
import tempfile
from collections import Counter
from pathlib import Path

from hep_agent.models.routing import AgentProfile
from hep_agent.orchestration import prepare_end_to_end

from evaluation.approval_policy_replay.replay_v1_1_0 import REACHED_APPROVAL, ROWS
from evaluation.approval_policy_replay.replay_v1_1_1 import (
    replay_decision as replay_v1_1_1,
)
from evaluation.paper_b_end_to_end import replay as replay_mod

HERE = Path(__file__).resolve().parent
RESPONSES = HERE / "semantic_route_v1_1_2" / "responses"
REQUEST_ID = "rb_ambig_vague_collider"
PROFILE = AgentProfile(
    primary_model="replayed",
    primary_timeout_seconds=300,
    max_repairs=2,
    max_planner_attempts=2,
)


def replay_semantic(row: dict[str, str]) -> str:
    record = json.loads(
        (RESPONSES / f"{row['model'].replace(':', '_')}.json").read_text()
    )
    response = replay_mod._response_from_record(record["response"])
    result = prepare_end_to_end(
        row["request_text"],
        client=replay_mod.MockClient([response]),
        profile_name="replay",
        profile=PROFILE,
        records_directory=tempfile.mkdtemp(),
    ).result
    if result.approval is None or not result.is_ready:
        return result.status.value
    return result.approval.decision.value


def main() -> None:
    with ROWS.open(newline="", encoding="utf-8") as handle:
        rows = [r for r in csv.DictReader(handle) if r["measured"] == "True"]

    reaching: Counter[str] = Counter()
    changed = []
    for row in rows:
        old = replay_v1_1_1(row)
        new = replay_semantic(row) if row["request_id"] == REQUEST_ID else old
        if (new in REACHED_APPROVAL) != (old in REACHED_APPROVAL):
            changed.append((row["model"], old or "stopped before approval", new))
        if row["false_acceptance"] == "True" or (
            row["request_class"] != "valid_supported_variant"
            and new in REACHED_APPROVAL
        ):
            if new in REACHED_APPROVAL:
                reaching[row["request_class"]] += 1

    print("Rows that now reach or no longer reach approval:")
    for model, old, new in changed:
        print(f"  {model:26s} {old:32s} -> {new}")
    print(
        "Problematic requests reaching approval under v1.1.2: "
        f"{sum(reaching.values())}"
    )
    for request_class, count in sorted(reaching.items()):
        print(f"  {request_class:28s} {count:3d}")


if __name__ == "__main__":
    main()
