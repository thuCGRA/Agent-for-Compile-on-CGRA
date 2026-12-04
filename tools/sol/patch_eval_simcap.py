#!/usr/bin/env python3
"""Make "the simulation never terminates" a first-class verdict in evaluate.py.

A configuration whose loop-exit STORE never fires leaves hycube_sim spinning on

    while(dmem[MEM_SIZE/2-1] == 0) executeCycle(count++);

So far that surfaced as `timeout after 300s`, which is indistinguishable from a
merely slow simulation, costs 5 minutes per cell and tells nobody which stage
died.  The simulator now has a cycle cap (SIMCAP / -N); this wires it into the
single evaluator:

  * evaluate() takes `simcap` (default 200000) and exports SIMCAP to the child,
  * a "SIMCAP:" line becomes stage="hang", exit code 2,
  * `--simcap 0` restores the old unlimited behaviour.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
P = os.path.join(ROOT, "tools", "sol", "evaluate.py")
MARK = "# SIMCAP:"

EDITS = [
    ("def run(argv, cwd, timeout):",
     "def run(argv, cwd, timeout, env=None):  # SIMCAP: env for the child"),

    ("""        proc = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT)""",
     """        proc = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, env=env)"""),

    ("""def evaluate(sol, kernel_dir, binaries, mem=None, timeout_map=300.0,
             timeout_sim=300.0, trace=None, mem_alloc=None, label="",
             keep=False):""",
     """def evaluate(sol, kernel_dir, binaries, mem=None, timeout_map=300.0,
             timeout_sim=300.0, trace=None, mem_alloc=None, label="",
             keep=False, simcap=200000):
    # SIMCAP: 0 = no cap (old behaviour: a hang looks like a slow simulation)."""),

    ("""        rc, log, wall = run(argv, scratch, timeout_sim)""",
     """        # SIMCAP: a configuration that never writes the loop-end sentinel spins
        # forever inside the simulator; cap it so "hang" is a verdict, not a timeout.
        sim_env = dict(os.environ)
        if simcap:
            sim_env["SIMCAP"] = str(int(simcap))
        rc, log, wall = run(argv, scratch, timeout_sim, env=sim_env)"""),

    ("""        m = RE_SIM.search(log)
        if not m:
            return rep.fail("sim", "no Matches/Mismatches line: %s" % log.strip()[:200])""",
     """        m = RE_SIM.search(log)
        if not m and "SIMCAP:" in log:
            # SIMCAP: the kernel ran off the cycle cap instead of writing the
            # loop-end sentinel, i.e. the emitted program never terminates.
            rep.set(stage="hang")
            rep.set(ok=False)
            rep.set(error="simulation never terminated within %d cycles: %s"
                     % (int(simcap), log.strip().splitlines()[-1][:160]))
            rep.set(wall_total=round(time.time() - t_start, 2))
            return rep
        if not m:
            return rep.fail("sim", "no Matches/Mismatches line: %s" % log.strip()[:200])"""),

    ("""    ap.add_argument("--timeout-sim", type=float, default=300.0)""",
     """    ap.add_argument("--timeout-sim", type=float, default=300.0)
    ap.add_argument("--simcap", type=int, default=200000,
                    help="simulator cycle cap; 0 disables it.  A capped run fails "
                         "in seconds with stage=hang instead of timing out")"""),

    ("""                   trace=args.trace, mem_alloc=args.mem_alloc, label=label,
                   keep=args.keep)""",
     """                   trace=args.trace, mem_alloc=args.mem_alloc, label=label,
                   keep=args.keep, simcap=args.simcap)"""),

    ("""    code = rep.close(0 if rep.data["ok"] else
                     (2 if rep.data["stage"] == "done" else""",
     """    code = rep.close(0 if rep.data["ok"] else
                     (2 if rep.data["stage"] in ("done", "hang") else"""),
]


def main():
    src = open(P).read()
    if MARK in src:
        print("already patched: %s" % P)
        return 0
    for old, new in EDITS:
        n = src.count(old)
        if n != 1:
            print("anchor not unique/found (%d): %r" % (n, old[:70]), file=sys.stderr)
            return 1
        src = src.replace(old, new, 1)
    open(P, "w").write(src)
    print("patched %s (SIMCAP verdict)" % P)
    return 0


if __name__ == "__main__":
    sys.exit(main())
