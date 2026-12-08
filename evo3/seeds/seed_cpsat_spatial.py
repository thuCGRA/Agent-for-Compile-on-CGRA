"""Seed: CP-SAT decides where, this file decides when, cheaply.

The CP-SAT model is good at packing and connectivity and demonstrably bad at
agreeing with PathFinder about phases -- its full (x, y, t) answer was rejected
on most kernels.  Taking only its (x, y) is the cheapest way to keep its packing
power without inheriting its timing model.

The budget is deliberately small: the score charges for every second spent
inside the solver, and a placement the router refuses is worth nothing however
long the solver thought about it.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib  # noqa: E402


def _read_xy(path):
    out = {}
    with open(path) as fh:
        for line in fh:
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            f = [int(q) for q in line.split()]
            if len(f) >= 3:
                out[f[0]] = (f[1], f[2])
    return out


def _cpsat_spatial(prob, ii, seconds):
    import subprocess
    out = os.path.join(prob["workdir"], "cpsat_%d.txt" % ii)
    cmd = [prob["python"], prob["ilp_mapper"],
           "--dfg", prob["dfg"], "--arch", prob["arch"],
           "--ii", str(ii), "--max-ii", str(ii), "--spatial",
           "--det-time", "%.1f" % seconds, "--time-limit", "%.1f" % (seconds * 2.0),
           "-o", out]
    try:
        subprocess.run(cmd, capture_output=True, text=True, timeout=seconds * 2.5,
                       env=dict(os.environ, PYTHONHASHSEED="0", CP_SAT_THREADS="1"))
    except Exception:
        return None
    if not os.path.isfile(out):
        return None
    return _read_xy(out) or None


# ------------------------------------------------------------ EVOLVE-BLOCK-START

def place(prob):
    nodes = _lib.parse_dfg(prob["dfg"])
    arch = _lib.parse_arch(prob["arch"])
    bound = int(prob.get("incumbent_ii") or prob.get("bound") or 4)

    for ii in (bound, bound + 1):
        xy = _cpsat_spatial(prob, ii, 5.0)
        if not xy or len(xy) != len(nodes):
            continue
        t = _lib.propagate_t(nodes, xy, ii, arch)
        pins = {i: (xy[i][0], xy[i][1], int(t[i])) for i in xy}
        return {"ii": ii, "pins": pins, "note": "cpsat spatial ii%d" % ii}
    return {"ii": bound, "pins": {}, "note": "cpsat gave no spatial placement"}

# -------------------------------------------------------------- EVOLVE-BLOCK-END