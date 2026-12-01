#!/usr/bin/env python3
"""Which edges of a routing are wrong?  Swap them into the reference one by one.

Takes the native (reference) L2 solution of a kernel and another L2 solution on
the SAME placement.  For every edge whose path differs, builds "reference with
only this edge replaced" and evaluates it.  An edge that breaks the reference
on its own is a routing the hardware does not accept; if every edge is fine
alone, the failure is an interaction and --pairs / --cumulative narrow it down.

  edge_swap.py <kernel> <sol.json> [--cumulative] [--binaries DIR] [-v]
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "sol"))
from sol import adapt, schema  # noqa: E402


def key(r):
    return (r["src"], r["dst"], r["path"][-1][3])


def regs(path, ii):
    return sum(1 for i in range(1, len(path)) if (path[i][2] - path[i - 1][2]) % ii == 1)


def fmt(path):
    return " ".join("%d,%d,%d:%s" % tuple(s) for s in path)


def evaluate(d, kernel, binaries, tmp):
    f = os.path.join(tmp, "sw.json")
    json.dump(d, open(f, "w"))
    cmd = [sys.executable, os.path.join(ROOT, "tools/sol/evaluate.py"), "--kernel",
           os.path.join(ROOT, "out", kernel), "--sol", f, "--timeout-sim", "60"]
    if binaries:
        cmd += ["--binaries", binaries]
    out = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
    line = (out.stdout.strip().splitlines() or ["?"])[-1]
    return " ".join(line.split()[3:])[:70]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("kernel")
    ap.add_argument("sol")
    ap.add_argument("--cumulative", action="store_true",
                    help="also add the harmless edges one after another")
    ap.add_argument("--binaries", default="")
    ap.add_argument("-v", action="store_true")
    args = ap.parse_args()

    kdir = os.path.join(ROOT, "out", args.kernel)
    ref_sol, _ = adapt.from_baseline(kdir)
    ref = ref_sol.to_dict()
    new = schema.Solution.load(args.sol).to_dict()
    ii = ref["ii"]
    pr = dict((p["node"], (p["x"], p["y"], p["t"])) for p in ref["placement"])
    pn = dict((p["node"], (p["x"], p["y"], p["t"])) for p in new["placement"])
    if pr != pn:
        sys.exit("the two solutions do not share a placement (%d node(s) differ)"
                 % sum(1 for n in pr if pr[n] != pn.get(n)))
    rm = dict((key(r), r) for r in ref["routing"])
    nm = dict((key(r), r) for r in new["routing"])
    tmp = tempfile.mkdtemp(prefix="edge_swap_")
    diff = [k for k in rm if k in nm and nm[k]["path"] != rm[k]["path"]]
    print("%s: %d edge(s), %d routed differently" % (args.kernel, len(rm), len(diff)))
    good = []
    for k in diff:
        d = json.loads(json.dumps(ref))
        d["routing"] = [nm[k] if key(r) == k else r for r in d["routing"]]
        v = evaluate(d, args.kernel, args.binaries, tmp)
        ok = "PASS" in v
        print("%-13s %-3s regs %d->%d  %s" % ("%d>%d" % k[:2], k[2][-2:],
                                               regs(rm[k]["path"], ii),
                                               regs(nm[k]["path"], ii), v))
        if ok:
            good.append(k)
        elif args.v:
            print("   native:", fmt(rm[k]["path"]))
            print("   ours  :", fmt(nm[k]["path"]))
    print("%d of %d differing edge(s) break the reference on their own" % (len(diff) - len(good), len(diff)))
    if args.cumulative:
        d = json.loads(json.dumps(ref))
        taken = []
        for k in good:
            trial = json.loads(json.dumps(d))
            trial["routing"] = [nm[k] if key(r) == k else r for r in trial["routing"]]
            v = evaluate(trial, args.kernel, args.binaries, tmp)
            if "PASS" in v:
                d = trial
                taken.append(k)
            else:
                print("interaction: %d>%d fails once %s are in: %s" % (
                    k[0], k[1], " ".join("%d>%d" % t[:2] for t in taken), v))
        print("cumulative: %d of %d harmless edge(s) coexist" % (len(taken), len(good)))


if __name__ == "__main__":
    main()
