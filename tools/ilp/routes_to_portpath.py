"""mrrg_router routes.json -> absolute-cycle ``--port-path`` v2."""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))
from sol import portpath  # noqa: E402


def _collapse_single_pe(steps):
    """Backward-compatible public wrapper used by tools/pipe/routing.py."""
    return portpath.collapse_single_pe(steps)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("routes")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--ii", type=int, required=True,
                    help="modulo II; required to encode absolute cycles")
    args = ap.parse_args(argv)

    with open(args.routes) as fh:
        data = json.load(fh)
    routes = data.get("routes") or []

    lines = [portpath.HEADER.rstrip("\n")]
    worst = 0
    written = 0
    for r in routes:
        steps = r.get("path") or r.get("steps") or []
        if not steps:
            continue
        lines.append(portpath.format_edge(r["src"], r["dst"], steps,
                                          args.ii, collapse=True))
        written += 1
        worst = max(worst, r.get("regs", 0))

    with open(args.out, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print("port-path v2: %d edge(s), absolute cycles -> %s "
          "(worst edge %d register step(s))" % (written, args.out, worst))
    if worst > args.ii - 1:
        print("NOTE: an edge wraps one or more whole II periods; v2 records this "
              "explicitly instead of asking the emitter to reconstruct it",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
