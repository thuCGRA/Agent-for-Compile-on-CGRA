#!/usr/bin/env python3
"""The CEGIS nogood clause is silently empty: it looks the slot up with a 3-tuple
while `at` / `slot_index` are keyed by `((x, y), t)`.

    for fb in forbidden or []:
        x, y, t = fb[n.idx]
        if (x, y, t) in slot_index:          # <-- never true
            lits.append(at[(n.idx, (x, y, t))].Not())

So every "this placement is unroutable, forbid it" clause was dropped on the
floor and the loop in tools/ilp/cegis.py could never learn anything.  Fix the
key, and keep the harmless guard for stale entries.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
P = os.path.join(HERE, "ilp_mapper.py")
MARK = "        # CEGIS_KEY:"

OLD = """            x, y, t = fb[n.idx]
            if (x, y, t) in slot_index:
                lits.append(at[(n.idx, (x, y, t))].Not())
"""

NEW = """            x, y, t = fb[n.idx]
            # CEGIS_KEY: `at` is keyed by ((x, y), t); the old 3-tuple lookup
            # never matched, so every nogood clause was dropped and the CEGIS
            # loop in tools/ilp/cegis.py could never learn anything.
            if ((x, y), t) in slot_index:
                lits.append(at[(n.idx, ((x, y), t))].Not())
"""


def main():
    src = open(P).read()
    if MARK in src:
        print("already patched: %s" % P)
        return 0
    if src.count(OLD) != 1:
        print("anchor not unique/found (%d)" % src.count(OLD), file=sys.stderr)
        return 1
    open(P, "w").write(src.replace(OLD, NEW, 1))
    print("patched %s (CEGIS nogood key)" % P)
    return 0


if __name__ == "__main__":
    sys.exit(main())
