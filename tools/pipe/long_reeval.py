#!/usr/bin/env python3
"""Re-evaluate the routed solutions a long_solve run saved, and say why a
refused one was refused.

Two things the first evaluation cannot tell apart:

  * "mapper refused" covers three different events: the replay rejected a
    path, the mapper gave up at the requested II, or the placement and every
    route were accepted and the bitstream emitter then hit an assertion.
  * A same-PE edge collapsed to its bare sink port.  The emitter resolves an
    ALU operand by comparing (node, latency) on the operand port with the
    candidate sources.  In inject mode the datapath output FU0.DP0.T carries
    the latency assignNode gave it, which is the phase; an edge that crosses
    an iteration boundary arrives II later, so nothing matches.  Writing the
    FU0.DP0.T step into the path makes the replay stamp the right latency.

So every solution is evaluated twice, as saved and with that step restored.
Solver timings are not touched: this only replays what was already solved.
"""
import csv
import glob
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
EVAL = os.path.join(ROOT, "tools", "sol", "evaluate.py")
COLS = ["kernel", "tag", "placing", "edges", "same_pe_edges",
        "as_saved", "as_saved_reason", "with_dp_step", "with_dp_step_reason"]


def restore_dp_step(sol):
    """Give every single-step (same PE, same cycle) edge its FU0.DP0.T step."""
    n = 0
    for r in sol["routing"]:
        p = r["path"]
        if len(p) == 1 and p[0][3] != "FU0.DP0.T":
            r["path"] = [[p[0][0], p[0][1], p[0][2], "FU0.DP0.T"]] + p
            n += 1
    return n


def reason(scratch):
    """Why the mapper did not produce a bitstream, from its own log."""
    log = os.path.join(scratch or "", "map.log")
    if not os.path.isfile(log):
        return ""
    s = open(log, errors="replace").read()
    m = re.search(r"PathFinderMapper\.cpp:(\d+): .*printHyCUBEBinary.*Assertion", s)
    if m:
        ok = re.search(r"INJECT: placed (\d+) node\(s\), routed (\d+) edge", s)
        return "emitter assertion at :%s%s" % (
            m.group(1), " (after %s edges were accepted)" % ok.group(2) if ok else "")
    m = re.search(r"(PORTPATH: edge [^\n]*|INJECT: could not [^\n]*|BUILDPATH: [^\n]*)", s)
    if m:
        return m.group(1)[:110]
    m = re.search(r"Assertion `([^']*)' failed", s)
    if m:
        return "assertion: " + m.group(1)[:80]
    if "FAILFAST" in s:
        return "infeasible at the requested II"
    return ""


def evaluate(kernel, sol_path, timeout_sim):
    rep = sol_path + ".report.json"
    if os.path.exists(rep):
        os.remove(rep)
    subprocess.run([sys.executable, EVAL, "--kernel", os.path.join(ROOT, "out", kernel),
                    "--sol", sol_path, "--timeout-sim", str(timeout_sim), "--keep",
                    "-o", rep, "--quiet"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if not os.path.isfile(rep):
        return "error", "no report"
    r = json.load(open(rep))
    if r.get("ok"):
        return "PASS %s/%s" % (r["matches"], r["mismatches"]), ""
    if r.get("matches") is not None and r.get("mismatches") is not None:
        return "%s/%s" % (r["matches"], r["mismatches"]), "wrong values"
    err = r.get("error") or ""
    if "never terminated" in err:
        return "sim hang", "loop-end sentinel never written"
    if r.get("stage") == "sim":
        m = re.search(r"Assertion `([^']*)'", err)
        return "sim assert", (m.group(1) if m else err)[:80]
    return "refused", reason(r.get("scratch")) or err[:80]


def main():
    out_dir = os.path.abspath(sys.argv[1])
    csv_path = sys.argv[2] if len(sys.argv) > 2 else os.path.join(out_dir, "reeval.csv")
    work = os.path.join(out_dir, "reeval")
    os.makedirs(work, exist_ok=True)
    rows = []
    for f in sorted(glob.glob(os.path.join(out_dir, "*.route.solution.json"))):
        base = os.path.basename(f)[:-len(".route.solution.json")]
        parts = base.split("__")
        kernel, stage = parts[0], parts[1]
        tag = parts[2] if len(parts) > 2 else ""
        sol = json.load(open(f))
        a_path = os.path.join(work, base + ".saved.json")
        json.dump(sol, open(a_path, "w"))
        n = restore_dp_step(sol)
        b_path = os.path.join(work, base + ".dpstep.json")
        json.dump(sol, open(b_path, "w"))
        a, ar = evaluate(kernel, a_path, 60)
        b, br = (a, ar) if n == 0 else evaluate(kernel, b_path, 60)
        rows.append({"kernel": kernel, "tag": tag,
                     "placing": "PathFinder" if stage == "route-native" else "CP-SAT",
                     "edges": len(sol["routing"]), "same_pe_edges": n,
                     "as_saved": a, "as_saved_reason": ar,
                     "with_dp_step": b, "with_dp_step_reason": br})
        print("%-14s %-4s %-10s edges=%-3d same-PE=%-2d | %-12s %-44s | %-12s %s" % (
            kernel, tag, rows[-1]["placing"], len(sol["routing"]), n, a, ar[:44], b, br[:60]))
        sys.stdout.flush()
    with open(csv_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    print("%d solution(s) -> %s" % (len(rows), csv_path))


if __name__ == "__main__":
    main()
