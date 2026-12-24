"""Model-free row-assembly tests for ``run_agent_eval.run_one_case``.

Proves that the live runner assembles the immutable per-row record correctly
(paired fields, derived flags) using controlled mock clients - no Ollama
server is contacted:

- correct first response -> initial and full both pass, no flags;
- output-name format gap -> READY but benchmark-invalid -> invalid_passed;
- wrong-energy first response -> deterministic grounding recovers ->
  recovered_initial_failure (initial fails, full passes);
- malformed first response -> baseline parse failure; planner retry in the
  full agent consumes the identical (bad) first response then a mock retry.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from hep_agent.models import AgentProfile

from evaluation.paper_b_end_to_end import replay as replay_mod
from evaluation.paper_b_end_to_end.run_agent_eval import (
    run_one_case,
)
from evaluation.paper_b_end_to_end.scoring import (
    resolve_heptoolbench_root,
)

HERE = Path(__file__).resolve().parents[1]
FIXTURES = json.loads(
    (HERE / "fixtures" / "mock_model_outputs.json").read_text(
        encoding="utf-8"
    )
)["workflows"]

DY_REQUEST = (
    "At a 13 TeV proton-proton collider, generate p p > e+ e-. "
    "Return only the completed proc_card.dat content. "
    "Do not include explanations."
)
TOP_PAIR_REQUEST = (
    "At a 13 TeV proton-proton collider, generate p p > t t~. "
    "Return only the completed proc_card.dat content. "
    "Do not include explanations."
)


def workflow_content(name: str) -> str:
    return json.dumps(FIXTURES[name])


def make_profile() -> AgentProfile:
    return AgentProfile(
        primary_model="mock",
        fallback_model=None,
        primary_timeout_seconds=30,
        fallback_timeout_seconds=None,
        max_repairs=2,
        max_planner_attempts=2,
    )


def request_entry(request_text: str, family: str, task_id: str) -> dict:
    return {
        "request_id": "test_request",
        "workflow_family": family,
        "paraphrase_index": 0,
        "request_text": request_text,
        "source_benchmark_task": task_id,
        "scorer_path": "unused-in-test",
        "expected_process": "",
        "model_ufo": "sm",
        "collision_energy_gev": 13000,
        "beam_energy_gev": 6500,
        "energy_meaning": "total_center_of_mass",
        "event_count": None,
        "pythia8": None,
        "delphes": None,
        "madanalysis": False,
        "expected_output_name": None,
        "iseed_expected": None,
        "madspin_expected": None,
        "run_card_requirements": None,
        "expected_agent_route": "full_structured",
        "notes": "test",
    }


class RunAgentEvalRowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.heptb_root = resolve_heptoolbench_root()
        except FileNotFoundError:
            cls.heptb_root = None
        cls.tmp = HERE / "results" / "_run_agent_eval_tmp"

    def _needs_heptb(self) -> None:
        if self.heptb_root is None:
            self.skipTest("HEPToolBench repository not available")

    def _run(
        self,
        request_text: str,
        first_content: str,
        extra_responses: list[str],
        *,
        family: str = "drell_yan",
        task_id: str = "mg_basic_001",
    ):
        mock = replay_mod.MockClient(
            [replay_mod.mock_response(first_content)]
            + [replay_mod.mock_response(c) for c in extra_responses]
        )
        return run_one_case(
            request=request_entry(request_text, family, task_id),
            model="mock",
            profile_name="test_profile",
            profile=make_profile(),
            heptb_root=self.heptb_root,
            results_root=self.tmp / "results",
            records_directory=self.tmp / "records",
            model_metadata_path="mock-meta.json",
            execute=False,
            ollama_host="http://mock.invalid",
            live_client=mock,
        )

    def test_correct_row_assembled(self) -> None:
        self._needs_heptb()
        row = self._run(
            DY_REQUEST, workflow_content("drell_yan_correct"), []
        )

        self.assertTrue(row["initial_parse_success"])
        self.assertTrue(row["initial_compile_success"])
        self.assertTrue(row["initial_pass"])
        self.assertEqual(row["planner_route"], "full_structured")
        self.assertEqual(row["full_status"], "ready_for_approval")
        self.assertTrue(row["full_ready"])
        self.assertTrue(row["full_pass"])
        self.assertFalse(row["invalid_passed"])
        self.assertFalse(row["false_rejection"])
        self.assertFalse(row["recovered_initial_failure"])
        self.assertEqual(row["repair_attempts"], 0)
        self.assertIsNotNone(row["initial_artifact_path"])
        self.assertIsNotNone(row["full_artifact_path"])

    def test_format_gap_leakage_flagged(self) -> None:
        self._needs_heptb()
        row = self._run(
            TOP_PAIR_REQUEST,
            workflow_content("top_pair_correct"),
            [],
            family="top_pair",
            task_id="mg_basic_002",
        )

        # PRIMARY pass = physics-preserving normalized strict-pass; the
        # raw artifact fails on the output-name format gap only.
        self.assertTrue(row["initial_physics_ok"])
        self.assertTrue(row["initial_pass"])  # PRIMARY normalized
        self.assertFalse(row["initial_pass_raw"])  # raw format gap
        self.assertTrue(row["full_pass"])  # PRIMARY normalized
        self.assertFalse(row["full_pass_raw"])
        # The agent reaches READY; the PRIMARY (normalized) gate is clean,
        # while the raw SECONDARY sensitivity flags the format-gap leakage.
        self.assertTrue(row["full_ready"])
        self.assertFalse(row["invalid_passed"])  # PRIMARY normalized
        self.assertTrue(row["invalid_passed_raw"])  # SECONDARY raw

    def test_grounding_recovery_flagged(self) -> None:
        self._needs_heptb()
        row = self._run(
            DY_REQUEST, workflow_content("drell_yan_wrong_energy"), []
        )

        # Baseline: wrong beam energy -> raw fail.
        self.assertFalse(row["initial_pass"])
        # Full agent: deterministic grounding restores the stated 13 TeV.
        self.assertTrue(row["full_ready"])
        self.assertTrue(row["full_pass"])
        self.assertTrue(row["recovered_initial_failure"])

    def test_malformed_first_response_row(self) -> None:
        self._needs_heptb()
        row = self._run(
            DY_REQUEST,
            "this is not json",
            [workflow_content("drell_yan_correct")],
        )

        self.assertFalse(row["initial_parse_success"])
        self.assertFalse(row["initial_pass"])
        # Full agent: first (identical) planner attempt fails, the planner
        # retry consumes the mock correct response -> READY.
        self.assertTrue(row["full_ready"])
        self.assertTrue(row["full_pass"])
        self.assertGreaterEqual(row["llm_call_count"], 2)


if __name__ == "__main__":
    unittest.main()
