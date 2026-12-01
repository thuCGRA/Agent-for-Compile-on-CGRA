#!/usr/bin/env python3
"""Add absolute-cycle port-path v2 support to the mapper (idempotent)."""
import io
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
H = os.path.join(ROOT, "src", "mapper", "include", "morpher", "mapper", "HeuristicMapper.h")
CPP = os.path.join(ROOT, "src", "mapper", "src", "mapper", "HeuristicMapper.cpp")
PF = os.path.join(ROOT, "src", "mapper", "src", "mapper", "PathFinderMapper.cpp")
MARK = "// PORTPATH_V2:"


def read(p):
    return io.open(p, encoding="utf-8").read()


def write(p, text):
    io.open(p, "w", encoding="utf-8").write(text)


def replace_once(text, old, new, path):
    n = text.count(old)
    if n != 1:
        raise RuntimeError("%s: anchor occurs %d time(s), expected 1" % (path, n))
    return text.replace(old, new)


def main():
    h = read(H)
    if MARK not in h:
        h = replace_once(h,
            "\t\tint x, y, t;\n\t\tstd::string port;\n",
            "\t\tint x, y, t;\n"
            "\t\t" + MARK + " cycle is absolute within the edge; -1 = legacy v1.\n"
            "\t\tint cycle = -1;\n"
            "\t\tstd::string port;\n", H)
        write(H, h)

    cpp = read(CPP)
    if MARK not in cpp:
        pattern = (r"bool CGRAXMLCompile::HeuristicMapper::loadPortPaths"
                   r"\(const std::string &path\)\n\{.*?\n\}\n// ===== PORTPATH: end")
        new_func = r'''bool CGRAXMLCompile::HeuristicMapper::loadPortPaths(const std::string &path)
{
	std::ifstream fh(path.c_str());
	if (!fh.is_open())
	{
		std::cout << "PORTPATH: cannot open " << path << "\n";
		return false;
	}
	std::string line;
	bool absolute = false;
	while (std::getline(fh, line))
	{
		// PORTPATH_V2: a header explicitly versions the per-step layout.
		if (line.find("# cgra-portpath/2") == 0) { absolute = true; continue; }
		if (line.find("# cgra-portpath/1") == 0) { absolute = false; continue; }
		std::string::size_type h = line.find('#');
		if (h != std::string::npos) line = line.substr(0, h);
		std::istringstream ss(line);
		int src, dst, n;
		if (!(ss >> src >> dst >> n)) continue;
		if (n <= 0) continue;
		PortPath pp;
		for (int i = 0; i < n; i++)
		{
			PortStep st;
			bool readOk = absolute
				? bool(ss >> st.x >> st.y >> st.t >> st.cycle >> st.port)
				: bool(ss >> st.x >> st.y >> st.t >> st.port);
			if (!readOk) break;
			pp.steps.push_back(st);
		}
		if ((int)pp.steps.size() == n)
		{
			portPaths[std::make_pair(src, dst)] = pp;
			portPathsTotal++;
		}
	}
	std::cout << "PORTPATH: loaded " << portPathsTotal << " port-level route(s)";
	if (absolute) std::cout << " (v2 absolute cycles)";
	std::cout << "\n";
	return portPathsTotal > 0;
}
// ===== PORTPATH: end'''.replace('\\"', '"')
        cpp2, n = re.subn(pattern, lambda _m: new_func, cpp, count=1, flags=re.S)
        if n != 1:
            raise RuntimeError("loadPortPaths function not found uniquely")
        write(CPP, cpp2)

    pf = read(PF)
    if MARK not in pf:
        start_anchor = "\t\t\t\t// Work backwards from the consumer so the last port lands exactly on\n"
        end_anchor = "\t\t\t\tif (ok)\n\t\t\t\t{\n\t\t\t\t\t// The producer's value is not available before start.first; a route\n"
        start = pf.find(start_anchor)
        end = pf.find(end_anchor, start)
        if start < 0 or end < 0:
            raise RuntimeError("replay timing block anchors not found")
        new_block = r'''				// PORTPATH_V2: consume absolute cycles directly when supplied.
				// Legacy v1 keeps the old modulo-II reconstruction below.
				int lat = destLat;
				std::vector<int> lats(st.size(), 0);
				bool absoluteCycles = !st.empty() && st[0].cycle >= 0;
				if (absoluteCycles)
				{
					for (size_t k = 0; k < st.size(); k++)
						if (st[k].cycle < 0) { ok = false; break; }
					if (ok)
					{
						int shift = destLat - st[st.size() - 1].cycle;
						for (size_t k = 0; k < st.size(); k++)
						{
							lats[k] = st[k].cycle + shift;
							int phase = ((lats[k] % ii) + ii) % ii;
							if (st[k].t != phase) { ok = false; break; }
							if (k > 0)
							{
								int step = lats[k] - lats[k - 1];
								if (step < 0 || step > 1) { ok = false; break; }
							}
						}
					}
				}
				else
				{
					// Work backwards from the consumer so the last port lands exactly on
					// the cycle the consumer expects; every earlier step is one cycle
					// earlier if its phase went back, otherwise in the same cycle.
					for (int k = (int)st.size() - 1; k >= 0; k--)
					{
						if (k == (int)st.size() - 1)
						{
							if (st[k].t != (lat % ii)) { ok = false; break; }
							lats[k] = lat;
						}
						else
						{
							int delta = ((st[k + 1].t - st[k].t) % ii + ii) % ii;
							if (delta > 1) { ok = false; break; }
							lats[k] = lats[k + 1] - delta;
						}
					}
				}
'''.replace('\\"', '"')
        pf = pf[:start] + new_block + pf[end:]
        write(PF, pf)

    print("port-path v2 support installed")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("patch failed: %s" % exc)
        sys.exit(1)
