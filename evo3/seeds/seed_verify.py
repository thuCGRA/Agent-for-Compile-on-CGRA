"""Seed: propose a geometry, let the backend veto it, fall back when it does.

Neither pure geometry nor pure "ask PathFinder" is a good policy: geometry is
free but usually wrong about phases, and asking PathFinder is right but costs a
full mapping run.  This seed does both -- it proposes a placement, spends one
mapper call to find out whether that placement is routable, and keeps the answer
only if the backend agrees.

Two properties make it a useful island start.  It cannot lose to the baseline
by more than the cost of one rejected probe, and it converts "learn to place
well" into a question the search can actually see the answer to, because a
rejected proposal is visible in the returned note rather than silently zero.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib  # noqa: E402


# ------------------------------------------------------------ EVOLVE-BLOCK-START

def geometry(nodes, arch, ii):
    """Spread by depth along x, by slot along y; children near their parents."""
    xy, taken = {}, set()
    for idx in _lib.topo(nodes):
        n = nodes[idx]
        kind = arch["mem"] if _lib.is_mem(n["op"]) else arch["alu"]
        cands = []
        for p in n["ins"]:
            if p not in xy:
                continue
            px, py = xy[p]
            cands += [(px + 1, py), (px, py + 1), (px, py - 1)]
        for c in cands:
            if c in kind and c not in taken:
                xy[idx] = c
                break
        if idx in xy:
            taken.add(xy[idx])
            continue
        for c in sorted(kind, key=lambda c: (c[0], c[1])):
            if c not in taken:
                xy[idx] = c
                taken.add(c)
                break
    return xy


def place(prob):
    nodes = _lib.parse_dfg(prob["dfg"])
    arch = _lib.parse_arch(prob["arch"])
    ii = int(prob.get("incumbent_ii") or prob.get("bound") or 4)

    xy = geometry(nodes, arch, ii)
    if len(xy) == len(nodes):
        t = _lib.propagate_t(nodes, xy, ii, arch)
        probe = {i: (xy[i][0], xy[i][1], int(t[i])) for i in xy}
        got_ii, got, log = _lib.call_mapper(prob, pins=probe, ii=ii,
                                            timeout=prob.get("place_timeout", 60))
        if got and len(got) == len(nodes):
            return {"ii": got_ii, "pins": got, "note": "own geometry, accepted"}

    got_ii, got, log = _lib.call_mapper(prob, timeout=prob.get("place_timeout", 60))
    if got:
        return {"ii": got_ii, "pins": got, "note": "fallback to backend"}
    return {"ii": ii, "pins": {}, "note": "no placement"}

# -------------------------------------------------------------- EVOLVE-BLOCK-END