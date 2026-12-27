# Changes in v1.1.4

- `six` is now a declared dependency in `pyproject.toml` and
  `requirements.txt`. A clean install could otherwise fail at import time,
  because no other dependency is guaranteed to bring it in.
- `evaluation/paper_b_revision/newer_model/` adds the Qwen3.5 27B runs
  (thinking disabled) under conditions A, B and C on both request sets,
  with `summarize.py`.
- `evaluation/paper_b_revision/physics_validation/` adds the comparison of
  agent cross sections with independently written MadGraph scripts.

Workflow construction, validation and approval are unchanged from
v1.1.3.
