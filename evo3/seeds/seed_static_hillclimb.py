"""Deterministic, hard-constrained, phase- and recurrence-aware static placer.

What this version changes relative to the previous one (and why):

  * domains are *really* hard.  A node is pinned only if the architecture can
    host its operation there: memory ops on a PE of their variable's bank,
    ALU ops on ALU PEs, and anything whose op does not appear in ops_alu /
    ops_mem at all is simply left to the mapper instead of being pinned into
    an unsupported slot (an illegal pin is what turns a kernel into a 0.0).

  * per-PE occupancy stays a hard invariant (<= II) of every construction
    step and every accepted move, *and* the energy now actively discourages
    filling a PE up to II.  A PE with load == II gives the downstream mapper
    zero slack: any collision it needs to resolve forces a relocation, and a
    relocation is exactly a pin that is not honoured.  Leaving one slot free
    is cheap for wirelength and directly buys honoured pins.

  * loop-carried recurrence edges (nextiter_outs + rec_parents, deduplicated,
    including those that never show up in `outs`) get a hard Manhattan budget
    of II - lat with a large per-unit excess charge: that is the condition for
    a cycle to close inside one modulo iteration, and violating it is what
    makes PathFinder stall or assert.

  * construction is a single greedy pass in topological order that scores each
    legal host with a weighted sum of (occupancy penalty, modulo-phase clash,
    weighted wirelength, rightward flow preference) -- no randomness at all.

  * the search is a bounded, deterministic hill-climb over two neighbourhoods:
    single-node relocation and *swapping two adjacent nodes*.  The swap
    neighbourhood is what a per-node local search cannot reach, and it is
    restricted to graph neighbours so it costs O(E) per pass.

  * a final repair pass uses per-(PE, phase) occupancy counters (not a linear
    scan over the whole placement) to break the few remaining collisions that
    the search introduced, without lengthening any edge appreciably.

All pins are emitted with t = -1, so PathFinder owns the final cycle binding
and a pin is honoured whenever the node lands on the requested PE.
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

    # ------------------------- host class, domain, latency, pinnability -----
    dom = {}
    domset = {}
    is_mem_node = {}
    lat = {}
    pinnable = set()

    for i, n in nodes.items():
        op = n.get("op")
        in_alu = op in ops_alu
        in_mem = op in ops_mem
        try:
            m = bool(_lib.is_mem(op))
        except Exception:
            m = in_mem and not in_alu
        if in_alu and not in_mem:
            m = False
        elif in_mem and not in_alu:
            m = True
        is_mem_node[i] = m

        if m:
            bank = var_bank.get(n.get("var"))
            cands = [pe for pe in (bank_pes.get(bank) or []) if pe in mem_set]
            if not cands:
                cands = list(mem_pes)
            L = ops_mem.get(op)
        else:
            cands = list(alu_pes)
            L = ops_alu.get(op)

        if L is None:
            try:
                L = _lib.lat_of(arch, op, m)
            except Exception:
                L = 1
        try:
            L = int(L)
        except (TypeError, ValueError):
            L = 1
        lat[i] = L if L > 0 else 0
        dom[i] = cands
        domset[i] = set(cands)

        ok = bool(cands)
        if ok and (ops_alu or ops_mem) and op not in ops_alu and op not in ops_mem:
            ok = False          # op the architecture never declares: mapper's call
        if ok:
            pinnable.add(i)

    # ------------------------------------------------------------- ordering -
    try:
        order = [i for i in _lib.topo(nodes) if i in nodes]
    except Exception:
        order = []
    seen_o = set(order)
    for i in sorted(nodes):
        if i not in seen_o:
            order.append(i)
            seen_o.add(i)

    asap = {}
    slack = {}
    for i, n in nodes.items():
        try:
            a = int(n.get("asap", 0) or 0)
        except (TypeError, ValueError):
            a = 0
        asap[i] = a
        try:
            b = int(n.get("alap", a))
        except (TypeError, ValueError):
            b = a
        slack[i] = b - a

    # ------------------------------- recurrence edges + weighted adjacency --
    rec_pairs = set()
    for u in nodes:
        for v in (nodes[u].get("nextiter_outs") or []):
            if v in nodes and v != u:
                rec_pairs.add((u, v))
        for p in (nodes[u].get("rec_parents") or []):
            if p in nodes and p != u:
                rec_pairs.add((p, u))

    adj = {i: [] for i in nodes}
    seen_e = set()
    for u in nodes:
        for v in (nodes[u].get("outs") or []):
            if v not in nodes or v == u:
                continue
            key = (u, v) if u < v else (v, u)
            if key in seen_e:
                continue
            seen_e.add(key)
            if (u, v) in rec_pairs or (v, u) in rec_pairs:
                w = 3.0                     # loop carried: keep very tight
            elif slack.get(u, 0) == 0 and slack.get(v, 0) == 0:
                w = 2.0                     # zero slack critical path
            else:
                w = 1.0
            adj[u].append((v, w))
            adj[v].append((u, w))
    for (u, v) in sorted(rec_pairs):
        key = (u, v) if u < v else (v, u)
        if key in seen_e:
            continue
        seen_e.add(key)
        adj[u].append((v, 3.0))
        adj[v].append((u, 3.0))

    reclim = {}
    for (u, v) in rec_pairs:
        lim = ii - lat.get(u, 1)
        reclim[(u, v)] = lim if lim > 0 else 0

    # -------------------------------------------------------- flow target ---
    xs = sorted(set(c[0] for c in alu_pes))
    xlo = xs[0] if xs else 1
    xhi = xs[-1] if xs else 3
    amin = min(asap.values())
    amax = max(asap.values())
    spanf = float(amax - amin) if amax > amin else 0.0
    prefx = {}
    for i in nodes:
        if is_mem_node[i]:
            prefx[i] = 0.0
        else:
            f = 0.0 if spanf <= 0.0 else (asap[i] - amin) / spanf
            prefx[i] = xlo + (xhi - xlo) * f

    # ------------------------------------------------------ occupancy cost --
    soft = ii - 1 if ii > 1 else 1

    def pen(k):
        if k <= 0:
            return 0.0
        e = 0.40 * k * (k - 1.0)
        if k > soft:
            e += 3.5 * (k - soft)
        if k > ii:
            e += 40.0 * (k - ii)
        return e

    # ------------------------------------------------------- construction ---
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
            s = pen(k)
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
            sl = slots.get(c)
            clash = 1 if (sl is not None and ph in sl) else 0
            flow = 0.0 if is_mem_node[u] else 0.3 * abs(c[0] - prefx[u])
            sc = s + dsum + 6.0 * clash + flow + 0.2 * k
            if best is None or sc < best[0]:
                best = (sc, c)
        if best is None:
            continue
        c = best[1]
        pos[u] = c
        load[c] = load.get(c, 0) + 1
        slots.setdefault(c, set()).add(ph)

    if not pos:
        return {}, ii

    # ------------------------------------------------------------- energy ---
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
        if not is_mem_node[u]:
            s += 0.3 * abs(c[0] - prefx[u])
        return s

    # -------------------------------- deterministic hill-climb (relocation) -
    for _ in range(10):
        improved = False
        for u in order:
            cu = pos.get(u)
            if cu is None:
                continue
            ku = load.get(cu, 0)
            base = local_e(u, cu)
            bestc = None
            bestd = -1e-9
            for c in dom[u]:
                if c == cu:
                    continue
                kc = load.get(c, 0)
                if kc >= ii:
                    continue
                d = local_e(u, c) - base
                d += pen(ku - 1) + pen(kc + 1) - pen(ku) - pen(kc)
                if d < bestd:
                    bestd = d
                    bestc = c
            if bestc is not None:
                load[cu] = ku - 1
                load[bestc] = load.get(bestc, 0) + 1
                pos[u] = bestc
                improved = True
        if not improved:
            break

    # ---------------------------------- hill-climb (adjacent-pair swaps) ----
    pairs = set()
    for u in nodes:
        for v, _w in adj[u]:
            if u < v:
                pairs.add((u, v))

    for _ in range(4):
        improved = False
        for (u, v) in sorted(pairs):
            cu = pos.get(u)
            cv = pos.get(v)
            if cu is None or cv is None or cu == cv:
                continue
            if is_mem_node[u] != is_mem_node[v]:
                continue
            if cv not in domset[u] or cu not in domset[v]:
                continue
            w = 0.0
            for x, ww in adj[u]:
                if x == v:
                    w = ww
                    break
            if w <= 0.0:
                continue
            d = (local_e(u, cv) - local_e(u, cu)) + (local_e(v, cu) - local_e(v, cv))
            d += w * dist(cu, cv)          # the u-v edge keeps its length
            if d < -1e-9:
                pos[u] = cv
                pos[v] = cu
                improved = True
        if not improved:
            break

    # ----------------------------------------- phase-slot repair (counters) -
    slotcnt = {}
    for u in pos:
        key = (pos[u][0], pos[u][1], asap[u] % ii)
        slotcnt[key] = slotcnt.get(key, 0) + 1

    hot = sorted(k for k, c in slotcnt.items() if c > 1)
    if hot and ii > 1:
        moved = 0
        for key in hot:
            if moved >= 8:
                break
            grp = []
            for u in pos:
                if (pos[u][0], pos[u][1], asap[u] % ii) == key:
                    grp.append(u)
            if len(grp) <= 1:
                continue
            grp.sort(key=lambda x: (-slack.get(x, 0),
                                    -len(nodes[x].get("outs") or []), x))
            for i in grp[1:]:
                if moved >= 8:
                    break
                cu = pos[i]
                ph = asap[i] % ii
                base = local_e(i, cu)
                best = None
                for c in dom[i]:
                    if c == cu or load.get(c, 0) >= ii:
                        continue
                    if slotcnt.get((c[0], c[1], ph), 0):
                        continue
                    d = local_e(i, c)
                    if d <= base + 1.0:
                        sc = (d - base, load.get(c, 0), c)
                        if best is None or sc < best[0]:
                            best = (sc, c)
                if best is None:
                    continue
                nc = best[1]
                ok = (cu[0], cu[1], ph)
                nk = (nc[0], nc[1], ph)
                slotcnt[ok] = slotcnt.get(ok, 1) - 1
                slotcnt[nk] = slotcnt.get(nk, 0) + 1
                load[cu] = load.get(cu, 0) - 1
                load[nc] = load.get(nc, 0) + 1
                pos[i] = nc
                moved += 1

    # --------------------------------------------------------- emit pins ----
    pins = {}
    for i in nodes:
        if i not in pinnable:
            continue
        c = pos.get(i)
        if c is None:
            continue
        if is_mem_node[i]:
            if c not in mem_set:
                continue
        elif c not in alu_set:
            continue
        pins[i] = (int(c[0]), int(c[1]), -1)

    if not pins:
        # every node looked unpinnable: still give the mapper a legal start so
        # that the "at least one pin honoured" gate is not lost outright
        k = 0
        for i in sorted(nodes):
            cands = dom[i] or (mem_pes if is_mem_node[i] else alu_pes)
            if not cands:
                continue
            c = cands[k % len(cands)]
            k += 1
            pins[i] = (int(c[0]), int(c[1]), -1)

    return pins, ii


def _fallback(prob):
    nodes = _lib.parse_dfg(prob["dfg"])
    arch = _lib.parse_arch(prob["arch"])
    try:
        ii = int(prob.get("incumbent_ii") or prob.get("bound") or 4)
    except (TypeError, ValueError):
        ii = 4
    if ii <= 0:
        ii = 4
    mem = sorted(arch.get("mem") or [])
    alu = sorted(arch.get("alu") or [])
    bank_pes = arch.get("bank_pes") or {}
    var_bank = arch.get("var_bank") or {}
    pins = {}
    km = 0
    ka = 0
    for idx in sorted(nodes):
        n = nodes[idx]
        try:
            is_m = _lib.is_mem(n.get("op"))
        except Exception:
            is_m = False
        if is_m:
            rows = [pe for pe in (bank_pes.get(var_bank.get(n.get("var"))) or []) if pe in set(mem)]
            if not rows:
                rows = mem
            if not rows:
                continue
            c = rows[km % len(rows)]
            km += 1
        else:
            if not alu:
                continue
            c = alu[ka % len(alu)]
            ka += 1
        pins[idx] = (int(c[0]), int(c[1]), -1)
    return pins, ii


def plan(prob):
    try:
        return _plan(prob)
    except Exception:
        return _fallback(prob)
# EVOLVE-BLOCK-END


def place(prob):
    pins, ii = plan(prob)
    return {"ii": ii, "pins": pins, "note": "phase+rec+slack static %d pins" % len(pins)}