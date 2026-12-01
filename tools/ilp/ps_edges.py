#!/usr/bin/env python3
"""Measure how the reference mapper times predicate (PS) edges.

For every DFG edge we print the cycle of the producer, the cycle of the
consumer, the number of hops, the number of register steps actually used in the
reference route, and the inferred delay `d = (t_dst - t_src - L_src) mod II`.

The point is to stop guessing: the data edges are known to satisfy
`t_dst = (t_src + L_src + d) mod II` with d in {0,1}; this tells us what the
predicate edges satisfy, and in particular whether they are allowed to take a
register step at all.
"""
import argparse
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from sol import adapt  # noqa: E402

NODE_START = re.compile(r"<Node\s+([^>]*)>")
OP_RE = re.compile(r"<OP>\s*([^<\s]+)\s*</OP>")
INPUT_RE = re.compile(r"<Input\s+idx=\"(\d+)\"")
OUTPUT_RE = re.compile(r"<Output\s+([^>]*)/?>")
ATTR = re.compile(r"(\w+)=\"([^\"]*)\"")
REG_RE = re.compile(r"(?:TREG|[NESW]R)_RO$")

MEM_OPS = ("LOAD", "STORE")


def is_mem_op(op):
    u = op.upper()
    return "LOAD" in u or "STORE" in u


def parse_dfg(path):
    src = open(path).read()
    nodes = {}
    order = []
    pos = 0
    starts = [m for m in NODE_START.finditer(src)]
    for i, m in enumerate(starts):
        attrs = dict(ATTR.findall(m.group(1)))
        idx = int(attrs["idx"])
        end = starts[i + 1].start() if i + 1 < len(starts) else len(src)
        block = src[m.end():end]
        om = OP_RE.search(block)
        op = om.group(1) if om else "?"
        nodes[idx] = {"idx": idx, "op": op, "in": [], "out": []}
        order.append(idx)
    # second pass: attach edges (need all nodes known, idx may come later)
    for i, m in enumerate(starts):
        attrs = dict(ATTR.findall(m.group(1)))
        idx = int(attrs["idx"])
        end = starts[i + 1].start() if i + 1 < len(starts) else len(src)
        block = src[m.end():end]
        inputs = [int(x) for x in INPUT_RE.findall(block)]
        nodes[idx]["in"] = inputs
        for oi, om in enumerate(OUTPUT_RE.finditer(block)):
            oa = dict(ATTR.findall(om.group(1)))
            child = int(oa.get("idx", -1))
            if child not in nodes:
                continue
            typ = oa.get("type", "")
            nxt = int(oa.get("nextiter", "0") or 0)
            nodes[idx]["out"].append((child, typ, nxt))
    return nodes, order


def mem_pes(arch):
    import json
    a = json.load(open(arch))
    sub = a["ARCH"]["CGRA"]["SUBMODS"][0]
    return {(m["X"], m["Y"]) for m in sub["MODS"] if m.get("MOD") == "PE_MEM"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("kernels", nargs="+")
    ap.add_argument("--out-root", default=os.path.join(ROOT, "out"))
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    print("%-10s %-5s %-5s %-4s %-4s %-4s %-4s %-4s %s" %
          ("kernel", "edge", "type", "src", "dst", "h", "regs", "d", "op"))
    for k in args.kernels:
        kdir = os.path.join(args.out_root, k)
        if not os.path.isdir(kdir):
            print("%-10s  (no %s)" % (k, kdir))
            continue
        try:
            sol, log = adapt.from_baseline(kdir)
        except Exception as e:
            print("%-10s  baseline failed: %s" % (k, e))
            continue
        ii = sol.ii
        nodes, order = parse_dfg(os.path.join(kdir, "dfg.xml"))
        arch = os.path.join(kdir, "arch.json")
        mp = mem_pes(arch) if os.path.exists(arch) else set()
        place = sol.slots()

        # reference routes keyed by (src, dst, operand)
        routes = {}
        for r in sol.routing or []:
            routes[(r.get("src"), r.get("dst"), r.get("operand"))] = r.get("path") or []

        hist = {}
        ps_rows = []
        for u in order:
            for (v, typ, nxt) in nodes[u]["out"]:
                if u not in place or v not in place:
                    continue
                xu, yu, tu = place[u]
                xv, yv, tv = place[v]
                hops = abs(xu - xv) + abs(yu - yv)
                op = nodes[v]["op"]
                lat = 2 if (xu, yu) in mp else 1
                d = (tv - tu - lat + nxt * ii) % ii
                path = routes.get((u, v, typ), [])
                regs = sum(1 for st in path if REG_RE.search(str(st[-1])))
                kind = "PS" if typ.upper().startswith("P") else "data"
                hist.setdefault(kind, {}).setdefault((d, regs % ii if ii else regs), 0)
                hist[kind][(d, regs % ii if ii else regs)] += 1
                if kind == "PS":
                    ps_rows.append((u, v, typ, hops, regs, d, op, tu, tv))
        print("--- %s (II=%d, %d nodes)" % (k, ii, len(place)))
        for (u, v, typ, hops, regs, d, op, tu, tv) in ps_rows:
            print("%-10s %-9s %-4s t%-2d t%-2d h=%-2d regs=%-2d d=%-2d %s"
                  % (k, "%d>%d" % (u, v), typ, tu, tv, hops, regs, d, op))
        for kind in sorted(hist):
            tot = sum(hist[kind].values())
            cells = " ".join("d=%d/reg%%II=%d:%d" % (d, r, c)
                             for (d, r), c in sorted(hist[kind].items()))
            print("    %-4s total=%-3d %s" % (kind, tot, cells))
    return 0


if __name__ == "__main__":
    sys.exit(main())
