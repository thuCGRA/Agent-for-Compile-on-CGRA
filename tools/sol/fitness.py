"""One ordering for every candidate, so that scores become comparable.

Lexicographic, smaller is better::

    (correctness, ii_used, lat, regs, hops, wall, errors)

* correctness first -- a placement the array executes wrongly is worth nothing
  no matter how elegant it is.  This is the one gate the project never relaxed
  (docs/01: ``mismatches == 0`` or it is not a solution).
* ``ii_used`` next -- the mapper's entire search is over II, and 4 -> 5 costs a
  quarter of the throughput.
* ``lat`` / ``regs`` / ``hops`` -- routing quality tie-breaks.
* ``wall`` last, because it is noisy and hardware-dependent.

Reports that carry ``ok: false`` sort behind every report that carries
``ok: true``; among the failures, "mapped but computed the wrong answer" beats
"the mapper refused it" because that one at least has a schedule to repair.
"""

FAIL_INFEASIBLE = 2
FAIL_MISMATCH = 1
FAIL_ERROR = 3


def _num(value, default=10 ** 9):
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def correctness(report):
    if report.get("ok"):
        return 0
    if report.get("stage") == "sim":
        return 1
    if report.get("stage") in ("done", "report"):
        return FAIL_MISMATCH
    if report.get("stage"):
        return FAIL_INFEASIBLE
    return FAIL_ERROR


def key(report):
    """-> tuple; use ``min`` over candidates."""
    return (correctness(report),
            _num(report.get("ii_used")),
            _num(report.get("lat")),
            _num(report.get("regs")),
            _num(report.get("hops")),
            _num(report.get("wall_total")),
            len(report.get("error") or ""))


def better(a, b):
    return key(a) < key(b)


def explain(report):
    if report.get("ok"):
        return "PASS II=%s lat=%s regs=%s hops=%s" % (
            report.get("ii_used"), report.get("lat"),
            report.get("regs"), report.get("hops"))
    return "FAIL stage=%s %s" % (report.get("stage") or "?",
                                 (report.get("error") or "").strip())[:120]
