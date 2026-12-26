"""Tests for semantic-route defaults, seeds and output names."""

import unittest

from hep_agent.models.semantic_process import (
    DEFAULT_SEMANTIC_NEVENTS,
    compile_semantic_process_workflow,
    extract_explicit_output_name,
    extract_explicit_random_seed,
)


class SemanticRouteDefaultsTests(unittest.TestCase):
    def test_unstated_event_count_uses_validated_default(self) -> None:
        workflow = compile_semantic_process_workflow(
            "Produce an electron and a positron from 13 TeV proton-proton "
            "collisions in the Standard Model.",
            "generate p p > e+ e-",
        )

        self.assertEqual(workflow.run.nevents, DEFAULT_SEMANTIC_NEVENTS)
        self.assertEqual(
            workflow.field_sources["run.nevents"].value,
            "validated_default",
        )

    def test_stated_seed_and_output_name_are_carried(self) -> None:
        workflow = compile_semantic_process_workflow(
            "Top and antitop production from 13 TeV proton-proton "
            "collisions. Settings: 10000 events; random seed 42; output "
            "directory TTbar_P8_Delphes.",
            "generate p p > t t~",
        )

        self.assertEqual(workflow.run.random_seed, 42)
        self.assertEqual(workflow.run.output_name, "TTbar_P8_Delphes")
        self.assertEqual(workflow.run.nevents, 10000)
        self.assertEqual(
            workflow.field_sources["run.random_seed"].value, "user"
        )
        self.assertEqual(
            workflow.field_sources["run.output_name"].value, "user"
        )

    def test_seed_phrasings(self) -> None:
        for text, seed in (
            ("use random seed 42", 42),
            ("seed 7; 100 events", 7),
            ("set the seed to 123", 123),
            ("no seed given here", None),
        ):
            with self.subTest(text=text):
                self.assertEqual(extract_explicit_random_seed(text), seed)

    def test_output_name_phrasings(self) -> None:
        for text, name in (
            ("Use HJ as the output directory.", "HJ"),
            ("output directory HJ.", "HJ"),
            ("MG5 settings: output TTbar_P8_Delphes; 10000 events", "TTbar_P8_Delphes"),
            ("Use output directory ../unsafe.", None),
            ("Return only the completed MG5 script content.", None),
        ):
            with self.subTest(text=text):
                self.assertEqual(extract_explicit_output_name(text), name)


if __name__ == "__main__":
    unittest.main()
