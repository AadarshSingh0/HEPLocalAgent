"""Run the frozen direct-native baseline (condition A) on the conversational set.

The baseline runner in ``paper_b_reviewer_extension`` reads its requests
from a fixed path. This wrapper points that path at
``paper_b_conversational/requests.json`` and otherwise runs the frozen
runner unchanged.
"""

from __future__ import annotations

import sys
from pathlib import Path

from evaluation.paper_b_reviewer_extension import run_native_baseline as native

native.PRIMARY_REQUESTS_PATH = Path(__file__).resolve().parent / "requests.json"

if __name__ == "__main__":
    raise SystemExit(native.main(sys.argv[1:]))
