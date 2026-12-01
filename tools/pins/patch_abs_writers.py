#!/usr/bin/env python3
"""Switch every port-path writer to the shared absolute-cycle v2 encoder."""
import io
import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def replace(path, old, new, count=1):
    text = io.open(path, encoding="utf-8").read()
    if new in text:
        print("already patched: %s" % path)
        return
    n = text.count(old)
    if n != count:
        raise SystemExit("%s: anchor count %d, expected %d" % (path, n, count))
    io.open(path, "w", encoding="utf-8").write(text.replace(old, new))
    print("patched: %s" % path)


adapt = os.path.join(ROOT, "tools", "sol", "adapt.py")
replace(adapt,
        "    from sol import schema                    # noqa: F401\n"
        "else:\n"
        "    from . import schema                     # noqa: F401\n",
        "    from sol import schema, portpath         # noqa: F401\n"
        "else:\n"
        "    from . import schema, portpath          # noqa: F401\n")

start = '''def _collapse_single_pe(steps):
    """Optionally fold a same-PE same-cycle walk to its sink port.

    Off by default (``PORTPATH_COLLAPSE=1`` turns it on): the collapsed form is
    what the mapper itself writes into routeInfo.log, but replaying it makes
    the mapper segfault on larger kernels (conv2d_2x2 and friends, rc=139 in
    ``resolvePort``).  The expanded form is what our five verified kernels
    replay byte-for-byte, so that is the default.
    """
    if os.environ.get("PORTPATH_COLLAPSE", "0") not in ("1", "true", "yes"):
        return steps
    if len(steps) > 1 and len(set((int(s[0]), int(s[1]), int(s[2])
                                   ) for s in steps)) == 1:
        return [steps[-1]]
    return steps
'''
replacement = '''def _collapse_single_pe(steps):
    """Optionally fold a same-PE same-cycle walk, with a hard invariant.

    Off by default (``PORTPATH_COLLAPSE=1`` turns it on), preserving the
    expanded form used by the five verified kernels.  Whether enabled or not,
    the shared validator forbids deleting a step across a PE/phase boundary.
    """
    if os.environ.get("PORTPATH_COLLAPSE", "0") not in ("1", "true", "yes"):
        return portpath.validate_collapse(steps, steps)
    return portpath.collapse_single_pe(steps)
'''
replace(adapt, start, replacement)

old = '''def to_portpath(sol, path):
    if sol.freedom != "L2" or not sol.routing:
        raise schema.SolutionError("--port-path needs an L2 solution")
    out = ["# src dst nsteps x y t port ..."]
    for r in sol.routing:
        steps = _collapse_single_pe(r["path"])
        parts = [str(int(r["src"])), str(int(r["dst"])), str(len(steps))]
        for st in steps:
            parts += [str(int(st[0])), str(int(st[1])), str(int(st[2])), str(st[3])]
        out.append(" ".join(parts))
    io.open(path, "w", encoding="utf-8").write("\\n".join(out) + "\\n")
    return path
'''
new = '''def to_portpath(sol, path):
    if sol.freedom != "L2" or not sol.routing:
        raise schema.SolutionError("--port-path needs an L2 solution")
    out = [portpath.HEADER.rstrip("\\n")]
    for r in sol.routing:
        steps = _collapse_single_pe(r["path"])
        out.append(portpath.format_edge(r["src"], r["dst"], steps,
                                        sol.ii, collapse=False))
    io.open(path, "w", encoding="utf-8").write("\\n".join(out) + "\\n")
    return path
'''
replace(adapt, old, new)

# The routeInfo converter retains v1 output when no II is supplied, so old
# scripts still work; supplying --ii opts into the canonical absolute form.
ri = os.path.join(ROOT, "tools", "ilp", "routeinfo_to_portpath.py")
replace(ri, "import sys\n", "import sys\nimport os\n")
replace(ri,
        "import os\n\nHEAD_RE",
        "import os\n\nsys.path.insert(0, os.path.dirname(os.path.dirname("
        "os.path.abspath(__file__))))\nfrom sol import portpath\n\nHEAD_RE")
replace(ri,
        '    ap.add_argument("-o", "--out", required=True)\n',
        '    ap.add_argument("-o", "--out", required=True)\n'
        '    ap.add_argument("--ii", type=int, default=0,\n'
        '                    help="emit absolute-cycle v2 when II is supplied")\n')
old_write = '''    out = io.open(args.out, "w", encoding="utf-8")
    out.write("# src dst nsteps x y t port ...\\n")
    for src, dst, chain in edges:
        parts = [str(src), str(dst), str(len(chain))]
        for (x, y, t, port) in chain:
            parts += [str(x), str(y), str(t), port]
        out.write(" ".join(parts) + "\\n")
    out.close()
'''
new_write = '''    out = io.open(args.out, "w", encoding="utf-8")
    if args.ii:
        out.write(portpath.HEADER)
        for src, dst, chain in edges:
            out.write(portpath.format_edge(src, dst, chain, args.ii) + "\\n")
    else:
        out.write("# cgra-portpath/1 (legacy phase-only; pass --ii for v2)\\n")
        out.write("# src dst nsteps x y t port ...\\n")
        for src, dst, chain in edges:
            parts = [str(src), str(dst), str(len(chain))]
            for (x, y, t, port) in chain:
                parts += [str(x), str(y), str(t), port]
            out.write(" ".join(parts) + "\\n")
    out.close()
'''
replace(ri, old_write, new_write)
print("all writers patched")
