#!/usr/bin/env python3
"""Compare two place x route summary CSVs (before / after the schedule constraint)."""
import csv
import sys

COLS = [("PathFinder(native)", "PathFinder(native)", "native"),
        ("PathFinder", "PathFinder", "PF+PF"), ("PathFinder", "MRRG", "PF+MRRG"),
        ("SA", "PathFinder", "SA+PF"), ("SA", "MRRG", "SA+MRRG"),
        ("CP-SAT", "PathFinder", "CP+PF"), ("CP-SAT", "MRRG", "CP+MRRG")]


def load(path):
    out = {}
    for r in csv.DictReader(open(path, encoding="utf-8-sig")):
        out[(r["kernel"], r["placing"], r["routing"])] = r
    return out


def cell(r):
    if r is None:
        return "-"
    if r["ok"] == "PASS":
        return "II%s ok" % r["ii_used"]
    if r["matches"] not in ("", "None") and r["mismatches"] not in ("", "None"):
        return "II%s %s/%s" % (r["ii_used"], r["matches"], r["mismatches"])
    e = r["error"]
    if r["stage"] == "route":
        return "rt:" + ("UNK" if "UNKNOWN" in e else "INF" if "INFEASIBLE" in e else
                        "INV" if "INVALID" in e else "err")
    if r["stage"] == "placement":
        return "pl:" + ("t/o" if "timeout" in e.lower() or "timed out" in e.lower() else "err")
    if r["stage"] == "hang" or "never terminated" in e:
        return "hang"
    if r["stage"] == "sim":
        return "assert" if "Assertion" in e or "hycube_simulator" in e else "sim"
    if r["stage"] == "inject":
        return "inject"
    return r["stage"] or "?"


def main():
    old, new = load(sys.argv[1]), load(sys.argv[2])
    kernels = []
    for (k, _, _) in new:
        if k not in kernels:
            kernels.append(k)
    print("%-14s %s" % ("kernel", " ".join("%-23s" % c[2] for c in COLS)))
    for k in kernels:
        row = []
        for p, r, _ in COLS:
            a, b = cell(old.get((k, p, r))), cell(new.get((k, p, r)))
            row.append("%-23s" % (b if a == b else "%s -> %s" % (a, b)))
        print("%-14s %s" % (k, " ".join(row)))
    print()
    print("%-10s %-8s %-8s" % ("method", "before", "after"))
    for p, r, name in COLS:
        a = sum(1 for k in kernels if old.get((k, p, r), {}).get("ok") == "PASS")
        b = sum(1 for k in kernels if new.get((k, p, r), {}).get("ok") == "PASS")
        print("%-10s %2d/%-5d %2d/%-5d" % (name, a, len(kernels), b, len(kernels)))


if __name__ == "__main__":
    main()
