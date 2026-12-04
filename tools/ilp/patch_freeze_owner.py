#!/usr/bin/env python3
"""Freeze must be producer-aware.

MRRG_FREEZE_SOL forbade a free edge from touching ANY port a frozen edge
visits.  But routing is multicast: 0>14, 0>15 and 0>16 leave producer 0 through
the same output port and share a prefix.  If 0>15 is frozen and 0>14 is free,
0>14 was barred from its own producer's fan-out trunk and had to detour, which
is what made the per-cycle hop bound look infeasible on native routings.

A frozen port is now forbidden only to *other* producers.
"""
import io
import os
import sys

P = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mrrg_router.py")

EDITS = [
    ("    edges, nodes, routes = set(), set(), []\n",
     "    edges, nodes, routes = set(), set(), []\n"
     "    owner = {}  # FREEZE_OWNER: port -> producers already using it\n"),
    ("            nodes.add((int(x), int(y), int(t) % ii, port))\n",
     "            nodes.add((int(x), int(y), int(t) % ii, port))\n"
     "            owner.setdefault((int(x), int(y), int(t) % ii, port),\n"
     "                             set()).add(r[\"src\"])\n"),
    ('    return {"edges": edges, "nodes": nodes, "routes": routes}\n',
     '    return {"edges": edges, "nodes": nodes, "routes": routes,\n'
     '            "owner": owner}\n'),
    ("        for nd in _freeze[\"nodes\"] - _mine:\n"
     "            if nd in users:\n"
     "                model.Add(sum(users[nd]) == 0)\n",
     "        # FREEZE_OWNER: a frozen port is closed to other producers only; the\n"
     "        # same producer may share its own fan-out trunk (multicast).\n"
     "        for (p, nd), var in y.items():\n"
     "            if nd in _mine:\n"
     "                continue\n"
     "            _own = _freeze[\"owner\"].get(nd)\n"
     "            if _own is not None and p not in _own:\n"
     "                model.Add(var == 0)\n"),
]


def main():
    src = io.open(P, encoding="utf-8").read()
    if "FREEZE_OWNER" in src:
        print("already patched")
        return 0
    for old, new in EDITS:
        if src.count(old) != 1:
            print("anchor not unique (%d): %s" % (src.count(old), old.strip()[:50]))
            return 1
        src = src.replace(old, new, 1)
    io.open(P, "w", encoding="utf-8").write(src)
    print("patched", P)
    return 0


if __name__ == "__main__":
    sys.exit(main())
