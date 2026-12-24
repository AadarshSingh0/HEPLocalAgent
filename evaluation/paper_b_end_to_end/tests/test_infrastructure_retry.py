"""Model-free tests for the frozen infrastructure-failure policy.

DESIGN.md section 5b. All tests use controlled mock clients - no Ollama
server is contacted. Covers:

A. timeout before first response -> infrastructure retry occurs
B. usable second attempt -> one paired semantic row; original timeout preserved
C. three consecutive timeouts -> infrastructure_unavailable
D. malformed REAL model response is NOT infrastructure-retried
E. scorer failure is NOT infrastructure-retried
F. READY/BLOCKED behaviour is unchanged
G. resume classification distinguishes completed semantic units, timed-out
   attempts needing retry, and permanently infrastructure-unavailable units
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from hep_agent.models import (
    AgentProfile,
    ModelFailureType,
    OllamaClient,
    OllamaClientError,
)

from evaluation.paper_b_end_to_end import infrastructure as infra_mod
from evaluation.paper_b_end_to_end import replay as replay_mod
from evaluation.paper_b_end_to_end.infrastructure import (
    INFRASTRUCTURE_INVALID,
    INFRASTRUCTURE_UNAVAILABLE,
    SEMANTIC,
    classify_row,
    load_attempts,
    semantic_rows,
)
from evaluation.paper_b_end_to_end.run_agent_eval import run_one_case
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


class TimeoutThenClient(OllamaClient):
    """Raises OllamaClientError for the first ``timeouts`` chat calls, then
    delegates to a wrapped client (models the remote server timing out)."""

    def __init__(self, delegate: OllamaClient, timeouts: int) -> None:
        super().__init__(host="http://mock.invalid")
        self._delegate = delegate
        self._timeouts = timeouts
        self.timeout_count = 0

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
        if self._timeouts > 0:
            self._timeouts -= 1
            self.timeout_count += 1
            raise OllamaClientError(
                "The Ollama request timed out.",
                failure_type=ModelFailureType.TIMEOUT,
            )
        return self._delegate.chat(
            model=model,
            messages=messages,
            response_schema=response_schema,
            temperature=temperature,
            num_predict=num_predict,
            timeout_seconds=timeout_seconds,
        )


class InfrastructureRetryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.heptb_root = resolve_heptoolbench_root()
        except FileNotFoundError:
            cls.heptb_root = None
        cls.tmp = HERE / "results" / "_infra_retry_tmp"

    def _needs_heptb(self) -> None:
        if self.heptb_root is None:
            self.skipTest("HEPToolBench repository not available")

    def _run(
        self,
        live_client: OllamaClient,
        *,
        request_text: str = DY_REQUEST,
        family: str = "drell_yan",
        task_id: str = "mg_basic_001",
        prior_infra_attempts: int = 0,
    ):
        attempts_path = self.tmp / "attempts" / "infrastructure_attempts.jsonl"
        attempts_path.parent.mkdir(parents=True, exist_ok=True)
        if attempts_path.is_file():
            attempts_path.unlink()
        row = run_one_case(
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
            live_client=live_client,
            infrastructure_attempts_path=attempts_path,
            prior_infra_attempts=prior_infra_attempts,
        )
        return row, attempts_path

    def test_A_timeout_then_retry_succeeds(self) -> None:
        self._needs_heptb()
        delegate = replay_mod.MockClient(
            [replay_mod.mock_response(workflow_content("drell_yan_correct"))]
        )
        client = TimeoutThenClient(delegate, timeouts=1)
        row, attempts_path = self._run(client)

        # The first attempt timed out; the retry obtained the usable response.
        self.assertEqual(row["row_kind"], SEMANTIC)
        self.assertEqual(row["infrastructure_attempts"], 2)
        self.assertEqual(row["first_response_attempt"], 2)
        # The canonical row reflects the SUCCESSFUL attempt (no error); the
        # timeout itself is preserved in infrastructure_attempts.jsonl.
        self.assertIsNone(row["first_call_error"])
        # Retry only happened once (2 total first-call attempts).
        self.assertEqual(client.timeout_count, 1)
        # The unit is a normal paired semantic measurement.
        self.assertTrue(row["full_ready"])
        self.assertTrue(row["full_pass"])
        self.assertTrue(row["replay_first_was_replayed"])
        # Original timeout attempt preserved as attempt-level provenance;
        # the successful second attempt is NOT an infrastructure attempt.
        attempts = load_attempts(attempts_path)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]["attempt"], 1)
        self.assertEqual(attempts[0]["outcome"], "timeout")

    def test_B_original_timeout_preserved_in_case_dir(self) -> None:
        self._needs_heptb()
        delegate = replay_mod.MockClient(
            [replay_mod.mock_response(workflow_content("drell_yan_correct"))]
        )
        client = TimeoutThenClient(delegate, timeouts=1)
        row, attempts_path = self._run(client)

        case_dir = (
            self.tmp / "results" / "cases" / "mock" / "test_request"
        )
        attempt_1 = case_dir / "initial_attempt_1.json"
        self.assertTrue(attempt_1.is_file())
        record_1 = json.loads(attempt_1.read_text(encoding="utf-8"))
        self.assertEqual(record_1["attempt"], 1)
        self.assertIn("timed out", record_1["first_call_error"])
        self.assertIsNone(record_1["response"])
        # The used first response file points at the successful attempt.
        used = json.loads(
            (case_dir / "initial_raw_response.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(used["attempt"], 2)
        self.assertIsNotNone(used["response"])

    def test_C_three_timeouts_infrastructure_unavailable(self) -> None:
        self._needs_heptb()
        delegate = replay_mod.MockClient(
            [replay_mod.mock_response(workflow_content("drell_yan_correct"))]
        )
        client = TimeoutThenClient(delegate, timeouts=3)
        row, attempts_path = self._run(client)

        self.assertEqual(row["row_kind"], INFRASTRUCTURE_UNAVAILABLE)
        self.assertEqual(row["full_status"], "infrastructure_unavailable")
        self.assertEqual(row["infrastructure_attempts"], 3)
        self.assertIsNone(row["first_response_attempt"])
        self.assertFalse(row["full_ready"])
        attempts = load_attempts(attempts_path)
        self.assertEqual(len(attempts), 3)
        self.assertTrue(
            all(a["outcome"] == "timeout" for a in attempts)
        )
        # Excluded from semantic denominators.
        self.assertNotIn(
            row, semantic_rows([row, {**row, "row_kind": SEMANTIC}])
        )
        self.assertEqual(classify_row(row), INFRASTRUCTURE_UNAVAILABLE)

    def test_D_malformed_real_response_not_retried(self) -> None:
        self._needs_heptb()
        delegate = replay_mod.MockClient(
            [
                replay_mod.mock_response("this is not json"),
                replay_mod.mock_response(workflow_content("drell_yan_correct")),
            ]
        )
        row, attempts_path = self._run(delegate)

        # A real (unparseable) response is a semantic measurement: the
        # baseline fails to parse, the full agent's planner retry recovers.
        self.assertEqual(row["row_kind"], SEMANTIC)
        self.assertEqual(row["infrastructure_attempts"], 1)
        self.assertEqual(row["first_response_attempt"], 1)
        self.assertFalse(row["initial_parse_success"])
        self.assertTrue(row["full_ready"])
        # No infrastructure attempts were recorded.
        self.assertEqual(load_attempts(attempts_path), [])

    def test_E_scorer_failure_not_retried(self) -> None:
        self._needs_heptb()
        delegate = replay_mod.MockClient(
            [
                replay_mod.mock_response(
                    workflow_content("drell_yan_wrong_energy")
                )
            ]
        )
        row, attempts_path = self._run(delegate)

        # Wrong beam energy fails the scorer but is NOT an infrastructure
        # failure; deterministic grounding recovers the stated 13 TeV.
        self.assertEqual(row["row_kind"], SEMANTIC)
        self.assertEqual(row["infrastructure_attempts"], 1)
        self.assertEqual(row["first_response_attempt"], 1)
        self.assertFalse(row["initial_pass"])
        self.assertTrue(row["full_pass"])
        self.assertTrue(row["recovered_initial_failure"])
        self.assertEqual(load_attempts(attempts_path), [])

    def test_F_ready_blocked_unchanged(self) -> None:
        self._needs_heptb()
        # READY: correct first response.
        delegate_ready = replay_mod.MockClient(
            [replay_mod.mock_response(workflow_content("drell_yan_correct"))]
        )
        row_ready, attempts_ready = self._run(delegate_ready)
        self.assertEqual(row_ready["full_status"], "ready_for_approval")
        self.assertEqual(row_ready["row_kind"], SEMANTIC)
        self.assertEqual(load_attempts(attempts_ready), [])

        # BLOCKED: repair stays wrong -> blocked (existing behaviour).
        delegate_blocked = replay_mod.MockClient(
            [
                replay_mod.mock_response(
                    workflow_content("drell_yan_wrong_energy")
                ),
                replay_mod.mock_response(
                    workflow_content("drell_yan_wrong_energy")
                ),
            ]
        )
        row_blocked, attempts_blocked = self._run(
            delegate_blocked,
            request_text=(
                "Simulate proton-proton collisions at a total centre-of-mass "
                "energy of 13 TeV. Generate 100 events. Do not use Pythia8 "
                "or Delphes."
            ),
            family="drell_yan",
            task_id="mg_basic_001",
        )
        self.assertEqual(row_blocked["row_kind"], SEMANTIC)
        self.assertIn(row_blocked["full_status"], {"blocked", "failed"})
        self.assertEqual(load_attempts(attempts_blocked), [])

    def test_G_resume_classification_and_backfill(self) -> None:
        self._needs_heptb()
        semantic = {
            "model": "m1",
            "request_id": "r1",
            "full_status": "ready_for_approval",
            "failure_category": None,
            "llm_call_count": 1,
        }
        unavailable = {
            "model": "m1",
            "request_id": "r2",
            "full_status": "infrastructure_unavailable",
            "row_kind": INFRASTRUCTURE_UNAVAILABLE,
            "failure_category": "model_infrastructure_failure",
            "llm_call_count": 0,
        }
        legacy_timeout = {
            "model": "m1",
            "request_id": "r3",
            "full_status": "failed",
            "failure_category": "model_infrastructure_failure",
            "llm_call_count": 0,
        }
        self.assertEqual(classify_row(semantic), SEMANTIC)
        self.assertEqual(
            classify_row(unavailable), INFRASTRUCTURE_UNAVAILABLE
        )
        self.assertEqual(
            classify_row(legacy_timeout), INFRASTRUCTURE_INVALID
        )

        # Backfill migrates ONLY the legacy timeout row, verbatim, idempotent.
        attempts_path = self.tmp / "attempts" / "backfill.jsonl"
        attempts_path.parent.mkdir(parents=True, exist_ok=True)
        if attempts_path.is_file():
            attempts_path.unlink()
        migrated = infra_mod.backfill_infrastructure_attempts(
            [semantic, unavailable, legacy_timeout],
            attempts_path,
            case_root=self.tmp / "results" / "cases",
        )
        self.assertEqual(migrated, 1)
        migrated_again = infra_mod.backfill_infrastructure_attempts(
            [semantic, unavailable, legacy_timeout],
            attempts_path,
            case_root=self.tmp / "results" / "cases",
        )
        self.assertEqual(migrated_again, 0)
        attempts = load_attempts(attempts_path)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]["model"], "m1")
        self.assertEqual(attempts[0]["request_id"], "r3")
        self.assertEqual(attempts[0]["attempt"], 1)
        self.assertEqual(
            attempts[0]["preserved_row"]["request_id"], "r3"
        )

        # A planner error before any usable response is NOT infrastructure
        # (not retryable) and NOT a semantic measurement.
        planner_fail = {
            "model": "m1",
            "request_id": "r4",
            "full_status": "failed",
            "row_kind": "failed_no_first_response",
            "failure_category": "no_first_response_planner_error",
            "llm_call_count": 0,
        }
        self.assertEqual(
            classify_row(planner_fail),
            infra_mod.NO_FIRST_RESPONSE,
        )
        self.assertNotIn(planner_fail, semantic_rows([planner_fail]))

        # Prior-attempt counting drives the retry budget: a unit with 1 prior
        # attempt gets at most 2 more (3 total).
        self.assertEqual(
            infra_mod.count_attempts(attempts_path, "m1", "r3"), 1
        )


if __name__ == "__main__":
    unittest.main()
