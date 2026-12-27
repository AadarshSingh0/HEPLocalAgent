"""Summarize the Qwen3.5 27B runs under conditions A, B and C.

Reads the redacted rows committed under ``results/`` and prints the
counts and 95% Wilson intervals reported in the paper. Writes
``results/summary.json``.
"""
from __future__ import annotations

import csv
import json
from math import sqrt
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
SETS = {
    "primary": ("agent_paper_b_end_to_end", "native_paper_b_end_to_end"),
    "conversational": ("agent_paper_b_conversational", "native_paper_b_conversational"),
}
UNAVAILABLE = "infrastructure_unavailable"


def wilson(k: int, n: int, z: float = 1.959964) -> list[float]:
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(100 * (c - h), 1), round(100 * (c + h), 1)]


def rows(name: str) -> dict[str, dict[str, str]]:
    (path,) = sorted((RESULTS / name).glob("*/rows.csv"))
    with path.open(newline="") as handle:
        return {r["request_id"]: r for r in csv.DictReader(handle)}


def count(entry: dict) -> dict:
    k, n = entry["pass"], entry["usable"]
    return {**entry, "wilson95_percent": wilson(k, n)}


def main() -> None:
    summary = {}
    for label, (agent_name, native_name) in SETS.items():
        agent, native = rows(agent_name), rows(native_name)
        a_ok = [k for k, r in native.items() if r["row_kind"] != UNAVAILABLE]
        c_ok = [k for k, r in agent.items() if r["row_kind"] != UNAVAILABLE]
        both = [k for k in c_ok if k in a_ok]
        summary[label] = {
            "planned": len(agent),
            "A": count({"usable": len(a_ok), "pass": sum(native[k]["task_pass"] == "True" for k in a_ok),
                        "pass_raw": sum(native[k]["task_pass_raw"] == "True" for k in a_ok)}),
            "B": count({"usable": len(c_ok), "pass": sum(agent[k]["initial_pass"] == "True" for k in c_ok),
                        "pass_raw": sum(agent[k]["initial_pass_raw"] == "True" for k in c_ok)}),
            "C": count({"usable": len(c_ok), "pass": sum(agent[k]["full_pass"] == "True" for k in c_ok),
                        "pass_raw": sum(agent[k]["full_pass_raw"] == "True" for k in c_ok)}),
            "paired_A_C": {"units": len(both),
                           "A_pass": sum(native[k]["task_pass"] == "True" for k in both),
                           "C_pass": sum(agent[k]["full_pass"] == "True" for k in both)},
            "B_equals_C_every_case": all(agent[k]["initial_pass"] == agent[k]["full_pass"] for k in c_ok),
            "corrections_total": sum(int(agent[k]["corrections_count"] or 0) for k in c_ok),
            "repair_attempts_total": sum(int(agent[k]["repair_attempts"] or 0) for k in c_ok),
            "invalid_passed": sum(agent[k]["invalid_passed"] == "True" for k in c_ok),
            "C_failures": {k: agent[k]["validation_issue_codes"] for k in c_ok if agent[k]["full_pass"] != "True"},
        }
    out = RESULTS / "summary.json"
    out.write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
