#!/usr/bin/env python3
"""Single-knob experiment: does the phase of the loop-exit comparator decide the hang?

mac at II=4 hangs with the tight model.  The only structural difference that
matters for termination is where the comparator (node 5, CMP) sits relative to
the loop-end STOREB (node 20019): the hang placement has CMP at (0,1,t=1), the
terminating one at (1,2,t=2).

So keep the whole hanging placement and move only the CMP's phase, 0..3, and see
which phases terminate.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from sol import adapt, schema  # noqa: E402


def load_pins(path):
    out = {}
    for line in open(path):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        p = line.split()
        if len(p) == 4:
            out[int(p[0])] = [int(p[1]), int(p[2]), int(p[3])]
    return out


def main():
    kernel = sys.argv[1]
    pins_path = sys.argv[2]
    node = int(sys.argv[3])
    ii = int(sys.argv[4]) if len(sys.argv) > 4 else 4
    kdir = os.path.join(ROOT, "out", kernel)
    xdim, ydim = adapt.arch_dims(os.path.join(kdir, "arch.json"))
    base = load_pins(pins_path)
    tmp = "/tmp/knob_%s_%d" % (kernel, node)
    os.makedirs(tmp, exist_ok=True)
    for t in range(ii):
        place = dict(base)
        place[node] = [place[node][0], place[node][1], t]
        sol = schema.Solution(kernel=kernel, xdim=xdim, ydim=ydim, freedom="L1",
                              ii=ii,
                              placement=[{"node": n, "x": p[0], "y": p[1], "t": p[2]}
                                         for n, p in sorted(place.items())],
                              routing=[], metrics={},
                              provenance={"knob": "phase of node %d" % node})
        path = os.path.join(tmp, "phase%d.json" % t)
        sol.save(path)
        out = subprocess.run(
            [os.path.join(ROOT, ".venv/bin/python"), "tools/sol/evaluate.py",
             "--kernel", kdir, "--sol", path, "--timeout-sim", "120", "--quiet"],
            cwd=ROOT, capture_output=True, text=True, env=dict(os.environ, SIMCAP="200000"))
        line = (out.stdout or out.stderr).strip().splitlines()
        print("  t=%-2d rc=%-2d %s" % (t, out.returncode, line[-1] if line else "?"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
