"""Seed: static chain geometry by default; consult PathFinder only on hard DFGs.

Static chain geometry already gets ~0.70-0.88 coverage in milliseconds on most
kernels, but fails on the three kernels where static routing/sim pressure breaks
down (heavy memory/edge pressure or II above the resource bound).

This seed splits the decision cleanly:
  - Default: fast static chain placement (memory ops on column 0, arithmetic
    grown across rows, t = -1, zero consultation time).
  - Hard DFGs (incumbent_ii > bound, or heavy memory/edge load): consult
    PathFinder at incumbent_ii and return its placement.

Evolution can improve both halves: the static placement heuristic (raising
coverage on the static kernels or rescuing more kernels without consultation)
and the consultation threshold.
"""

import _lib


# EVOLVE-BLOCK-START
def _is_hard(prob, nodes):
    """Decide from DFG/II structure alone whether to consult PathFinder."""
    ii = int(prob.get("incumbent_ii") or 0)
    bound = int(prob.get("bound") or 0)
    if ii > bound > 0:
        return True
    n_nodes = len(nodes)
    n_mem = sum(1 for n in nodes.values() if _lib.is_mem(n["op"]))
    n_edges = sum(len(n["ins"]) for n in nodes.values())
    if n_mem >= 8 and n_nodes <= 30:
        return True
    if n_edges >= 48:
        return True
    return False


def _static_chain(nodes, arch):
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
                step = 1 if (px + 1 < xdim and (px + 1, py) not in taken) else 0
                col = min(xdim - 1, max(1, px + step))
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
    return pins


def plan(prob):
    nodes = _lib.parse_dfg(prob["dfg"])
    arch = _lib.parse_arch(prob["arch"])
    ii = int(prob.get("incumbent_ii") or prob.get("bound") or 4)

    if _is_hard(prob, nodes):
        got_ii, got, _log = _lib.call_mapper(
            prob, ii=ii, timeout=prob.get("place_timeout", 45))
        if got and got_ii:
            return got, got_ii, "hybrid-pf (%d pins)" % len(got)

    pins = _static_chain(nodes, arch)
    return pins, ii, "hybrid-static (%d pins)" % len(pins)
# EVOLVE-BLOCK-END


def place(prob):
    pins, ii, note = plan(prob)
    return {"ii": ii, "pins": pins, "note": note}
