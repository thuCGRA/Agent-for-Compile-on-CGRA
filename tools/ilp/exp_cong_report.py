#!/usr/bin/env python3
"""Turn the TSV produced by exp_cong_rate.py into a rate table.

The question the sweep answers is not "which objective finds a routable
placement" but "how often does it", so every count below is out of the number
of seeds actually tried at that configuration.
"""
import collections
import statistics
import sys


def median(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def fmt(v, width=5):
    if v is None:
        return " " * (width - 1) + "-"
    if isinstance(v, float):
        return ("%.1f" % v).rjust(width)
    return str(v).rjust(width)


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "runs/cong_rate/sweep.tsv"
    rows = []
    for ln in open(path):
        f = ln.rstrip("\n").split("\t")
        if len(f) < 12 or f[0] == "kernel":
            continue
        rows.append(dict(kernel=f[0], config=f[1], seed=f[2], ilp_status=f[4],
                         ilp_hops=None if f[5] == "-" else int(f[5]),
                         cols=f[6], pes=None if f[7] == "-" else int(f[7]),
                         xmax=None if f[8] == "-" else int(f[8]),
                         route=f[9],
                         regs=None if f[10] in ("-", "None") else int(f[10]),
                         rt_hops=None if f[11] in ("-", "None") else int(f[11])))
    by = collections.defaultdict(list)
    for r in rows:
        by[(r["kernel"], r["config"])].append(r)

    print("%-10s %-9s %4s %6s %6s %6s %7s %7s %8s %8s"
          % ("kernel", "config", "n", "routed", "infeas", "unknown", "rate",
             "hops", "rt_hops", "regs"))
    order = ["off", "col0.2", "col0.5", "col1.0", "col2.0", "arr0.5", "arr1.0", "mincols3"]
    for kernel in sorted({r["kernel"] for r in rows}):
        for cfg in order:
            g = by.get((kernel, cfg))
            if not g:
                continue
            n = len(g)
            ok = sum(1 for r in g if r["route"] in ("OPTIMAL", "FEASIBLE"))
            inf = sum(1 for r in g if r["route"] == "INFEASIBLE")
            unk = sum(1 for r in g if r["route"] in ("UNKNOWN", "SKIP"))
            print("%-10s %-9s %4d %6d %6d %6d %6s %7s %8s %8s"
                  % (kernel, cfg, n, ok, inf, unk, "%d/%d" % (ok, n),
                     fmt(median([r["ilp_hops"] for r in g])),
                     fmt(median([r["rt_hops"] for r in g])),
                     fmt(median([r["regs"] for r in g]))))
        print()


if __name__ == "__main__":
    main()
