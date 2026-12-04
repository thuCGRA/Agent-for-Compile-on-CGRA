#!/usr/bin/env python3
"""Print (do not assert) the four bypass bits the emitter is unhappy about.

Insert a report BEFORE each assert so the brace structure is untouched; the
previous attempt wrapped the assert in an if-block and broke the build.

Idempotent, marker BYPASSDBG.
"""
import io
import sys

F = "src/mapper/src/mapper/PathFinderMapper.cpp"
DIRS = [("north", "NR", "northi"), ("east", "ER", "easti"),
        ("west", "WR", "westi"), ("south", "SR", "southi")]

s = io.open(F, encoding="utf-8").read()
if "BYPASSDBG" in s:
    print("already patched")
    sys.exit(0)

n = 0
for d, reg, inport in DIRS:
    old = ('assert(pe->getSingleRegPort("%s_RI")->getNode() != '
           'pe->getInternalPort("%s_XBARI")->getNode());' % (reg, d.upper()))
    new = ('std::cout << "### BYPASSDBG pe=" << pe->getName() << " dir=%s node=" '
           '<< (pe->getInternalPort("%s_XBARI")->getNode() ? '
           'pe->getInternalPort("%s_XBARI")->getNode()->idx : -1) '
           '<< " in_lat=" << %s->getLat()'
           ' << " xbar_lat=" << pe->getInternalPort("%s_XBARI")->getLat()'
           ' << " reg_node=" << (pe->getSingleRegPort("%s_RI")->getNode() ? '
           'pe->getSingleRegPort("%s_RI")->getNode()->idx : -1)'
           ' << " reg_lat=" << pe->getSingleRegPort("%s_RI")->getLat()'
           ' << std::endl; // BYPASSDBG\n'
           '\t\t\t\t\t\t\t%s') % (d, d.upper(), d.upper(), inport, d.upper(), reg, reg, reg, old)
    if old not in s:
        sys.exit("anchor not found for %s" % d)
    s = s.replace(old, new)
    n += 1
io.open(F, "w", encoding="utf-8").write(s)
print("inserted", n, "report(s)")
