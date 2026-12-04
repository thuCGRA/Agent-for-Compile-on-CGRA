"""Give SAMapper a seedable RNG.

``SimulatedAnnealingMapper.cpp`` seeds from ``std::random_device`` (lines ~419 and
~463) and from ``std::chrono::system_clock::now()`` (~903), so the same input can
produce a different placement on every run -- which makes the SA arm of any
comparison irreproducible (and occasionally crashes the mapper outright).

``SA_SEED=<n>`` pins it; unset keeps the old behaviour.
"""

import io
import sys

CPP = "src/mapper/src/mapper/SimulatedAnnealingMapper.cpp"

HELPER = '''static unsigned long saSeed()
{
	// SA_SEED=<n> makes the annealer reproducible; unset keeps it random.
	const char *e = std::getenv("SA_SEED");
	if (e != NULL && e[0] != '\\0')
		return std::strtoul(e, NULL, 10);
	std::random_device r;
	return (unsigned long)r();
}

'''


def main():
    src = io.open(CPP, encoding="utf-8").read()
    if "saSeed()" in src:
        print("already patched")
        return 0
    if "#include <cstdlib>" not in src:
        src = src.replace("#include <bitset>", "#include <bitset>\n#include <cstdlib>", 1)
    # put the helper just before SAMap
    anchor = "bool CGRAXMLCompile::SAMapper::SAMap(CGRA *cgra, DFG *dfg)"
    assert src.count(anchor) == 1
    src = src.replace(anchor, HELPER + anchor, 1)

    old = "\tstd::random_device r;\n\tstd::default_random_engine e1(r());\n"
    n = src.count(old)
    src = src.replace(old, "\tstd::default_random_engine e1(saSeed());\n")
    old2 = "\tunsigned seed = std::chrono::system_clock::now().time_since_epoch().count();\n"
    m = src.count(old2)
    src = src.replace(old2, "\tunsigned seed = saSeed();\n")
    io.open(CPP, "w", encoding="utf-8").write(src)
    print("patched: %d random_device site(s), %d clock site(s)" % (n, m))
    return 0


if __name__ == "__main__":
    sys.exit(main())
