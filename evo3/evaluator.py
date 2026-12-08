"""famou entry point: one candidate file in, one score dict out.

Contract required by famou-v2: `evaluate(path_user_py)` must return
`combined_score` (float, higher is better) and `validity` (0..1).  Every number
here comes from PathFinder and hycube_simulator; a candidate can change the
placement policy and nothing else.

A candidate that raises still returns a dict, because famou aborts the rollout on
an exception -- but a *harness* fault must not be mistaken for a bad candidate,
so anything other than a candidate error propagates with its traceback attached.
"""

import os
import sys
import traceback

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from evo3 import harness  # noqa: E402


def evaluate(path_user_py, gpu_ids=None, **kwargs):
    try:
        rep = harness.evaluate(path_user_py, verbose=False)
    except Exception as exc:
        return {
            "combined_score": 0.0,
            "validity": 0.0,
            "error_info": "%s: %s" % (type(exc).__name__, exc),
            "traceback": traceback.format_exc()[-2000:],
        }
    if "combined_score" not in rep or "validity" not in rep:
        raise RuntimeError("harness returned an unexpected report: %s" % sorted(rep))
    rep.pop("kernels", None)  # famou keeps the metrics, not the per-kernel log
    return rep


if __name__ == "__main__":
    import json
    out = evaluate(sys.argv[1])
    print(json.dumps({k: v for k, v in out.items() if k != "traceback"},
                     indent=2, ensure_ascii=False)[:3000])