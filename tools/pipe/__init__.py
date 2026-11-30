"""Placing and routing as two separate stages.

The compiler used to be one blob: every tool produced its own private file and
the C++ mapper decided placement, phase, II and routing in one pass.  This
package exposes the two halves the mapper has always had internally, so each
half can be replaced -- by a CP-SAT solver, by a search, by a human, by whatever
comes next -- without the other half noticing.

    Problem  (dfg.xml, arch.json, dims)
       |
       |  placing.py          -> Solution(freedom="L1"|"L0")   "which PE, which cycle"
       v
    routing.py               -> Solution(freedom="L2")          "which ports on which hop"
       |
       v
    tools/sol/evaluate.py    -> cgra-report/1                    one judge, one score
"""
