"""Record/replay client tests (DESIGN.md section F).

Proves that the evaluation-only clients:
- compute deterministic chat-call keys;
- record every delegated call (in-memory and JSONL);
- replay the FIRST call verbatim (byte-identical content) and delegate the
  rest - this is the paired-sample mechanism;
- support keyed transcript replay for scripted model-free runs.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from evaluation.paper_b_end_to_end.replay import (
    MockClient,
    RecordingClient,
    ReplayClient,
    chat_call_key,
    mock_response,
)

SYSTEM = "system prompt"
USER = "user request"


class RecordReplayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(__file__).resolve().parent / (
            "_record_replay_tmp"
        )
        self.tmp.mkdir(parents=True, exist_ok=True)
        # Fresh transcript file per test to keep assertions independent.
        self.transcript_log = self.tmp / (
            f"transcript_{id(self)}.jsonl"
        )
        if self.transcript_log.exists():
            self.transcript_log.unlink()

    def test_chat_call_key_deterministic(self) -> None:
        messages = [{"role": "system", "content": SYSTEM},
                    {"role": "user", "content": USER}]
        schema = {"type": "object"}

        first = chat_call_key("model-a", messages, schema)
        second = chat_call_key("model-a", messages, schema)
        self.assertEqual(first, second)

        different_model = chat_call_key("model-b", messages, schema)
        self.assertNotEqual(first, different_model)

        different_schema = chat_call_key(
            "model-a", messages, {"type": "array"}
        )
        self.assertNotEqual(first, different_schema)

    def test_recording_client_records_calls(self) -> None:
        delegate = MockClient(
            [mock_response("response-one"), mock_response("response-two")]
        )
        log_path = self.transcript_log
        recording = RecordingClient(delegate, log_path=log_path)

        messages = [{"role": "user", "content": USER}]
        first = recording.chat(model="m", messages=messages)
        second = recording.chat(model="m", messages=messages)

        self.assertEqual(first.content, "response-one")
        self.assertEqual(second.content, "response-two")
        self.assertEqual(len(recording.records), 2)

        lines = log_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        record = json.loads(lines[0])
        self.assertEqual(record["model"], "m")
        self.assertEqual(record["response"]["content"], "response-one")
        self.assertTrue(record["key"])

    def test_replay_client_replays_first_call_verbatim(self) -> None:
        recorded = mock_response("THE-IDENTICAL-FIRST-RESPONSE")
        delegate = MockClient([mock_response("repair-response")])
        replay = ReplayClient(delegate, first_response=recorded)

        messages = [{"role": "user", "content": USER}]

        first = replay.chat(model="m", messages=messages)
        self.assertEqual(first.content, "THE-IDENTICAL-FIRST-RESPONSE")
        self.assertTrue(replay.first_was_replayed)

        second = replay.chat(model="m", messages=messages)
        self.assertEqual(second.content, "repair-response")
        self.assertEqual(len(delegate.calls), 1)

    def test_replay_client_matches_transcript_keys(self) -> None:
        key = chat_call_key("m", [{"role": "user", "content": USER}])
        transcript = {key: mock_response("scripted-by-key")}
        delegate = MockClient([])
        replay = ReplayClient(delegate, transcript=transcript)

        response = replay.chat(
            model="m", messages=[{"role": "user", "content": USER}]
        )
        self.assertEqual(response.content, "scripted-by-key")

        different = chat_call_key(
            "m", [{"role": "user", "content": "other"}]
        )
        self.assertNotIn(different, transcript)

    def test_replay_client_first_then_keyed_transcript(self) -> None:
        recorded = mock_response("FIRST")
        key = chat_call_key("m", [{"role": "user", "content": USER}])
        transcript = {key: mock_response("KEYED")}
        delegate = MockClient([])

        replay = ReplayClient(
            delegate, first_response=recorded, transcript=transcript
        )

        messages = [{"role": "user", "content": USER}]
        first = replay.chat(model="m", messages=messages)
        self.assertEqual(first.content, "FIRST")

        second = replay.chat(model="m", messages=messages)
        self.assertEqual(second.content, "KEYED")

    def test_mock_client_exhaustion_raises(self) -> None:
        client = MockClient([mock_response("only-one")])
        client.chat(model="m", messages=[{"role": "user", "content": "x"}])
        with self.assertRaises(RuntimeError):
            client.chat(model="m", messages=[{"role": "user", "content": "x"}])


if __name__ == "__main__":
    unittest.main()
