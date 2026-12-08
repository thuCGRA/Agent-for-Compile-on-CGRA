"""Seed: deterministic pure-Python simulated annealing spatial placer.

Optimizes a capacity-respecting, bank-respecting 2D placement over Manhattan
wirelength (weighted higher on loop-carried recurrence and critical-path edges)
plus load-spreading penalty, in a few milliseconds of Python. Leaves cycle t=-1
to PathFinder.
"""

import math
import random
import _lib


# EVOLVE-BLOCK-START
def plan(prob):
    nodes = _lib.parse_dfg(prob["dfg"])
    arch = _lib.parse_arch(prob["arch"])
    ii = int(prob.get("incumbent_ii") or prob.get("bound") or 4)
    alu_pes = sorted(arch["alu"])
    mem_pes = sorted(arch["mem"])
    rng = random.Random(0)

    # Allowed PE domain per node
    domains = {}
    for idx, n in nodes.items():
        if _lib.is_mem(n["op"]):
            bank = arch["var_bank"].get(n.get("var"))
            domains[idx] = list(arch["bank_pes"].get(bank) or mem_pes)
        else:
            domains[idx] = list(alu_pes)

    # Weighted undirected adjacency for wirelength energy
    adj = {i: [] for i in nodes}
    for u, n in nodes.items():
        ni = set(n.get("nextiter_outs") or [])
        slack_u = n.get("alap", n["asap"]) - n["asap"]
        for v in n["outs"]:
            if v not in nodes or v == u:
                continue
            w = 1.0
            if v in ni:
                w = 2.0
            elif slack_u == 0 and (nodes[v].get("alap", nodes[v]["asap"]) - nodes[v]["asap"]) == 0:
                w = 1.5
            adj[u].append((v, w))
            adj[v].append((u, w))

    # Initial feasible placement: balanced round-robin in topological order
    order = _lib.topo(nodes)
    xy = {}
    load = {}
    for idx in order:
        dom = domains[idx]
        parents = [xy[p] for p in nodes[idx]["ins"] if p in xy]
        under = [c for c in dom if load.get(c, 0) < ii] or dom
        pick = min(under, key=lambda c: (load.get(c, 0), sum(_lib.dist(c, p) for p in parents), c))
        xy[idx] = pick
        load[pick] = load.get(pick, 0) + 1

    def pe_pen(cnt):
        if cnt <= ii:
            return 0.35 * cnt * cnt
        return 0.35 * ii * ii + 25.0 * (cnt - ii)

    def edge_cost(u, pos):
        s = 0.0
        px, py = pos
        for v, w in adj[u]:
            vx, vy = xy[v]
            s += w * (abs(px - vx) + abs(py - vy))
        return s

    # Deterministic simulated annealing over moves and swaps
    node_list = sorted(nodes)
    movable = [u for u in node_list if len(domains[u]) > 1]
    n_steps = min(2500, max(400, 60 * len(node_list)))
    t0, t1 = 2.5, 0.05

    best_xy = dict(xy)
    def total_energy():
        e = 0.0
        for u in node_list:
            e += 0.5 * edge_cost(u, xy[u])
        for c in load.values():
            e += pe_pen(c)
        return e

    cur_e = total_energy()
    best_e = cur_e

    if movable:
        for step in range(n_steps):
            frac = step / float(max(1, n_steps - 1))
            temp = t0 * ((t1 / t0) ** frac)
            u = movable[rng.randrange(len(movable))]
            old_p = xy[u]
            dom = domains[u]
            new_p = dom[rng.randrange(len(dom))]
            if new_p == old_p:
                continue
            c_old = load.get(old_p, 0)
            c_new = load.get(new_p, 0)
            de = (edge_cost(u, new_p) - edge_cost(u, old_p))
            de += (pe_pen(c_old - 1) + pe_pen(c_new + 1) - pe_pen(c_old) - pe_pen(c_new))
            if de <= 0.0 or rng.random() < math.exp(-de / temp):
                xy[u] = new_p
                load[old_p] = c_old - 1
                load[new_p] = c_new + 1
                cur_e += de
                if cur_e < best_e:
                    best_e = cur_e
                    best_xy = dict(xy)

    pins = {idx: (best_xy[idx][0], best_xy[idx][1], -1) for idx in node_list}
    return pins, ii
# EVOLVE-BLOCK-END


def place(prob):
    pins, ii = plan(prob)
    return {"ii": ii, "pins": pins, "note": "static SA %d pins" % len(pins)}
