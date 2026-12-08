"""Same fit/holdout partition as evo2, plus the budgets this track uses.

The partition is unchanged on purpose: evo2 and evo3 must be comparable, and a
different split would make the two tables incomparable.
"""

FIT = ("trmm", "sum", "array_add", "fir", "conv2", "mac", "hpcg", "array_cond",
       "conv3", "mults2", "conv2d_2x2", "gemm_w1", "microspeech_1", "mac2")

HOLDOUT = ("mults1", "conv2d_3x3", "gemm", "microspeech_2", "microspeech_3",
           "microspeech_4", "gemm_w2", "gemm_w3")

# Kernels this backend cannot be scored on, with the reason.  Excluded from both
# splits rather than silently scored zero: the gate fails for every policy on
# them, so keeping them would only dilute every candidate by the same amount.
UNAVAILABLE = {
    "microspeech_2": "PathFinder -m 0 fails to map in a clean directory (II 9, "
                     "'Map Failed'), while the other build placed it at II 9 in 248 s",
    "mults2": "PathFinder -m 0 needs 312 s in a clean directory, above MAP_TIMEOUT; "
              "the 4.8 s seen earlier came from leftover artefacts in the data dir",
    "gemm_w3": "routeInfo pins do not replay under --pins_mode 1, so the reference "
               "placement for it is not trustworthy",
}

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
        ks = list(FIT)
    elif which == "holdout":
        ks = list(HOLDOUT)
    elif which == "all":
        ks = list(FIT) + list(HOLDOUT)
    else:
        raise ValueError("unknown split %r" % (which,))
    return [k for k in ks if k not in UNAVAILABLE]


def place_timeout(which="fit"):
    return PLACE_TIMEOUT_FIT if which == "fit" else PLACE_TIMEOUT_HOLDOUT