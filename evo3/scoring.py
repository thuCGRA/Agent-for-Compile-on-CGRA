"""The score: pass the gate first, then buy II, then buy time.

Per kernel, with ``ii_ref`` the II PathFinder reaches on its own::

    gate  := routed at the requested ii AND ii <= ii_ref AND sim mismatches == 0
    v_k   := 0                                   if the gate fails
           := 0.5 * ii_term + 0.5 * time_term    otherwise
    ii_term   = 1.0 if ii < ii_ref else 0.5
    time_term = TAU / (TAU + t_prog)             (0.2 s -> 0.91, 2 s -> 0.50, 16 s -> 0.11)

Why the time axis uses a fixed scale rather than PathFinder's own runtime.

The first version scored ``2 * t_ref / (t_ref + t_prog)`` with ``t_ref`` measured
from PathFinder.  That turned out to measure the filesystem: with the flags this
pipeline uses, the mapper writes its artefacts next to the ``-d`` argument and
picks them up again on the next invocation, so the same kernel costs 9 s in one
directory, 16 s in another and 635 s in a third -- the same inputs, the same
binary, three answers an order of magnitude apart.  A denominator like that makes
every candidate's score depend on how long PathFinder happened to take while
nobody was looking.

So the time axis is calibrated in absolute seconds, and PathFinder's runtime is
reported next to the score instead of inside it.  ``ii_ref`` stays: II is stable
across runs and directories, and it is the quality claim.

What this preserves from the original intent: "correct but slower than a static
heuristic" is still worth less than "correct and fast", and solver time cannot be
bought, because ``t_prog`` includes every second the program itself spends -- a
program that burns a minute in CP-SAT to shave a millisecond off the router
loses.  What it gives up: the score no longer says "faster than PathFinder"; the
results table says that, per kernel, with the caveat attached.
"""

from . import split

TAU = 2.0                # seconds; the midpoint of the time axis
PASS_ONLY = 0.5          # ii_term when the placement is no better than PathFinder


def gate(ok, ii, ii_ref):
    return bool(ok) and ii > 0 and ii <= ii_ref


def ii_term(ii, ii_ref):
    return 1.0 if ii < ii_ref else PASS_ONLY


def time_term(t_prog, tau=None):
    tau = TAU if tau is None else float(tau)
    t_prog = max(float(t_prog), 1e-3)
    return tau / (tau + t_prog)


def kernel_value(rec, ref, tau=None):
    r = ref[rec["kernel"]]
    ii = int(rec.get("ii") or 0)
    if not gate(bool(rec.get("ok")), ii, int(r["ii_ref"])):
        return 0.0
    t_prog = float(rec.get("t_prog") or 0.0) + float(rec.get("map_s") or 0.0)
    return 0.5 * ii_term(ii, int(r["ii_ref"])) + 0.5 * time_term(t_prog, tau)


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
    """Landmarks on the new scale, so a score can be read without a table."""
    kernels = kernels or split.kernels("fit")
    out = {}
    for name, t_prog in (("static_50ms", 0.05), ("static_200ms", 0.2),
                         ("static_1s", 1.0), ("consult_pf_16s", 16.0)):
        out[name] = round(0.5 * PASS_ONLY + 0.5 * time_term(t_prog), 4)
    out["ii_one_better_static"] = round(0.5 * 1.0 + 0.5 * time_term(0.2), 4)
    out["kernels"] = len(kernels)
    return out