#!/usr/bin/env python
"""Load one candidate program, ask it for a placement per kernel, write JSON.

Run as a subprocess by harness.py so a candidate that loops, exits or corrupts
its own globals costs one evaluation and not the run.  A candidate only ever
sees what is in the ``prob`` dict handed to ``place``.
"""

import argparse
import importlib.util
import json
import sys
import time
import traceback


def load_module(path):
    spec = importlib.util.spec_from_file_location("candidate_%d" % (abs(hash(path)) % 10 ** 8), path)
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
        mod = load_module(a.program)
        if not hasattr(mod, "place"):
            raise AttributeError("program has no place(prob)")
    except Exception as exc:
        for p in json.load(open(a.probs)):
            res[p["kernel"]] = {"error": "import failed: %s: %s"
                                % (type(exc).__name__, exc),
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
                      "s": round(time.time() - t0, 3)}
        except Exception as exc:
            res[k] = {"error": "%s: %s" % (type(exc).__name__, exc),
                      "trace": traceback.format_exc()[-1500:],
                      "s": round(time.time() - t0, 3)}
    json.dump(res, open(a.out, "w"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
