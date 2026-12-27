# Hand-written MadGraph5_aMC@NLO scripts

These command scripts (Standard Model, leading order, parton level) were written by an AI agent (Claude) from general knowledge of the MadGraph5_aMC@NLO command syntax, following a list of required commands, seeds, energies and event counts supplied with the request. They were written without access to the other tool's scripts, cards, logs or results, and without looking at any example scripts on this machine. The behaviour of the launch questions was checked in the public MadGraph source code, tag v3.5.7 (`ControlSwitch` and `ask` in `extended_cmd.py`, `AskRun` in `madevent_interface.py`, and the default-card creation in `export_v4.py`); no other web documentation was consulted. The scripts were not run by the agent that wrote them.

Sources:

- https://raw.githubusercontent.com/mg5amcnlo/mg5amcnlo/v3.5.7/madgraph/interface/extended_cmd.py
- https://raw.githubusercontent.com/mg5amcnlo/mg5amcnlo/v3.5.7/madgraph/interface/madevent_interface.py
- https://raw.githubusercontent.com/mg5amcnlo/mg5amcnlo/v3.5.7/madgraph/iolibs/export_v4.py
- https://raw.githubusercontent.com/mg5amcnlo/mg5amcnlo/v3.5.7/madgraph/interface/launch_ext_program.py
- https://github.com/mg5amcnlo/mg5amcnlo/tree/v3.5.7/Template/LO/Cards (file names only)

Files:

- `README.md`
- `hand_ee_seed201.mg5`
- `hand_ee_seed202.mg5`
- `hand_tt_seed201.mg5`
- `hand_tt_seed202.mg5`
- `hand_ttscan_07tev.mg5`
- `hand_ttscan_08tev.mg5`
- `hand_ttscan_09tev.mg5`
- `hand_ttscan_10tev.mg5`
- `hand_ttscan_11tev.mg5`
- `hand_ttscan_12tev.mg5`
- `hand_ttscan_13tev.mg5`
- `hand_ttscan_14tev.mg5`

Each script writes to an output directory named after itself, relative to the directory where `mg5_aMC` is started. That directory should not already exist.
