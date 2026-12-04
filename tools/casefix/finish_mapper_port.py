#!/usr/bin/env python3
"""Finish porting upstream Morpher_CGRA_Mapper 706b0b4..b2ec107 onto our mapper tree.

`patch -p1 < mapper_706b0b4_b2ec107.patch` applies 45 of 48 files cleanly.  This script resolves
the rest:
  * src/CMakeLists.txt             - upstream comments out the hard-coded gcc-7; ours already does.
  * src/mapper/PathFinderMapper.cpp - one hunk (VADD/VMUL marks bit 61) sits next to our edits.
  * src/mapper/SimulatedAnnealingMapper.cpp - rewritten upstream; take theirs, then re-add our
    SA_SEED / SAPIN hooks and drop the two writes to /home/zhaoying/gemver_before.txt.
usage: finish_mapper_port.py <mapper tree> <upstream SimulatedAnnealingMapper.cpp>
"""
import io
import re
import sys

root, sa_up = sys.argv[1], sys.argv[2]


def rd(p):
    return io.open(p, encoding="utf-8", errors="surrogateescape").read()


def wr(p, s):
    io.open(p, "w", encoding="utf-8", errors="surrogateescape").write(s)


# ---- PathFinderMapper.cpp: the VADD/VMUL hunk
p = root + "/src/mapper/PathFinderMapper.cpp"
s = rd(p)
if '"VADD"' not in s:
    key = "\t\t\t\t\tInsFArr[getIndexOfBin(t+1, Y, X)] = insF;"
    assert s.count(key) == 1, s.count(key)
    add = ("\n\t\t\t\t\t//check vadd and vmul. if so, marking 61 bit, so the RTL know we invoke FP8*8 unit.\n"
           "\t\t\t\t\tif(mappedOP && (mappedOP->op == \"VADD\" || mappedOP->op == \"VMUL\")){\n"
           "\t\t\t\t\t\tinsF.constant[0] = '1';\n"
           "\t\t\t\t\t}\n")
    s = s.replace(key, add + key)
    wr(p, s)
    print("PathFinderMapper.cpp: VADD/VMUL hunk applied")

# ---- SimulatedAnnealingMapper.cpp: theirs + our hooks
p = root + "/src/mapper/SimulatedAnnealingMapper.cpp"
old = rd(p)
s = rd(sa_up)
m = re.search(r"\nvoid CGRAXMLCompile::SAMapper::dumpSAPlacement\(\)\n\{.*?\n\}\n", old, re.S)
assert m, "our dumpSAPlacement not found"
dump_fn = m.group(0)

seed_fn = ('static unsigned long saSeed()\n{\n'
           '\t// SA_SEED=<n> makes the annealer reproducible; unset keeps it random.\n'
           '\tconst char *e = std::getenv("SA_SEED");\n'
           '\tif (e != NULL && e[0] != \'\\0\')\n'
           '\t\treturn std::strtoul(e, NULL, 10);\n'
           '\tstd::random_device r;\n'
           '\treturn (unsigned long)r();\n}\n\n')
key = "} /* namespace CGRAXMLCompile */\n"
assert s.count(key) == 1
s = s.replace(key, key + "\n" + seed_fn)
first_inc = s.index("#include")
s = s[:first_inc] + "#include <cstdlib>\n" + s[first_inc:]

n1 = len(re.findall(r"\tstd::random_device r;\n\tstd::default_random_engine e1\(r\(\)\);", s))
s = re.sub(r"\tstd::random_device r;\n\tstd::default_random_engine e1\(r\(\)\);",
           "\tstd::default_random_engine e1(saSeed());", s)
n2 = len(re.findall(r"unsigned seed = std::chrono::system_clock::now\(\)\.time_since_epoch\(\)\.count\(\);", s))
s = s.replace("unsigned seed = std::chrono::system_clock::now().time_since_epoch().count();",
              "unsigned seed = saSeed();")
print("SA: seeded %d engine(s), %d shuffle seed(s)" % (n1, n2))

# the two debugging dumps to a developer's home directory
pat = re.compile(r"\t\tmapped_mrrg_info mmi;\n\t\tget_mapped_mrrg_info\(mmi\);\n\t\tstd::ofstream result_file;\n"
                 r"\t\tresult_file\.open\(\"/home/zhaoying/gemver_before\.txt\"\);\n"
                 r"\t\tresult_file<< mmi\.toStr\(\);\n\t\tresult_file\.close\(\);\n")
n3 = len(pat.findall(s))
s = pat.sub("\t\tdumpSAPlacement();\n", s)
assert "/home/zhaoying" not in s, "hard-coded path left"
print("SA: replaced %d /home/zhaoying dump(s) by dumpSAPlacement()" % n3)
assert n3 == 2
s = s.rstrip("\n") + "\n" + dump_fn
wr(p, s)

h = rd(root + "/include/morpher/mapper/SimulatedAnnealingMapper.h")
assert "dumpSAPlacement" in h, "header lost our declaration"
print("done")
