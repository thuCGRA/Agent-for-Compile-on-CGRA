"""Same fit/holdout partition as evo2, plus the budgets this track uses.

The partition is unchanged on purpose: evo2 and evo3 must be comparable, and a
different split would make the two tables incomparable.
"""

FIT = ("trmm", "sum", "array_add", "fir", "conv2", "mac", "hpcg", "array_cond",
       "conv3", "mults2", "conv2d_2x2", "gemm_w1", "microspeech_1", "mac2")

HOLDOUT = ("mults1", "conv2d_3x3", "gemm", "microspeech_2", "microspeech_3",
           "microspeech_4", "gemm_w2", "gemm_w3")

NTR = 40

# Seconds a candidate program may spend placing one kernel.  Unlike evo2 this is
# a plain wall-clock cap: there is no solver budget to make deterministic, and
# the score already charges for the time spent.
PLACE_TIMEOUT_FIT = 45.0
PLACE_TIMEOUT_HOLDOUT = 120.0
MAP_TIMEOUT = 120.0
SIM_TIMEOUT = 120.0
CONC = 1  # one kernel at a time: timing is part of the score, and
           # concurrent mapper runs on one box inflate it nonlinearly (mac2
           # measured 16 s alone, 636 s with four neighbours)


def kernels(which="fit"):
    if which == "fit":
        return list(FIT)
    if which == "holdout":
        return list(HOLDOUT)
    if which == "all":
        return list(FIT) + list(HOLDOUT)
    raise ValueError("unknown split %r" % (which,))


def place_timeout(which="fit"):
    return PLACE_TIMEOUT_FIT if which == "fit" else PLACE_TIMEOUT_HOLDOUT