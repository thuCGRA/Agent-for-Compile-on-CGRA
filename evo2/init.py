"""Baseline placer: CP-SAT at the structural bound, escalating II when it fails.

The evolved part is `place()`.  It may call the CP-SAT model however it likes --
which II to try, in what order, with how much budget, with which relaxation
ladder -- but it does not get to emit a bitstream or decide whether the result
works.  Phases are its to choose when it uses the full model; `--spatial` leaves
them to the router.

Only this file's EVOLVE-BLOCK is rewritten by the search.  Everything above it
is the contract, and nothing below it is judged differently.
"""

import os
import subprocess
import sys
import time

# ---------------------------------------------------------------- fixed part

MEM_OPS = ("LOAD", "STORE")


def _now():
    return time.time()


def _is_mem(op):
    op = (op or "").upper()
    return "LOAD" in op or "STORE" in op


def _read_pins(path):
    out = {}
    with open(path) as fh:
        for line in fh:
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            f = [int(q) for q in line.split()]
            if len(f) < 4:
                continue
            out[f[0]] = (f[1], f[2], f[3], f[4] if len(f) > 4 else None)
    return out


def _ilp_env():
    """Reproducibility knobs for the CP-SAT model.

    PYTHONHASHSEED is not cosmetic: with the default hash seed two runs of the
    same model return different equally-good placements, and a 61-hop answer
    once came back as 59 hops.  Fixed seed + fixed worker count +
    interleave_search is what makes `--det-time` mean anything.
    """
    env = dict(os.environ)
    env["PYTHONHASHSEED"] = "0"
    env.setdefault("CP_SAT_THREADS", "8")
    env.setdefault("CP_SAT_INTERLEAVE", "1")
    return env


def _run_ilp(prob, ii, det, wall, spatial=False, relax="auto"):
    """Ask the CP-SAT model for a placement at exactly `ii`.

    Returns (pins | None, note).  A `None` means infeasible or out of budget --
    the two are not distinguished on purpose: the policy's job is escalation,
    not diagnosis.
    """
    out = os.path.join(prob["workdir"], "pins_%d%s.txt" % (ii, "_s" if spatial else ""))
    cmd = [prob["python"], prob["ilp_mapper"],
           "--dfg", prob["dfg"], "--arch", prob["arch"],
           "--ii", str(ii), "--max-ii", str(ii),
           "--time-limit", "%.1f" % max(5.0, wall), "--det-time", "%.1f" % max(1.0, det),
           "--relax", relax, "-o", out]
    if spatial:
        cmd.append("--spatial")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=wall + 60, env=_ilp_env())
    except subprocess.TimeoutExpired:
        return None, "timeout"
    if not os.path.isfile(out):
        tail = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()
        return None, (tail[-1][:120] if tail else "no output")
    pins = _read_pins(out)
    if len(pins) != len(prob["nodes"]):
        return None, "partial placement (%d/%d)" % (len(pins), len(prob["nodes"]))
    return pins, "ok"


# ------------------------------------------------------------ EVOLVE-BLOCK-START

def place(prob):
    """All of the budget at the structural bound; escalate only when it fails.

    Measured on this machine (8 threads, interleave on, wall roughly equals det):
    trmm solves at det 30, gemm_w1 and microspeech_1 at 60, conv2d_2x2 not before
    90.  So the budget is spent once, where an answer is worth the most, and a
    second II is only tried when the first attempt left time on the clock.
    """
    bound = int(prob["bound"])
    det_total = float(prob["det_budget"])
    wall_total = float(prob["wall_budget"])
    started = _now()
    notes = []
    # The wall limit must never be the binding constraint: if it is, the answer
    # becomes a function of how busy the machine is (two runs of this baseline
    # disagreed on whether conv2d_2x2 was placeable).  det is the stop condition.
    pins, note = _run_ilp(prob, bound, det_total, wall_total * 0.95)
    notes.append("ii%d:%s" % (bound, note))
    if pins is not None:
        return {"ii": bound, "pins": pins, "note": " ".join(notes)}
    left = wall_total - (_now() - started)
    if left > 45.0:
        pins, note = _run_ilp(prob, bound + 1, max(20.0, det_total * 0.3), left - 10.0)
        notes.append("ii%d:%s" % (bound + 1, note))
        if pins is not None:
            return {"ii": bound + 1, "pins": pins, "note": " ".join(notes)}
    return {"ii": bound, "pins": {}, "note": " ".join(notes) + " (no placement)"}

# -------------------------------------------------------------- EVOLVE-BLOCK-END
