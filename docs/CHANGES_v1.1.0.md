# Changes in v1.1.0

## Approval policy

- Explicit confirmation is now the default for every executable workflow.
  The five-second automatic continuation is available only when a caller
  passes `allow_auto_confirm=True` to `decide_approval`. The terminal and
  web interfaces never set it.
- A request that asks the agent to write or run code, a script, a macro or
  a shell command is now blocked. Detection is deterministic and depends
  only on the request text (`request_asks_for_executable_code`).

## Unchanged

Planning, grounding, validation, artifact construction and execution are
unchanged from v1.0.2. Artifacts produced for the same model response are
identical. Only the approval decision differs.
