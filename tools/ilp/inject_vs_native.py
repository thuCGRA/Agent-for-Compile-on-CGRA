#!/usr/bin/env python3
"""Same placement, two routings: the mapper's native run vs inject-mode A*.

"PathFinder + PathFinder" in the matrices is not the native flow.  It takes the
placement of the native run and hands it to inject mode (--pins_mode 6), which
places every node at its pin and then routes each edge with ONE
LeastCostPathAstar call, in XML order, with no negotiation and no way back.
The native flow routes while it places.  This tool puts the two routings of the
same placement side by side:

  per edge   delay (cycles between leaving the producer and reaching the
             operand port), hops, and whether the port chain is the same
  verdicts   native as recorded, inject A* (L1), and the inject chains replayed
             as an explicit L2 solution (they must agree, or the comparison
             below is not about the same routing)

and writes the inject chains out as an L2 solution so that edge_swap.py,
balance_check.py, emit_rules.py and realtime_check.py can be pointed at it.

  inject_vs_native.py <kernel>... [--out DIR] [--binaries DIR] [-v]

Needs a mapper built with tools/pins/patch_inject_dbg2.py (INJECTDBG prints the
A* chains).
"""
import argparse
import csv
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)
sys.path.insert(0, os.path.join(TOOLS, "sol"))

from sol import adapt, schema  # noqa: E402
from sol.evaluate import evaluate  # noqa: E402

RE_STEP = re.compile(r"^### EDGESTEP (\d+) (\d+) (-?\d+) CGRA_Ins\.(\S+)$", re.M)
RE_PE = re.compile(r"^(PE(?:_MEM)?_X(\d+)_Y(\d+)-T(\d+))\.(.+)$")


def parse_chains(log):
    """{(src, dst): [(abs_cycle, x, y, phase, port), ...]} from an INJECTDBG log."""
    chains = {}
    for src, dst, lat, name in RE_STEP.findall(log):
        m = RE_PE.match(name.replace("|", ""))
        if not m:
            raise ValueError("unparsed port name: %s" % name)
        chains.setdefault((int(src), int(dst)), []).append(
            (int(lat), int(m.group(2)), int(m.group(3)), int(m.group(4)), m.group(5)))
    return chains


def native_delay(path, ii):
    """Cycles spent on a recorded route: every step either stays in its phase
    or moves to the next one."""
    d = 0
    for a, b in zip(path, path[1:]):
        step = (int(b[2]) - int(a[2])) % ii
        if step not in (0, 1):
            raise ValueError("phase jump of %d on a recorded route" % step)
        d += step
    return d


def hops(path):
    return sum(abs(int(a[0]) - int(b[0])) + abs(int(a[1]) - int(b[1]))
               for a, b in zip(path, path[1:]))


ABS_LAT = {}        # node -> absolute latency, filled per kernel when --abs-lat is on
_plain_pins = adapt.to_pins_text


def pins_text(sol, path):
    """The pin file, with the absolute latency as a fifth column when known.

    The fifth column is only read by a mapper built with
    tools/pins/patch_pin_lat.py; any other build ignores it silently, so the
    caller has to check the result actually changed.
    """
    if not ABS_LAT:
        return _plain_pins(sol, path)
    with open(path, "w") as fh:
        fh.write("# node x y t lat\n")
        for e in sorted(sol.placement, key=lambda e: e["node"]):
            fh.write("%d %d %d %d %d\n" % (e["node"], e["x"], e["y"], e["t"],
                                           ABS_LAT[e["node"]]))


adapt.to_pins_text = pins_text      # evaluate() writes its pins through this name


def run_inject(kdir, l1, mapper):
    tmp = tempfile.mkdtemp(prefix="ivn_")
    for f in ("dfg.xml", "arch.json"):
        shutil.copy(os.path.join(kdir, f), tmp)
    pins_text(l1, os.path.join(tmp, "pins.txt"))
    env = dict(os.environ, INJECTDBG="1")
    # unbuffered: when the emitter asserts, a block-buffered pipe loses the last
    # EDGEDBG lines and the edges look as if they had never been routed
    proc = subprocess.run(
        ["stdbuf", "-o0", "-e0", mapper, "-d", "dfg.xml", "-j", "arch.json", "-x", str(l1.xdim), "-y", str(l1.ydim),
         "-i", str(l1.ii), "-t", "HyCUBE_4REG", "-m", "0", "--pins", "pins.txt", "--pins_mode", "6"],
        cwd=tmp, env=env, capture_output=True, text=True, timeout=300)
    log = (proc.stdout or "") + (proc.stderr or "")
    shutil.rmtree(tmp, ignore_errors=True)
    return proc.returncode, log


def verdict(sol, kdir, binaries):
    rep = evaluate(sol, kdir, binaries, timeout_map=300.0, timeout_sim=120.0,
                   label=sol.kernel, simcap=200000)
    d = rep.data
    rep.close(0 if d["ok"] else 2)
    if d["ok"]:
        return "PASS %s/%s" % (d["matches"], d["mismatches"])
    if d.get("matches") is not None:
        return "%s/%s" % (d["matches"], d["mismatches"])
    return "%s: %s" % (d.get("stage"), (d.get("error") or "")[:50])


def one(kernel, args, rows):
    kdir = os.path.join(args.binaries, kernel)
    ref, _ = adapt.from_baseline(kdir)
    ii = int(ref.ii)
    l1 = adapt.project(ref, "L1")
    ABS_LAT.clear()
    if args.abs_lat:
        # the absolute schedule the native routes imply: T(n) = t(n) + II*k(n)
        from ilp import balance_check
        T, bad, pbad = balance_check.potentials(ref, kdir)
        if bad or pbad:
            print("%-11s native routes are not balanced, no absolute schedule" % kernel)
            return
        ABS_LAT.update(T)
    bindir = args.mapper_dir or args.binaries
    rc, log = run_inject(kdir, l1, os.path.join(bindir, "cgra_xml_mapper"))
    chains = parse_chains(log)
    if not chains:
        print("%-11s inject produced no chains (rc=%d): %s"
              % (kernel, rc, log.strip().splitlines()[-1][:90] if log.strip() else ""))
        return
    native = {(r["src"], r["dst"]): r["path"] for r in ref.routing}

    routing = []
    n_same = n_delay = n_path = 0
    lost = 0
    detail = []
    for key in sorted(native):
        npath = native[key]
        ch = chains.get(key)
        if ch is None:
            detail.append("%d>%d  native only" % key)
            continue
        # the native record starts at the FU output port; A* starts one port
        # earlier, on the datapath's own T
        steps = [list(s[1:]) for s in ch]
        if steps and steps[0][3] == "FU0.DP0.T":
            steps = steps[1:]
        d_inj = ch[-1][0] - ch[0][0]
        d_nat = native_delay(npath, ii)
        same_path = [list(p) for p in npath] == steps
        routing.append({"src": key[0], "dst": key[1], "path": steps})
        if same_path:
            n_same += 1
        elif d_inj == d_nat:
            n_path += 1
        else:
            n_delay += 1
            lost += d_nat - d_inj
        if not same_path:
            detail.append("%d>%d  delay native %d inject %d (%+d)  hops native %d inject %d"
                          % (key[0], key[1], d_nat, d_inj, d_inj - d_nat, hops(npath), hops(steps)))
        rows.append({"kernel": kernel, "ii": ii, "src": key[0], "dst": key[1],
                     "delay_native": d_nat, "delay_inject": d_inj,
                     "delay_diff": d_inj - d_nat,
                     "whole_periods_dropped": (d_nat - d_inj) // ii if (d_nat - d_inj) % ii == 0 else "",
                     "hops_native": hops(npath), "hops_inject": hops(steps),
                     "same_chain": "yes" if same_path else "no"})

    l2 = schema.Solution(kernel=kernel, arch=ref.arch, xdim=ref.xdim, ydim=ref.ydim,
                         freedom="L2", ii=ii, placement=l1.placement, routing=routing,
                         provenance={"solver": "inject-astar", "from": "native placement"})
    l2.validate()
    out = os.path.join(args.out, "%s.inject%s.solution.json"
                       % (kernel, ".abslat" if args.abs_lat else ""))
    l2.save(out)
    ref.save(os.path.join(args.out, "%s.native.solution.json" % kernel))

    v_nat = verdict(ref, kdir, bindir)
    v_l1 = verdict(l1, kdir, bindir)
    v_l2 = verdict(l2, kdir, bindir)
    total = len(native)
    print("%-11s II=%d edges=%d  same chain %d | same delay, other chain %d | other delay %d "
          "(cycles dropped %d)" % (kernel, ii, total, n_same, n_path, n_delay, lost))
    print("%-11s native %-14s inject A* %-22s inject chains replayed %s"
          % ("", v_nat, v_l1, v_l2))
    if args.verbose:
        for line in detail:
            print("    " + line)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("kernels", nargs="+")
    ap.add_argument("--out", default=os.path.join(ROOT, "runs", "inject_vs_native"))
    ap.add_argument("--binaries", default=os.path.join(ROOT, "out"))
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--abs-lat", action="store_true",
                    help="pin every node at the absolute latency the native routes imply "
                         "(needs a mapper built with tools/pins/patch_pin_lat.py)")
    ap.add_argument("--mapper-dir", default="",
                    help="directory holding cgra_xml_mapper and hycube_simulator to use "
                         "instead of --binaries (kernel inputs still come from --binaries)")
    ap.add_argument("--csv", default="edges.csv")
    args = ap.parse_args()
    args.out = os.path.abspath(args.out)
    os.makedirs(args.out, exist_ok=True)
    rows = []
    for k in args.kernels:
        try:
            one(k, args, rows)
        except Exception as exc:
            print("%-11s ERROR %s: %s" % (k, type(exc).__name__, str(exc)[:160]))
    keys = ["kernel", "ii", "src", "dst", "delay_native", "delay_inject", "delay_diff",
            "whole_periods_dropped", "hops_native", "hops_inject", "same_chain"]
    with open(os.path.join(args.out, args.csv), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    print("wrote %s (%d edge rows)" % (os.path.join(args.out, args.csv), len(rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
