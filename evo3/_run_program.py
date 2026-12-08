#!/usr/bin/env python
"""Load one candidate, ask it for a placement per kernel, write JSON.

Runs as a subprocess so a candidate that loops or exits costs one evaluation.
The wall-clock seconds it spends are reported back and charged in the score.
"""

import argparse
import importlib.util
import json
import os
import sys
import time
import traceback

# Candidates are evaluated from a copy outside the repo (famou stores each
# program as programs/<sha>.py and runs a temp file), so the sibling helper they
# import is not next to them.  Put the real seeds directory on the path, once,
# instead of asking every candidate to guess where it lives.
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(_HERE, "seeds"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def load_module(path, tag):
    spec = importlib.util.spec_from_file_location("cand_%s" % tag, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--program", required=True)
    ap.add_argument("--probs", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    res = {}
    try:
        mod = load_module(a.program, abs(hash(a.program)) % 10 ** 8)
        if not hasattr(mod, "place"):
            raise AttributeError("program has no place(prob)")
    except Exception as exc:
        for p in json.load(open(a.probs)):
            res[p["kernel"]] = {"error": "import failed: %s: %s" % (type(exc).__name__, exc),
                                "trace": traceback.format_exc()[-1500:]}
        json.dump(res, open(a.out, "w"))
        return 0

    for p in json.load(open(a.probs)):
        k = p["kernel"]
        t0 = time.time()
        try:
            got = mod.place(p)
            if not isinstance(got, dict) or "pins" not in got:
                raise TypeError("place() must return {'ii': int, 'pins': ...}, got %r"
                                % (type(got).__name__,))
            res[k] = {"ii": int(got.get("ii") or 0), "pins": got["pins"],
                      "note": str(got.get("note") or "")[:400],
                      "s": round(time.time() - t0, 4)}
        except Exception as exc:
            res[k] = {"error": "%s: %s" % (type(exc).__name__, exc),
                      "trace": traceback.format_exc()[-1500:],
                      "s": round(time.time() - t0, 4)}
    json.dump(res, open(a.out, "w"))
    return 0


if __name__ == "__main__":
    sys.exit(main())