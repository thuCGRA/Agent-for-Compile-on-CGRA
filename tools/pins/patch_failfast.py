"""Make inject / port-path mapping runs stop at the first failure.

Why: a solution produced by an external solver carries phases (and, for
``--port-path``, wires) that were computed for one specific II.  The mapper's
retry loop increments II on failure and re-modulates every phase, so a failed
injection can silently come back as "Map Success with II = 5" for a solution the
solver never produced -- and that becomes a false positive in any fitness score.
Retrying is only meaningful when the cycle is the mapper's own decision
(``--pins_mode 2`` spatial-only, or the plain PathFinder run).

Exit codes after this patch: 0 mapped, 1 configuration/IO error, 2 infeasible
at the requested II without retrying.
"""
import io
import re
import sys

SRC = "src/mapper/src/CGRA_xml_compiler.cpp"
MARK = "// FAILFAST:"

DECL = """%(i)s// FAILFAST: a pinned solution is only valid at the II it was solved for.
%(i)sbool injectGiven = (args.pins_mode == 6) || !args.port_path_file.empty() ||
%(i)s                    !args.route_path_file.empty();
"""

BLOCK = """%(i)s// FAILFAST: do not retry -- a larger II would re-modulate the pinned phases
%(i)s// and report success for a solution we never actually evaluated.
%(i)sif (injectGiven)
%(i)s{
%(i)s\tdelete tempCGRA;
%(i)s\tstd::cout << "### FAILFAST: infeasible at II = " << II
%(i)s\t\t\t  << ", not retrying\\n";
%(i)s\treturn 2;
%(i)s}
"""

def indent_of(text, start):
    j = start
    while j > 0 and text[j - 1] not in "\n":
        j -= 1
    return text[j:start]

def main():
    src = io.open(SRC, encoding="utf-8").read()
    if MARK in src:
        print("already patched")
        return 0

    m = re.search(r"\n([ \t]*)(bool mappingSuccess = false;)", src)
    if not m:
        print("FAIL: mappingSuccess declaration not found", file=sys.stderr)
        return 1
    ind = m.group(1)
    src = src[:m.start(1)] + (DECL % {"i": ind}) + src[m.start(1):]

    m2 = re.search(r"\n([ \t]*)(if \(!mappingSuccess\))\n([ \t]*)\{ *\n", src)
    if not m2:
        print("FAIL: failure branch not found", file=sys.stderr)
        return 1
    ind = m2.group(1)
    pos = m2.end()
    src = src[:pos] + (BLOCK % {"i": ind}) + src[pos:]

    io.open(SRC, "w", encoding="utf-8").write(src)
    print("patched %s" % SRC)
    return 0

if __name__ == "__main__":
    sys.exit(main())
