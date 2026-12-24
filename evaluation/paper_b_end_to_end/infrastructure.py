"""Infrastructure-failure handling (frozen pre-analysis protocol clarification).

DESIGN.md section 5 (revision 1.2). The original DESIGN.md did **not**
explicitly specify the treatment of transport/server timeouts; this module
implements the frozen clarification:

A (model, request) unit becomes a valid semantic measurement only when a
usable first planner response is obtained. A transport/server/Ollama timeout
or equivalent infrastructure error occurring **before** any first planner
response is obtained is an ``infrastructure_invalid_attempt`` and NOT a
semantic planner failure. Such attempts:

- remain preserved verbatim (per-attempt raw files in the case dir plus the
  run-level ``infrastructure_attempts.jsonl`` attempt-level provenance);
- never enter the planner-only / full-agent correctness denominators;
- are eligible for retry with the EXACT SAME model, request, OLLAMA_HOST,
  300 s timeout, generation settings, profile, scorer, normalization, and
  frozen request set;
- at most 3 total first-call attempts per (model, request) - the original
  plus up to 2 additional infrastructure-only attempts;
- are retried ONLY when no usable first planner response was obtained because
  of a transport/server/Ollama timeout or equivalent infrastructure failure
  (``OllamaClientError``). Never because of: bad physics, scorer failure,
  parsing failure after a real response, validation blocks, or low quality -
  those remain genuine measured outcomes.

Once one usable first response is obtained, it is frozen and the normal
paired design applies (planner-only derived from it, replayed into the full
agent). If all 3 attempts fail, the unit is marked
``infrastructure_unavailable`` and is kept outside the primary semantic
denominator while being reported explicitly (secondary operational metric:
first-attempt completion rate).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from hep_agent.models import OllamaClientError

MAX_INFRASTRUCTURE_ATTEMPTS = 3

# Row classification values.
SEMANTIC = "semantic"
INFRASTRUCTURE_INVALID = "infrastructure_invalid"
INFRASTRUCTURE_UNAVAILABLE = "infrastructure_unavailable"
NO_FIRST_RESPONSE = "failed_no_first_response"


def is_infrastructure_error(exc: BaseException) -> bool:
    """True only for transport/server-level Ollama failures.

    ``OllamaClientError`` covers timeouts, connection errors, HTTP failures
    and invalid transport responses - i.e. no usable first response exists.
    Everything else (planner parse errors etc.) is NOT infrastructure.
    """

    return isinstance(exc, OllamaClientError)


def classify_row(row: dict[str, Any]) -> str:
    """Classify one canonical row.

    Returns one of:
    - ``semantic``: a usable first response was obtained and measured;
    - ``infrastructure_invalid``: no usable first response, transport-level
      failure (legacy rows committed before the retry policy; retryable);
    - ``infrastructure_unavailable``: all infrastructure attempts exhausted;
    - ``failed_no_first_response``: no usable first response for a
      non-infrastructure reason (not retryable, not a semantic measurement).
    """

    if row.get("row_kind") == INFRASTRUCTURE_UNAVAILABLE:
        return INFRASTRUCTURE_UNAVAILABLE
    if row.get("full_status") == "infrastructure_unavailable":
        return INFRASTRUCTURE_UNAVAILABLE
    if row.get("row_kind") == NO_FIRST_RESPONSE:
        return NO_FIRST_RESPONSE
    if (
        row.get("full_status") == "failed"
        and row.get("failure_category") == "model_infrastructure_failure"
        and row.get("llm_call_count", 0) == 0
    ):
        return INFRASTRUCTURE_INVALID
    return SEMANTIC


def semantic_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rows that are valid semantic measurements (usable first response)."""

    return [r for r in rows if classify_row(r) == SEMANTIC]


def row_key(row: dict[str, Any]) -> tuple[str, str]:
    return (str(row["model"]), str(row["request_id"]))


def load_attempts(path: str | Path | None) -> list[dict[str, Any]]:
    if not path:
        return []
    attempts_path = Path(path)
    if not attempts_path.is_file():
        return []
    records: list[dict[str, Any]] = []
    for line in attempts_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


def append_attempt(path: str | Path | None, record: dict[str, Any]) -> None:
    if not path:
        return
    attempts_path = Path(path)
    attempts_path.parent.mkdir(parents=True, exist_ok=True)
    with attempts_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")


def count_attempts(
    path: str | Path | None,
    model: str,
    request_id: str,
) -> int:
    """Number of first-call attempts already recorded for a unit."""

    return sum(
        1
        for record in load_attempts(path)
        if record.get("model") == model
        and record.get("request_id") == request_id
    )


def _utc_label() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def backfill_infrastructure_attempts(
    rows: list[dict[str, Any]],
    attempts_path: str | Path | None,
    *,
    case_root: str | Path | None = None,
) -> int:
    """Record attempt-1 entries for legacy infrastructure-invalid rows.

    Idempotent: a (model, request_id, attempt=1) record is appended only if
    no attempt record exists yet for that unit. The original row is embedded
    verbatim under ``preserved_row`` so no history is silently replaced. The
    error text is recovered from the case-dir ``initial_raw_response.json``
    when available (legacy rows do not carry ``first_call_error``).
    """

    existing = {
        (r.get("model"), r.get("request_id"))
        for r in load_attempts(attempts_path)
    }
    migrated = 0
    for row in rows:
        if classify_row(row) != INFRASTRUCTURE_INVALID:
            continue
        key = (row.get("model"), row.get("request_id"))
        if key in existing:
            continue
        error = None
        raw_path = row.get("initial_model_raw_path")
        if raw_path:
            try:
                raw_record = json.loads(
                    Path(raw_path).read_text(encoding="utf-8")
                )
                error = raw_record.get("first_call_error")
            except (OSError, ValueError):
                error = None
        if error is None:
            error = f"{row.get('failure_category')}: no usable first response"
        append_attempt(
            attempts_path,
            {
                "model": row.get("model"),
                "request_id": row.get("request_id"),
                "attempt": 1,
                "timestamp_utc": _utc_label(),
                "outcome": "timeout",
                "error": error,
                "raw_path": raw_path,
                "preserved_row": row,
                "case_root": str(case_root) if case_root else None,
            },
        )
        existing.add(key)
        migrated += 1
    return migrated
