#!/usr/bin/env python3
"""Sweep placement objectives and measure how often the result is routable at
the physical port capacity.

For each (kernel, config, seed) we solve the placement with a fixed time limit
and a fixed CP-SAT seed, summarise it, then route it with mrrg_router at
MRRG_CAP=1 (the physical value).  One TSV row per combination, flushed
immediately.

Two things this run exists to settle:

  * the earlier claim that "MIN_COLUMNS=3 turns CAP=1 infeasible into feasible"
    rested on a single incumbent per configuration, and a time-limited CP-SAT
    returns a different incumbent every run.  A rate needs repeats.
  * a placement is only useful for evolution if it is *reliably* routable, so
    the interesting number is the fraction of seeds that route, not the best
    one.

Columns: kernel config seed ii ilp_status ilp_hops cols pes xmax route_status
         regs rt_hops err
  ilp_status   OPTIMAL (proved) or FEASIBLE (time limit hit, incumbent)
  route_status OPTIMAL/FEASIBLE (routed), INFEASIBLE (no routing exists at
               CAP=1), UNKNOWN (router hit its own time limit), SKIP
"""
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PY = sys.executable
MAPPER = os.path.join(ROOT, "tools", "ilp", "ilp_mapper.py")
ROUTER = os.path.join(ROOT, "tools", "ilp", "mrrg_router.py")

CONFIGS = [
    ("off", {}),
    ("col0.02", {"ILP_CONG_WEIGHT": "0.02"}),
    ("col0.05", {"ILP_CONG_WEIGHT": "0.05"}),
    ("col0.1", {"ILP_CONG_WEIGHT": "0.1"}),
    ("col0.2", {"ILP_CONG_WEIGHT": "0.2"}),
    ("col0.5", {"ILP_CONG_WEIGHT": "0.5"}),
    ("arr1.0", {"ILP_ARR_WEIGHT": "1.0"}),
    ("mincols3", {"ILP_MIN_COLUMNS": "3"}),
]

RE_HOPS = re.compile(r"hops=(\d+)")
RE_STATUS = re.compile(r"^II = \d+\s+\w+\s+(\w+)", re.M)


def read_pins(path):
    pins = {}
    for ln in open(path):
        ln = ln.split("#")[0].strip()
        if not ln:
            continue
        f = ln.split()
        pins[int(f[0])] = (int(f[1]), int(f[2]), int(f[3]))
    return pins


def solve(kernel, ii, env_extra, time_limit, seed):
    d = tempfile.mkdtemp(prefix="sweep_")
    pins = os.path.join(d, "pins.txt")
    env = dict(os.environ, CP_SAT_THREADS="1", CP_SAT_SEED=str(seed))
    env.update(env_extra)
    cmd = [PY, MAPPER, "--dfg", "out/%s/dfg.xml" % kernel, "--arch", "out/%s/arch.json" % kernel,
           "--ii", str(ii), "--time-limit", str(time_limit), "--max-ii", str(ii),
           "-o", pins]
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=ROOT)
    if not os.path.exists(pins):
        tail = (r.stdout + r.stderr).strip().splitlines()
        return None, None, None, (tail[-1][:80] if tail else "no pins")
    m = RE_HOPS.search(r.stdout)
    s = RE_STATUS.search(r.stdout)
    return pins, (int(m.group(1)) if m else None), (s.group(1) if s else "?"), None


def route(kernel, pins, ii, time_limit):
    env = dict(os.environ, MRRG_CAP="1", CP_SAT_THREADS="1", CP_SAT_SEED="0")
    out = os.path.join(os.path.dirname(pins), "routes.json")
    cmd = [PY, ROUTER, "--dfg", "out/%s/dfg.xml" % kernel, "--arch", "out/%s/arch.json" % kernel,
           "--pins", pins, "--ii", str(ii), "--time-limit", str(time_limit), "-o", out]
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=ROOT)
    if not os.path.exists(out):
        tail = (r.stdout + r.stderr).strip().splitlines()
        return "SKIP", None, None, (tail[-1][:70] if tail else "no routes")
    d = json.load(open(out))
    st = d.get("status") or "?"
    routes = d.get("routes") or []
    regs = sum(int(x.get("regs") or 0) for x in routes)
    hops = sum(max(0, len(x.get("path") or []) - 1) for x in routes)
    return st, regs, hops, None


def main():
    kernels = sys.argv[1].split(",") if len(sys.argv) > 1 else ["array_add", "mac"]
    seed_from = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    seed_to = int(sys.argv[3]) if len(sys.argv) > 3 else 2
    ii = int(sys.argv[4]) if len(sys.argv) > 4 else 4
    t_solve = float(sys.argv[5]) if len(sys.argv) > 5 else 20.0
    t_route = float(sys.argv[6]) if len(sys.argv) > 6 else 20.0
    print("kernel\tconfig\tseed\tii\tilp_status\tilp_hops\tcols\tpes\txmax"
          "\troute_status\tregs\trt_hops\terr", flush=True)
    for kernel in kernels:
        for name, env_extra in CONFIGS:
            for seed in range(seed_from, seed_to):
                pins, hops_ilp, st_ilp, err = solve(kernel, ii, env_extra, t_solve, seed)
                if pins is None:
                    print("%s\t%s\t%d\t%d\t-\t-\t-\t-\t-\tSKIP\t-\t-\t%s"
                          % (kernel, name, seed, ii, (err or "")), flush=True)
                    continue
                P = read_pins(pins)
                cols = {}
                for (x, y, t) in P.values():
                    cols[x] = cols.get(x, 0) + 1
                pes = len({(x, y) for (x, y, t) in P.values()})
                xmax = max(x for (x, y, t) in P.values())
                st, regs, hops_rt, rerr = route(kernel, pins, ii, t_route)
                print("%s\t%s\t%d\t%d\t%s\t%s\t%s\t%d\t%d\t%s\t%s\t%s\t%s"
                      % (kernel, name, seed, ii, st_ilp, hops_ilp,
                         ";".join("%d:%d" % (c, cols[c]) for c in sorted(cols)), pes, xmax,
                         st, regs, hops_rt, (rerr or "")), flush=True)
    print("DONE", flush=True)


if __name__ == "__main__":
    main()
