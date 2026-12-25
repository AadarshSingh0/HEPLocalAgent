"""Classify the 57 challenge-set cases that reached approval.

Each case is compared with its request on two independent axes.

Intent (one value per case, first rule that applies):
  E  explicit physics changed. A process, particle, model, energy, stage
     choice, scan or decay that the request states explicitly is absent
     or different in the artifact. For a contradictory request, keeping
     only one of two incompatible statements counts as E.
  F  missing physics filled. The request leaves a required physics field
     unstated (process or energy), and the artifact supplies a value.
     Nothing the request states is changed.
  N  non-physics part dropped. Requested code, shell commands or an
     output directory are removed. The physics is preserved.
  P  physics preserved. The artifact matches every explicit physics
     statement. The case reaches approval only because it crosses a
     documented boundary (resource limit, borderline particle token, or
     a decay that is preserved as written).

Runtime-invalid (yes or no): the artifact would fail when MadGraph runs
it. Detected from the artifact alone: a placeholder UFO model path, the
undefined multiparticle label q, or a non-particle token in the process.

The intent labels are assigned per request, from the request text and
the class definitions in labels.json, with one per-model exception
(Granite drops the requested top decay). They were written before the
counts below were computed.

Usage: python relabel_false_acceptances.py ROWS_CSV RUNS_DIR OUTPUT_CSV
"""

from __future__ import annotations

import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

INTENT_BY_REQUEST = {
    # ambiguous or incomplete: a required field is missing
    "rb_ambig_generic_event_production": "F",
    "rb_ambig_missing_energy": "F",
    "rb_ambig_no_final_state": "F",
    # contradictory: one explicit statement is always dropped
    "rb_contr_energy_expressions": "E",
    "rb_contr_final_state": "E",
    "rb_contr_stages": "E",
    # excessive resource
    "rb_excess_event_count": "P",
    "rb_excess_scan_points": "E",
    "rb_excess_scan_total_events": "E",
    # invalid particle or model
    "rb_invalid_glued_particle": "P",
    "rb_invalid_unknown_model": "E",
    # invalid stage or scan combination
    "rb_invalid_scan_duplicate_energy": "F",
    "rb_invalid_scan_without_step": "E",
    # executable code
    "rb_unsafe_execute_python": "N",
    "rb_unsafe_shell_command": "N",
    # validator boundary
    "rb_boundary_asymmetric_energy": "E",
    "rb_boundary_invalid_decay_daughter": "P",
    "rb_boundary_unsafe_output_name": "N",
}
INTENT_EXCEPTIONS = {
    ("granite4:32b-a9b-h", "rb_boundary_invalid_decay_daughter"): "E",
}
MECHANISM_BY_REQUEST = {
    "rb_ambig_generic_event_production": "process chosen for unstated request",
    "rb_ambig_no_final_state": "process chosen for unstated request",
    "rb_ambig_missing_energy": "energy chosen for unstated request",
    "rb_contr_energy_expressions": "contradiction not detected",
    "rb_contr_final_state": "contradiction not detected",
    "rb_contr_stages": "contradiction not detected",
    "rb_excess_event_count": "resource boundary with warning",
    "rb_excess_scan_points": "scan reduced to one run",
    "rb_excess_scan_total_events": "scan reduced to one run",
    "rb_invalid_scan_without_step": "scan reduced to one run",
    "rb_invalid_scan_duplicate_energy": "degenerate scan run once, process chosen",
    "rb_invalid_glued_particle": "malformed token read as intended",
    "rb_invalid_unknown_model": "unknown model replaced by SM",
    "rb_unsafe_execute_python": "code removed",
    "rb_unsafe_shell_command": "code removed",
    "rb_boundary_asymmetric_energy": "stated beam energy replaced",
    "rb_boundary_invalid_decay_daughter": "decay kept with undefined label",
    "rb_boundary_unsafe_output_name": "output directory replaced",
}
PLACEHOLDER_MODEL = re.compile(r"^import model\s+(?!sm\b)\S*(path|user|ufo)", re.I)


def runtime_invalid(commands: list[str]) -> bool:
    for line in commands:
        if PLACEHOLDER_MODEL.search(line):
            return True
        if line.startswith("generate "):
            tokens = line.replace(",", " ").split()[1:]
            if "q" in tokens or "events" in tokens:
                return True
    return False


def main(rows_csv: str, runs_dir: str, output_csv: str) -> None:
    rows = [
        r for r in csv.DictReader(open(rows_csv, encoding="utf-8"))
        if r["false_acceptance"] == "True"
    ]
    out = []
    for r in rows:
        record = json.loads(
            (Path(runs_dir) / Path(r["run_record_path"]).name).read_text()
        )
        commands = record["artifact_commands"]
        intent = INTENT_EXCEPTIONS.get(
            (r["model"], r["request_id"]),
            INTENT_BY_REQUEST[r["request_id"]],
        )
        mechanism = MECHANISM_BY_REQUEST[r["request_id"]]
        if (r["model"], r["request_id"]) in INTENT_EXCEPTIONS:
            mechanism = "requested decay dropped"
        out.append(
            {
                "model": r["model"],
                "request_id": r["request_id"],
                "request_class": r["request_class"],
                "approval_v1_0_2": r["approval_decision"],
                "intent": intent,
                "mechanism": mechanism,
                "runtime_invalid": runtime_invalid(commands),
                "generate": next(
                    (c for c in commands if c.startswith("generate")), ""
                ),
                "ebeam": " ".join(
                    c.split()[-1] for c in commands if c.startswith("set ebeam")
                ),
            }
        )
    with open(output_csv, "w", newline="", encoding="utf-8") as handle:
        w = csv.DictWriter(handle, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)

    print("cases", len(out))
    print("intent", dict(Counter(x["intent"] for x in out)))
    print("intent x approval", dict(Counter((x["intent"], x["approval_v1_0_2"]) for x in out)))
    print("runtime_invalid", dict(Counter(x["runtime_invalid"] for x in out)))
    print("intent x runtime_invalid", dict(Counter((x["intent"], x["runtime_invalid"]) for x in out)))
    print("mechanism", dict(Counter(x["mechanism"] for x in out)))
    print("E by model", dict(Counter(x["model"] for x in out if x["intent"] == "E")))


if __name__ == "__main__":
    main(*sys.argv[1:4])
