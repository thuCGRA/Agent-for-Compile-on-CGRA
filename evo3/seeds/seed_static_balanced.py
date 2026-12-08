"""Seed: phase-aware, load-balanced constructive static spatial placement.

Places every node to a PE without consulting the router (t = -1 so PathFinder
derives exact phases). Tracks an estimated arrival time per node (asap / parent
arrival + latency + hop distance) and avoids placing two nodes with the same
modulo-II phase on the same PE, preventing slot collisions that stall routing.
"""

import _lib


# EVOLVE-BLOCK-START
def plan(prob):
    nodes = _lib.parse_dfg(prob["dfg"])
    arch = _lib.parse_arch(prob["arch"])
    ii = int(prob.get("incumbent_ii") or prob.get("bound") or 4)
    alu_pes = sorted(arch["alu"])
    mem_pes = sorted(arch["mem"])

    # Topological order ignoring loop-carried nextiter edges, critical path first
    indeg = {i: 0 for i in nodes}
    nextiter_set = {}
    for u, n in nodes.items():
        ni = set(n.get("nextiter_outs") or [])
        nextiter_set[u] = ni
        for v in n["outs"]:
            if v in indeg and v not in ni:
                indeg[v] += 1

    def prio(i):
        n = nodes[i]
        slack = n.get("alap", n["asap"]) - n["asap"]
        return (n["asap"], slack, -len(n["outs"]), i)

    ready = sorted([i for i, d in indeg.items() if d == 0], key=prio)
    order = []
    while ready:
        u = ready.pop(0)
        order.append(u)
        ni = nextiter_set[u]
        for v in nodes[u]["outs"]:
            if v in indeg and v not in ni:
                indeg[v] -= 1
                if indeg[v] == 0:
                    ready.append(v)
        ready.sort(key=prio)
    seen = set(order)
    order += sorted((i for i in nodes if i not in seen), key=prio)

    xy = {}
    est_t = {}
    load = {}
    used_slots = set()  # (x, y, phase)
    pins = {}

    for idx in order:
        n = nodes[idx]
        p_ids = [p for p in n["ins"] if p in xy]
        if _lib.is_mem(n["op"]):
            bank = arch["var_bank"].get(n.get("var"))
            cands = arch["bank_pes"].get(bank) or mem_pes
        else:
            cands = alu_pes

        def est_arrival(c):
            if not p_ids:
                return n["asap"]
            best = 0
            for p in p_ids:
                on_mem = xy[p] in arch["mem"]
                lat = _lib.lat_of(arch, nodes[p]["op"], on_mem)
                arr = est_t[p] + lat + _lib.dist(xy[p], c)
                if arr > best:
                    best = arr
            return best

        def cost(c):
            ld = load.get(c, 0)
            arr = est_arrival(c)
            ph = arr % ii
            slot_clash = 1 if (c[0], c[1], ph) in used_slots else 0
            asap_clash = 1 if (c[0], c[1], n["asap"] % ii) in used_slots else 0
            over_cap = 1 if ld >= ii else 0
            wl = sum(_lib.dist(c, xy[p]) for p in p_ids)
            center = 0.05 * (abs(c[0] - 1.5) + abs(c[1] - 1.5))
            return (over_cap, slot_clash, asap_clash, wl + 0.8 * ld + center, ld, c[0], c[1])

        pick = min(cands, key=cost)
        arr = est_arrival(pick)
        xy[idx] = pick
        est_t[idx] = arr
        load[pick] = load.get(pick, 0) + 1
        used_slots.add((pick[0], pick[1], arr % ii))
        pins[idx] = (pick[0], pick[1], -1)

    return pins, ii
# EVOLVE-BLOCK-END


def place(prob):
    pins, ii = plan(prob)
    return {"ii": ii, "pins": pins, "note": "static balanced %d pins" % len(pins)}
