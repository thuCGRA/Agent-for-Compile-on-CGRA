"""evo2 -- evolving a CGRA placer against the real backend.

The contract with an evolved program is one function::

    def place(prob) -> {"ii": int, "pins": {node: (x, y, t) | (x, y, t, lat)}}

`prob` is a plain dict (see harness.problem_for).  Everything else -- routing,
bitstream emission, simulation, scoring -- is frozen and owned by us.  A
candidate never sees the holdout kernels, and never decides what "correct"
means.
"""

__all__ = ["paths", "split", "pins", "runner", "fitness", "harness"]
