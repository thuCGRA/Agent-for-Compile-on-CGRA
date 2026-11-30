"""Make SAMapper emit its placement (idempotent, index-based)."""

import io
import sys

CPP = "src/mapper/src/mapper/SimulatedAnnealingMapper.cpp"
HDR = "src/mapper/include/morpher/mapper/SimulatedAnnealingMapper.h"

FUNC = '''void CGRAXMLCompile::SAMapper::dumpSAPlacement()
{
	// SAPIN: expose the SA placement so a two-stage pipeline can consume it.
	std::cout << "### SAPIN " << dfg_node_placement.size() << "\\n";
	for (DFGNode *node : sortedNodeList)
	{
		std::map<DFGNode *, std::pair<DataPath *, int> >::iterator it = dfg_node_placement.find(node);
		if (it == dfg_node_placement.end() || it->second.first == NULL)
			continue;
		std::cout << "SAPIN " << node->idx << " "
				  << it->second.first->getPE()->getName() << " "
				  << it->second.second << "\\n";
	}
	std::cout << "### SAPIN END\\n";
}

'''


def insert_before(src, anchor, text, label):
    i = src.find(anchor)
    assert i > 0, "anchor not found: " + label
    return src[:i] + text + src[i:]


def main():
    src = io.open(CPP, encoding="utf-8").read()
    if "dumpSAPlacement" in src:
        print("cpp: already patched")
    else:
        src = insert_before(src, "std::string CGRAXMLCompile::SAMapper::mapStatus()",
                            FUNC, "mapStatus")

        marker = '"find a valid initial mapping'
        i = src.find(marker)
        assert i > 0, "no initial-mapping log line"
        j = src.find("\t\treturn true;", i)
        assert j > 0, "no early return after it"
        src = src[:j] + "\t\tdumpSAPlacement();\n" + src[j:]

        tail = "\treturn isCurrMappingValid();\n}\n"
        k = src.rfind(tail)
        assert k > 0, "no tail return"
        src = (src[:k] + "\tif (isCurrMappingValid())\n\t{\n\t\tdumpSAPlacement();\n\t}\n"
               + tail + src[k + len(tail):])
        io.open(CPP, "w", encoding="utf-8").write(src)
        print("cpp: patched")

    hdr = io.open(HDR, encoding="utf-8").read()
    if "dumpSAPlacement" in hdr:
        print("hdr: already patched")
    else:
        hdr = insert_before(hdr, "\tint congest_num;",
                            "\tvoid dumpSAPlacement();  // SAPIN: expose the placement\n\n",
                            "congest_num")
        io.open(HDR, "w", encoding="utf-8").write(hdr)
        print("hdr: patched")
    return 0


if __name__ == "__main__":
    sys.exit(main())
