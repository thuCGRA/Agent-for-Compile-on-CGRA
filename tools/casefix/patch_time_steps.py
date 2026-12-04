#!/usr/bin/env python3
"""TS30: keep 30 as the routing time-step budget of the PathFinder mapper.

Upstream Morpher_CGRA_Mapper 706b0b4..b2ec107 lowers
`allowed_time_steps_for_connection` in PathFinderMapper::estimateRouting from
30 to 5.  Our tree had 30 before the port, and the 22-case result in
docs/15-cases.md was measured with 30, so the port keeps it.  (QuickMapper has
its own copy of the constant and is left at upstream's 5.)

usage: patch_time_steps.py <mapper source tree>
"""
import io
import sys

OLD = "\tint allowed_time_steps_for_connection = 5;\n"
NEW = "\tint allowed_time_steps_for_connection = 30; // TS30: upstream used 5\n"


def main():
    root = sys.argv[1].rstrip("/")
    path = root + "/src/mapper/PathFinderMapper.cpp"
    s = io.open(path, encoding="utf-8", errors="surrogateescape").read()
    if "// TS30:" in s:
        print("already patched:", path)
        return 0
    assert s.count(OLD) == 1, "anchor count %d" % s.count(OLD)
    io.open(path, "w", encoding="utf-8", errors="surrogateescape").write(s.replace(OLD, NEW))
    print("patched:", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
