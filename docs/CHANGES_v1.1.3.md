# Changes in v1.1.3

- `HEP_AGENT_OLLAMA_THINK=false` (or `true`) sets Ollama's `think` field
  on every chat request. Thinking-mode models such as Qwen3.5 can
  otherwise spend the whole token budget on hidden reasoning and return
  empty content. Unset, no `think` field is sent, as before.
- On the semantic route, the run record now lists the request as the
  source of an explicitly stated random seed and output name.
- `evaluation/paper_b_revision/statistics.py` computes the intervals
  reported in the revised paper.

Workflow construction, validation and approval are unchanged from
v1.1.2.
