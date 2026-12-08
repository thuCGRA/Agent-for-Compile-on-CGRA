"""Seed: keep every edge a short hop, then let the hop count decide the phase.

The bet is that what makes a placement rejectable is not congestion but hop
count: PathFinder derives a phase from the accumulated latency and hops, so a
placement whose children sit next to their parents has a phase that survives the
mapper's own estimate.  Load balance is the enemy here -- spreading nodes over
the array is exactly what makes hop counts large.

The proposal is probed once against the backend before it is trusted.  A rejected
proposal is not fatal: the seed falls back to asking PathFinder, so the island
starts near the baseline and the only thing left to evolve is whether the
geometry earns its keep.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib  # noqa: E402


# ------------------------------------------------------------ EVOLVE-BLOCK-START

def geometry(nodes, arch, ii):
    xy, taken = {}, set()

    def free(c):
        return c not in taken and 0 <= c[0] < arch["xdim"] and 0 <= c[1] < arch["ydim"]

    for idx in _lib.topo(nodes):
        n = nodes[idx]
        if _lib.is_mem(n["op"]):
            bank = arch["var_bank"].get("B", arch["var_bank"].get("A", 0))
            pool = arch["bank_pes"].get(bank) or sorted(arch["mem"])
        else:
            pool = sorted(arch["alu"])

        want = []
        for p in n["ins"]:
            if p not in xy:
                continue
            px, py = xy[p]
            want += [(px + 1, py), (px, py + 1), (px, py - 1), (px - 1, py)]

        pick = None
        for c in want:
            if c in pool and free(c):
                pick = c
                break
        if pick is None:
            best = None
            for c in pool:
                if not free(c):
                    continue
                score = sum(_lib.dist(c, xy[p]) for p in n["ins"] if p in xy)
                score += 0.01 * c[0]
                if best is None or score < best[0]:
                    best = (score, c)
            pick = best[1] if best else pool[idx % len(pool)]
        xy[idx] = pick
        taken.add(pick)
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
            return {"ii": got_ii, "pins": got, "note": "chain geometry accepted"}

    got_ii, got, log = _lib.call_mapper(prob, timeout=prob.get("place_timeout", 60))
    if got:
        return {"ii": got_ii, "pins": got, "note": "chain geometry rejected, fallback"}
    return {"ii": ii, "pins": {}, "note": "no placement"}

# -------------------------------------------------------------- EVOLVE-BLOCK-END