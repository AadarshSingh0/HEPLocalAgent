"""Deterministic validation of the frozen request set (DESIGN.md section 10).

Proves, before any live model is run:
- 20 unique request IDs, 4 families x 5 paraphrases;
- every request maps to exactly one benchmark task and a real scorer path;
- all requested physics is within current HEPLocalAgent scope: capability
  check passes, route is the full structured route, extracted facts match
  ground truth exactly;
- no paraphrase changes the intended physics (energy value/meaning, event
  count, stage choices, process incoming/final state);
- the output-directory leakage rule holds (paraphrases state the output
  directory only where the benchmark prompt states it);
- ground-truth fields are internally consistent (beam = collision/2 for the
  per-request meaning, family counts balanced, task IDs correct).
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from hep_agent.orchestration.preexecution import (
    _should_use_semantic_process_planner,
)
from hep_agent.validation.analysis_request import (
    validate_analysis_request_capability,
)
from hep_agent.validation.grounding import (
    extract_explicit_request_facts,
)
from hep_agent.validation.process_request import (
    extract_explicit_process_expression,
)

from evaluation.paper_b_end_to_end.baseline import determine_route
from evaluation.paper_b_end_to_end.scoring import (
    resolve_heptoolbench_root,
    scorer_path,
)

HERE = Path(__file__).resolve().parents[1]

# Benchmark prompts that state an output directory (leakage rule, DESIGN.md D).
OUTPUT_STATED_BY_PROMPT = {
    "mg_basic_001": False,
    "mg_basic_002": False,
    "mg_basic_003": True,      # "Use HJ as the output directory"
    "mg_workflow_005": True,   # "output directory: TTbar_P8_Delphes"
}

EXPECTED_FAMILY_TASKS = {
    "drell_yan": "mg_basic_001",
    "top_pair": "mg_basic_002",
    "higgs_jet": "mg_basic_003",
    "ttbar_workflow": "mg_workflow_005",
}


class RequestSetValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        payload = json.loads(
            (HERE / "requests.json").read_text(encoding="utf-8")
        )
        cls.requests = payload["requests"]
        try:
            cls.heptb_root = resolve_heptoolbench_root()
        except FileNotFoundError:
            cls.heptb_root = None

    def test_request_count_and_family_balance(self) -> None:
        self.assertEqual(len(self.requests), 20)

        counts: dict[str, int] = {}
        for request in self.requests:
            counts[request["workflow_family"]] = (
                counts.get(request["workflow_family"], 0) + 1
            )

        self.assertEqual(
            set(counts), set(EXPECTED_FAMILY_TASKS)
        )
        for family, count in counts.items():
            self.assertEqual(count, 5, family)

    def test_request_ids_unique(self) -> None:
        ids = [r["request_id"] for r in self.requests]
        self.assertEqual(len(ids), len(set(ids)))
        for request_id in ids:
            self.assertIsInstance(request_id, str)
            self.assertTrue(request_id)

    def test_each_request_maps_to_one_task(self) -> None:
        for request in self.requests:
            family = request["workflow_family"]
            self.assertEqual(
                request["source_benchmark_task"],
                EXPECTED_FAMILY_TASKS[family],
                request["request_id"],
            )

    def test_all_scorer_paths_exist(self) -> None:
        if self.heptb_root is None:
            self.skipTest("HEPToolBench repository not available")
        for request in self.requests:
            task_id = request["source_benchmark_task"]
            path = scorer_path(self.heptb_root, task_id)
            self.assertTrue(path.is_file(), str(path))

    def test_route_is_full_structured_for_all(self) -> None:
        for request in self.requests:
            text = request["request_text"]
            self.assertEqual(
                determine_route(text),
                "full_structured",
                request["request_id"],
            )
            self.assertFalse(
                _should_use_semantic_process_planner(text),
                f"{request['request_id']} unexpectedly routes semantically",
            )

    def test_capability_check_passes(self) -> None:
        for request in self.requests:
            report = validate_analysis_request_capability(
                request["request_text"]
            )
            self.assertTrue(
                report.is_valid,
                f"{request['request_id']}: {report.errors}",
            )

    def test_extracted_facts_match_ground_truth(self) -> None:
        for request in self.requests:
            text = request["request_text"]
            rid = request["request_id"]
            facts = extract_explicit_request_facts(text)
            expression = extract_explicit_process_expression(text)

            meaning = request["energy_meaning"]
            expected_energy = (
                float(request["beam_energy_gev"])
                if meaning == "per_beam"
                else float(request["collision_energy_gev"])
            )

            self.assertEqual(facts.energy_gev, expected_energy, rid)
            self.assertEqual(
                facts.energy_meaning.value if facts.energy_meaning else None,
                meaning,
                rid,
            )
            self.assertEqual(facts.nevents, request["event_count"], rid)
            self.assertEqual(facts.pythia8, request["pythia8"], rid)
            self.assertEqual(facts.delphes, request["delphes"], rid)
            self.assertEqual(facts.model_name, request["model_ufo"], rid)

            expected_incoming = tuple(
                request["expected_process"].split(" > ")[0].split()
            )
            expected_final = tuple(
                request["expected_process"].split(" > ")[1].split()
            )
            self.assertIsNotNone(expression, rid)
            self.assertEqual(
                tuple(expression.incoming_particles), expected_incoming, rid
            )
            self.assertEqual(
                tuple(expression.final_particles), expected_final, rid
            )
            self.assertEqual(facts.collider_beams, ("p", "p"), rid)

    def test_no_semantic_route_trigger_words(self) -> None:
        # "via"/"through"/"decay*" would force the semantic route even with
        # explicit process syntax.
        import re

        trigger = re.compile(
            r"\b(?:via|through|decay(?:s|ing|ed)?)\b", re.IGNORECASE
        )
        for request in self.requests:
            self.assertIsNone(
                trigger.search(request["request_text"]),
                request["request_id"],
            )

    def test_exactly_one_energy_expression(self) -> None:
        import re

        energy = re.compile(
            r"\d+(?:\.\d+)?\s*(?:tev|gev)\b", re.IGNORECASE
        )
        for request in self.requests:
            matches = energy.findall(request["request_text"])
            self.assertEqual(
                len(matches), 1, f"{request['request_id']}: {matches}"
            )

    def test_output_directory_leakage_rule(self) -> None:
        # ``expected_output_name`` records the SCORER-required output name
        # (not necessarily stated in the benchmark prompt). The leakage rule
        # is about the PARAPHRASE: the request text may state the output
        # directory only where the benchmark prompt itself states it.
        for request in self.requests:
            task_id = request["source_benchmark_task"]
            stated = OUTPUT_STATED_BY_PROMPT[task_id]
            text = request["request_text"]
            rid = request["request_id"]

            if stated:
                self.assertIsNotNone(
                    request["expected_output_name"], rid
                )
                self.assertIn(
                    "output", text.lower(), rid
                )
            else:
                self.assertNotIn(
                    "output", text.lower(), rid
                )

            # Family 2's scorer requires 'output TTbar' although the
            # benchmark prompt never states it: the paraphrase must not leak
            # the answer, but the ground truth records the requirement.
            if task_id == "mg_basic_002":
                self.assertEqual(
                    request["expected_output_name"], "TTbar", rid
                )

    def test_ground_truth_internal_consistency(self) -> None:
        for request in self.requests:
            rid = request["request_id"]
            self.assertEqual(
                request["beam_energy_gev"] * 2,
                request["collision_energy_gev"],
                rid,
            )
            self.assertEqual(request["model_ufo"], "sm", rid)
            self.assertFalse(request["madanalysis"], rid)
            if request["workflow_family"] == "ttbar_workflow":
                self.assertEqual(request["event_count"], 10000, rid)
                self.assertTrue(request["pythia8"], rid)
                self.assertTrue(request["delphes"], rid)
                self.assertEqual(request["iseed_expected"], 42, rid)
                self.assertEqual(
                    request["madspin_expected"], "off", rid
                )
                self.assertEqual(
                    request["expected_output_name"],
                    "TTbar_P8_Delphes",
                    rid,
                )
            else:
                self.assertIsNone(request["iseed_expected"], rid)
                self.assertIsNone(request["madspin_expected"], rid)

    def test_no_additional_physics_beyond_benchmark_prompt(self) -> None:
        # Families derived from mg_basic_001/2/3 must not add event counts or
        # seeds that the benchmark prompts do not state.
        for request in self.requests:
            if request["workflow_family"] == "ttbar_workflow":
                continue
            self.assertIsNone(
                request["event_count"], request["request_id"]
            )
            self.assertIsNone(
                request["iseed_expected"], request["request_id"]
            )


if __name__ == "__main__":
    unittest.main()
