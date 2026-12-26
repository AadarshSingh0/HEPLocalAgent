"""Tests for the optional Ollama thinking switch."""

import os
import unittest
from unittest import mock

from hep_agent.models.ollama import OllamaClient


class OllamaThinkTests(unittest.TestCase):
    def test_default_sends_no_think_field(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HEP_AGENT_OLLAMA_THINK", None)
            self.assertIsNone(OllamaClient("http://x:1").think)

    def test_false_disables_thinking(self) -> None:
        with mock.patch.dict(os.environ, {"HEP_AGENT_OLLAMA_THINK": "false"}):
            self.assertIs(OllamaClient("http://x:1").think, False)

    def test_true_enables_thinking(self) -> None:
        with mock.patch.dict(os.environ, {"HEP_AGENT_OLLAMA_THINK": "on"}):
            self.assertIs(OllamaClient("http://x:1").think, True)


if __name__ == "__main__":
    unittest.main()
