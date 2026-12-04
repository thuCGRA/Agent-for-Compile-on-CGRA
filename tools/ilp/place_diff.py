#!/usr/bin/env python3
"""Diff two placements of one kernel, and show the predicate chain that matters."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from ilp.ps_edges import parse_dfg  # noqa: E402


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


def main():
    kernel = sys.argv[1]
    a_path, b_path = sys.argv[2], sys.argv[3]
    kdir = os.path.join(ROOT, "out", kernel)
    nodes, order = parse_dfg(os.path.join(kdir, "dfg.xml"))
    a = load_pins(a_path)
    b = load_pins(b_path)
    print("node op        %-14s %-14s" % (os.path.basename(a_path), os.path.basename(b_path)))
    diff = []
    for n in sorted(set(a) | set(b)):
        pa, pb = a.get(n), b.get(n)
        mark = "" if pa == pb else ("  <-- DIFF" if pa and pb else "  <-- MISSING")
        if pa != pb:
            diff.append(n)
        print("%-4d %-9s %-14s %-14s%s" % (n, nodes.get(n, {}).get("op", "?"),
                                           str(pa), str(pb), mark))
    print("\n%d of %d nodes differ: %s" % (len(diff), len(set(a) | set(b)), diff))
    # print the predicate producers of every STOREB node
    for n in sorted(nodes):
        op = nodes[n]["op"]
        if "STORE" not in op.upper():
            continue
        preds = [(u, typ) for u in order for (v, typ, nxt) in nodes[u]["out"]
                 if v == n and typ.upper().startswith("P")]
        print("STORE node %d (%s) predicate from %s; pins a=%s b=%s"
              % (n, op, preds, a.get(n), b.get(n)))
        for (u, typ) in preds:
            print("   producer %d op=%s  a=%s b=%s"
                  % (u, nodes[u]["op"], a.get(u), b.get(u)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
