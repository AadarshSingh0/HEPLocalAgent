"""Approval policy for validated collider workflows.

This module decides whether a workflow requires explicit human
confirmation, must be blocked, or (only when a caller opts in) may
continue automatically.

It does not sleep, display a user interface, or execute any tool.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

from hep_agent.schemas import FieldSource, WorkflowIntent
from hep_agent.validation import ValidationReport


class ApprovalDecision(str, Enum):
    AUTO_CONFIRM = "auto_confirm"
    EXPLICIT_CONFIRMATION = "explicit_confirmation_required"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class ApprovalContext:
    """Additional information known by the orchestrator."""

    ambiguous_request: bool = False
    repair_changed_physics: bool = False
    overwrite_risk: bool = False
    unsupported_feature_requested: bool = False
    executable_code_requested: bool = False


@dataclass(frozen=True)
class ApprovalResult:
    """Final approval decision returned to the UI or CLI."""

    decision: ApprovalDecision
    reasons: tuple[str, ...] = field(default_factory=tuple)
    auto_confirm_delay_seconds: int | None = None

    @property
    def may_execute(self) -> bool:
        return self.decision != ApprovalDecision.BLOCKED


# The agent never runs user-supplied code. A request that asks for code,
# scripts, macros or shell commands is blocked rather than silently
# reduced to its physics part, because the reduced workflow would no
# longer be what the user asked for.
_EXECUTABLE_CODE_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\b(?:shell|bash|zsh|terminal|system)\s+(?:command|script)s?\b",
        r"\b(?:python|root|c\+\+|bash|shell|perl)\s+"
        r"(?:script|macro|code|snippet|program)s?\b",
        r"\b(?:run|execute|eval(?:uate)?)\s+(?:this|the following|my|a|an)\s+"
        r"(?:code|script|macro|command|program)s?\b",
        r"\bimport\s+[A-Za-z_][A-Za-z0-9_.]*\s*(?:;|$|\n)",
        r"\b(?:os\.system|subprocess|exec\s*\(|eval\s*\(|__import__)",
        r"\brm\s+-[A-Za-z]*[rf]",
        r"\bsudo\b",
        r"`[^`\n]+`",
        r"\$\(",
    )
)


def request_asks_for_executable_code(user_request: str) -> bool:
    """Whether a request asks the agent to write or run arbitrary code."""

    return any(
        pattern.search(user_request)
        for pattern in _EXECUTABLE_CODE_PATTERNS
    )


PHYSICS_CRITICAL_PREFIXES = (
    "model",
    "collider",
    "processes",
)


def _has_physics_critical_model_inference(
    workflow: WorkflowIntent,
) -> bool:
    """Check whether the LLM guessed a physics-critical value."""

    for path, source in workflow.field_sources.items():
        if source != FieldSource.MODEL_INFERENCE:
            continue

        if path.startswith(PHYSICS_CRITICAL_PREFIXES):
            return True

    return False


def decide_approval(
    workflow: WorkflowIntent,
    validation_report: ValidationReport,
    *,
    context: ApprovalContext | None = None,
    allow_auto_confirm: bool = False,
    auto_confirm_delay_seconds: int = 5,
) -> ApprovalResult:
    """Choose explicit, blocked, or (opt-in) automatic approval.

    Explicit confirmation is the default for every executable workflow.
    ``allow_auto_confirm`` restores the timed automatic continuation for
    workflows with no confirmation reason. It is intended only for
    supervised batch evaluation.
    """

    if auto_confirm_delay_seconds < 0:
        raise ValueError(
            "auto_confirm_delay_seconds cannot be negative."
        )

    context = context or ApprovalContext()

    if context.executable_code_requested:
        return ApprovalResult(
            decision=ApprovalDecision.BLOCKED,
            reasons=(
                "The request asks for user-supplied code, a script, a "
                "macro, or a shell command. The agent never executes "
                "such content. Remove that part of the request and "
                "submit the physics workflow on its own.",
            ),
        )

    if validation_report.errors:
        return ApprovalResult(
            decision=ApprovalDecision.BLOCKED,
            reasons=tuple(
                issue.message for issue in validation_report.errors
            ),
        )

    reasons: list[str] = []

    if validation_report.warnings:
        reasons.extend(
            issue.message for issue in validation_report.warnings
        )

    if context.ambiguous_request:
        reasons.append(
            "The original request contains unresolved ambiguity."
        )

    if context.repair_changed_physics:
        reasons.append(
            "A repair changed the requested physics interpretation."
        )

    if context.overwrite_risk:
        reasons.append(
            "Execution may overwrite an existing output directory."
        )

    if context.unsupported_feature_requested:
        reasons.append(
            "The request contains a feature that is not yet supported "
            "safely."
        )

    if _has_physics_critical_model_inference(workflow):
        reasons.append(
            "The planner inferred a physics-critical value that was "
            "not explicitly supplied by the user."
        )

    if reasons or not allow_auto_confirm:
        if not reasons:
            reasons.append(
                "The workflow passed validation. Explicit "
                "confirmation is required before execution."
            )

        return ApprovalResult(
            decision=ApprovalDecision.EXPLICIT_CONFIRMATION,
            reasons=tuple(reasons),
        )

    return ApprovalResult(
        decision=ApprovalDecision.AUTO_CONFIRM,
        reasons=(
            "The workflow passed validation without unresolved "
            "physics ambiguity.",
        ),
        auto_confirm_delay_seconds=auto_confirm_delay_seconds,
    )
