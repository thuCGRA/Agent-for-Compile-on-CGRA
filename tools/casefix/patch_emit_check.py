#!/usr/bin/env python3
"""EMITCHK: make an unencodable mapping a failure instead of a crash.

printHyCUBEBinary() asserts that a PE's direction port does not carry the same
value into the direction register and straight to that crossbar in the same
cycle.  When the PathFinder search produces such a mapping, the mapper dies with
an assertion (gemm_w1 at II=4) and the driver reports MAP FAILED, although the
same DFG maps fine at II=5.  Detect the condition when the mapping is complete
and refuse the mapping, so the existing per-II retry loop takes over.  The
refusal also lifts `upperboundII`: updateCongestionCosts pins it to the II at
which congestion disappeared, and the driver would otherwise stop with
"upperbound II reached" instead of trying II+1.

EMITCHK=0 in the environment restores the upstream behaviour.

usage: patch_emit_check.py <mapper source tree>
"""
import io
import sys

H_DECL = "\tbool checkConflictedPortCompatibility();\n"
H_ADD = H_DECL + "\tbool emitConfigIsLegal(); // EMITCHK:\n"

C_DEF_ANCHOR = "bool CGRAXMLCompile::PathFinderMapper::checkConflictedPortCompatibility()"
C_DEF = r'''// EMITCHK: a direction port can either write the direction register or pass the
// value straight to the crossbar, not both with one value in one cycle.  The
// binary emitter cannot encode that, and it used to abort on an assertion.
bool CGRAXMLCompile::PathFinderMapper::emitConfigIsLegal()
{
	const char *e = getenv("EMITCHK");
	if (e && e[0] == '0')
		return true;
	const char *dirs[4] = {"NORTH", "EAST", "WEST", "SOUTH"};
	const char *regs[4] = {"NR", "ER", "WR", "SR"};
	std::unordered_set<PE *> allPEs = cgra->getAllPEList();
	for (PE *pe : allPEs)
	{
		for (int i = 0; i < 4; ++i)
		{
			Port *in = pe->getInPort(std::string(dirs[i]) + "_I");
			Port *xb = pe->getInternalPort(std::string(dirs[i]) + "_XBARI");
			Port *ri = pe->getSingleRegPort(std::string(regs[i]) + "_RI");
			if (in == NULL || xb == NULL || ri == NULL)
				continue;
			if (in->getNode() && in->getNode() == xb->getNode() && in->getLat() == xb->getLat() &&
			    ri->getNode() && ri->getNode() == xb->getNode())
			{
				std::cout << "EMITCHK: " << pe->getName() << " " << dirs[i] << " would carry node "
				          << xb->getNode()->idx << " through the register and the crossbar in one cycle\n";
				return false;
			}
		}
	}
	return true;
}

'''

C_CALL_ANCHOR = "\t\tcheckConflictedPortCompatibility();\n"
C_CALL = C_CALL_ANCHOR + (
    "\n\t\t// EMITCHK: refuse a mapping the binary emitter cannot encode.  This is not\n"
    "\t\t// a congestion problem, so do not let the congestion-based upper bound\n"
    "\t\t// (see updateCongestionCosts) stop the II loop from trying a larger II.\n"
    "\t\tif (!emitConfigIsLegal())\n"
    "\t\t{\n"
    "\t\t\tclearCurrMapping();\n"
    "\t\t\tif (this->upperboundII < this->cgra->get_t_max() + 8)\n"
    "\t\t\t\tthis->upperboundII = this->cgra->get_t_max() + 8;\n"
    "\t\t\treturn false;\n"
    "\t\t}\n"
)


def main():
    root = sys.argv[1].rstrip("/")
    h = root + "/include/morpher/mapper/PathFinderMapper.h"
    c = root + "/src/mapper/PathFinderMapper.cpp"
    hs = io.open(h, encoding="utf-8", errors="surrogateescape").read()
    cs = io.open(c, encoding="utf-8", errors="surrogateescape").read()
    if "// EMITCHK:" in hs:
        print("already patched")
        return 0
    assert hs.count(H_DECL) == 1, "header anchor"
    assert cs.count(C_CALL_ANCHOR) == 1, "call anchor (%d)" % cs.count(C_CALL_ANCHOR)
    assert cs.count(C_DEF_ANCHOR) == 1, "definition anchor"
    hs = hs.replace(H_DECL, H_ADD)
    cs = cs.replace(C_CALL_ANCHOR, C_CALL)
    cs = cs.replace(C_DEF_ANCHOR, C_DEF + C_DEF_ANCHOR)
    io.open(h, "w", encoding="utf-8", errors="surrogateescape").write(hs)
    io.open(c, "w", encoding="utf-8", errors="surrogateescape").write(cs)
    print("patched:", h, c)
    return 0


if __name__ == "__main__":
    sys.exit(main())
