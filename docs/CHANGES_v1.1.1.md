# Changes in v1.1.1

## Collider-energy grounding

- Each stated energy now takes its meaning (total or per beam) from the
  words next to it, not from anywhere in the request. "13 TeV ... with
  6500 GeV per beam" is read as 13 TeV in total.
- A non-scan request that states incompatible collider energies (a total
  and a per-beam energy that disagree, or two different beam energies)
  now fails grounding with `conflicting_energy_statements` and is
  blocked. Previously the parser could combine the value of one
  statement with the meaning of the other.
- Energy values outside a collider-energy context, such as a particle
  mass, are no longer taken as the collider energy when a collider
  energy is also stated.

Across the 53 published evaluation requests, only the two challenge-set
energy contradictions change. `evaluation/approval_policy_replay/replay_v1_1_1.py`
replays the effect on the recorded rows.
