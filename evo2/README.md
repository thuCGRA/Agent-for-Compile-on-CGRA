# evo2 — evolving the CP-SAT placement *policy*

Design notes, scores and the three reproducibility traps: `docs/17-evo2.md`.

    evo2/init.py         baseline policy (the only evolvable file)
    evo2/harness.py      build problem → run candidate → route → simulate → score
    evo2/evaluator.py    famou entry point (combined_score / validity)
    evo2/runner.py       frozen backend: mapper --pins_mode 7, then simulator
    evo2/reference.py    bound / ii_ref, anchors, --verify-bin
    evo2/fitness.py      the score and its self-check
    evo2/split.py        fit 14 / holdout 8, budgets
    evo2/distill.py      copy inputs out of runs/casefix/all22 (40 MB)
    evo2/calibrate.py    measure det ↔ wall

Prerequisites: `runs/casefix/{bin_up,bin_split}` (archived binaries, see §6 of the
doc) and `evo2/data` (`python -m evo2.distill`).  Then:

    bash evo2/run.sh --regen
    bash evo2/run.sh

A candidate is scored by running the real mapper and the real simulator on its
placement.  Nothing in this directory predicts routability; that is the whole
point of the directory.