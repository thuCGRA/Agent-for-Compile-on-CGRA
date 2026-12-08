"""Seed: size/II-adaptive selective static placer for small AND large DFGs.

Combines deterministic recurrence- and phase-aware spatial placement with
adaptive partial pinning:
  * Small / low-II kernels (n <= 32 and II <= 5): pin all architecture-supported
    nodes (full coverage when routing slack is ample).
  * Large / high-II kernels (n > 32 or II >= 6): place the full graph first so
    every edge guides geometry, then emit pins selectively for the structural
    backbone (memory ops, recurrence-cycle nodes, critical-path / high-degree
    hubs) while capping per-PE pinned load below II - 1 so PathFinder retains
    spatial routing freedom.

All pins use t = -1. Pure static, zero randomness, zero mapper consultation.
"""

import _lib


# EVOLVE-BLOCK-START
def _plan(prob):
    nodes = _lib.parse_dfg(prob["dfg"])
    arch = _lib.parse_arch(prob["arch"])

    def _pint(v):
        try:
            v = int(v)
        except (TypeError, ValueError):
            return None
        return v if v > 0 else None

    ii = _pint(prob.get("incumbent_ii")) or _pint(prob.get("bound")) or 4
    if not nodes:
        return {}, ii

    dist = _lib.dist
    alu_pes = sorted(arch.get("alu") or [])
    mem_pes = sorted(arch.get("mem") or [])
    alu_set = set(alu_pes)
    mem_set = set(mem_pes)
    var_bank = arch.get("var_bank") or {}
    bank_pes = arch.get("bank_pes") or {}
    ops_alu = arch.get("ops_alu") or {}
    ops_mem = arch.get("ops_mem") or {}

    # 1. Host class, domain, latency, architecture op support
    dom = {}
    domset = {}
    is_mem = {}
    lat = {}
    pinnable = set()
    for i, n in nodes.items():
        op = n.get("op")
        in_alu = op in ops_alu
        in_mem = op in ops_mem
        m = _lib.is_mem(op)
        if in_alu and not in_mem:
            m = False
        elif in_mem and not in_alu:
            m = True
        is_mem[i] = m
        if m:
            bank = var_bank.get(n.get("var"))
            cands = [pe for pe in (bank_pes.get(bank) or []) if pe in mem_set] or list(mem_pes)
            L = ops_mem.get(op)
        else:
            cands = list(alu_pes)
            L = ops_alu.get(op)
        if L is None:
            L = _lib.lat_of(arch, op, m)
        lat[i] = max(0, int(L or 1))
        dom[i] = cands
        domset[i] = set(cands)
        if cands and (not (ops_alu or ops_mem) or op in ops_alu or op in ops_mem):
            pinnable.add(i)

    # 2. Topological order, ASAP/slack, recurrence & weighted adjacency
    order = [i for i in _lib.topo(nodes) if i in nodes]
    seen_o = set(order)
    for i in sorted(nodes):
        if i not in seen_o:
            order.append(i)

    asap = {i: int(nodes[i].get("asap", 0) or 0) for i in nodes}
    slack = {i: int(nodes[i].get("alap", asap[i])) - asap[i] for i in nodes}

    rec_pairs = set()
    rec_nodes = set()
    for u, n in nodes.items():
        for v in (n.get("nextiter_outs") or []):
            if v in nodes and v != u:
                rec_pairs.add((u, v))
                rec_nodes.add(u)
                rec_nodes.add(v)
        for p in (n.get("rec_parents") or []):
            if p in nodes and p != u:
                rec_pairs.add((p, u))
                rec_nodes.add(p)
                rec_nodes.add(u)

    adj = {i: [] for i in nodes}
    seen_e = set()
    for u, n in nodes.items():
        for v in (n.get("outs") or []):
            if v not in nodes or v == u:
                continue
            key = (u, v) if u < v else (v, u)
            if key in seen_e:
                continue
            seen_e.add(key)
            if (u, v) in rec_pairs or (v, u) in rec_pairs:
                w = 3.0
            elif slack[u] == 0 and slack[v] == 0:
                w = 2.0
            else:
                w = 1.0
            adj[u].append((v, w))
            adj[v].append((u, w))
    for u, v in sorted(rec_pairs):
        key = (u, v) if u < v else (v, u)
        if key not in seen_e:
            seen_e.add(key)
            adj[u].append((v, 3.0))
            adj[v].append((u, 3.0))

    reclim = {(u, v): max(0, ii - lat[u]) for (u, v) in rec_pairs}

    # Rightward flow target for ALU columns
    xs = sorted(set(c[0] for c in alu_pes)) or [1, 3]
    xlo, xhi = xs[0], xs[-1]
    amin, amax = min(asap.values()), max(asap.values())
    spanf = float(amax - amin) if amax > amin else 0.0
    prefx = {
        i: (0.0 if is_mem[i] else xlo + (xhi - xlo) * ((asap[i] - amin) / spanf if spanf > 0 else 0.0))
        for i in nodes
    }

    # Soft occupancy headroom: tighter slack on larger/higher-II graphs
    soft = max(1, ii - 1)
    def pen(k):
        if k <= 0:
            return 0.0
        e = 0.40 * k * (k - 1.0)
        if k > soft:
            e += 4.0 * (k - soft)
        if k > ii:
            e += 45.0 * (k - ii)
        return e

    # 3. Greedy topological placement over ALL pinnable nodes
    pos = {}
    load = {}
    slots = {}
    for u in order:
        if u not in pinnable:
            continue
        nbr = [(p, w) for (p, w) in adj[u] if p in pos]
        ph = asap[u] % ii
        best = None
        for c in dom[u]:
            k = load.get(c, 0)
            s = pen(k + 1) - pen(k)
            dsum = 0.0
            for p, w in nbr:
                d = dist(c, pos[p])
                dsum += w * d
                lim = reclim.get((u, p))
                if lim is not None and d > lim:
                    dsum += 25.0 * (d - lim)
                lim = reclim.get((p, u))
                if lim is not None and d > lim:
                    dsum += 25.0 * (d - lim)
            clash = 1 if ph in slots.get(c, ()) else 0
            flow = 0.0 if is_mem[u] else 0.3 * abs(c[0] - prefx[u])
            sc = s + dsum + 6.0 * clash + flow
            if best is None or sc < best[0]:
                best = (sc, c)
        if best is not None:
            c = best[1]
            pos[u] = c
            load[c] = load.get(c, 0) + 1
            slots.setdefault(c, set()).add(ph)

    if not pos:
        return {}, ii

    def local_e(u, c):
        s = 0.0
        for v, w in adj[u]:
            pv = pos.get(v)
            if pv is None:
                continue
            d = dist(c, pv)
            s += w * d
            lim = reclim.get((u, v))
            if lim is not None and d > lim:
                s += 25.0 * (d - lim)
            lim = reclim.get((v, u))
            if lim is not None and d > lim:
                s += 25.0 * (d - lim)
        if not is_mem[u]:
            s += 0.3 * abs(c[0] - prefx[u])
        return s

    # 4. Deterministic hill-climb: relocations + adjacent-pair swaps
    for _ in range(8):
        moved = False
        for u in order:
            cu = pos.get(u)
            if cu is None:
                continue
            ku = load[cu]
            base = local_e(u, cu)
            bestc, bestd = None, -1e-9
            for c in dom[u]:
                if c == cu or load.get(c, 0) >= ii:
                    continue
                kc = load.get(c, 0)
                d = (local_e(u, c) - base) + (pen(ku - 1) + pen(kc + 1) - pen(ku) - pen(kc))
                if d < bestd:
                    bestd, bestc = d, c
            if bestc is not None:
                load[cu] -= 1
                load[bestc] = load.get(bestc, 0) + 1
                pos[u] = bestc
                moved = True
        if not moved:
            break

    pairs = sorted({(u, v) for u in nodes for v, _ in adj[u] if u < v})
    for _ in range(3):
        moved = False
        for u, v in pairs:
            cu, cv = pos.get(u), pos.get(v)
            if cu is None or cv is None or cu == cv or is_mem[u] != is_mem[v]:
                continue
            if cv not in domset[u] or cu not in domset[v]:
                continue
            w = next((ww for x, ww in adj[u] if x == v), 0.0)
            d = (local_e(u, cv) - local_e(u, cu)) + (local_e(v, cu) - local_e(v, cv)) + w * dist(cu, cv)
            if d < -1e-9:
                pos[u], pos[v] = cv, cu
                moved = True
        if not moved:
            break

    # 5. Size/II-adaptive pin selection: keep full pins on small low-II graphs,
    #    leave routing slack on dense / high-II graphs.
    n_tot = len(nodes)
    large_or_high_ii = (n_tot > 32) or (ii >= 6)

    if not large_or_high_ii:
        selected = sorted(pos)
    else:
        # Budget scales smoothly: ~60-70% around 36-50 nodes, ~45-55% around 70-80 nodes
        frac = max(0.45, min(0.70, 32.0 / float(n_tot)))
        target = max(len([u for u in pos if is_mem[u]]), int(round(frac * n_tot)))
        pe_cap = max(1, ii - 2) if ii >= 6 else max(1, ii - 1)

        def priority(u):
            deg = len(adj[u])
            return (
                1 if is_mem[u] else 0,
                1 if u in rec_nodes else 0,
                1 if slack[u] == 0 else 0,
                deg,
                -asap[u],
                -u,
            )

        ranked = sorted(pos, key=priority, reverse=True)
        selected = []
        pe_used = {}
        slot_used = set()
        for u in ranked:
            if len(selected) >= target:
                break
            c = pos[u]
            ph = asap[u] % ii
            if not is_mem[u]:
                if pe_used.get(c, 0) >= pe_cap:
                    continue
                if (c[0], c[1], ph) in slot_used:
                    continue
            else:
                if pe_used.get(c, 0) >= ii:
                    continue
            selected.append(u)
            pe_used[c] = pe_used.get(c, 0) + 1
            slot_used.add((c[0], c[1], ph))

    pins = {}
    for i in selected:
        c = pos[i]
        if (is_mem[i] and c in mem_set) or (not is_mem[i] and c in alu_set):
            pins[i] = (int(c[0]), int(c[1]), -1)
    return pins, ii


def plan(prob):
    return _plan(prob)
# EVOLVE-BLOCK-END


def place(prob):
    pins, ii = plan(prob)
    return {"ii": ii, "pins": pins, "note": "adaptive static %d pins" % len(pins)}
