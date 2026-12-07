"""The score: pass the gate first, then buy II, then buy time.

Per kernel, with ``ii_ref`` the II PathFinder reaches on its own and ``t_ref``
the seconds it spends placing and routing::

    gate  := routed at the requested ii AND ii <= ii_ref AND sim mismatches == 0
    v_k   := 0                                   if the gate fails
           := 0.5 * ii_term + 0.5 * time_term    otherwise
    ii_term   = 1.0 if ii < ii_ref else 0.5      (the gate forbids ii > ii_ref)
    time_term = 2 * t_ref / (t_ref + t_prog)     (equal 1.0, 3x faster 1.5, 3x slower 0.5)

Two things this fixes relative to evo2.  First, "correct but slower than
PathFinder" is no longer worth 0.4: this track exists to find the same
correctness faster, so a slow correct placement must not look like progress.
Second, the score cannot be bought with solver time, because ``t_prog`` includes
the seconds the program itself spent -- a program that burns a minute in CP-SAT
to shave a millisecond off the router loses.

Reproduction of PathFinder itself scores 0.75 by construction (ii == ii_ref,
t_prog == t_ref), so 0.75 is the number every candidate has to beat.
"""

from . import split

PASS_ONLY = 0.5          # ii_term when the placement is no better than PathFinder
EQUAL_TIME = 1.0         # time_term when t_prog == t_ref


def gate(ok, ii, ii_ref):
    return bool(ok) and ii > 0 and ii <= ii_ref


def ii_term(ii, ii_ref):
    return 1.0 if ii < ii_ref else PASS_ONLY


def time_term(t_prog, t_ref, floor=1e-3):
    t_ref = max(float(t_ref), floor)
    t_prog = max(float(t_prog), floor)
    return 2.0 * t_ref / (t_ref + t_prog)


def kernel_value(rec, ref, floor=1e-3):
    r = ref[rec["kernel"]]
    ii = int(rec.get("ii") or 0)
    if not gate(bool(rec.get("ok")), ii, int(r["ii_ref"])):
        return 0.0
    t_prog = float(rec.get("t_prog") or 0.0) + float(rec.get("map_s") or 0.0)
    return 0.5 * ii_term(ii, int(r["ii_ref"])) + 0.5 * time_term(t_prog, r["t_ref"], floor)


def summarise(records, ref, kernels=None):
    kernels = kernels or [r["kernel"] for r in records]
    vals = []
    ok_n = passed = better = 0
    for r in records:
        v = kernel_value(r, ref)
        r["value"] = round(v, 6)
        vals.append(v)
        if r.get("ok") and int(r.get("ii") or 0) <= int(ref[r["kernel"]]["ii_ref"]):
            passed += 1
        if r.get("ok"):
            ok_n += 1
            if int(r.get("ii") or 0) < int(ref[r["kernel"]]["ii_ref"]):
                better += 1
    n = len(vals) or 1
    return {
        "combined_score": round(sum(vals) / n, 6),
        "validity": round(passed / float(n), 4),
        "metrics": {
            "kernels": len(vals),
            "kernels_routed": ok_n,
            "kernels_passing_gate": passed,
            "kernels_ii_improved": better,
            "ii_sum": sum(int(r.get("ii") or 0) for r in records if r.get("ok")),
            "t_prog_s": round(sum(float(r.get("t_prog") or 0.0) for r in records), 2),
            "map_s": round(sum(float(r.get("map_s") or 0.0) for r in records), 2),
        },
    }


def anchors(ref, kernels=None):
    """What PathFinder itself scores, and the ceiling if every II dropped one."""
    kernels = kernels or split.kernels("fit")
    pf = 0.0
    for k in kernels:
        r = ref[k]
        pf += 0.5 * PASS_ONLY + 0.5 * EQUAL_TIME
    return {"pathfinder": pf / float(len(kernels))}