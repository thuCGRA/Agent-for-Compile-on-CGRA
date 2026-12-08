"""Seed: hand the placement question to PathFinder itself, then replay it.

This is the literal starting point of the track -- "PathFinder native placement,
PathFinder as the router".  It cannot lose the baseline, because the placement
it returns is the one the baseline produced; the only thing it can cost is the
second mapper call that routes the replay, which is why it lands just under the
1.0-equivalent baseline score rather than on it.

Its job in the search is to define the floor and to be the fallback that a
mutant can keep for the kernels it has not learned to handle yet.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib  # noqa: E402

MAX_PIN_TRIES = 2


# ------------------------------------------------------------ EVOLVE-BLOCK-START

def place(prob):
    """Ask PathFinder for a placement and hand it straight back.

    `-i 0` lets the mapper pick its own starting II; that II is what the replay
    is keyed on, so a program that hard-codes a smaller II here gets a rejected
    replay rather than a free win.
    """
    ii, pins, log = _lib.call_mapper(prob, timeout=prob.get("place_timeout", 60))
    if not pins or not ii:
        return {"ii": prob.get("incumbent_ii") or prob.get("bound") or 4, "pins": {},
                "note": "pathfinder produced no placement"}
    return {"ii": ii, "pins": pins, "note": "pf-native (%d pins)" % len(pins)}

# -------------------------------------------------------------- EVOLVE-BLOCK-END