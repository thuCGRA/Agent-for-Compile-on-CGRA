"""Record which crossbar direction each placed node's own operands use.

Pass 1 of the two-pass MRRG router leaves crossbar ownership unconstrained and
picks routes freely.  For each edge, only the **last** crossbar on the path is
the one that feeds the consumer's operand port, i.e. the channel the resident op
actually needs; every earlier crossbar on the path belongs to a PE the value only
passes through, and those are precisely the borrows we want pass 2 to avoid.  So
we emit one ``x y t DIR node`` line per edge, taken from its final crossbar.
"""
import sys


def main(argv):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("-o", "--out", required=True)
    args = ap.parse_args(argv)

    seen = set()
    for ln in open(args.path):
        t = ln.split()
        if not t or t[0].startswith("#"):
            continue
        dst = int(t[1])
        n = int(t[2])
        steps = []
        i = 3
        for _ in range(n):
            steps.append((int(t[i]), int(t[i + 1]), int(t[i + 2]), t[i + 3]))
            i += 4
        for (x, y, tt, port) in reversed(steps):
            if port.endswith("_XBARI"):
                seen.add((x, y, tt, port[:-6], dst))
                break
    with open(args.out, "w") as fh:
        for (x, y, tt, d, dst) in sorted(seen):
            fh.write("%d %d %d %s %d\n" % (x, y, tt, d, dst))
    print("xbar dirs: %d" % len(seen))


if __name__ == "__main__":
    main(sys.argv[1:])
