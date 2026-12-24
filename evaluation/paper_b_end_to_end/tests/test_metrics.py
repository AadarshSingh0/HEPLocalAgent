"""Frozen metric computation tests (DESIGN.md section 5).

Hand-built rows with known truth values verify the P1-P8 arithmetic and the
Wilson 95% interval implementation.
"""

from __future__ import annotations

import unittest

from evaluation.paper_b_end_to_end.metrics import (
    compute_full_metrics,
    compute_metrics,
    wilson_interval,
)


def make_row(
    *,
    initial_pass: bool,
    full_ready: bool,
    full_pass: bool,
    repairs: int = 0,
    fallback: bool = False,
    family: str = "drell_yan",
    model: str = "mock",
    initial_score: float = 1.0,
    full_score: float = 1.0,
) -> dict:
    # PRIMARY = normalized strict-pass (unsuffixed columns); the *_raw
    # columns are the SECONDARY raw-artifact sensitivity. Callers may
    # override the *_raw columns to model the format gap (DESIGN.md 4/8).
    return {
        "model": model,
        "workflow_family": family,
        "initial_pass": initial_pass,
        "initial_pass_raw": initial_pass,
        "full_ready": full_ready,
        "full_pass": full_pass,
        "full_pass_raw": full_pass,
        "repair_attempts": repairs,
        "fallback_used": fallback,
        "initial_score": initial_score,
        "initial_score_raw": initial_score,
        "full_score": full_score,
        "full_score_raw": full_score,
        "initial_physics_ok": initial_pass,
        "full_physics_ok": full_pass,
    }


class WilsonIntervalTests(unittest.TestCase):
    def test_known_values(self) -> None:
        # 0/20 -> [0, 1 - 0.05^(1/20)]-ish lower bound 0
        lower, upper = wilson_interval(0, 20)
        self.assertEqual(lower, 0.0)
        self.assertGreater(upper, 0.0)
        self.assertLessEqual(upper, 1.0)

        lower, upper = wilson_interval(20, 20)
        self.assertEqual(upper, 1.0)
        self.assertLess(lower, 1.0)

        lower, upper = wilson_interval(10, 20)
        self.assertAlmostEqual(lower, 0.299, places=2)
        self.assertAlmostEqual(upper, 0.701, places=2)

    def test_zero_total_returns_none(self) -> None:
        self.assertIsNone(wilson_interval(0, 0))


class MetricComputationTests(unittest.TestCase):
    def test_full_metrics_on_hand_built_rows(self) -> None:
        # 10 rows: 4 initial-pass, 6 initial-fail.
        # Full: 2 of the initial-fail recover (fail->pass), 1 initial-pass
        #   degrades to not-ready (pass->fail in ready terms), 3 initial-pass
        #   stay pass, 4 initial-fail stay fail.
        rows = [
            # initial pass, full ready + pass (x3)
            make_row(initial_pass=True, full_ready=True, full_pass=True),
            make_row(initial_pass=True, full_ready=True, full_pass=True),
            make_row(initial_pass=True, full_ready=True, full_pass=True),
            # initial pass, full NOT ready (false rejection)
            make_row(initial_pass=True, full_ready=False, full_pass=False),
            # initial fail, full ready + pass (recovery, x2)
            make_row(initial_pass=False, full_ready=True, full_pass=True),
            make_row(initial_pass=False, full_ready=True, full_pass=True),
            # initial fail, full ready but artifact fails (leakage)
            make_row(initial_pass=False, full_ready=True, full_pass=False),
            # initial fail, full blocked (x3)
            make_row(initial_pass=False, full_ready=False, full_pass=False),
            make_row(initial_pass=False, full_ready=False, full_pass=False),
            make_row(initial_pass=False, full_ready=False, full_pass=False),
        ]

        metrics = compute_full_metrics(rows)
        primary = metrics["primary"]

        self.assertEqual(primary["n"], 10)
        self.assertEqual(
            primary["p1_planner_only_pass"]["count"], 4
        )
        self.assertEqual(
            primary["p2_full_agent_success"]["count"], 5
        )
        self.assertEqual(
            primary["p3_lift_pp"], round((0.5 - 0.4) * 100.0, 2)
        )
        transitions = primary["p3_transitions"]
        self.assertEqual(transitions["fail_to_fail"], 4)
        self.assertEqual(transitions["fail_to_pass"], 2)
        self.assertEqual(transitions["pass_to_pass"], 3)
        self.assertEqual(transitions["pass_to_fail"], 1)

        recovery = primary["p4_recovery"]
        self.assertEqual(recovery["count"], 2)
        self.assertEqual(recovery["denominator"], 6)

        leakage = primary["p5_gate_leakage"]
        # ready = 3 + 2 + 1 = 6; invalid-ready = 1
        self.assertEqual(leakage["count"], 1)
        self.assertEqual(leakage["denominator"], 6)

        false_rejection = primary["p6_false_rejection"]
        self.assertEqual(false_rejection["count"], 1)
        self.assertEqual(false_rejection["denominator"], 4)

        non_ready = primary["p6_valid_request_non_ready"]
        self.assertEqual(non_ready["count"], 4)
        self.assertEqual(non_ready["denominator"], 10)

    def test_repair_metrics(self) -> None:
        rows = [
            make_row(
                initial_pass=False,
                full_ready=True,
                full_pass=True,
                repairs=1,
            ),
            make_row(
                initial_pass=False,
                full_ready=True,
                full_pass=True,
                repairs=2,
            ),
            make_row(
                initial_pass=False,
                full_ready=False,
                full_pass=False,
                repairs=2,
            ),
            make_row(
                initial_pass=True,
                full_ready=True,
                full_pass=True,
                repairs=0,
            ),
        ]
        primary = compute_metrics(rows)
        self.assertEqual(primary["p7_repair_used"]["count"], 3)
        self.assertEqual(primary["p7_mean_repair_attempts"], 1.25)
        self.assertEqual(
            primary["p7_success_after_repair"]["count"], 2
        )
        self.assertEqual(
            primary["p7_success_after_repair"]["denominator"], 3
        )

    def test_secondary_raw_reported_separately(self) -> None:
        # PRIMARY = normalized strict-pass; SECONDARY = raw strict-pass.
        # Format gap: normalized passes, raw fails (DESIGN.md sections 4/5).
        rows = [
            make_row(
                initial_pass=False,
                full_ready=True,
                full_pass=True,
            )
        ]
        rows[0]["full_pass_raw"] = False
        rows[0]["initial_pass_raw"] = False

        metrics = compute_full_metrics(rows)
        self.assertTrue(
            metrics["primary"]["p2_full_agent_success"]["count"]
        )
        self.assertFalse(
            metrics["secondary_raw"]["p2_full_agent_success"]["count"]
        )
        self.assertEqual(
            metrics["secondary_raw"]["p1_planner_only_pass"]["count"],
            0,
        )


if __name__ == "__main__":
    unittest.main()
