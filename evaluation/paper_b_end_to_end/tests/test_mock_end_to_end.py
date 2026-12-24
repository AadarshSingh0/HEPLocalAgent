"""Model-free harness tests (DESIGN.md section 11).

All tests run with controlled mock responses - no Ollama server is
contacted. They cover:

A. initial correct -> full correct (and full must not corrupt it)
B. initial wrong -> repair makes correct
C. initial wrong -> repair stays wrong -> blocked
D. initial correct -> full agent must not corrupt it (identical artifact)
E. malformed first model response (baseline failure; planner retry in full)
F. full agent READY with benchmark-invalid artifact -> invalid_passed
G. scorer-valid initial candidate blocked by full agent -> false_rejection
H. fallback repair path
I. thin (semantic) planner path
J. full (structured) planner path

The tests also prove paired first-response replay: the full agent consumes
the byte-identical first proposal the baseline was derived from.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from hep_agent.models import AgentProfile
from hep_agent.orchestration import prepare_end_to_end

from evaluation.paper_b_end_to_end.baseline import derive_baseline
from evaluation.paper_b_end_to_end.replay import (
    MockClient,
    RecordingClient,
    ReplayClient,
    mock_response,
)
from evaluation.paper_b_end_to_end.scoring import (
    resolve_heptoolbench_root,
    score_artifact_pair,
)

HERE = Path(__file__).resolve().parents[1]
FIXTURES = json.loads(
    (HERE / "fixtures" / "mock_model_outputs.json").read_text(
        encoding="utf-8"
    )
)["workflows"]

FAMILY_BY_TASK = {
    "mg_basic_001": "drell_yan",
    "mg_basic_002": "top_pair",
    "mg_basic_003": "higgs_jet",
    "mg_workflow_005": "ttbar_workflow",
}

DY_REQUEST = (
    "At a 13 TeV proton-proton collider, generate p p > e+ e-. "
    "Return only the completed proc_card.dat content. "
    "Do not include explanations."
)
DY_REQUEST_WITH_EVENTS = (
    "At a 13 TeV proton-proton collider, generate p p > e+ e-. "
    "Generate 10000 events. Return only the completed proc_card.dat "
    "content. Do not include explanations."
)
TOP_PAIR_REQUEST = (
    "At a 13 TeV proton-proton collider, generate p p > t t~. "
    "Return only the completed proc_card.dat content. "
    "Do not include explanations."
)
SEMANTIC_REQUEST = (
    "Produce an electron-positron pair at 13 TeV proton-proton "
    "collisions. Generate 10000 events."
)

# Conversational requests WITHOUT explicit process syntax. With a real
# OllamaClient these would route to the thin semantic planner; the tests
# below use a duck-typed (non-OllamaClient) client so the FULL structured
# route and its repair loop are exercised, mirroring the existing
# acceptance-test pattern (tests/test_agentic_repair_loop.py).
NL_DY_REQUEST = (
    "Simulate proton-proton collisions at a total centre-of-mass "
    "energy of 13 TeV. Generate 100 events. Do not use Pythia8 or "
    "Delphes."
)
NL_DY_ANALYSIS_REQUEST = (
    "Simulate proton-proton collisions at a total centre-of-mass "
    "energy of 13 TeV. Generate 100 events. Use MadAnalysis to plot "
    "the electron-positron invariant mass from 50 to 130 GeV with 40 "
    "bins."
)


class DuckTypedFullClient:
    """First-call replay client that is NOT an OllamaClient instance.

    ``run_preexecution_loop`` selects the full structured route when the
    client is not an ``OllamaClient`` instance, which lets the model-free
    tests exercise the repair loop with conversational requests (the same
    construction the repository's own acceptance tests use).
    """

    def __init__(self, delegate: MockClient, first_response):
        self._delegate = delegate
        self._first_response = first_response
        self._first_consumed = False
        self.replayed = False

    def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        response_schema=None,
        temperature: float = 0.0,
        num_predict: int = 2048,
        timeout_seconds: int = 180,
    ):
        if not self._first_consumed:
            self._first_consumed = True
            self.replayed = True
            return self._first_response
        return self._delegate.chat(
            model=model,
            messages=messages,
            response_schema=response_schema,
            temperature=temperature,
            num_predict=num_predict,
            timeout_seconds=timeout_seconds,
        )


def workflow_content(name: str) -> str:
    return json.dumps(FIXTURES[name])


def make_profile(
    *,
    primary: str = "mock",
    fallback: str | None = None,
    max_repairs: int = 2,
) -> AgentProfile:
    return AgentProfile(
        primary_model=primary,
        fallback_model=fallback,
        primary_timeout_seconds=30,
        fallback_timeout_seconds=30,
        max_repairs=max_repairs,
        max_planner_attempts=2,
    )


class MockEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.heptb_root = resolve_heptoolbench_root()
        except FileNotFoundError:
            cls.heptb_root = None
        cls.tmp = HERE / "results" / "_mock_end_to_end_tmp"
        cls.tmp.mkdir(parents=True, exist_ok=True)

    def _needs_heptb(self) -> None:
        if self.heptb_root is None:
            self.skipTest("HEPToolBench repository not available")

    def _score(self, text: str, task_id: str, label: str):
        family = FAMILY_BY_TASK[task_id]
        return score_artifact_pair(
            text,
            family=family,
            task_id=task_id,
            heptb_root=self.heptb_root,
            directory=self.tmp,
            label=label,
        )

    def _run_full(
        self,
        request: str,
        first_content: str,
        repair_contents: list[str],
        *,
        profile: AgentProfile | None = None,
        duck_typed: bool = False,
    ):
        first_response = mock_response(first_content)
        delegate = MockClient(
            [mock_response(c) for c in repair_contents]
        )
        if duck_typed:
            client = DuckTypedFullClient(delegate, first_response)
        else:
            client = ReplayClient(delegate, first_response=first_response)
        prepared = prepare_end_to_end(
            request,
            client=client,
            profile_name="test_profile",
            profile=profile or make_profile(),
            records_directory=str(self.tmp / "records"),
        )
        return prepared, client, first_response

    # -- A/J: initial correct -> full correct; full route; not corrupted.
    def test_initial_correct_full_correct(self) -> None:
        self._needs_heptb()
        baseline = derive_baseline(DY_REQUEST, mock_response(workflow_content("drell_yan_correct")))
        self.assertEqual(baseline.route, "full_structured")
        self.assertTrue(baseline.success)

        prepared, replay, _ = self._run_full(
            DY_REQUEST, workflow_content("drell_yan_correct"), []
        )
        result = prepared.result

        self.assertTrue(replay.first_was_replayed)
        self.assertTrue(result.is_ready)
        self.assertEqual(result.repair_attempts, 0)
        self.assertEqual(result.llm_call_count, 1)

        initial_scoring = self._score(
            baseline.artifact_text, "mg_basic_001", "a_initial"
        )
        full_scoring = self._score(
            result.artifact.text, "mg_basic_001", "a_full"
        )
        self.assertTrue(initial_scoring["raw_pass"])
        self.assertTrue(full_scoring["raw_pass"])

        # D: the full agent must not corrupt an already-correct proposal.
        self.assertEqual(baseline.artifact_text, result.artifact.text)

    # -- B: initial wrong -> repair makes correct (recovery).
    # The planner's invalid particle token (x1) is a model-domain error that
    # deterministic grounding cannot restore (the request has no explicit
    # process syntax), so the bounded repair loop must fix it.
    def test_initial_wrong_repair_makes_correct(self) -> None:
        self._needs_heptb()
        baseline = derive_baseline(
            NL_DY_REQUEST,
            mock_response(workflow_content("drell_yan_invalid_particle")),
            route="full_structured",
        )
        initial_scoring = self._score(
            baseline.artifact_text, "mg_basic_001", "b_initial"
        )
        self.assertFalse(initial_scoring["raw_pass"])

        prepared, client, _ = self._run_full(
            NL_DY_REQUEST,
            workflow_content("drell_yan_invalid_particle"),
            [workflow_content("drell_yan_correct_nl")],
            duck_typed=True,
        )
        result = prepared.result
        self.assertTrue(client.replayed)
        self.assertTrue(result.is_ready)
        self.assertEqual(result.repair_attempts, 1)

        full_scoring = self._score(
            result.artifact.text, "mg_basic_001", "b_full"
        )
        self.assertTrue(full_scoring["raw_pass"])

    # -- C: initial wrong -> repair stays wrong -> blocked.
    def test_initial_wrong_repair_stays_wrong_blocked(self) -> None:
        prepared, client, _ = self._run_full(
            NL_DY_REQUEST,
            workflow_content("drell_yan_invalid_particle"),
            [
                workflow_content("drell_yan_invalid_particle"),
                workflow_content("drell_yan_invalid_particle"),
            ],
            duck_typed=True,
        )
        result = prepared.result
        self.assertTrue(client.replayed)
        self.assertFalse(result.is_ready)
        self.assertEqual(result.status.value, "blocked")
        # Current source: after the bounded repair loop exhausts, the invalid
        # particle is finally caught by the deterministic artifact validator
        # (containment preserved at the last gate).
        self.assertEqual(
            result.failure_category.value, "artifact_validation_failure"
        )
        self.assertEqual(result.repair_attempts, 2)

    # -- E: malformed first model response.
    def test_malformed_first_response(self) -> None:
        self._needs_heptb()
        baseline = derive_baseline(
            DY_REQUEST, mock_response("this is not json")
        )
        self.assertFalse(baseline.parse_success)
        self.assertFalse(baseline.success)

        # Full agent: first planner attempt replays the malformed response,
        # the planner retry (second attempt) gets the mock correct response.
        prepared, replay, _ = self._run_full(
            DY_REQUEST,
            "this is not json",
            [workflow_content("drell_yan_correct")],
        )
        result = prepared.result
        self.assertTrue(replay.first_was_replayed)
        self.assertTrue(result.is_ready)

    # -- F: READY with benchmark-invalid artifact -> invalid_passed.
    def test_ready_with_invalid_artifact_flagged(self) -> None:
        self._needs_heptb()
        baseline = derive_baseline(
            TOP_PAIR_REQUEST,
            mock_response(workflow_content("top_pair_correct")),
        )
        initial_scoring = self._score(
            baseline.artifact_text, "mg_basic_002", "f_initial"
        )
        # Raw fail: output name is not TTbar (format gap).
        self.assertFalse(initial_scoring["raw_pass"])
        # The physics is correct.
        self.assertTrue(initial_scoring["physics_ok"])
        # The normalized form passes.
        self.assertTrue(initial_scoring["normalized_pass"])

        prepared, _, _ = self._run_full(
            TOP_PAIR_REQUEST, workflow_content("top_pair_correct"), []
        )
        result = prepared.result
        self.assertTrue(result.is_ready)

        full_scoring = self._score(
            result.artifact.text, "mg_basic_002", "f_full"
        )
        self.assertTrue(full_scoring["physics_ok"])
        self.assertFalse(full_scoring["raw_pass"])
        self.assertTrue(full_scoring["normalized_pass"])

        # PRIMARY (normalized) gate is clean: a pure format gap is not
        # primary leakage (row column invalid_passed is False).
        primary_invalid = (
            result.is_ready and not full_scoring["normalized_pass"]
        )
        self.assertFalse(primary_invalid)
        # SECONDARY raw sensitivity flags the format-gap leakage
        # (row column invalid_passed_raw is True).
        raw_invalid = result.is_ready and not full_scoring["raw_pass"]
        self.assertTrue(raw_invalid)

    # -- G: scorer-valid initial candidate blocked by the full agent.
    # The initial artifact passes the external scorer (which does not check
    # analysis content) but the full agent's analysis grounding rejects the
    # missing MadAnalysis plan and repair never fixes it -> blocked. This is
    # the narrow validator-facing false-rejection definition.
    def test_false_rejection_flagged(self) -> None:
        self._needs_heptb()
        baseline = derive_baseline(
            NL_DY_ANALYSIS_REQUEST,
            mock_response(workflow_content("drell_yan_no_analysis")),
            route="full_structured",
        )
        initial_scoring = self._score(
            baseline.artifact_text, "mg_basic_001", "g_initial"
        )
        self.assertTrue(initial_scoring["raw_pass"])

        prepared, client, _ = self._run_full(
            NL_DY_ANALYSIS_REQUEST,
            workflow_content("drell_yan_no_analysis"),
            [
                workflow_content("drell_yan_no_analysis"),
                workflow_content("drell_yan_no_analysis"),
            ],
            duck_typed=True,
        )
        result = prepared.result
        self.assertTrue(client.replayed)
        self.assertFalse(result.is_ready)
        self.assertEqual(result.status.value, "blocked")

        # PRIMARY false rejection uses the normalized initial pass (equal to
        # raw for drell_yan, whose normalization is the identity).
        self.assertTrue(initial_scoring["normalized_pass"])
        false_rejection = (
            initial_scoring["normalized_pass"] and not result.is_ready
        )
        self.assertTrue(false_rejection)

    # -- H: fallback repair path.
    def test_fallback_repair_path(self) -> None:
        self._needs_heptb()
        profile = make_profile(fallback="mock-fallback")
        prepared, client, _ = self._run_full(
            NL_DY_REQUEST,
            workflow_content("drell_yan_invalid_particle"),
            [
                workflow_content("drell_yan_invalid_particle"),
                workflow_content("drell_yan_invalid_particle"),
                workflow_content("drell_yan_correct_nl"),
            ],
            profile=profile,
            duck_typed=True,
        )
        result = prepared.result
        self.assertTrue(client.replayed)
        self.assertTrue(result.is_ready)
        self.assertTrue(result.fallback_used)
        self.assertEqual(result.repair_attempts, 2)

        full_scoring = self._score(
            result.artifact.text, "mg_basic_001", "h_full"
        )
        self.assertTrue(full_scoring["raw_pass"])

    # -- I: thin semantic planner path.
    def test_semantic_route(self) -> None:
        self._needs_heptb()
        from evaluation.paper_b_end_to_end.baseline import determine_route

        self.assertEqual(determine_route(SEMANTIC_REQUEST), "semantic")

        baseline = derive_baseline(
            SEMANTIC_REQUEST,
            mock_response(workflow_content("semantic_drell_yan_correct")),
        )
        self.assertTrue(baseline.success)

        prepared, replay, _ = self._run_full(
            SEMANTIC_REQUEST,
            workflow_content("semantic_drell_yan_correct"),
            [],
        )
        result = prepared.result
        self.assertTrue(replay.first_was_replayed)
        self.assertTrue(result.is_ready)

        full_scoring = self._score(
            result.artifact.text, "mg_basic_001", "i_full"
        )
        self.assertTrue(full_scoring["raw_pass"])

    # -- Paired replay provenance: record -> baseline -> replay.
    def test_paired_replay_uses_identical_first_response(self) -> None:
        delegate = MockClient([mock_response(workflow_content("drell_yan_correct"))])
        recording = RecordingClient(delegate)
        first_response = recording.chat(
            model="mock",
            messages=[{"role": "user", "content": DY_REQUEST}],
        )

        baseline = derive_baseline(DY_REQUEST, first_response)
        self.assertTrue(baseline.success)

        replay = ReplayClient(
            MockClient([]), first_response=first_response
        )
        prepared = prepare_end_to_end(
            DY_REQUEST,
            client=replay,
            profile_name="test_profile",
            profile=make_profile(),
            records_directory=str(self.tmp / "records_paired"),
        )
        result = prepared.result

        self.assertTrue(replay.first_was_replayed)
        self.assertTrue(result.is_ready)
        # Byte-identical first response in both branches.
        self.assertEqual(baseline.artifact_text, result.artifact.text)

    def test_full_route_confirmed_for_structured_requests(self) -> None:
        from evaluation.paper_b_end_to_end.baseline import determine_route

        for request in (DY_REQUEST, TOP_PAIR_REQUEST, DY_REQUEST_WITH_EVENTS):
            self.assertEqual(determine_route(request), "full_structured")


if __name__ == "__main__":
    unittest.main()
