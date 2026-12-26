# Conversational-set results

- `agent/20261225T061119Z/`: live B/C run under release 1.1.1 (four
  models, 80 cases). Under 1.1.1 the semantic route could not pass any
  case (see `../README.md`). `cases/*/*/initial_raw_response.json` hold
  the recorded first responses.
- `replay_v1_1_2/`: B and C re-derived from those first responses under
  release 1.1.2 with `../replay_first_responses.py`. 71/80 pass after
  normalization in both B and C, 33/80 without normalization.
- `native/20261225T063346Z/`: condition A (direct native generation). 49
  usable responses, 0 passes. 31 cases were infrastructure-unavailable.
  The raw model outputs are archived separately.
- `condition_d/`: condition D (no model), 0/20.

The private Ollama host, scratch paths and home paths are replaced by
placeholders in these copies.
