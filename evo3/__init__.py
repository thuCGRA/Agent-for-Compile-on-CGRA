"""evo3: evolve a placement policy for PathFinder's own router.

Difference from evo2 in one line: evo2 asked whether CP-SAT's placement could be
routed at all; evo3 asks whether a policy can reproduce PathFinder's placement
faster, and only then better.  The baseline is PathFinder itself, measured on
the judging binary.
"""