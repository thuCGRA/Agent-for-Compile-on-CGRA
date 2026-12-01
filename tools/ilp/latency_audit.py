#!/usr/bin/env python3
"""Latency audit: does the router's predicted delay survive the emitter?

The router plans `sum(regs) = need + w*II` cycles of register delay for an edge.
The emitter does not read that number: it rebuilds absolute cycles step by step
from the port path, so a wrap that the router "declared" only exists if the port
sequence really crosses an II boundary in the right place.

This tool closes the loop for one kernel and one placement:

    placement --(mrrg_router)--> routes.json --(routes_to_portpath)--> port path
              --(cgra_xml_mapper --pins_mode 6 --port-path)--> routeInfo.log

and prints, per edge, the register delay the router planned next to the delay
the mapper's own routeInfo shows.  Equal on every edge = the two sides agree;
one column of diffs = the edges whose wrap was lost or shifted.
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from sol import adapt  # noqa: E402
from ilp import routeinfo_to_portpath  # noqa: E402

REG_RE = re.compile(r"(?:TREG|[NESW]R)_RO$")
MAPPER = os.path.join(ROOT, "out", "cgra_xml_mapper")
PY = os.path.join(ROOT, ".venv", "bin", "python")


def load_pins(path):
    out = {}
    for line in open(path):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        p = line.split()
        if len(p) == 4:
            out[int(p[0])] = (int(p[1]), int(p[2]), int(p[3]))
    return out


def regs_of(chain):
    return sum(1 for st in chain if REG_RE.search(str(st[-1])))


def run(cmd, cwd, env=None, timeout=600):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                       env=env, timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kernel", required=True)
    ap.add_argument("--pins", default=None, help="placement text file; default = the reference one")
    ap.add_argument("--ii", type=int, default=0, help="0 = take the reference II")
    ap.add_argument("--max-wrap", type=int, default=2)
    ap.add_argument("--slack", type=int, default=1)
    ap.add_argument("--time-limit", type=float, default=30.0)
    ap.add_argument("--mapper-timeout", type=float, default=300.0)
    ap.add_argument("--sim", action="store_true",
                    help="also run the simulator on what the mapper emitted")
    ap.add_argument("--simcap", type=int, default=200000)
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()

    kdir = os.path.abspath(args.kernel)
    if not os.path.isdir(kdir):
        print("no such kernel dir: %s" % kdir)
        return 3

    if args.pins:
        place = load_pins(args.pins)
        ii = args.ii or 4
        src_desc = args.pins
    else:
        sol, log = adapt.from_baseline(kdir)
        place = {n: (x, y, t) for n, (x, y, t) in sol.slots().items()}
        ii = args.ii or sol.ii
        src_desc = os.path.basename(log or "?")

    tmp = tempfile.mkdtemp(prefix="audit_")
    for name in ("dfg.xml", "arch.json", "trace_0.txt", "mem_alloc.txt"):
        src = os.path.join(kdir, name)
        if os.path.exists(src):
            shutil.copy(src, os.path.join(tmp, name))
    # a trace is optional for mapping but the mapper expects the file next to dfg
    pins_path = os.path.join(tmp, "pins.txt")
    with open(pins_path, "w") as f:
        for n in sorted(place):
            x, y, t = place[n]
            f.write("%d %d %d %d\n" % (n, x, y, t))
    xdim, ydim = adapt.arch_dims(os.path.join(kdir, "arch.json"))
    print("kernel=%s  ii=%d  %dx%d  placement=%s (%d nodes)"
          % (os.path.basename(kdir), ii, xdim, ydim, src_desc, len(place)))

    # ---- 1. router ------------------------------------------------------
    routes_path = os.path.join(tmp, "routes.json")
    rc, out = run([PY, "tools/ilp/mrrg_router.py",
                   "--dfg", os.path.join(tmp, "dfg.xml"),
                   "--arch", os.path.join(tmp, "arch.json"),
                   "--pins", pins_path, "--ii", str(ii),
                   "--slack", str(args.slack), "--max-wrap", str(args.max_wrap),
                   "--time-limit", str(args.time_limit),
                   "-o", routes_path],
                  cwd=ROOT, timeout=args.time_limit + 120)
    if not os.path.exists(routes_path):
        print("router failed (rc=%d):\n%s" % (rc, out.strip()[-600:]))
        return 1
    data = json.load(open(routes_path))
    print("router: status=%s wall=%.2fs edges=%s"
          % (data.get("status"), data.get("wall", 0.0), data.get("edges")))
    router_regs = {}
    for r in data.get("routes") or []:
        router_regs.setdefault((r["src"], r["dst"]), []).append(int(r.get("regs") or 0))

    # ---- 2. port path ---------------------------------------------------
    # Build the L2 solution and let adapt.to_portpath() collapse same-PE
    # same-cycle steps: the emitter asserts (PathFinderMapper.cpp:4699) when a
    # register input port ends up owning the crossbar's node, which is exactly
    # what an uncollapsed path produces.
    from sol import schema
    routing = []
    for r in data.get("routes") or []:
        routing.append({
            "src": int(r["src"]), "dst": int(r["dst"]),
            "operand": str(r.get("operand", "I1")),
            "path": [[int(p[0]), int(p[1]), int(p[2]), str(p[3])] for p in r["path"]],
            "regs": int(r.get("regs") or 0),
        })
    l2 = schema.Solution(
        kernel=os.path.basename(kdir), arch="arch.json", xdim=xdim, ydim=ydim,
        freedom="L2", ii=ii,
        placement=[{"node": n, "x": p[0], "y": p[1], "t": p[2]}
                   for n, p in sorted(place.items())],
        routing=routing, metrics={}, provenance={"audit": True})
    pp = os.path.join(tmp, "portpath.txt")
    adapt.to_portpath(l2, pp)
    print("port path: %d line(s), collapsed per edge" % len(routing))

    # ---- 3. emitter -----------------------------------------------------
    cmd = [MAPPER, "-d", "dfg.xml", "-j", "arch.json",
           "-x", str(xdim), "-y", str(ydim), "-i", str(ii), "-t", "HyCUBE_4REG",
           "-m", "0", "--pins", "pins.txt", "--pins_mode", "6",
           "--port-path", "portpath.txt"]
    rc, out = run(cmd, cwd=tmp, timeout=args.mapper_timeout,
                  env=dict(os.environ, INJECTDBG="1"))
    # The emitter never writes routeInfo when it is replaying a port path (that
    # file comes from printMappingLog2() inside the normal Map() flow), so the
    # inject path prints its own per-edge cycle counts under INJECTDBG=1.
    dbg = re.findall(r"^### EDGEDBG (\d+) (\d+) (\d+) (-?\d+) (-?\d+) (\d+)$",
                     out, re.M)
    steps = re.findall(r"^### EDGESTEP (\d+) (\d+) (-?\d+) (\S+)$", out, re.M)
    mapper_regs = {}
    if steps:
        # A register step is an adjacent pair whose phase advances by exactly
        # one cycle.  Counting ``_RO`` ports instead would overcount by one: a
        # register visit is ``_RO -> _RI``, so the port is named twice but only
        # one cycle is spent.  This metric is the same quantity the router
        # reports (number of cost-1 arcs).
        seq = {}
        for (src, dst, cyc, _port) in steps:
            seq.setdefault((int(src), int(dst)), []).append(int(cyc))
        for key, cycs in seq.items():
            delay = sum(1 for a, b in zip(cycs, cycs[1:]) if (b - a) % ii == 1)
            mapper_regs[key] = [delay]
        witness = "%d EDGESTEP line(s)" % len(steps)
    elif dbg:
        for (src, dst, _n, _t0, _tN, regs) in dbg:
            mapper_regs.setdefault((int(src), int(dst)), []).append(int(regs))
        witness = "%d EDGEDBG edge(s) (raw _RO count)" % len(dbg)
    else:
        logs = sorted(glob.glob(os.path.join(tmp, "*_Iter=*.routeInfo.log")))
        if not logs:
            print("mapper produced no witness of its routes (rc=%d):\n%s"
                  % (rc, out.strip()[-1200:]))
            return 1
        for (src, dst, chain) in routeinfo_to_portpath.parse(logs[-1]):
            mapper_regs.setdefault((src, dst), []).append(regs_of(chain))
        witness = os.path.basename(logs[-1])
    print("mapper: rc=%d  witness=%s" % (rc, witness))

    # ---- 4. compare -----------------------------------------------------
    keys = sorted(set(router_regs) | set(mapper_regs))
    print("\n%-12s %-8s %-8s %-6s %s"
          % ("edge", "router", "mapper", "delta", "verdict"))
    bad = 0
    for key in keys:
        rv = router_regs.get(key)
        mv = mapper_regs.get(key)
        r = sum(rv) if rv else None
        m = sum(mv) if mv else None
        if r is None or m is None:
            verdict = "MISSING (%s)" % ("router" if r is None else "mapper")
            bad += 1
        elif r == m:
            verdict = "ok"
        else:
            verdict = "DIFF"
            bad += 1
        print("%-12s %-8s %-8s %-6s %s"
              % ("%d>%d" % key, r, m, (m - r) if (r is not None and m is not None) else "?",
                 verdict))
    print("\n%d of %d edge(s) disagree" % (bad, len(keys)))

    # ---- 5. optional: does the arrangement actually compute? -------------
    sim_code = None
    if args.sim:
        sim_code = run_sim(tmp, kdir, xdim, ydim, rc, args.simcap)

    if args.keep:
        print("kept: %s" % tmp)
    else:
        shutil.rmtree(tmp, ignore_errors=True)
    if sim_code is not None:
        return 0 if (not bad and sim_code == 0) else 2
    return 2 if bad else 0


def arch_mem(arch_path):
    try:
        arch = json.load(open(arch_path, encoding="utf-8"))["ARCH"]
    except Exception:
        return 4096
    for key, val in arch.items():
        if not key.startswith("SPM_B") or not isinstance(val, dict):
            continue
        le = (val.get("DATA_LAYOUT") or {}).get("loopend")
        if isinstance(le, int) and le >= 0:
            return 2 * (le + 1)
    return 4096


def run_sim(tmp, kdir, xdim, ydim, map_rc, simcap):
    """Run the cycle-accurate simulator on what the mapper just emitted."""
    if map_rc != 0:
        print("sim: skipped (the mapper failed)")
        return None
    bins = sorted(glob.glob(os.path.join(tmp, "*_binary.bin")))
    if not bins:
        print("sim: skipped (no binary)")
        return None
    traces = sorted(glob.glob(os.path.join(tmp, "trace_*.txt")))
    if not traces:
        print("sim: skipped (no trace next to dfg)")
        return None
    sim = os.path.join(ROOT, "out", "hycube_simulator")
    mem = arch_mem(os.path.join(kdir, "arch.json"))
    env = dict(os.environ, SIMCAP=str(simcap))
    cmd = [sim, "-x", str(xdim), "-y", str(ydim),
           "-c", os.path.basename(bins[-1]),
           "-d", os.path.basename(traces[0]),
           "-a", "mem_alloc.txt", "-m", str(mem)]
    rc, out = run(cmd, cwd=tmp, env=env, timeout=1800)
    m = re.search(r"Matches::(\d+),\s*Mismatches::(\d+)", out)
    cap = re.search(r"SIMCAP: cycle cap (\d+) reached", out)
    if m:
        good = int(m.group(2)) == 0 and int(m.group(1)) > 0
        print("sim: matches=%s mismatches=%s  %s"
              % (m.group(1), m.group(2), "PASS" if good else "FAIL"))
        return 0 if good else 2
    if cap:
        print("sim: HANG -- the loop-end sentinel was never written within %s cycles"
              % cap.group(1))
        return 2
    print("sim: no verdict (rc=%d): %s" % (rc, out.strip()[-400:]))
    return 2


if __name__ == "__main__":
    sys.exit(main())
