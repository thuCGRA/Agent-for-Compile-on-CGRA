"""famou (Baidu Famou 2.0) evaluator for evo2.

The contract: ``evaluate(path_user_py) -> dict`` with `combined_score` (higher is
better) and `validity` in {0, 1}.  Everything else becomes a reported metric.

What is frozen here, and why it is the whole point of this branch: a candidate's
score is produced by running the *real* route-and-simulate backend on its
placement.  No static model of routability.  The first evo attempt let a
hand-written router stand in for the mapper; it called 8 of 11 unroutable
placements routable and the search happily climbed to 0.84 on placements that
produced no bitstream at all.

`validity` is kept at 0/1 as the contract asks.  The graded signal lives in
`combined_score` (0.4 for "correct but slower than PathFinder" upward), so a
candidate that fixes one kernel is rewarded even while others still fail.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from evo2 import harness, split      # noqa: E402


def evaluate(path_user_py, gpu_ids=None):
    kernels = split.kernels("fit")
    det = float(os.environ.get("EVO2_DET", split.DET_FIT))
    ntr = int(os.environ.get("EVO2_NTR", split.NTR))
    try:
        rep = harness.evaluate(path_user_py, kernels=kernels, det=det, ntr=ntr,
                               verbose=True)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        return {"combined_score": 0.0, "validity": 0.0,
                "error_info": "%s: %s" % (type(exc).__name__, exc)}

    failed = [r["kernel"] for r in rep["kernels"] if not r.get("ok")]
    out = {
        "combined_score": round(float(rep["combined_score"]), 6),
        # famou documents validity as 0.0-1.0 and uses it to break ties, so
        # hand it the graded ratio instead of a flag.
        "validity": round(float(rep["validity"]), 4),
        "kernels_ok": rep["metrics"]["kernels_ok"],
        "kernels_at_bound": rep["metrics"]["kernels_at_bound"],
        "ii_sum": rep["metrics"]["ii_sum"],
        "eval_seconds": rep["seconds"],
        "failed_kernels": ",".join(failed) if failed else "-",
    }
    return out


if __name__ == "__main__":
    prog = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "init.py")
    print(evaluate(prog))


# Nothing to pip install: the backend runs out of ~/acc-thu/.venv and every path
# this evaluator touches is local.  Declaring it explicitly stops famou from
# guessing the evaluator's own module name as a PyPI dependency.
evaluate.required_packages = []
