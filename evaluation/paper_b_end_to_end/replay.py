"""Evaluation-only recording/replay Ollama clients (paired-sample design).

DESIGN.md section F requires both conditions to consume the *identical*
first planner response. This module provides:

- ``chat_call_key``: a deterministic SHA-256 of one chat call's
  (model, messages, response_schema), used for transcript matching.
- ``RecordingClient``: subclasses ``OllamaClient`` (so production routing's
  ``isinstance(client, OllamaClient)`` check is preserved), delegates every
  call to a real/mock client and records the full request/response transcript
  to JSONL.
- ``ReplayClient``: subclasses ``OllamaClient``; its first chat call returns a
  supplied ``ModelResponse`` verbatim (the recorded first planner response),
  any calls matching an optional keyed transcript are replayed, and all other
  calls delegate to the wrapped client (repairs/fallback go to the real
  server during live runs).
- ``MockClient``: a scripted client for model-free tests; returns canned
  ``ModelResponse`` objects in call order.

No production planning behaviour is changed: these clients only wrap the
``chat`` transport.
"""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from hep_agent.models import (
    ModelResponse,
    OllamaClient,
)


def chat_call_key(
    model: str,
    messages: list[dict[str, str]],
    response_schema: dict[str, Any] | None = None,
) -> str:
    """Return a deterministic key for one chat call."""

    payload = json.dumps(
        {
            "model": model,
            "messages": messages,
            "response_schema": response_schema,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _response_record(
    response: ModelResponse,
) -> dict[str, Any]:
    return {
        "model": response.model,
        "content": response.content,
        "total_duration_ns": response.total_duration_ns,
        "load_duration_ns": response.load_duration_ns,
        "prompt_eval_count": response.prompt_eval_count,
        "eval_count": response.eval_count,
    }


def _response_from_record(record: dict[str, Any]) -> ModelResponse:
    return ModelResponse(
        model=record.get("model") or "",
        content=record.get("content") or "",
        total_duration_ns=record.get("total_duration_ns"),
        load_duration_ns=record.get("load_duration_ns"),
        prompt_eval_count=record.get("prompt_eval_count"),
        eval_count=record.get("eval_count"),
    )


class RecordingClient(OllamaClient):
    """Ollama client that records every chat call to a JSONL transcript."""

    def __init__(
        self,
        delegate: OllamaClient,
        log_path: str | Path | None = None,
    ) -> None:
        super().__init__(host=getattr(delegate, "host", None))
        self._delegate = delegate
        self._log_path = (
            Path(log_path) if log_path is not None else None
        )
        self.records: list[dict[str, Any]] = []

    def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        response_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
        num_predict: int = 2048,
        timeout_seconds: int = 180,
    ) -> ModelResponse:
        started = time.perf_counter()
        response = self._delegate.chat(
            model=model,
            messages=messages,
            response_schema=response_schema,
            temperature=temperature,
            num_predict=num_predict,
            timeout_seconds=timeout_seconds,
        )
        elapsed = time.perf_counter() - started

        record = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "wall_seconds": round(elapsed, 4),
            "key": chat_call_key(model, messages, response_schema),
            "model": model,
            "messages": messages,
            "response_schema": response_schema,
            "temperature": temperature,
            "num_predict": num_predict,
            "response": _response_record(response),
        }

        self.records.append(record)

        if self._log_path is not None:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            with self._log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")

        return response


class ReplayClient(OllamaClient):
    """Ollama client that replays the first call and optional transcript.

    The first chat call returns ``first_response`` verbatim - this is the
    paired-sample mechanism: the full agent consumes exactly the same first
    planner response the baseline was derived from. Calls whose key is in
    ``transcript`` are replayed; all other calls delegate to ``delegate``
    (the real server for live runs, a ``MockClient`` for model-free tests).
    """

    def __init__(
        self,
        delegate: OllamaClient,
        first_response: ModelResponse | None = None,
        transcript: dict[str, ModelResponse] | None = None,
    ) -> None:
        super().__init__(host=getattr(delegate, "host", None))
        self._delegate = delegate
        self._first_response = first_response
        self._transcript = transcript or {}
        self._first_consumed = False
        self.replayed_calls: list[str] = []
        self.delegated_calls: list[str] = []

    def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        response_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
        num_predict: int = 2048,
        timeout_seconds: int = 180,
    ) -> ModelResponse:
        key = chat_call_key(model, messages, response_schema)

        if not self._first_consumed and self._first_response is not None:
            self._first_consumed = True
            self.replayed_calls.append(key)
            return self._first_response

        if key in self._transcript:
            self.replayed_calls.append(key)
            return self._transcript[key]

        self.delegated_calls.append(key)
        return self._delegate.chat(
            model=model,
            messages=messages,
            response_schema=response_schema,
            temperature=temperature,
            num_predict=num_predict,
            timeout_seconds=timeout_seconds,
        )

    @property
    def first_was_replayed(self) -> bool:
        return self._first_consumed and bool(self.replayed_calls)


class MockClient(OllamaClient):
    """Scripted client for model-free tests.

    ``responses`` is a list of ``ModelResponse`` objects returned in call
    order. A trailing sentinel of ``None`` means "raise" - tests that need to
    assert no further call happened can supply fewer responses and expect an
    error, or simply let ``chat`` raise ``RuntimeError`` when exhausted.
    """

    def __init__(self, responses: list[ModelResponse | None]) -> None:
        super().__init__(host="http://mock.invalid")
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        response_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
        num_predict: int = 2048,
        timeout_seconds: int = 180,
    ) -> ModelResponse:
        self.calls.append(
            {
                "model": model,
                "first_system_prefix": (messages[0]["content"][:60]
                                       if messages else ""),
            }
        )

        if not self._responses:
            raise RuntimeError(
                "MockClient exhausted: no scripted response for a "
                "further chat call."
            )

        next_response = self._responses.pop(0)

        if next_response is None:
            raise RuntimeError(
                "MockClient reached its scripted end-of-calls marker."
            )

        return next_response


def mock_response(content: str, model: str = "mock") -> ModelResponse:
    """Build a ModelResponse with the given content."""

    return ModelResponse(
        model=model,
        content=content,
        total_duration_ns=1_000_000,
    )
