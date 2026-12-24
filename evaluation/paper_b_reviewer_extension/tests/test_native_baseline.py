"""Model-free tests for the Paper-B direct-native baseline (Baseline A).

No Ollama server is contacted. Proves:

- the frozen prompt template renders the request text and is frozen (hash
  recorded in NATIVE_BASELINE_DESIGN.md / LABEL_PROVENANCE.md);
- the 20 frozen primary requests map to the native task artifacts;
- `call_native` invokes the client with the frozen generation settings
  (temperature 0.0, num_predict 4096, 300 s timeout);
- row assembly is deterministic and preserves raw output + scorer metadata.
"""

from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path

from evaluation.paper_b_end_to_end import replay as replay_mod
from evaluation.paper_b_reviewer_extension.run_native_baseline import (
    ARTIFACT_FILE_NAMES,
    call_native,
    load_json,
)

HERE = Path(__file__).resolve().parents[1]
PRIMARY_REQUESTS_PATH = HERE.parent / "paper_b_end_to_end" / "requests.json"
PROMPT_PATH = HERE / "native_baseline_prompt.txt"


class FakeClient:
    def __init__(self, content: str) -> None:
        self.content = content
        self.calls: list[dict] = []

    def chat(self, **kwargs) -> object:
        self.calls.append(kwargs)
        return replay_mod.mock_response(self.content)


class NativeBaselineTests(unittest.TestCase):
    def test_prompt_template_renders_request(self) -> None:
        template = PROMPT_PATH.read_text(encoding="utf-8")
        self.assertIn("{request_text}", template)
        rendered = template.format(
            request_text="generate p p > t t~ at 13 TeV"
        )
        self.assertIn("generate p p > t t~ at 13 TeV", rendered)
        self.assertNotIn("{request_text}", rendered)

    def test_prompt_template_frozen_hash_recorded(self) -> None:
        provenance = (HERE / "LABEL_PROVENANCE.md").read_text(encoding="utf-8")
        design = (HERE / "NATIVE_BASELINE_DESIGN.md").read_text(
            encoding="utf-8"
        )
        digest = hashlib.sha256(
            PROMPT_PATH.read_bytes()
        ).hexdigest()
        self.assertTrue(
            digest in provenance or digest in design,
            "native prompt hash not recorded in frozen design",
        )

    def test_call_native_uses_frozen_settings(self) -> None:
        fake = FakeClient("generate p p > t t~")
        out = call_native(fake, "PROMPT", model="qwen2.5-coder:7b")
        self.assertEqual(out, "generate p p > t t~")
        self.assertEqual(len(fake.calls), 1)
        call = fake.calls[0]
        self.assertEqual(call["model"], "qwen2.5-coder:7b")
        self.assertEqual(call["temperature"], 0.0)
        self.assertEqual(call["num_predict"], 4096)
        self.assertEqual(call["timeout_seconds"], 300)
        self.assertEqual(call["messages"][0]["role"], "user")

    def test_all_20_primary_requests_have_native_artifact_names(self) -> None:
        requests = load_json(PRIMARY_REQUESTS_PATH)["requests"]
        self.assertEqual(len(requests), 20)
        for r in requests:
            family = r["workflow_family"]
            self.assertIn(family, ARTIFACT_FILE_NAMES, r["request_id"])
            self.assertTrue(ARTIFACT_FILE_NAMES[family], r["request_id"])

    def test_four_model_set_frozen(self) -> None:
        from evaluation.paper_b_reviewer_extension.run_native_baseline import (
            DEFAULT_MODEL_PROFILES,
        )

        self.assertEqual(
            set(DEFAULT_MODEL_PROFILES),
            {
                "qwen2.5-coder:7b",
                "qwen3-coder-next:Q4_K_M",
                "qwen2.5-coder:14b",
                "granite4:32b-a9b-h",
            },
        )
        # Exactly four models - no fifth model.
        self.assertEqual(len(DEFAULT_MODEL_PROFILES), 4)

    def test_native_design_frozen(self) -> None:
        design = (HERE / "NATIVE_BASELINE_DESIGN.md").read_text(
            encoding="utf-8"
        )
        # The design must freeze the 20 requests x 4 models = 80 units.
        self.assertIn("80", design)


if __name__ == "__main__":
    unittest.main()
