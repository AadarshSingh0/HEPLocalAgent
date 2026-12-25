"""Condition D: the full HEPLocalAgent pipeline with no language model.

Condition C replays the model's first planner response through grounding,
validation, construction and scoring. Condition D runs the same code path,
but the planner response is produced by deterministic code from the
request text alone:

* ``extract_explicit_request_facts`` (the parser that grounding uses) is
  applied to the request.
* A WorkflowIntent proposal is assembled from those facts. Fields the
  parser does not recover take fixed defaults that do not depend on the
  request: model ``sm``; beams ``p p``; hard-process incoming particles
  equal to the beams; energy 13 TeV total centre of mass; schema defaults
  for event count (10000), seed (none) and output name (none); Pythia8
  and Delphes off.
* If the parser recovers no final state, no proposal can be formed and
  the case is recorded as a failure.
* Requests that the agent sends to its thin semantic route receive the
  same facts in that route's format: a ``generate`` line built from the
  recovered particles, with the recovered Pythia8 and Delphes choices.
* Any further planner call (repair) returns the same proposal, so no
  model content enters the pipeline at any point.

These rules were fixed before any condition D result was computed.
The agent code is release 1.0.2 (identical to the evaluated commit
feeccfb), and scoring uses the same HEPToolBench scorers at 509205c and
the same normalization as conditions B and C.

Usage (repository root, release 1.0.2 checked out):

    HEPTOOLBENCH_ROOT=/path/to/HEPToolBench@509205c PYTHONPATH=src:. \
        python run_condition_d.py OUTPUT_DIR [REQUESTS_JSON]
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

from hep_agent.models import ModelResponse
from hep_agent.models.routing import AgentProfile
from hep_agent.orchestration import prepare_end_to_end
from hep_agent.validation.grounding import extract_explicit_request_facts

from evaluation.paper_b_end_to_end import replay as replay_mod
from evaluation.paper_b_end_to_end.baseline import determine_route
from evaluation.paper_b_end_to_end.scoring import (
    resolve_heptoolbench_root,
    score_artifact_pair,
)

REPO = Path.cwd()
REQUESTS = REPO / "evaluation" / "paper_b_end_to_end" / "requests.json"
DEFAULT_ENERGY_GEV = 13_000.0
PROFILE = AgentProfile(
    primary_model="deterministic-parser",
    fallback_model=None,
    primary_timeout_seconds=300,
    fallback_timeout_seconds=None,
    max_repairs=2,
    max_planner_attempts=2,
)


def proposal_from_request(text: str) -> dict | None:
    facts = extract_explicit_request_facts(text)

    if not facts.final_particles:
        return None

    beams = list(facts.collider_beams or ("p", "p"))
    incoming = list(facts.process_incoming or beams)
    energy = facts.energy_gev or DEFAULT_ENERGY_GEV
    meaning = (
        facts.energy_meaning.value
        if facts.energy_meaning is not None
        else "total_center_of_mass"
    )
    hadron = all(b in ("p", "p~") for b in beams)

    return {
        "schema_version": "1.0",
        "task_type": "run_simulation",
        "model": {
            "name": facts.model_name or "sm",
            "source": "builtin",
            "model_path": None,
        },
        "collider": {
            "collider_type": "hadron" if hadron else "lepton",
            "beams": [{"particle": b} for b in beams],
            "energy": {"value_gev": energy, "meaning": meaning},
        },
        "processes": [
            {
                "process_id": "process_1",
                "incoming_particles": incoming,
                "final_particles": [
                    {"particle": p} for p in facts.final_particles
                ],
                "required_intermediates": [],
                "excluded_particles": [],
                "coupling_orders": {},
            }
        ],
        "run": {
            "nevents": facts.nevents or 10_000,
            "random_seed": None,
            "timeout_seconds": 1800,
            "output_name": None,
        },
        "pipeline": {
            "madgraph": True,
            "pythia8": bool(facts.pythia8),
            "delphes": bool(facts.delphes),
            "madanalysis": False,
        },
        "analysis": None,
        "field_sources": {},
        "notes": [],
    }


def semantic_proposal(text: str) -> dict | None:
    facts = extract_explicit_request_facts(text)

    if not facts.final_particles:
        return None

    incoming = " ".join(facts.process_incoming or facts.collider_beams or ("p", "p"))
    return {
        "process": f"generate {incoming} > {' '.join(facts.final_particles)}",
        "pythia8": facts.pythia8,
        "delphes": facts.delphes,
    }


def main(out_dir: str, requests_path: str | None = None) -> None:
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    heptb = resolve_heptoolbench_root(None)
    requests = json.loads(
        Path(requests_path or REQUESTS).read_text()
    )["requests"]
    rows = []

    for req in requests:
        rid = req["request_id"]
        case_dir = out / "cases" / rid
        case_dir.mkdir(parents=True, exist_ok=True)
        text = req["request_text"]
        route = determine_route(text)
        proposal = (
            proposal_from_request(text)
            if route == "full_structured"
            else semantic_proposal(text)
        )
        (case_dir / "proposal.json").write_text(
            json.dumps(proposal, indent=2) + "\n"
        )

        row = {
            "request_id": rid,
            "workflow_family": req["workflow_family"],
            "route": route,
            "proposal_formed": proposal is not None,
            "full_status": "",
            "full_ready": False,
            "corrections_count": "",
            "llm_call_count": "",
            "raw_pass": False,
            "norm_pass": False,
            "raw_score": "",
            "norm_score": "",
            "physics_ok": False,
        }

        if proposal is not None:
            content = json.dumps(proposal)
            client = replay_mod.MockClient(
                [ModelResponse(model="deterministic-parser", content=content)]
                * 8
            )
            prepared = prepare_end_to_end(
                text,
                client=client,
                profile_name="condition_d",
                profile=PROFILE,
                records_directory=str(case_dir / "records"),
            )
            result = prepared.result
            row.update(
                full_status=result.status.value,
                full_ready=result.is_ready,
                corrections_count=len(result.corrections),
                llm_call_count=result.llm_call_count,
            )

            if result.artifact is not None:
                scored = score_artifact_pair(
                    result.artifact.text,
                    family=req["workflow_family"],
                    task_id=req["source_benchmark_task"],
                    heptb_root=heptb,
                    directory=case_dir,
                    label="full",
                )
                row.update(
                    raw_pass=scored["raw_pass"],
                    norm_pass=scored["normalized_pass"],
                    raw_score=scored["raw_score"],
                    norm_score=scored["normalized_score"],
                    physics_ok=scored["physics_ok"],
                )

        rows.append(row)
        print(
            f"{rid:20s} formed={row['proposal_formed']!s:5s} "
            f"status={row['full_status']:24s} raw={row['raw_pass']!s:5s} "
            f"norm={row['norm_pass']!s:5s} score={row['norm_score']}"
        )

    with (out / "rows.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main(*sys.argv[1:3])
