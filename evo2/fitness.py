"""The score, and the two numbers it has to sit between.

One kernel contributes ``v_k`` in [0, 1]::

    not correct                           -> 0.0
    ii <= bound                           -> 1.0
    bound < ii <= ii_ref, d = ii_ref-bound -> 0.4 + 0.6 * (ii_ref - ii) / d
    ii > ii_ref                           -> 0.4 * ii_ref / ii

`bound` is the structural lower bound PathFinder prints (`max(ResMin, RecMin,
UserGiven)`); `ii_ref` is what PathFinder itself achieves on that kernel and
stays fixed forever, so beating it is worth something and falling behind it
costs something.  The 0.4 floor is deliberate: "correct but two cycles slower
than PathFinder" must not look like a failure, or the search spends its budget
buying correctness it already has.  That is what went wrong in the first evo
run, where a kernel that timed out and a kernel that mapped badly both scored 0.

`combined_score` is the plain mean over the kernels being measured, so every
kernel weighs the same no matter how big it is.
"""

from . import split

AT_BOUND = 1.0
ON_REF = 0.4


def core(ok, ii, bound, ii_ref):
    if not ok:
        return 0.0
    if ii <= bound:
        return AT_BOUND
    d = ii_ref - bound
    if d > 0 and ii <= ii_ref:
        return ON_REF + (AT_BOUND - ON_REF) * (ii_ref - ii) / float(d)
    if ii <= 0:
        return 0.0
    return ON_REF * ii_ref / float(ii)


def kernel_value(rec, reference):
    ref = reference[rec["kernel"]]
    return core(bool(rec.get("ok")), int(rec.get("ii") or 0),
                int(ref["bound"]), int(ref["ii_ref"]))


def summarise(records, reference):
    """records: dicts with kernel / ok / ii (ii = the II the mapper used)."""
    vals, ok_n, at_bound = [], 0, 0
    for r in records:
        r["value"] = kernel_value(r, reference)
        vals.append(r["value"])
        if r.get("ok"):
            ok_n += 1
            if int(r.get("ii") or 0) <= int(reference[r["kernel"]]["bound"]):
                at_bound += 1
    n = len(records) or 1
    return {
        "combined_score": sum(vals) / n,
        "validity": ok_n / float(n),
        "metrics": {
            "kernels": len(records),
            "kernels_ok": ok_n,
            "kernels_at_bound": at_bound,
            "ii_sum": sum(int(r.get("ii") or 0) for r in records if r.get("ok")),
            "map_s": round(sum(r.get("map_s") or 0.0 for r in records), 2),
            "sim_s": round(sum(r.get("sim_s") or 0.0 for r in records), 2),
        },
    }


def anchors(meta, kernels=None):
    """Recompute what the archived run scored, with this formula.

    `pf` is PathFinder's own placement routed by PathFinder: its II equals
    `ii_ref` by definition, so the number is arithmetic.  `cp_sat` replays the
    CP-SAT placer's outcomes from the same archive (the `CP-SAT+PF` column):
    passing kernels are scored at the II that column reports.
    """
    ref = meta["kernels"]
    kernels = kernels or split.kernels("fit")
    pf, cs = 0.0, 0.0
    for k in kernels:
        r = ref[k]
        pf += core(True, r["ii_ref"], r["bound"], r["ii_ref"])
        cs += core(r.get("cp_sat_result") == "PASS", r.get("cp_sat_ii") or 0,
                   r["bound"], r["ii_ref"])
    return {"pf": pf / float(len(kernels)), "cp_sat": cs / float(len(kernels))}


def selfcheck(meta, kernels=None, tol=1e-6):
    """The formula must reproduce the archived scores; the curve must be sane."""
    problems = []
    got = anchors(meta, kernels)
    for name in ("pf", "cp_sat"):
        want = meta.get("anchors", {}).get(name)
        if want is None:
            problems.append("reference.json has no archived %s anchor" % name)
        elif abs(got[name] - want) > tol:
            problems.append("%s anchor %.6f != archived %.6f" % (name, got[name], want))
    prev = None
    for ii in range(1, 24):
        v = core(True, ii, 4, 6)
        # the curve must be non-increasing in ii: bigger II never scores better
        if prev is not None and v > prev + 1e-12:
            problems.append("curve rises at ii=%d (%.4f > %.4f)" % (ii, v, prev))
        prev = v
    if core(False, 4, 4, 6) != 0.0:
        problems.append("an incorrect mapping scores non-zero")
    if core(True, 4, 4, 6) != 1.0:
        problems.append("II == bound does not score 1.0")
    return {"ok": not problems, "problems": problems, "recomputed": got,
            "archived": meta.get("anchors")}
