"""famou entry point: one candidate file in, one score dict out.

Contract required by famou-v2: `evaluate(path_user_py)` must return
`combined_score` (float, higher is better) and `validity` (0..1).  Every number
here comes from PathFinder and hycube_simulator; a candidate can change the
placement policy and nothing else.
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
        return harness.evaluate_program(path_user_py)
    except Exception as exc:  # a broken candidate must not kill the rollout
        return {
            "combined_score": 0.0,
            "validity": 0.0,
            "error_info": "%s: %s" % (type(exc).__name__, exc),
            "traceback": traceback.format_exc()[-1500:],
        }


if __name__ == "__main__":
    import json
    print(json.dumps(evaluate(sys.argv[1]), indent=2, ensure_ascii=False))