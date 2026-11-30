"""End to end: problem -> placing -> routing -> one report.

    .venv/bin/python tools/pipe/run.py --kernel out/array_add --placer ilp --router mrrg --ii 4

Add ``--router delegate`` to let the mapper's A* route (and decide phase, if the
placement is L0).  ``--placer file --place <solution.json>`` takes a candidate
from anywhere else -- that is the door an evolutionary search uses.
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

from pipe.problem import Problem            # noqa: E402
from pipe import placing, routing           # noqa: E402
from sol import schema                      # noqa: E402
from sol.evaluate import evaluate           # noqa: E402

EXIT = {"done": 0, "placement": 1, "route": 1, "inject": 1, "sim": 2}

BANNER = "%-12s %-9s %-9s %-5s %-11s %-6s %s"


def one(problem, placer_name, router_name, place_args, route_args, binaries,
        out_dir, timeout_map, timeout_sim, quiet=False):
    sol = placing.PLACERS[placer_name](problem, **place_args)
    routed = routing.ROUTERS[router_name](problem, sol, **route_args)
    if routed is not None:
        sol = routed               # ``delegate`` returns None: keep the placement's freedom
    sol.validate()

    rep = evaluate(sol, problem.dir, binaries, mem=problem.mem,
                   timeout_map=timeout_map, timeout_sim=timeout_sim,
                   label=problem.kernel)
    code = EXIT.get(rep.data["stage"], 3) if not rep.data["ok"] else 0
    rep.close(code)

    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        sol.save(os.path.join(out_dir, "solution.json"))
        with open(os.path.join(out_dir, "report.json"), "w") as fh:
            json.dump(rep.data, fh, indent=1, ensure_ascii=False)

    if not quiet:
        print(BANNER % (
            problem.kernel, placer_name, router_name,
            sol.freedom + "/" + str(rep.data["ii_used"]),
            "%s/%s" % (rep.data["matches"], rep.data["mismatches"]),
            "PASS" if rep.data["ok"] else "FAIL",
            (rep.data["error"] or "").replace("\n", " ")[:90]))
    return code, rep


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kernel", required=True, help="a directory such as out/array_add")
    ap.add_argument("--placer", default="baseline", choices=sorted(placing.PLACERS))
    ap.add_argument("--router", default="delegate", choices=sorted(routing.ROUTERS))
    ap.add_argument("--ii", type=int, default=0, help="0 = let the stage decide")
    ap.add_argument("--spatial", action="store_true", help="placer drops the phase column")
    ap.add_argument("--place", default="", help="with --placer file: a solution.json")
    ap.add_argument("--time-limit", type=float, default=60.0, help="per solver call")
    ap.add_argument("--slack", type=int, default=1, help="routing slack")
    ap.add_argument("--max-wrap", type=int, default=2, help="whole periods a value may wait")
    ap.add_argument("--allow-long", action="store_true",
                    help="keep edges with more registers than II-1")
    ap.add_argument("--binaries", default=os.path.join(ROOT, "out"))
    ap.add_argument("--out-dir", default="", help="write solution.json + report.json here")
    ap.add_argument("--timeout-map", type=float, default=300.0)
    ap.add_argument("--timeout-sim", type=float, default=300.0)
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args(argv)

    try:
        problem = Problem(args.kernel)
    except (IOError, OSError) as exc:
        print("setup: %s" % exc, file=sys.stderr)
        return 3

    if args.placer == "file":
        place_args = {"path": args.place}
    elif args.placer == "ilp":
        place_args = {"ii": args.ii, "time_limit": args.time_limit,
                      "spatial": args.spatial}
    elif args.placer == "baseline":
        place_args = {"ii": args.ii or None}
    else:
        place_args = {}

    route_args = {"time_limit": args.time_limit, "slack": args.slack,
                  "max_wrap": args.max_wrap, "allow_long": args.allow_long}

    try:
        code, _rep = one(problem, args.placer, args.router, place_args, route_args,
                         args.binaries, args.out_dir, args.timeout_map,
                         args.timeout_sim, quiet=args.quiet)
        return code
    except (placing.PlacerError, routing.RouteError, schema.SolutionError) as exc:
        print(BANNER % (problem.kernel, args.placer, args.router, "-", "-", "FAIL",
                        str(exc).replace("\n", " ")[:90]))
        if args.out_dir:
            os.makedirs(args.out_dir, exist_ok=True)
            with open(os.path.join(args.out_dir, "report.json"), "w") as fh:
                json.dump({"schema": "cgra-report/1", "kernel": problem.kernel,
                           "ok": False, "stage": "solver",
                           "error": str(exc)[:400]}, fh, indent=1)
        return 1


if __name__ == "__main__":
    sys.exit(main())
