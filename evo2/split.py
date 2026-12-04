"""Which kernels a candidate is scored on, and which it never sees.

The split is fixed and committed: `fit` is what every candidate is evaluated on,
`holdout` is measured by us at the end of a run and is never copied into a
candidate's sandbox.  Both lists cover all 22 C cases that produce a DFG, so no
kernel is silently dropped.

Layer by size and by how much II room there is (the columns are the archived
grid run, exp/2026-12-03-place-route-grid):

    fit   = 11 cases PathFinder already maps at its structural lower bound
          + 3 cases with II headroom (gemm_w1, microspeech_1, mac2)
    hold   = the five cases >= 49 nodes, plus mults1 (36 nodes, bound 6) and
            conv2d_3x3 (70 nodes, II 5 -> 6)
"""

FIT = ("trmm", "sum", "array_add", "fir", "conv2", "mac", "hpcg", "array_cond",
       "conv3", "mults2", "conv2d_2x2", "gemm_w1", "microspeech_1", "mac2")

HOLDOUT = ("mults1", "conv2d_3x3", "gemm", "microspeech_2", "microspeech_3",
           "microspeech_4", "gemm_w2", "gemm_w3")

# Traces simulated per kernel.  One broken bitstream fails every trace alike, and
# 40 is enough to see 502 mismatches on microspeech_4; capping keeps an
# evaluation inside a minute (trmm ships 992 traces, microspeech 2688).
NTR = 40

# Deterministic-time budget handed to one solve, per kernel.  Calibrated from
# the archived first-solution times (6-16 s for <=26 nodes, 15-29 s for 28-39,
# 28-75 s for the rest) -- a full stop well before the 900 s the grid run used.
DET_FIT = 40.0
DET_HOLDOUT = 90.0

# Wall clock cap = this * the deterministic budget.  calibrate.py measures the
# real ratio on this machine and writes it to evo2/calibration.json; this is the
# conservative fallback.
WALL_SCALE = 3.0
CONC = 14                   # one subprocess per kernel, single-threaded CP-SAT


def kernels(which="fit"):
    if which == "fit":
        return list(FIT)
    if which == "holdout":
        return list(HOLDOUT)
    if which == "all":
        return list(FIT) + list(HOLDOUT)
    raise ValueError("unknown split %r" % (which,))


def budget(which="fit"):
    return DET_FIT if which == "fit" else DET_HOLDOUT
