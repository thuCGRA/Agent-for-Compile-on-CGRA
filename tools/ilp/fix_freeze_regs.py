import io, re, sys
P = "tools/ilp/mrrg_router.py"
src = io.open(P, encoding="utf-8").read()
old = '''        edges.add((r["src"], r["dst"]))
        routes.append({"src": r["src"], "dst": r["dst"],
                       "operand": r.get("operand", "I1"), "path": steps})'''
new = '''        edges.add((r["src"], r["dst"]))
        # A register crossing is a `*_RO` step followed by the matching `*_RI`
        # step; counting `_RO` ports alone over-counts by one per edge.
        regs = sum(1 for a, b in zip(steps, steps[1:])
                   if str(a[3]).endswith("_RO") and str(b[3]).endswith("_RI"))
        routes.append({"src": r["src"], "dst": r["dst"],
                       "operand": r.get("operand", "I1"), "path": steps,
                       "regs": regs})'''
if old not in src:
    print("anchor missing"); sys.exit(1)
src = src.replace(old, new, 1)
io.open(P, "w", encoding="utf-8").write(src)
print("frozen routes now carry regs")
