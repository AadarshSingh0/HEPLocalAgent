# Analyses added for the revised HEPLocalAgent paper

Both analyses use recorded data only. No model is called.

## condition_d/

The full HEPLocalAgent pipeline at release 1.0.2, with the planner
replaced by a deterministic proposal built from the request text by the
grounding parser (`extract_explicit_request_facts`). The rules and
defaults are stated in the script header. Scoring uses the same
HEPToolBench scorers at commit `509205c` and the same normalization as
conditions B and C.

    git checkout v1.0.2
    HEPTOOLBENCH_ROOT=/path/to/HEPToolBench@509205c PYTHONPATH=src:. \
        python evaluation/paper_b_revision/condition_d/run_condition_d.py OUT

Result on the 20 valid requests: 15/20 pass after normalization, 5/20
without. All five top-pair-workflow requests fail because the parser
does not read the random seed. On the 47 primary units, C passes 43 and
D 36 (19 and 12 unmodified). On the 61-unit panel, A, B, C and D pass
2, 8, 52 and 45. Every unit that C passes and D fails is a
top-pair-workflow case.

On the conversational set in `evaluation/paper_b_conversational/`, which
states every process in words, D passes 0 of 20.

## challenge_set_classification/

Classification of the 57 challenge-set cases that reached approval in
release 1.0.2, from their run records (`run_records/`). The criteria are
in the script header.

    python relabel_false_acceptances.py \
        ../../results/published/reviewer_extension/rows.csv \
        run_records false_acceptance_labels.csv
