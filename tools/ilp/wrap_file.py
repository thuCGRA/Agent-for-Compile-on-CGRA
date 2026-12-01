"""Write MRRG_WRAP_FILE for a kernel from its reference route.

The router constrains `sum(regs) == need + w*ii` with `need = (t_dst - t_src_out)
% ii`, where `t_src_out` is the producer's *output* cycle (`t_src + op latency`,
2 in a memory column and 1 elsewhere).  This tool counts the register steps of
each reference route and reports the w that makes that identity hold, i.e. the
whole II periods the reference spends waiting inside register files.  That
quantity is invisible in a (x, y, t) placement.
"""
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "sol"))
from sol import adapt  # noqa: E402
from ilp import wrap_info  # noqa: E402


def main():
    kdir = sys.argv[1]
    out = sys.argv[2]
    sol, _log = adapt.from_baseline(kdir)
    ii = sol.ii
    slots = sol.slots()
    mem = wrap_info.mem_pes(os.path.join(kdir, "arch.json"))
    n = 0
    worst = 0
    with io.open(out, "w", encoding="utf-8") as fh:
        fh.write("# src dst wrap  (whole II periods the reference spends in registers)\n")
        for r in sol.routing:
            path = r["path"]
            steps = sum(1 for k in range(1, len(path))
                        if (path[k][2] - path[k - 1][2]) % ii == 1)
            sx, sy, st = slots[r["src"]]
            dt = slots[r["dst"]][2]
            lat = 2 if (sx, sy) in mem else 1
            need = (dt - (st + lat)) % ii
            if steps < need or (steps - need) % ii != 0:
                print("ERROR: edge %d>%d steps=%d need=%d cannot be expressed"
                      % (r["src"], r["dst"], steps, need))
                continue
            w = (steps - need) // ii
            worst = max(worst, w)
            fh.write("%d %d %d\n" % (r["src"], r["dst"], w))
            n += 1
    print("%s: II=%d, %d edge(s), max wrap %d -> %s"
          % (os.path.basename(kdir.rstrip("/")), ii, n, worst, out))


if __name__ == "__main__":
    main()
