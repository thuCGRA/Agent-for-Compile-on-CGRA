#!/usr/bin/env python3
"""Compare the MEM_ORDER arms of runs/casefix/batch10.sh.

For every kernel and every arm: II, simulation verdict, and for each memory
recurrence pair the audit line the mapper printed (gap = lat(S) - lat(L)).

usage: mem_order_report.py <casefix dir> [csv]
"""
import csv
import glob
import os
import re
import sys

ROW = re.compile(r"^\[(\S+)\] (\S+) banks=(\S+) nodes=(\d+) II=(\d*) traces=(\d+) run=(\d+) "
                 r"matches=(\d+) mismatches=(\d+) no_result=(\d+)\s*(.*?)\s*(PASS|FAIL)\s*$")
FAILROW = re.compile(r"^\[(\S+)\] (.*(?:FAILED).*)$")
PAIR = re.compile(r"### MEMORD pair store=(\d+) load=(\d+) latS=(-?\d+) latL=(-?\d+) gap=(-?\d+) "
                  r"ii=(\d+) keyS=(\d+) keyL=(\d+) mode=(\d+)")
MODES = ("0", "1", "2")


def read_arm(root, m):
    out = {}
    log = os.path.join(root, "batch10_m%s.log" % m)
    if not os.path.exists(log):
        return out, False
    done = False
    for line in open(log, errors="replace"):
        line = line.rstrip("\n")
        if line.startswith("BATCH10"):
            done = True
            continue
        mm = ROW.match(line)
        if mm:
            k = mm.group(1)
            out[k] = dict(kernel=k, nodes=int(mm.group(4)), ii=mm.group(5), traces=int(mm.group(6)),
                          run=int(mm.group(7)), matches=int(mm.group(8)), mismatches=int(mm.group(9)),
                          no_result=int(mm.group(10)), note=mm.group(11), verdict=mm.group(12))
            continue
        mm = FAILROW.match(line)
        if mm:
            out[mm.group(1)] = dict(kernel=mm.group(1), nodes="", ii="", traces="", run="", matches="",
                                    mismatches="", no_result="", note=mm.group(2), verdict="FAIL")
    return out, done


def pairs_of(root, m, k):
    """The audit lines of the successful Map() call (the last ones in the log)."""
    cands = [os.path.join(root, "p10_m%s" % m, k + ".map.log")]
    cands += glob.glob(os.path.join(root, "p10_m%s" % m, k, "m0*", "map.log"))
    best = []
    for f in cands:
        if not os.path.exists(f):
            continue
        cur = []
        for line in open(f, errors="replace"):
            mm = PAIR.search(line)
            if mm:
                cur.append(tuple(int(x) for x in mm.groups()))
        if cur:
            # one line per pair per successful Map(); keep the last block
            ii = cur[-1][5]
            best = [c for c in cur if c[5] == ii]
            seen, uniq = set(), []
            for c in reversed(best):
                if (c[0], c[1]) in seen:
                    continue
                seen.add((c[0], c[1]))
                uniq.append(c)
            best = list(reversed(uniq))
            break
    return best


def relation(p):
    s, l, lat_s, lat_l, gap, ii, key_s, key_l, mode = p
    if gap < ii:
        return "store earlier (gap %d < II %d)" % (gap, ii)
    if gap == ii:
        return "same cycle, %s first" % ("store" if key_s < key_l else "LOAD")
    return "store LATER (gap %d > II %d)" % (gap, ii)


def main():
    root = sys.argv[1]
    arms, done = {}, {}
    for m in MODES:
        arms[m], done[m] = read_arm(root, m)
    kernels = []
    for m in MODES:
        for k in arms[m]:
            if k not in kernels:
                kernels.append(k)
    order = ["trmm", "sum", "array_add", "fir", "conv2", "mac", "array_cond", "gemm_w1", "hpcg", "mults1",
             "mults2", "gemm", "conv3", "mac2", "conv2d_2x2", "conv2d_3x3", "gemm_w2", "gemm_w3",
             "microspeech_1", "microspeech_2", "microspeech_3", "microspeech_4"]
    kernels.sort(key=lambda k: order.index(k) if k in order else 99)

    print("arms finished:", ", ".join("m%s=%s(%d rows)" % (m, "yes" if done[m] else "NO", len(arms[m])) for m in MODES))
    print()
    hdr = "%-14s %5s | %-22s | %-22s | %-22s" % ("kernel", "nodes", "MEM_ORDER=0 (off)", "=1 (tile order)", "=2 (strict)")
    print(hdr)
    print("-" * len(hdr))
    rows = []
    for k in kernels:
        cells = []
        for m in MODES:
            r = arms[m].get(k)
            if r is None:
                cells.append("(running)")
                continue
            if r["ii"] == "":
                cells.append("FAIL " + r["note"][:16])
            else:
                cells.append("II=%s %s/%s %s" % (r["ii"], r["matches"], r["mismatches"], r["verdict"]))
            ps = pairs_of(root, m, k)
            if not ps:
                rows.append(dict(kernel=k, nodes=r["nodes"], mem_order=m, ii=r["ii"], matches=r["matches"],
                                 mismatches=r["mismatches"], no_result=r["no_result"], verdict=r["verdict"],
                                 store="", load="", lat_store="", lat_load="", gap="", relation="no memory recurrence",
                                 note=r["note"]))
            for p in ps:
                rows.append(dict(kernel=k, nodes=r["nodes"], mem_order=m, ii=r["ii"], matches=r["matches"],
                                 mismatches=r["mismatches"], no_result=r["no_result"], verdict=r["verdict"],
                                 store=p[0], load=p[1], lat_store=p[2], lat_load=p[3], gap=p[4],
                                 relation=relation(p), note=r["note"]))
        n = next((arms[m][k]["nodes"] for m in MODES if k in arms[m]), "")
        print("%-14s %5s | %-22s | %-22s | %-22s" % (k, n, cells[0], cells[1], cells[2]))

    print()
    print("memory recurrence pairs (kernels that have one):")
    print("%-14s %-4s %3s  %-9s %-9s %4s  %s" % ("kernel", "arm", "II", "store@lat", "load@lat", "gap", "relation"))
    for r in rows:
        if r["store"] == "":
            continue
        print("%-14s m%-3s %3s  %-9s %-9s %4s  %s   -> %s/%s %s" % (
            r["kernel"], r["mem_order"], r["ii"], "%s@%s" % (r["store"], r["lat_store"]),
            "%s@%s" % (r["load"], r["lat_load"]), r["gap"], r["relation"], r["matches"], r["mismatches"], r["verdict"]))

    if len(sys.argv) > 2:
        cols = ["kernel", "nodes", "mem_order", "ii", "matches", "mismatches", "no_result", "verdict",
                "store", "load", "lat_store", "lat_load", "gap", "relation", "note"]
        with open(sys.argv[2], "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow(r)
        print("\nwrote %s (%d rows)" % (sys.argv[2], len(rows)))


if __name__ == "__main__":
    main()
