"""Scoring-adapter tests (DESIGN.md section 10).

Proves, per workflow family, before any model is run:
- the canonical known-correct artifact passes the UNMODIFIED HEPToolBench
  scorer (raw and normalized);
- one intentionally wrong artifact (a real physics mistake) is rejected in
  both raw and normalized forms;
- the frozen normalization transforms convert a correct agent-style artifact
  (raw-failing on format only) into a normalized pass, without touching any
  physics-bearing setting;
- the physics-content diagnostic is derived only from the raw scorer JSON.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from evaluation.paper_b_end_to_end.scoring import (
    load_task_map,
    normalize_artifact,
    physics_content_ok,
    resolve_heptoolbench_root,
    score_submission,
)

HERE = Path(__file__).resolve().parents[1]

# Known-correct canonical artifacts (the HEPToolBench expected/ files).
EXPECTED_ARTIFACTS = {
    "mg_basic_001": (
        "tasks/mg_basic/task_001_drell_yan_template/expected/proc_card.dat"
    ),
    "mg_basic_002": (
        "tasks/mg_basic/task_002_top_pair_freeform/expected/proc_card.dat"
    ),
    "mg_basic_003": (
        "tasks/mg_basic/task_003_higgs_jet_freeform/expected/proc_card.dat"
    ),
    "mg_workflow_005": (
        "tasks/mg_workflow/task_005_ttbar_pythia_delphes_direct/expected/mg5_script.txt"
    ),
}

# Intentionally wrong artifacts: real physics mistakes per family.
WRONG_ARTIFACTS = {
    # wrong final state (muon pair instead of electron pair)
    "mg_basic_001": (
        "import model sm\n"
        "define p = g u c d s u~ c~ d~ s~\n"
        "generate p p > mu+ mu-\n"
        "output DY_ee\n"
        "launch\n"
        "set ebeam1 6500\n"
        "set ebeam2 6500\n"
    ),
    # wrong beam energy (13000 per beam instead of 6500)
    "mg_basic_002": (
        "import model sm\n"
        "define p = g u c d s u~ c~ d~ s~\n"
        "generate p p > t t~\n"
        "output TTbar\n"
        "launch\n"
        "set ebeam1 13000\n"
        "set ebeam2 13000\n"
    ),
    # wrong process (h jj instead of h j)
    "mg_basic_003": (
        "import model sm\n"
        "define p = g u c d s u~ c~ d~ s~\n"
        "define j = g u c d s u~ c~ d~ s~\n"
        "generate p p > h jj\n"
        "output HJ\n"
        "launch\n"
        "set ebeam1 6500\n"
        "set ebeam2 6500\n"
    ),
    # wrong stage (shower off instead of Pythia8) and wrong seed
    "mg_workflow_005": (
        "import model sm\n"
        "define p = g u c d s u~ c~ d~ s~\n"
        "generate p p > t t~\n"
        "output TTbar_P8_Delphes\n"
        "launch\n"
        "shower=OFF\n"
        "detector=Delphes\n"
        "analysis=OFF\n"
        "madspin=OFF\n"
        "done\n"
        "set nevents 10000\n"
        "set iseed 7\n"
        "set ebeam1 6500\n"
        "set ebeam2 6500\n"
        "done\n"
    ),
}

# Agent-style correct artifact per family (what the deterministic builder
# emits for a perfect workflow). These raw-fail on format only for families
# 2/3/5 and must normalize to a pass.
AGENT_STYLE_CORRECT = {
    "mg_basic_001": (
        "import model sm\n"
        "generate p p > e+ e-\n"
        "output hep_agent_output\n"
        "set automatic_html_opening False --no_save\n"
        "launch hep_agent_output\n"
        "shower=OFF\n"
        "detector=OFF\n"
        "analysis=OFF\n"
        "set nevents 10000\n"
        "set iseed 0\n"
        "set ebeam1 6500\n"
        "set ebeam2 6500\n"
        "done\n"
    ),
    "mg_basic_002": (
        "import model sm\n"
        "generate p p > t t~\n"
        "output hep_agent_output\n"
        "set automatic_html_opening False --no_save\n"
        "launch hep_agent_output\n"
        "shower=OFF\n"
        "detector=OFF\n"
        "analysis=OFF\n"
        "set nevents 10000\n"
        "set iseed 0\n"
        "set ebeam1 6500\n"
        "set ebeam2 6500\n"
        "done\n"
    ),
    "mg_basic_003": (
        "import model sm\n"
        "generate p p > h j\n"
        "output hep_agent_output\n"
        "set automatic_html_opening False --no_save\n"
        "launch hep_agent_output\n"
        "shower=OFF\n"
        "detector=OFF\n"
        "analysis=OFF\n"
        "set nevents 10000\n"
        "set iseed 0\n"
        "set ebeam1 6500\n"
        "set ebeam2 6500\n"
        "done\n"
    ),
    "mg_workflow_005": (
        "import model sm\n"
        "generate p p > t t~\n"
        "output TTbar_P8_Delphes\n"
        "set automatic_html_opening False --no_save\n"
        "launch TTbar_P8_Delphes\n"
        "shower=Pythia8\n"
        "detector=Delphes\n"
        "analysis=OFF\n"
        "set nevents 10000\n"
        "set iseed 42\n"
        "set ebeam1 6500\n"
        "set ebeam2 6500\n"
        "done\n"
    ),
}

# Families whose agent-style correct artifact raw-fails on FORMAT ONLY.
FORMAT_GAP_FAMILIES = {"mg_basic_002", "mg_basic_003", "mg_workflow_005"}

FAMILY_BY_TASK = {
    "mg_basic_001": "drell_yan",
    "mg_basic_002": "top_pair",
    "mg_basic_003": "higgs_jet",
    "mg_workflow_005": "ttbar_workflow",
}


class ScoringAdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.heptb_root = resolve_heptoolbench_root()
        except FileNotFoundError:
            cls.heptb_root = None
        cls.tmp_dir = HERE / "results" / "_scoring_adapter_tmp"
        cls.tmp_dir.mkdir(parents=True, exist_ok=True)

    def _score(self, task_id: str, text: str, label: str):
        path = self.tmp_dir / f"{label}_{task_id}.mg5"
        path.write_text(text, encoding="utf-8")
        return score_submission(self.heptb_root, task_id, path)

    def _needs_heptb(self) -> None:
        if self.heptb_root is None:
            self.skipTest("HEPToolBench repository not available")

    def test_canonical_expected_artifacts_pass(self) -> None:
        self._needs_heptb()
        for task_id, relpath in EXPECTED_ARTIFACTS.items():
            with self.subTest(task_id=task_id):
                path = self.heptb_root / "local_llm_benchmark" / relpath
                result = score_submission(self.heptb_root, task_id, path)
                self.assertTrue(result["passed"], task_id)
                self.assertEqual(result["score"], 1.0, task_id)

    def test_wrong_artifacts_rejected(self) -> None:
        self._needs_heptb()
        for task_id, text in WRONG_ARTIFACTS.items():
            with self.subTest(task_id=task_id):
                family = FAMILY_BY_TASK[task_id]
                raw = self._score(task_id, text, "wrong")
                self.assertFalse(raw["passed"], task_id)
                normalized_text = normalize_artifact(text, family)
                norm = self._score(
                    task_id, normalized_text, "wrong_norm"
                )
                self.assertFalse(norm["passed"], task_id)

    def test_agent_style_correct_normalizes_to_pass(self) -> None:
        self._needs_heptb()
        for task_id, text in AGENT_STYLE_CORRECT.items():
            with self.subTest(task_id=task_id):
                family = FAMILY_BY_TASK[task_id]
                raw = self._score(task_id, text, "agent_style")
                normalized_text = normalize_artifact(text, family)
                norm = self._score(
                    task_id, normalized_text, "agent_style_norm"
                )

                if task_id in FORMAT_GAP_FAMILIES:
                    self.assertFalse(raw["passed"], task_id)
                    self.assertTrue(norm["passed"], task_id)
                else:
                    self.assertTrue(raw["passed"], task_id)

    def test_normalization_never_changes_physics_lines(self) -> None:
        for task_id, text in AGENT_STYLE_CORRECT.items():
            with self.subTest(task_id=task_id):
                family = FAMILY_BY_TASK[task_id]
                normalized = normalize_artifact(text, family)

                for line in text.splitlines():
                    stripped = line.strip()
                    if any(
                        stripped.startswith(prefix)
                        for prefix in (
                            "import model",
                            "generate",
                            "set nevents",
                            "set iseed",
                            "set ebeam",
                            "shower=",
                            "detector=",
                            "analysis=",
                        )
                    ):
                        self.assertIn(
                            stripped, normalized, (task_id, stripped)
                        )

    def test_physics_content_diagnostic(self) -> None:
        self._needs_heptb()
        # A correct agent-style workflow artifact has correct physics
        # content even when the raw format fails.
        family = FAMILY_BY_TASK["mg_basic_002"]
        raw = self._score(
            "mg_basic_002",
            AGENT_STYLE_CORRECT["mg_basic_002"],
            "physics_ok",
        )
        self.assertTrue(physics_content_ok(raw, family))

        wrong_family = FAMILY_BY_TASK["mg_basic_001"]
        wrong = self._score(
            "mg_basic_001",
            WRONG_ARTIFACTS["mg_basic_001"],
            "physics_wrong",
        )
        self.assertFalse(physics_content_ok(wrong, wrong_family))

    def test_normalize_is_idempotent(self) -> None:
        for task_id, text in AGENT_STYLE_CORRECT.items():
            family = FAMILY_BY_TASK[task_id]
            once = normalize_artifact(text, family)
            twice = normalize_artifact(once, family)
            self.assertEqual(once, twice, task_id)

    def test_task_map_consistency(self) -> None:
        task_map = load_task_map()
        for family, entry in task_map["families"].items():
            self.assertEqual(
                FAMILY_BY_TASK[entry["benchmark_task_id"]], family
            )


if __name__ == "__main__":
    unittest.main()
