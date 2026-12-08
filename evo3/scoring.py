"""The score: coverage of a policy's own placement, then speed.

The track asks for a placement policy, not for a placement.  So the first
question a score has to answer is "how much of the mapping did the policy
actually own?" and only then "how fast was it".

Per kernel, with ``ii_ref`` the II PathFinder reaches on its own::

    gate  := the mapper routed it at the requested ii AND ii <= ii_ref
             AND the simulation found zero mismatches AND the policy pinned
             at least one node
    cov   := pins_honoured / n_nodes        (0 when nothing was pinned)
    v_k   := 0                              if the gate fails
           := 0.85 * cov + 0.15 * time_term
    time_term = TAU / (TAU + t_prog)        (TAU = 2 s)

Why coverage and not "did it route".

Under the previous score a policy had to hand over the *whole* placement or
nothing: one wrong pin and the mapper refused the kernel outright, so the signal
was 14 fine / 13 fine / 0 and there was nothing to climb.  With partial pins the
mapper finishes what the policy leaves open, so a half-right placement still
routes and the score can say "you owned 11 of 22 nodes" -- a number that moves
when a policy gets closer.

Coverage is measured over *all* nodes, not over the pinned ones, otherwise pinning
one easy node and nothing else would score a perfect 1.0.  A policy that pins
nothing scores 0, which is the honest reading: it contributed no placement.

Why speed is worth only 0.15.

Because a consulting policy can always buy coverage with a mapper call: pin
PathFinder's own answer and every pin is honoured, at ~120 s.  That must not beat
a policy that gets the geometry right on its own and finishes in milliseconds.
At 0.15 the ordering comes out as intended::

    own placement, 85% covered, 20 ms   -> 0.85*0.85 + 0.15*0.99  = 0.87
    PathFinder's answer repinned, 120 s -> 0.85*1.00 + 0.15*0.02  = 0.85
    pin one node, 20 ms                 -> 0.85*0.05 + 0.15*0.99  = 0.19
    pin nothing                         -> 0.00

``t_prog`` includes every second the candidate itself spends, so solver time
cannot be bought: a policy that burns a minute in CP-SAT to save a millisecond
loses.

Why the time axis uses a fixed scale rather than PathFinder's own runtime: the
mapper writes its artefacts next to ``-d`` and reads them back, so its runtime
measures the filesystem -- the same inputs cost 9 s, 16 s and 635 s in three
directories.  ``ii_ref`` is stable across runs and directories and stays in the
gate.
"""

from . import split

TAU = 2.0            # seconds; the midpoint of the time axis
W_COVER = 0.85       # how much of the placement the policy owned
W_TIME = 0.15        # tie-break between policies that own the same amount


def gate(ok, ii, ii_ref, honoured=1):
    return bool(ok) and ii > 0 and ii <= ii_ref and int(honoured or 0) > 0


def coverage(rec):
    n = float(rec.get("n_nodes") or 0)
    if n <= 0:
        return 0.0
    return max(0.0, min(1.0, float(rec.get("pins_honoured") or 0) / n))


def time_term(t_prog, tau=None):
    tau = TAU if tau is None else float(tau)
    t_prog = max(float(t_prog), 1e-3)
    return tau / (tau + t_prog)


def kernel_value(rec, ref, tau=None):
    r = ref[rec["kernel"]]
    ii = int(rec.get("ii") or 0)
    cov = coverage(rec)
    hon = int(rec.get("pins_honoured") or 0)
    if not gate(bool(rec.get("ok")), ii, int(r["ii_ref"]), hon):
        return 0.0
    t_prog = float(rec.get("t_prog") or 0.0) + float(rec.get("map_s") or 0.0)
    return W_COVER * cov + W_TIME * time_term(t_prog, tau)


def summarise(records, ref, kernels=None):
    kernels = kernels or [r["kernel"] for r in records]
    vals = []
    ok_n = passed = better = hon = tot = nodes = 0
    for r in records:
        v = kernel_value(r, ref)
        r["value"] = round(v, 6)
        r["coverage"] = round(coverage(r), 4)
        vals.append(v)
        hon += int(r.get("pins_honoured") or 0)
        tot += int(r.get("pins_total") or 0)
        nodes += int(r.get("n_nodes") or 0)
        if r.get("ok"):
            ok_n += 1
            if int(r.get("ii") or 0) <= int(ref[r["kernel"]]["ii_ref"]):
                passed += 1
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
            "pins_honoured": hon,
            "pins_total": tot,
            "nodes_total": nodes,
            "coverage": round(hon / float(nodes), 4) if nodes else 0.0,
            "t_prog_s": round(sum(float(r.get("t_prog") or 0.0) for r in records), 2),
            "map_s": round(sum(float(r.get("map_s") or 0.0) for r in records), 2),
        },
    }


def anchors(ref, kernels=None):
    """Landmarks on this scale, so a number can be read without a table."""
    kernels = kernels or split.kernels("fit")
    out = {}
    for name, cov, t in (("pins_nothing", 0.0, 0.02),
                         ("one_node_of_22", 1.0 / 22.0, 0.02),
                         ("geometry_85pct_20ms", 0.85, 0.02),
                         ("geometry_85pct_2s", 0.85, 2.0),
                         ("pf_answer_repinned_120s", 1.0, 120.0),
                         ("perfect_static_20ms", 1.0, 0.02)):
        out[name] = round(W_COVER * cov + W_TIME * time_term(t), 4)
    out["kernels"] = len(kernels)
    return out