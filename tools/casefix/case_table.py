#!/usr/bin/env python3
"""Turn a case log (default runs/casefix/batch9.log) into a table + CSV.

usage: case_table.py <out.csv> [log]

Each line of the log looks like
  [sum] 4x4 banks=2x2048 nodes=18 II=4 traces=1 run=1 matches=87 mismatches=0 no_result=0  PASS
  [gemm_w1] nodes=26 traces=64 MAP FAILED (4x4)
"""
import csv
import io
import os
import re
import sys

LOG = sys.argv[2] if len(sys.argv) > 2 else "runs/casefix/batch9.log"
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/cases.csv"

RE_OK = re.compile(
    r"^\[(?P<k>[^\]]+)\]\s+(?:(?P<grid>\dx\d)\s+)?(?:banks=(?P<nb>\d+)x(?P<bs>\d+)\s+)?"
    r"nodes=(?P<nodes>\d+)\s+(?:II=(?P<ii>\d+)\s+)?(?:traces=(?P<tr>\d+)\s+)?"
    r"(?:run=(?P<run>\d+)\s+)?(?:matches=(?P<m>\d+)\s+)?(?:mismatches=(?P<mm>\d+)\s+)?"
    r"(?:no_result=(?P<nr>\d+)\s+)?\s*(?P<what>PASS|FAIL|MAP FAILED.*)$")
RE_BAD = re.compile(r"^\[(?P<k>[^\]]+)\]\s+(?:nodes=(?P<nodes>\d+)\s+)?(?:traces=(?P<tr>\d+)\s+)?(?P<what>MAP FAILED.*)$")

ORDER = ["trmm", "sum", "array_add", "fir", "conv2", "mac", "array_cond", "gemm_w1", "hpcg",
         "mults1", "mults2", "gemm", "conv3", "mac2", "conv2d_2x2", "conv2d_3x3",
         "gemm_w2", "gemm_w3", "microspeech_1", "microspeech_2", "microspeech_3", "microspeech_4"]


def parse():
    rows = {}
    for line in io.open(LOG, encoding="utf-8", errors="replace"):
        line = line.strip()
        m = RE_OK.match(line) or RE_BAD.match(line)
        if not m:
            continue
        d = m.groupdict()
        k = d["k"]
        r = {"kernel": k, "nodes": d.get("nodes") or "", "grid": d.get("grid") or "4x4",
             "banks": ("%sx%s" % (d["nb"], d["bs"])) if d.get("nb") else "",
             "ii": d.get("ii") or "", "traces": d.get("tr") or "", "run": d.get("run") or "",
             "matches": d.get("m") or "", "mismatches": d.get("mm") or "",
             "no_result": d.get("nr") or "",
             "verdict": "PASS" if d["what"] == "PASS" else ("FAIL" if d["what"] == "FAIL" else "MAP FAILED")}
        rows[k] = r
    return rows


def main():
    rows = parse()
    keys = [k for k in ORDER if k in rows] + [k for k in sorted(rows) if k not in ORDER]
    print("%-14s %6s %5s %3s %8s %-5s %s" % ("kernel", "nodes", "banks", "II", "run/traces", "verdict", "matches/mismatches"))
    npass = 0
    for k in keys:
        r = rows[k]
        if r["verdict"] == "PASS":
            npass += 1
        rt = "%s/%s" % (r["run"], r["traces"]) if r["run"] else r["traces"]
        print("%-14s %6s %5s %3s %10s %-5s %s" % (
            k, r["nodes"], r["banks"], r["ii"], rt, r["verdict"],
            "%s/%s" % (r["matches"], r["mismatches"]) if r["matches"] else r["no_result"] or "-"))
    print("\npass %d / %d" % (npass, len(keys)))
    if keys:
        with io.open(OUT, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["kernel", "nodes", "grid", "banks", "ii", "traces", "run",
                                               "matches", "mismatches", "no_result", "verdict"])
            w.writeheader()
            for k in keys:
                w.writerow(rows[k])
        print("wrote", OUT)


if __name__ == "__main__":
    main()
