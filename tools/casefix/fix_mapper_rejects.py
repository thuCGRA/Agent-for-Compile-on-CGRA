#!/usr/bin/env python3
"""Re-apply the two mapper-upstream.patch hunks that this tree keeps losing.

Both are context collisions, not missing features: `toolchain/patches/0002-pinned-
mapper.patch` puts our own lines right where upstream's patch expects to find
unchanged ones, so the hunk is rejected while the code *using* the new symbols
applies cleanly -- and the build then fails, or worse, succeeds with an option
table that disagrees with the code:

  * ``src/CGRA_xml_compiler.cpp`` -- ``#include <morpher/mapper/QuickMapper.h>``
    missing while ``new QuickMapper(...)`` is present.
  * ``include/morpher/util/util.h`` -- the ``--syn_dfg`` / ``--print_stat`` /
    ``--morpher_light`` registrations missing while ``get_option("--syn_dfg")``
    is present.  That one is silent: the mapper prints
    ``(get error) option not found: --syn_dfg`` and exits 0 with no bitstream.

Idempotent.  usage: fix_mapper_rejects.py <mapper tree>
"""
import io
import sys

root = sys.argv[1]


def rd(p):
    return io.open(p, encoding="utf-8", errors="surrogateescape").read()


def wr(p, s):
    io.open(p, "w", encoding="utf-8", errors="surrogateescape").write(s)


def once(text, old, new, what):
    if new.strip() and new.strip() in text:
        print("  skip %s (already there)" % what)
        return text
    n = text.count(old)
    assert n == 1, "%s: anchor appears %d times" % (what, n)
    print("  fix  %s" % what)
    return text.replace(old, new)


# 1. the QuickMapper include
p = root + "/src/CGRA_xml_compiler.cpp"
s = rd(p)
s = once(s, "#include <morpher/mapper/SimulatedAnnealingMapper.h>\n",
         "#include <morpher/mapper/SimulatedAnnealingMapper.h>\n"
         "#include <morpher/mapper/QuickMapper.h>\n",
         "CGRA_xml_compiler.cpp: QuickMapper include")
wr(p, s)

# 2. the three option registrations
p = root + "/include/morpher/util/util.h"
s = rd(p)
s = once(s, '\t\t.add_option<bool>("", "--lisa_training", "lisa training", false)\n',
         '\t\t.add_option<bool>("", "--lisa_training", "lisa training", false)\n'
         '\t\t.add_option<bool>("", "--syn_dfg", "synthetic DFG", false)\n'
         '\t\t.add_option<bool>("-p", "--print_stat", "printing status", false)\n'
         '\t\t.add_option<bool>("", "--morpher_light", "morpher light version, will use quick mapper", false)\n',
         "util.h: --syn_dfg / --print_stat / --morpher_light")
wr(p, s)
print("done")
