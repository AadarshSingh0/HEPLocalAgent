# Cross-section validation against independent MadGraph scripts

Agent runs (planner profile `qwen_primary`, Qwen3-Coder-Next) are compared
with command scripts written independently by a separate AI assistant
(see `HANDWRITTEN_SCRIPTS_README.md`), run unchanged with different seeds.
All runs: MadGraph5_aMC@NLO 3.5.13, leading order, NNPDF2.3 LO
(lhaid 230000), default scale and cuts, m_t = 173 GeV.

- `comparison_fixed_energy.csv`: Drell-Yan and top pair at 13 TeV,
  10 000 events, agent seeds 101/102 against independent seeds 201/202.
- `comparison_scan.csv`: top pair from 7 to 14 TeV, 2000 events per point.
- `part_a_agent_requests_and_approvals.csv`: exact wordings, plans shown at
  approval and the decision typed. With the exact wording the agent planned
  a Pythia8 shower, which was declined at approval. The runs were repeated
  with "MadGraph only, no shower."
- `scan_agent/exact_request_refused.txt`: the web interface asking for the
  incoming particles before planning the scan.
- `fixed_energy_agent/`, `scan_agent/`, `fixed_energy_handwritten/`,
  `scan_handwritten/`, `mssm_sps1a/`: commands, cards and session logs.

The Ollama host and local paths are replaced by placeholders.
