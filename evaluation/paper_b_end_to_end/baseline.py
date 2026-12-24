"""Planner-only baseline derivation (PRIMARY CONDITION 1).

DESIGN.md section E: the baseline measures the model's first proposal without
validator-guided rescue. Exactly one planning model response is used; the only
processing applied is deterministic representation-to-artifact compilation:

- full structured route:  ``parse_planner_content`` ->
  ``build_madgraph_workflow_artifact``
- thin semantic route:    ``parse_semantic_planner_output`` ->
  ``compile_semantic_process_workflow`` -> builder

No grounding corrections, no reconciliation, no validation, no repair, and no
second model call are applied. If the first response cannot be parsed or
compiled, the baseline is a failure - it is never rescued.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from hep_agent.builders import (
    MadGraphBuildError,
    build_madgraph_workflow_artifact,
)
from hep_agent.models import (
    ModelResponse,
    OllamaClient,
    PlannerError,
    parse_planner_content,
    plan_workflow,
)
from hep_agent.models.semantic_process import (
    SemanticPlanningError,
    compile_semantic_process_workflow,
    parse_semantic_planner_output,
    plan_semantic_process,
)
from hep_agent.orchestration.preexecution import (
    _should_use_semantic_process_planner,
)


@dataclass(frozen=True)
class BaselineResult:
    """Outcome of the planner-only derivation for one request."""

    route: str  # "full_structured" | "semantic"
    parse_success: bool
    compile_success: bool
    artifact_text: str | None = None
    workflow: dict[str, Any] | None = None
    parse_error: str | None = None
    compile_error: str | None = None

    @property
    def success(self) -> bool:
        return self.parse_success and self.compile_success


def determine_route(request: str) -> str:
    """Return the production route for a request.

    Mirrors ``run_preexecution_loop``: for any ``OllamaClient`` instance
    (which all evaluation clients subclass), the semantic route is chosen by
    ``_should_use_semantic_process_planner``; otherwise the full structured
    route is used.
    """

    if _should_use_semantic_process_planner(request):
        return "semantic"
    return "full_structured"


def record_first_planner_call(
    request: str,
    *,
    model: str,
    profile: Any,
    recording_client: OllamaClient,
) -> ModelResponse:
    """Make exactly the first model call the full agent would make.

    The returned ``ModelResponse`` is the identical response consumed by the
    baseline and replayed into the full agent (paired-sample requirement).
    """

    route = determine_route(request)

    try:
        if route == "semantic":
            result = plan_semantic_process(
                request,
                client=recording_client,
                model=model,
                timeout_seconds=profile.primary_timeout_seconds,
            )
        else:
            result = plan_workflow(
                request,
                client=recording_client,
                model=model,
                timeout_seconds=profile.primary_timeout_seconds,
            )
        return result.model_response

    except (PlannerError, SemanticPlanningError):
        # The planner call itself succeeded at the transport level, but the
        # response did not parse. The recording client has already stored the
        # raw response; return it verbatim so the BASELINE records the parse
        # failure honestly and the full agent replays the identical raw
        # response (its planner retry may then recover).
        if not recording_client.records:
            raise
        last = recording_client.records[-1]["response"]
        return ModelResponse(
            model=str(last.get("model") or model),
            content=str(last.get("content") or ""),
            total_duration_ns=last.get("total_duration_ns"),
            load_duration_ns=last.get("load_duration_ns"),
            prompt_eval_count=last.get("prompt_eval_count"),
            eval_count=last.get("eval_count"),
        )


def derive_baseline(
    request: str,
    first_response: ModelResponse,
    route: str | None = None,
) -> BaselineResult:
    """Derive the planner-only artifact from one recorded first response."""

    route = route or determine_route(request)

    if route == "semantic":
        return _derive_semantic_baseline(request, first_response)

    return _derive_full_baseline(first_response)


def _derive_full_baseline(
    first_response: ModelResponse,
) -> BaselineResult:
    try:
        workflow = parse_planner_content(first_response.content)
    except PlannerError as exc:
        return BaselineResult(
            route="full_structured",
            parse_success=False,
            compile_success=False,
            parse_error=f"{exc.failure_type.value}: {exc}",
        )

    try:
        artifact = build_madgraph_workflow_artifact(workflow)
    except MadGraphBuildError as exc:
        return BaselineResult(
            route="full_structured",
            parse_success=True,
            compile_success=False,
            workflow=workflow.model_dump(mode="json"),
            compile_error=f"builder_failure: {exc}",
        )

    return BaselineResult(
        route="full_structured",
        parse_success=True,
        compile_success=True,
        artifact_text=artifact.text,
        workflow=workflow.model_dump(mode="json"),
    )


def _derive_semantic_baseline(
    request: str,
    first_response: ModelResponse,
) -> BaselineResult:
    try:
        command, pythia8, delphes = parse_semantic_planner_output(
            first_response.content
        )
    except SemanticPlanningError as exc:
        return BaselineResult(
            route="semantic",
            parse_success=False,
            compile_success=False,
            parse_error=f"{exc.code}: {exc}",
        )

    try:
        workflow = compile_semantic_process_workflow(
            request,
            command,
            pythia8_hint=pythia8,
            delphes_hint=delphes,
        )
    except SemanticPlanningError as exc:
        return BaselineResult(
            route="semantic",
            parse_success=True,
            compile_success=False,
            compile_error=f"{exc.code}: {exc}",
        )

    try:
        artifact = build_madgraph_workflow_artifact(workflow)
    except MadGraphBuildError as exc:
        return BaselineResult(
            route="semantic",
            parse_success=True,
            compile_success=False,
            workflow=workflow.model_dump(mode="json"),
            compile_error=f"builder_failure: {exc}",
        )

    return BaselineResult(
        route="semantic",
        parse_success=True,
        compile_success=True,
        artifact_text=artifact.text,
        workflow=workflow.model_dump(mode="json"),
    )
