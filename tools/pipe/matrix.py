"""Cross product: {placing} x {routing} x {kernel}.

    .venv/bin/python tools/pipe/matrix.py --kernels array_add mac --placers astar sa ilp

One row per cell, and one ``native`` row per kernel that replays the mapper's own
recorded solution (the reference: a mapping the tool produced and believes in).
Every cell goes through the same evaluator, so numbers are comparable.
"""

import argparse
import csv
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

from pipe.problem import Problem                       # noqa: E402
from pipe import placing, routing                      # noqa: E402
from sol import adapt, schema                          # noqa: E402
from sol.evaluate import evaluate                      # noqa: E402

FIELDS = ["kernel", "placing", "routing", "freedom", "ii", "matches",
          "mismatches", "stage", "wall", "error"]


def _row(kernel, placer, router, sol=None, rep=None, stage="", error="", wall=0.0):
    return {
        "kernel": kernel, "placing": placer, "routing": router,
        "freedom": sol.freedom if sol is not None else "-",
        "ii": (rep.data.get("ii_used") if rep is not None
               else (sol.ii if sol is not None else None)),
        "matches": (rep.data.get("matches") if rep is not None else None),
        "mismatches": (rep.data.get("mismatches") if rep is not None else None),
        "stage": (rep.data.get("stage") if rep is not None else stage),
        "wall": round(wall, 1),
        "error": (error or (rep.data.get("error") if rep is not None else "") or "")[:120],
    }


def cell(prob, placer, router, args):
    """place -> route -> evaluate, with every failure turned into a row."""
    t0 = time.time()
    try:
        sol = placing.PLACERS[placer](
            prob, ii=args.ii, timeout=args.place_timeout,
            time_limit=args.solve_time)
    except Exception as exc:                        # noqa: BLE001 - reported, not raised
        return _row(prob.kernel, placer, router, stage="placement",
                    error="%s: %s" % (type(exc).__name__, exc),
                    wall=time.time() - t0)
    try:
        routed = routing.ROUTERS[router](
            prob, sol, time_limit=args.solve_time, slack=args.slack,
            max_wrap=args.max_wrap, allow_long=args.allow_long)
        if routed is not None:
            sol = routed
        sol.validate()
    except Exception as exc:                        # noqa: BLE001
        return _row(prob.kernel, placer, router, sol=sol, stage="route",
                    error="%s: %s" % (type(exc).__name__, exc),
                    wall=time.time() - t0)
    try:
        rep = evaluate(sol, prob.dir, args.binaries, mem=prob.mem,
                       timeout_map=args.timeout_map, timeout_sim=args.timeout_sim,
                       label=prob.kernel)
    except Exception as exc:                        # noqa: BLE001
        return _row(prob.kernel, placer, router, sol=sol, stage="evaluate",
                    error="%s: %s" % (type(exc).__name__, exc),
                    wall=time.time() - t0)
    return _row(prob.kernel, placer, router, sol=sol, rep=rep, wall=time.time() - t0)


def native(prob, args):
    """Replay the mapper's own solution through --port-path (the reference)."""
    t0 = time.time()
    try:
        sol, _log = adapt.from_baseline(prob.dir)
        rep = evaluate(sol, prob.dir, args.binaries, mem=prob.mem,
                       timeout_map=args.timeout_map, timeout_sim=args.timeout_sim,
                       label=prob.kernel)
    except Exception as exc:                        # noqa: BLE001
        return _row(prob.kernel, "mapper", "own", stage="native",
                    error="%s: %s" % (type(exc).__name__, exc),
                    wall=time.time() - t0)
    return _row(prob.kernel, "mapper", "own", sol=sol, rep=rep,
                wall=time.time() - t0)


def fmt(row):
    ii = row["ii"] if row["ii"] is not None else "-"
    mm = ("%s/%s" % (row["matches"], row["mismatches"])
          if row["matches"] is not None else "-")
    verdict = "PASS" if (row["stage"] == "done"
                         and row["mismatches"] in (0, "0")) else "FAIL"
    return "%-11s %-9s %-9s %-2s II=%-3s %-11s %-4s %5.1fs %s" % (
        row["kernel"], row["placing"], row["routing"], row["freedom"], ii,
        mm, verdict, row["wall"], (row["error"] or "")[:60])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kernels", nargs="+", required=True,
                    help="short names under out/, e.g. array_add mac")
    ap.add_argument("--placers", nargs="+", default=["astar", "sa", "ilp"])
    ap.add_argument("--routers", nargs="+", default=["delegate", "mrrg"])
    ap.add_argument("--ii", type=int, default=0, help="0 = let the placer decide")
    ap.add_argument("--solve-time", type=float, default=60.0)
    ap.add_argument("--place-timeout", type=float, default=300.0)
    ap.add_argument("--timeout-map", type=float, default=240.0)
    ap.add_argument("--timeout-sim", type=float, default=120.0)
    ap.add_argument("--slack", type=int, default=1)
    ap.add_argument("--max-wrap", type=int, default=2)
    ap.add_argument("--allow-long", action="store_true")
    ap.add_argument("--plugins", nargs="+", default=[], help="extra --pins_mode 7 arm? (unused)")
    ap.add_argument("--binaries", default=os.path.join(ROOT, "out"))
    ap.add_argument("--out", default="", help="write matrix.csv + matrix.json here")
    ap.add_argument("--no-native", action="store_true")
    args = ap.parse_args(argv)

    rows = []
    for k in args.kernels:
        try:
            prob = Problem(os.path.join(args.binaries, k))
        except Exception as exc:                    # noqa: BLE001
            print("setup %-11s %s" % (k, exc), flush=True)
            continue
        print("=== %s (%d nodes, %dx%d)" % (k, len(prob.nodes), prob.xdim, prob.ydim),
              flush=True)
        if not args.no_native:
            row = native(prob, args)
            rows.append(row)
            print("  " + fmt(row), flush=True)
        for p in args.placers:
            for r in args.routers:
                row = cell(prob, p, r, args)
                rows.append(row)
                print("  " + fmt(row), flush=True)

    if args.out:
        os.makedirs(args.out, exist_ok=True)
        with open(os.path.join(args.out, "matrix.csv"), "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(rows)
        with open(os.path.join(args.out, "matrix.json"), "w") as fh:
            json.dump(rows, fh, indent=1)

    ok = [r for r in rows if r["stage"] == "done" and r["mismatches"] in (0, "0")]
    print("\nsummary: %d cell(s), %d PASS" % (len(rows), len(ok)), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
