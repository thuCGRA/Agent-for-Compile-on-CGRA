"""Seed: grow the pinned set along the dependence chain, stop where unsure.

Same idea as ``seed_pin_mem`` but taken further: pin the memory operations (their
row is forced by the bank) and then the arithmetic nodes in dependence order,
placing each next to the parent it reads from and one column to the right, so the
mapper has less freedom to spend and less reason to disagree.

The interesting part is where it stops.  Pinning a node the mapper would have
placed elsewhere does not fail the kernel -- the pin is simply dropped and the
node is not counted -- but it does not earn anything either, so the policy is
only worth the nodes it gets right.
"""

import _lib


# EVOLVE-BLOCK-START
def plan(prob):
    nodes = _lib.parse_dfg(prob["dfg"])
    arch = _lib.parse_arch(prob["arch"])
    ii = int(prob.get("incumbent_ii") or prob.get("bound") or 4)
    xdim, ydim = arch["xdim"], arch["ydim"]

    order = [i for i in _lib.topo(nodes) if i is not None]
    pins, xy, taken = {}, {}, set()

    for idx in order:
        n = nodes[idx]
        if _lib.is_mem(n["op"]):
            bank = arch["var_bank"].get(n.get("var"))
            rows = arch["bank_pes"].get(bank) or sorted(arch["mem"])
            picks = [c for c in rows if c not in taken]
            pick = picks[0] if picks else rows[0]
        else:
            col = 1 + (len(xy) % max(1, xdim - 1))
            parents = [xy[p] for p in n["ins"] if p in xy]
            if parents:
                px, py = parents[-1]
                col = min(xdim - 1, max(1, px + (1 if px + 1 < xdim and (px + 1, py) not in taken else 0)))
                rows = [py] + [y for y in range(ydim) if y != py]
            else:
                rows = list(range(ydim))
            pick = None
            for y in rows:
                c = (col, y)
                if c not in taken:
                    pick = c
                    break
            if pick is None:
                pick = (col, rows[0])
        xy[idx] = pick
        taken.add(pick)
        pins[idx] = (pick[0], pick[1], -1)

    return pins, ii
# EVOLVE-BLOCK-END


def place(prob):
    pins, ii = plan(prob)
    return {"ii": ii, "pins": pins, "note": "pinned %d nodes by chain" % len(pins)}