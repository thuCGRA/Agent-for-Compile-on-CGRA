"""Seed: pin what a placement policy can be sure of, leave the rest.

The score credits covered nodes, so the way up is to name the nodes whose
position is forced by the algorithm and stay quiet about the ones that are a
matter of taste.  This seed names exactly the memory operations, because their
row is fixed by the bank they address: bank 0 lives on y in {0,1}, bank 1 on
y in {2,3}.  Everything else -- all the arithmetic -- is left to the mapper.

It is the low rung of the ladder: small coverage, almost no cost, and it cannot
lose the kernel, because the mapper finishes the placement.
"""

import _lib


# EVOLVE-BLOCK-START
def plan(prob):
    nodes = _lib.parse_dfg(prob["dfg"])
    arch = _lib.parse_arch(prob["arch"])
    ii = int(prob.get("incumbent_ii") or prob.get("bound") or 4)

    pins = {}
    used = {}
    for idx in _lib.topo(nodes):
        n = nodes[idx]
        if not _lib.is_mem(n["op"]):
            continue
        bank = arch["var_bank"].get(n.get("var"))
        rows = arch["bank_pes"].get(bank) or sorted(arch["mem"])
        # spread the memory ops of one bank over its own physical PEs
        k = used.get(bank, 0)
        used[bank] = k + 1
        x, y = rows[k % len(rows)]
        pins[idx] = (x, y, -1)
    return pins, ii
# EVOLVE-BLOCK-END


def place(prob):
    pins, ii = plan(prob)
    return {"ii": ii, "pins": pins, "note": "pinned %d memory nodes" % len(pins)}