#!/usr/bin/env python3
"""Compare predicate-edge timing across placements (baseline vs ILP variants).

`ps_edges.py` measured the reference: every PS edge satisfies the same rule as
data edges, `t_dst = (t_src + L_src + d) mod II` with d in {0,1} -- and routes
may wrap whole II periods in registers.  So "predicate timing is unmodelled" was
too strong a claim; the question becomes which *placement* property makes a
predicate chain fail at runtime.

This script prints, for one kernel and several placements, the PS edge table
(`d`, same-PE, wrap class when a route exists) so two placements can be diffed.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from sol import adapt  # noqa: E402
from ilp.ps_edges import parse_dfg, mem_pes, REG_RE  # noqa: E402


def load_pins(path):
    out = {}
    ii = None
    for line in open(path):
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) >= 4:
            out[int(parts[0])] = (int(parts[1]), int(parts[2]), int(parts[3]))
    return out


def load_arch(path):
    a = json.load(open(path))
    return (a["ARCH"]["CGRA"]["SUBMODS"][0]["DIMS"]["X"],
            a["ARCH"]["CGRA"]["SUBMODS"][0]["DIMS"]["Y"])


def ps_table(kdir, placement, ii, routes=None):
    nodes, order = parse_dfg(os.path.join(kdir, "dfg.xml"))
    mp = mem_pes(os.path.join(kdir, "arch.json"))
    rows = []
    for u in order:
        for (v, typ, nxt) in nodes[u]["out"]:
            if not typ.upper().startswith("P"):
                continue
            if u not in placement or v not in placement:
                continue
            xu, yu, tu = placement[u]
            xv, yv, tv = placement[v]
            lat = 2 if (xu, yu) in mp else 1
            d = (tv - tu - lat + nxt * ii) % ii
            hops = abs(xu - xv) + abs(yu - yv)
            same = (xu, yu) == (xv, yv)
            regs = wraps = None
            if routes is not None:
                path = routes.get((u, v)) or []
                ts = [st[2] for st in path]
                regs = sum(1 for st in path if REG_RE.search(str(st[-1])))
                if ts:
                    # count how many times the step cycle sequence wraps past II
                    wraps = 0
                    for a, b in zip(ts, ts[1:]):
                        if b < a:
                            wraps += 1
            rows.append((u, v, nodes[v]["op"], d, hops, same, regs, wraps, nxt))
    return rows


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("kernel")
    ap.add_argument("--ii", type=int, default=4)
    ap.add_argument("--pins", action="append", default=[],
                    help="label=path (placement text file)")
    args = ap.parse_args()
    kdir = os.path.join(ROOT, "out", args.kernel)
    ii = args.ii

    cols = []
    sol, log = adapt.from_baseline(kdir)
    routes = {(r["src"], r["dst"]): (r.get("path") or []) for r in (sol.routing or [])}
    cols.append(("baseline", sol.slots(), routes))
    for spec in args.pins:
        label, path = spec.split("=", 1)
        cols.append((label, load_pins(path), None))

    tables = {}
    for label, place, rt in cols:
        tables[label] = {(r[0], r[1]): r for r in ps_table(kdir, place, ii, rt)}

    keys = sorted(set().union(*[set(t) for t in tables.values()]))
    hdr = "%-9s %-8s %-3s" % ("edge", "op", "nxt")
    for label, _, _ in cols:
        hdr += " | %-22s" % label
    print(hdr)
    for key in keys:
        line = "%-9s %-8s %-3s" % ("%d>%d" % key,
                                   tables[cols[0][0]].get(key, (0, 0, "?"))[2],
                                   tables[cols[0][0]].get(key, (0, 0, "?", 0, 0, 0, 0, 0, 0))[8])
        for label, _, _ in cols:
            r = tables[label].get(key)
            if r is None:
                line += " | %-22s" % "-"
            else:
                _u, _v, _op, d, hops, same, regs, wraps, _n = r
                line += " | d=%-2d h=%-2d %-4s" % (d, hops, "same" if same else "cross")
                if regs is not None:
                    line += " r=%-2d w=%s" % (regs, wraps)
                else:
                    line += " " * 8
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
