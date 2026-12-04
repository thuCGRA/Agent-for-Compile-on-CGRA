#!/usr/bin/env python3
"""Make the CP-SAT placer schedule in absolute time, not only modulo II.

The timing table ties the phases of an edge together modulo II:
    t_v = (t_u + L + d + nextiter*II) mod II
That is necessary, not sufficient.  Around a recurrence cycle the phases can be
consistent while the latencies add up to two periods for a distance-1
recurrence; the placement then has no absolute schedule and the router's
balance constraint (rightly) reports INFEASIBLE.  trmm at II=4 is the example:
cycle 1>2>7>0>1, latency 8 > II*1.

PLACE_BALANCE: one integer k per node (T = t + II*k) and one wrap w >= 0 per
edge:
    t_v - t_u - L - d + II*(k_v - k_u + nextiter - w) == 0
L depends on where the producer sits (2 in a PE_MEM column), so it joins the
allowed-assignment tuples as a seventh column.

ILP_BALANCE=0 switches it off, ILP_MAX_WRAP (default 2) bounds w,
PS edges are left out (they are never routed).
"""
import io
import os
import sys

MARK = "# PLACE_BALANCE:"

A1 = "    hop_vars = []\n    delay_vars = []\n"
B1 = ("    " + MARK + " absolute iteration index of every node, T = phase + II*k\n"
      "    _bal = __import__(\"os\").environ.get(\"ILP_BALANCE\", \"1\") != \"0\"\n"
      "    _bal_wrap = int(__import__(\"os\").environ.get(\"ILP_MAX_WRAP\", \"2\"))\n"
      "    k_var = {}\n"
      "    if _bal:\n"
      "        for _n in nodes.values():\n"
      "            k_var[_n.idx] = model.NewIntVar(0, 4 * len(nodes) + 4, \"k_%d\" % _n.idx)\n"
      + A1)

A2 = ("                            tuples.append(\n"
      "                                (pe_index[pu], tu, pe_index[pv], tv, hh, dd)\n"
      "                            )\n")
B2 = ("                            tuples.append(\n"
      "                                (pe_index[pu], tu, pe_index[pv], tv, hh, dd, lat)\n"
      "                            )\n")

A3 = ("            model.AddAllowedAssignments(\n"
      "                [pe_var[n.idx], ph_var[n.idx], pe_var[v], ph_var[v], h, d],\n"
      "                tuples,\n"
      "            )\n")
B3 = ("            " + MARK + " the producer latency is part of the tuple (it depends on the column)\n"
      "            _lv = model.NewIntVar(0, 16, \"l_%d_%d\" % (n.idx, v))\n"
      "            model.AddAllowedAssignments(\n"
      "                [pe_var[n.idx], ph_var[n.idx], pe_var[v], ph_var[v], h, d, _lv],\n"
      "                tuples,\n"
      "            )\n"
      "            if _bal and _t != \"PS\":\n"
      "                _wv = model.NewIntVar(0, _bal_wrap, \"w_%d_%d\" % (n.idx, v))\n"
      "                model.Add(ph_var[v] - ph_var[n.idx] - _lv - d\n"
      "                          + ii * (k_var[v] - k_var[n.idx] + nextiter - _wv) == 0)\n")


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "ilp_mapper.py")
    s = io.open(path, encoding="utf-8").read()
    if MARK in s:
        print("already patched")
        return 0
    for a in (A1, A2, A3):
        if s.count(a) != 1:
            print("anchor not found exactly once:\n" + a)
            return 1
    s = s.replace(A1, B1).replace(A2, B2).replace(A3, B3)
    io.open(path, "w", encoding="utf-8").write(s)
    print("patched", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
