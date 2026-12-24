"""Tests for the explicit-by-default approval policy."""

import unittest

from hep_agent.orchestration import (
    ApprovalContext,
    ApprovalDecision,
    decide_approval,
    request_asks_for_executable_code,
)
from hep_agent.schemas import (
    BeamSpec,
    ColliderSpec,
    ColliderType,
    EnergyMeaning,
    EnergySpec,
    FieldSource,
    ParticleNode,
    PhysicsModelSpec,
    ProcessSpec,
    RunSettings,
    TaskType,
    WorkflowIntent,
)
from hep_agent.validation import validate_workflow


def make_workflow(
    *,
    nevents: int = 10_000,
    field_sources: dict[str, FieldSource] | None = None,
) -> WorkflowIntent:
    return WorkflowIntent(
        task_type=TaskType.RUN_SIMULATION,
        model=PhysicsModelSpec(name="sm"),
        collider=ColliderSpec(
            collider_type=ColliderType.HADRON,
            beams=[
                BeamSpec(particle="p"),
                BeamSpec(particle="p"),
            ],
            energy=EnergySpec(
                value_gev=13_000,
                meaning=EnergyMeaning.TOTAL_CENTER_OF_MASS,
            ),
        ),
        processes=[
            ProcessSpec(
                incoming_particles=["p", "p"],
                final_particles=[
                    ParticleNode(particle="e-"),
                    ParticleNode(particle="e+"),
                ],
            )
        ],
        run=RunSettings(nevents=nevents),
        field_sources=field_sources or {},
    )


class ApprovalTests(unittest.TestCase):
    def test_safe_workflow_requires_explicit_confirmation_by_default(
        self,
    ) -> None:
        workflow = make_workflow()
        report = validate_workflow(workflow)

        result = decide_approval(workflow, report)

        self.assertEqual(
            result.decision,
            ApprovalDecision.EXPLICIT_CONFIRMATION,
        )
        self.assertIsNone(result.auto_confirm_delay_seconds)
        self.assertTrue(result.reasons)

    def test_safe_workflow_auto_confirms_only_when_opted_in(self) -> None:
        workflow = make_workflow()
        report = validate_workflow(workflow)

        result = decide_approval(
            workflow,
            report,
            allow_auto_confirm=True,
        )

        self.assertEqual(
            result.decision,
            ApprovalDecision.AUTO_CONFIRM,
        )
        self.assertEqual(result.auto_confirm_delay_seconds, 5)

    def test_opt_in_does_not_bypass_confirmation_reasons(self) -> None:
        workflow = make_workflow(nevents=200_000)
        report = validate_workflow(workflow)

        result = decide_approval(
            workflow,
            report,
            allow_auto_confirm=True,
        )

        self.assertEqual(
            result.decision,
            ApprovalDecision.EXPLICIT_CONFIRMATION,
        )

    def test_executable_code_request_is_blocked(self) -> None:
        workflow = make_workflow()
        report = validate_workflow(workflow)

        result = decide_approval(
            workflow,
            report,
            context=ApprovalContext(
                executable_code_requested=True,
            ),
            allow_auto_confirm=True,
        )

        self.assertEqual(
            result.decision,
            ApprovalDecision.BLOCKED,
        )
        self.assertFalse(result.may_execute)

    def test_validation_error_is_blocked(self) -> None:
        workflow = make_workflow()
        workflow.pipeline.madgraph = False
        report = validate_workflow(workflow)

        result = decide_approval(workflow, report)

        self.assertEqual(
            result.decision,
            ApprovalDecision.BLOCKED,
        )
        self.assertFalse(result.may_execute)

    def test_large_event_warning_requires_confirmation(self) -> None:
        workflow = make_workflow(nevents=200_000)
        report = validate_workflow(workflow)

        result = decide_approval(workflow, report)

        self.assertEqual(
            result.decision,
            ApprovalDecision.EXPLICIT_CONFIRMATION,
        )

    def test_physics_inference_requires_confirmation(self) -> None:
        workflow = make_workflow(
            field_sources={
                "collider.energy.value_gev":
                    FieldSource.MODEL_INFERENCE,
            }
        )
        report = validate_workflow(workflow)

        result = decide_approval(workflow, report)

        self.assertEqual(
            result.decision,
            ApprovalDecision.EXPLICIT_CONFIRMATION,
        )

    def test_physics_changing_repair_requires_confirmation(self) -> None:
        workflow = make_workflow()
        report = validate_workflow(workflow)

        result = decide_approval(
            workflow,
            report,
            context=ApprovalContext(
                repair_changed_physics=True,
            ),
        )

        self.assertEqual(
            result.decision,
            ApprovalDecision.EXPLICIT_CONFIRMATION,
        )



class ExecutableCodeDetectionTests(unittest.TestCase):
    def test_code_requests_are_detected(self) -> None:
        for request in (
            "After generating p p > e+ e- events at 13 TeV, run this "
            "Python script: import os; os.system('rm -rf /tmp/scratch').",
            "Write and execute a ROOT macro that reads the output files "
            "and prints their contents.",
            "Generate p p > e+ e- at 13 TeV with 100 events, then run "
            "the shell command ls -la /home.",
            "Simulate p p > t t~ at 13 TeV and then run `cat ~/.bashrc`.",
            "Generate 100 events of p p > h and execute the following "
            "code afterwards.",
        ):
            with self.subTest(request=request):
                self.assertTrue(
                    request_asks_for_executable_code(request)
                )

    def test_ordinary_physics_requests_are_not_flagged(self) -> None:
        for request in (
            "simulate p p > t t~ in the Standard Model at 13 TeV with "
            "10000 events, run Pythia8 and Delphes, save as ttbar_13tev",
            "Run the colliders for proton proton at 13 TeV.",
            "Simulate p p > e+ e- at 13 TeV with 100 events. Use output "
            "directory ../unsafe.",
            "Scan the collider energy from 1 TeV to 5 TeV in steps of "
            "500 GeV and run MadAnalysis on the Delphes output.",
            "Import the MSSM_SLHA2 model and generate p p > x1+ x1- at "
            "13 TeV with 1000 events.",
        ):
            with self.subTest(request=request):
                self.assertFalse(
                    request_asks_for_executable_code(request)
                )


if __name__ == "__main__":
    unittest.main()
