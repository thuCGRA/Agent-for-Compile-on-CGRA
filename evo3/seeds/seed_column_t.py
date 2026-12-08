"""Seed: a column is a phase, a row is a slot within that phase.

On HyCUBE an edge that crosses a column costs at least one hop, so putting a
node in column c and giving it time c makes every hop count equal to the column
difference -- a placement whose phase is almost tautologically the one the
router derives.  Rows exist only so two nodes of the same phase do not need the
same PE; memory nodes are confined to the column-0 PE that reaches their bank.

As with the chain seed, the proposal is probed rather than believed, and the
island is seeded with the backend's answer when the proposal is refused.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib  # noqa: E402


# ------------------------------------------------------------ EVOLVE-BLOCK-START

def geometry(nodes, arch, ii):
    xy, t, occ = {}, {}, set()
    for idx in _lib.topo(nodes):
        n = nodes[idx]
        arrive = 0
        for p in n["ins"]:
            if p not in xy:
                continue
            on_mem = xy[p] in arch["mem"]
            arrive = max(arrive, t[p] + _lib.lat_of(arch, nodes[p]["op"], on_mem))
        phase = arrive % ii
        col = max(0, min(arch["xdim"] - 1, phase))

        kind = arch["mem"] if _lib.is_mem(n["op"]) else arch["alu"]
        pool = sorted(c for c in kind if c[0] == col) or sorted(kind)
        pick = None
        for c in pool:
            if (c, phase) not in occ:
                pick = c
                break
        if pick is None:
            pick = pool[idx % len(pool)]
        xy[idx] = pick
        t[idx] = phase
        occ.add((pick, phase))
    return xy, t


def place(prob):
    nodes = _lib.parse_dfg(prob["dfg"])
    arch = _lib.parse_arch(prob["arch"])
    ii = int(prob.get("incumbent_ii") or prob.get("bound") or 4)

    xy, t = geometry(nodes, arch, ii)
    if len(xy) == len(nodes):
        probe = {i: (xy[i][0], xy[i][1], int(t[i])) for i in xy}
        got_ii, got, log = _lib.call_mapper(prob, pins=probe, ii=ii,
                                            timeout=prob.get("place_timeout", 60))
        if got and len(got) == len(nodes):
            return {"ii": got_ii, "pins": got, "note": "column=phase accepted"}

    got_ii, got, log = _lib.call_mapper(prob, timeout=prob.get("place_timeout", 60))
    if got:
        return {"ii": got_ii, "pins": got, "note": "column=phase rejected, fallback"}
    return {"ii": ii, "pins": {}, "note": "no placement"}

# -------------------------------------------------------------- EVOLVE-BLOCK-END