"""Re-derive conditions B and C from recorded first responses.

On the semantic route the agent makes no repair or fallback call, so B
and C depend only on the model's first planner response and on
deterministic code. This script replays the recorded first responses of
a live run through the checked-out release and scores them exactly as
``run_agent_eval.py`` does. If the pipeline ever asks for a further
model call, the case is recorded as ``needs_model_call`` and not scored.

    HEPTOOLBENCH_ROOT=/path/to/HEPToolBench@509205c PYTHONPATH=src:. \
        python evaluation/paper_b_conversational/replay_first_responses.py \
        RUN_DIR OUTPUT_DIR
"""

from __future__ import annotations

import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

from hep_agent import __version__
from hep_agent.models.routing import AgentProfile
from hep_agent.orchestration import prepare_end_to_end

from evaluation.paper_b_end_to_end import replay as replay_mod
from evaluation.paper_b_end_to_end.baseline import derive_baseline
from evaluation.paper_b_end_to_end.scoring import (
    resolve_heptoolbench_root,
    score_artifact_pair,
)

HERE = Path(__file__).resolve().parent
REQUESTS = {
    r["request_id"]: r
    for r in json.loads((HERE / "requests.json").read_text())["requests"]
}
PROFILE = AgentProfile(
    primary_model="replayed",
    primary_timeout_seconds=300,
    max_repairs=2,
    max_planner_attempts=2,
)


def score(text, req, directory, label):
    if text is None:
        return False, False
    s = score_artifact_pair(
        text,
        family=req["workflow_family"],
        task_id=req["source_benchmark_task"],
        heptb_root=HEPTB,
        directory=directory,
        label=label,
    )
    return s["raw_pass"], s["normalized_pass"]


def main(run_dir: str, out_dir: str) -> None:
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    rows = []

    for raw_path in sorted(Path(run_dir).glob("cases/*/*/initial_raw_response.json")):
        record = json.loads(raw_path.read_text())
        req = REQUESTS[record["request_id"]]
        row = {
            "model": record["model"],
            "request_id": record["request_id"],
            "usable": record["response"] is not None,
            "status": "",
            "B_raw": False, "B_norm": False,
            "C_raw": False, "C_norm": False,
        }

        if record["response"] is not None:
            response = replay_mod._response_from_record(record["response"])
            case_dir = out / "cases" / raw_path.parent.parent.name / req["request_id"]
            baseline = derive_baseline(req["request_text"], response)
            row["B_raw"], row["B_norm"] = score(
                baseline.artifact_text, req, case_dir, "initial"
            )
            client = replay_mod.MockClient([response])
            try:
                prepared = prepare_end_to_end(
                    req["request_text"],
                    client=client,
                    profile_name="replay",
                    profile=PROFILE,
                    records_directory=str(case_dir / "records"),
                )
            except RuntimeError:
                row["status"] = "needs_model_call"
            else:
                result = prepared.result
                row["status"] = result.status.value
                if result.artifact is not None:
                    row["C_raw"], row["C_norm"] = score(
                        result.artifact.text, req, case_dir, "full"
                    )
        rows.append(row)

    with (out / "rows.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    totals = defaultdict(lambda: defaultdict(int))
    for row in rows:
        for key in ("usable", "B_raw", "B_norm", "C_raw", "C_norm"):
            totals[row["model"]][key] += bool(row[key])
            totals["all"][key] += bool(row[key])
        totals[row["model"]]["planned"] += 1
        totals["all"]["planned"] += 1
        totals["all"]["needs_model_call"] += row["status"] == "needs_model_call"

    summary = {"hep_agent_version": __version__, "totals": totals}
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    HEPTB = resolve_heptoolbench_root(None)
    main(*sys.argv[1:3])
