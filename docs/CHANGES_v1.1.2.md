# Changes in v1.1.2

## Semantic route

The thin semantic route now accepts the same requests as the full
structured route.

- An unstated event count takes the validated default of 10000 events,
  as on the full route, instead of blocking construction. The run record
  marks the value as a validated default.
- A random seed stated in the request ("random seed 42", "seed 7") is
  carried into the workflow. It was previously dropped.
- A plain output-directory name stated in the request ("Use HJ as the
  output directory", "output TTbar_P8_Delphes") is carried into the
  workflow. Paths and other unsafe names are ignored.

These gaps were found when the conversational request set, which routes
every request through the semantic route, scored zero in conditions B
and C under v1.1.1 even with a correct model answer.
`evaluation/paper_b_conversational/replay_first_responses.py` re-derives
B and C from the recorded first responses under this release.
