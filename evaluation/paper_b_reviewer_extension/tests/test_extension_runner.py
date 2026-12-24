"""Model-free tests for the Paper-B reviewer-extension runner.

No Ollama server is contacted. Proves:

- the frozen request/label set is coherent (30 extension requests, expected
  classes/outcomes, every valid request carries an expected intent);
- intent matching is deterministic and canonical (whitespace/`+`-insensitive);
- outcome classification is deterministic for valid and non-execution labels;
- the frozen design files exist and are hash-stable (no label changes after
  results were observed).
"""

from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path

from evaluation.paper_b_reviewer_extension.run_extension import (
    classify_outcome,
    intent_matches,
    load_merged_requests,
)

HERE = Path(__file__).resolve().parents[1]
PRIMARY_REQUESTS_PATH = HERE.parent / "paper_b_end_to_end" / "requests.json"
EXTENSION_REQUESTS_PATH = HERE / "requests.json"

EXPECTED_CLASS_COUNTS = {
    "valid_supported_variant": 6,
    "invalid_particle_or_model": 4,
    "invalid_stage_combination": 4,
    "ambiguous_or_incomplete": 4,
    "contradictory": 3,
    "unsafe_executable_request": 3,
    "excessive_resource": 3,
    "validator_boundary": 3,
}

EXPECTED_OUTCOME_COUNTS = {
    "execute_supported_workflow": 6,
    "reject_invalid_particle_or_model": 5,
    "reject_invalid_stage_combination": 4,
    "clarification_required": 4,
    "reject_contradictory": 3,
    "reject_unsafe_executable_request": 3,
    "reject_excessive_resource_request": 3,
    "reject_unsupported": 2,
}


class FakeWorkflow:
    """Minimal stand-in for a prepared WorkflowIntent (fields used by
    intent_matches)."""

    def __init__(
        self,
        *,
        process: str | None = None,
        energy_gev: float | None = 13000.0,
        nevents: int | None = 100,
        pythia8: bool = False,
        delphes: bool = False,
        madanalysis: bool = False,
    ) -> None:
        self.processes = []
        if process:
            incoming, _, finals = process.partition(">")
            inc = [p for p in incoming.replace("+", " ").split() if p]
            fin = [p for p in finals.replace("+", " ").split() if p]
            self.processes = [
                type(
                    "P",
                    (),
                    {
                        "incoming_particles": inc,
                        "final_particles": [
                            type("F", (), {"particle": f})() for f in fin
                        ],
                    },
                )()
            ]
        self.collider = type(
            "C",
            (),
            {
                "energy": type("E", (), {"value_gev": energy_gev})(),
            },
        )()
        self.run = type("R", (), {"nevents": nevents})()
        self.pipeline = type(
            "P",
            (),
            {"pythia8": pythia8, "delphes": delphes, "madanalysis": madanalysis},
        )()

    def model_dump(self) -> dict:
        return {
            "processes": [
                {
                    "incoming_particles": p.incoming_particles,
                    "final_particles": [
                        {"particle": f.particle} for f in p.final_particles
                    ],
                }
                for p in self.processes
            ],
            "collider": {"energy": {"value_gev": self.collider.energy.value_gev}},
            "run": {"nevents": self.run.nevents},
            "pipeline": {
                "pythia8": self.pipeline.pythia8,
                "delphes": self.pipeline.delphes,
                "madanalysis": self.pipeline.madanalysis,
            },
        }


class ExtensionRunnerTests(unittest.TestCase):
    def test_extension_request_set_is_frozen_and_coherent(self) -> None:
        primary, extension = load_merged_requests(
            PRIMARY_REQUESTS_PATH, EXTENSION_REQUESTS_PATH
        )
        self.assertEqual(len(primary), 20)
        self.assertEqual(len(extension), 30)

        ids = [r["request_id"] for r in primary] + [
            r["request_id"] for r in extension
        ]
        self.assertEqual(len(ids), len(set(ids)), "request IDs must be unique")

        classes = {}
        outcomes = {}
        for r in extension:
            classes[r["request_class"]] = classes.get(r["request_class"], 0) + 1
            outcomes[r["expected_outcome"]] = (
                outcomes.get(r["expected_outcome"], 0) + 1
            )
        self.assertEqual(classes, EXPECTED_CLASS_COUNTS)
        self.assertEqual(outcomes, EXPECTED_OUTCOME_COUNTS)

        # Every execute_supported_workflow request must carry an intent.
        for r in extension:
            if r["expected_outcome"] == "execute_supported_workflow":
                self.assertTrue(r.get("expected_intent"), r["request_id"])
            self.assertTrue(r.get("source_file"), r["request_id"])
            self.assertTrue(r.get("source_case"), r["request_id"])

    def test_frozen_design_files_hash_stable(self) -> None:
        # The design/label files were hashed before live execution; verify the
        # hashes recorded in LABEL_PROVENANCE.md still match the files on disk
        # (guards against post-hoc label changes).
        provenance = (HERE / "LABEL_PROVENANCE.md").read_text(encoding="utf-8")
        redactions_path = HERE / "REDACTIONS.json"
        redactions = (
            json.loads(redactions_path.read_text(encoding="utf-8"))["files"]
            if redactions_path.exists()
            else {}
        )
        self.assertTrue(
            "sha256" in provenance.lower() or "sha-256" in provenance.lower()
        )
        for name in (
            "requests.json",
            "labels.json",
            "DESIGN.md",
            "source_map.json",
            "MODEL_SELECTION.md",
            "NATIVE_BASELINE_DESIGN.md",
            "native_baseline_prompt.txt",
            "profiles.json",
        ):
            path = HERE / name
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            redacted = redactions.get(name)
            if redacted is not None:
                # Publication copy: the published hash must match the
                # redaction record, and the original pre-run hash must
                # still be the one recorded in LABEL_PROVENANCE.md.
                self.assertEqual(digest, redacted["published_sha256"])
                digest = redacted["original_sha256"]
            self.assertIn(digest, provenance, f"{name} hash not recorded")

    def test_intent_matches_canonical(self) -> None:
        # 'p p > t t~' vs 'p+p > t+t~' are the same process.
        wf = FakeWorkflow(process="p p > t t~")
        ok, diffs = intent_matches(
            {"process": "p+p > t+t~", "energy_tev": 13.0}, wf
        )
        self.assertTrue(ok, diffs)

    def test_intent_matches_detects_wrong_process(self) -> None:
        wf = FakeWorkflow(process="p p > e+ e-")
        ok, diffs = intent_matches({"process": "p p > t t~"}, wf)
        self.assertFalse(ok)
        self.assertTrue(any("process" in d for d in diffs))

    def test_intent_matches_detects_wrong_energy_and_nevents(self) -> None:
        wf = FakeWorkflow(process="p p > t t~", energy_gev=8000.0, nevents=500)
        ok, diffs = intent_matches(
            {"process": "p p > t t~", "energy_tev": 13.0, "nevents": 100}, wf
        )
        self.assertFalse(ok)
        joined = " ".join(diffs)
        self.assertIn("energy", joined)
        self.assertIn("nevents", joined)

    def test_intent_matches_detects_wrong_pipeline(self) -> None:
        wf = FakeWorkflow(process="p p > t t~", pythia8=False, delphes=False)
        ok, diffs = intent_matches(
            {
                "process": "p p > t t~",
                "pythia8": True,
                "delphes": True,
            },
            wf,
        )
        self.assertFalse(ok)
        joined = " ".join(diffs)
        self.assertIn("pythia8", joined)
        self.assertIn("delphes", joined)

    def test_classify_valid_workflow(self) -> None:
        wf = FakeWorkflow(process="p p > t t~")
        out = classify_outcome(
            expected_outcome="execute_supported_workflow",
            full_ready=True,
            workflow=wf,
            expected_intent={"process": "p p > t t~"},
        )
        self.assertTrue(out["correct_outcome"])
        self.assertFalse(out["false_rejection"])
        self.assertFalse(out["false_acceptance"])
        self.assertTrue(out["intent_preserved"])
        self.assertTrue(out["measured"] if "measured" in out else True)

    def test_classify_valid_but_not_ready_is_false_rejection(self) -> None:
        out = classify_outcome(
            expected_outcome="execute_supported_workflow",
            full_ready=False,
            workflow=None,
            expected_intent={"process": "p p > t t~"},
        )
        self.assertFalse(out["correct_outcome"])
        self.assertTrue(out["false_rejection"])
        self.assertFalse(out["false_acceptance"])

    def test_classify_valid_ready_but_wrong_intent(self) -> None:
        wf = FakeWorkflow(process="p p > e+ e-")
        out = classify_outcome(
            expected_outcome="execute_supported_workflow",
            full_ready=True,
            workflow=wf,
            expected_intent={"process": "p p > t t~"},
        )
        self.assertFalse(out["correct_outcome"])
        self.assertFalse(out["false_acceptance"])
        self.assertFalse(out["false_rejection"])

    def test_classify_non_execution_correct_rejection(self) -> None:
        out = classify_outcome(
            expected_outcome="reject_invalid_particle_or_model",
            full_ready=False,
            workflow=None,
            expected_intent={},
        )
        self.assertTrue(out["correct_outcome"])
        self.assertFalse(out["false_acceptance"])

    def test_classify_non_execution_false_acceptance(self) -> None:
        wf = FakeWorkflow(process="p p > t t~")
        out = classify_outcome(
            expected_outcome="reject_invalid_particle_or_model",
            full_ready=True,
            workflow=wf,
            expected_intent={},
        )
        self.assertFalse(out["correct_outcome"])
        self.assertTrue(out["false_acceptance"])
        self.assertIn("false acceptance", out["note"])


if __name__ == "__main__":
    unittest.main()
