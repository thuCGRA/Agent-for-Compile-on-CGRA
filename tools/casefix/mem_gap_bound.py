#!/usr/bin/env python3
"""Lower bound of lat(STORE) - lat(LOAD) for every memory recurrence pair, from the DFG alone.

A value needs at least the latency of each operation it passes through, so
    gap_min = longest path LOAD -> STORE, weighting every node on the path except the STORE
with the smallest latency that operation can have (memory operation 2, anything else 1; a
transfer between PEs can be combinational, 0 cycles).

  shared cycle allowed (MEM_ORDER 0/1):  II >= gap_min
  strict            (MEM_ORDER 2):       II >= gap_min + 1

usage: mem_gap_bound.py <dir with <kernel>/dfg.xml> [kernel ...]
"""
import os
import re
import sys


def read(path):
    s = open(path, errors="replace").read()
    starts = [m.start() for m in re.finditer(r"<Node\s", s)]
    ops, outs, recs = {}, {}, {}
    for i, st in enumerate(starts):
        blk = s[st: starts[i + 1] if i + 1 < len(starts) else len(s)]
        idx = int(re.search(r'idx="(\d+)"', blk).group(1))
        op = re.search(r"<OP>\s*([^<\s]+)", blk)
        ops[idx] = op.group(1) if op else "?"
        ob = re.search(r"<Outputs>(.*?)</Outputs>", blk, re.S)
        outs[idx] = []
        if ob:
            for m in re.finditer(r"<Output\s+([^>]*)/?>", ob.group(1)):
                a = m.group(1)
                d = int(re.search(r'idx="(\d+)"', a).group(1))
                ni = re.search(r'nextiter="(\d+)"', a)
                outs[idx].append((d, int(ni.group(1)) if ni else 0))
        rp = re.search(r"<RecParents>(.*?)</RecParents>", blk, re.S)
        recs[idx] = [int(x) for x in re.findall(r'idx="(\d+)"', rp.group(1))] if rp else []
    return ops, outs, recs


def lat(op):
    return 2 if ("LOAD" in op or "STORE" in op) else 1


def longest(ops, outs, src, dst):
    """Longest path over same-iteration edges; returns (length, path) or (None, None)."""
    memo = {}

    def go(n, stack):
        if n == dst:
            return 0, [n]
        if n in memo:
            return memo[n]
        best = (None, None)
        for d, ni in outs.get(n, []):
            if ni or d in stack:
                continue
            l, p = go(d, stack | {d})
            if l is None:
                continue
            if best[0] is None or l + lat(ops[n]) > best[0]:
                best = (l + lat(ops[n]), [n] + p)
        memo[n] = best
        return best

    return go(src, {src})


def main():
    root = sys.argv[1]
    names = sys.argv[2:] or sorted(os.listdir(root))
    print("%-14s %-22s %7s  %-10s %-10s  %s" % ("kernel", "pair", "gap_min", "II>=shared", "II>=strict", "longest path"))
    for k in names:
        f = os.path.join(root, k, "dfg.xml")
        if not os.path.isfile(f):
            continue
        ops, outs, recs = read(f)
        for n, ps in recs.items():
            for p in ps:
                if "STORE" not in ops[n] or "LOAD" not in ops.get(p, ""):
                    continue
                l, path = longest(ops, outs, p, n)
                if l is None:
                    print("%-14s store %d <- load %d: no same-iteration path" % (k, n, p))
                    continue
                print("%-14s %-22s %7d  %-10d %-10d  %s" % (
                    k, "store %d <- load %d" % (n, p), l, l, l + 1,
                    " > ".join("%d:%s" % (x, ops[x]) for x in path)))


if __name__ == "__main__":
    main()
