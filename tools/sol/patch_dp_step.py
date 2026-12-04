#!/usr/bin/env python3
"""Same-PE edges keep their datapath output step.

A route whose every step sits in one (PE, cycle) used to be folded to its bare
sink port.  That loses information the emitter needs.  printHyCUBEBinary picks
an ALU operand source by comparing (node, latency) on the operand port with
each candidate source.  In inject mode FU0.DP0.T carries the latency
assignNode gave it, which is the phase.  An edge that crosses an iteration
boundary reaches its operand II later, so no candidate matches and the emitter
asserts ("source not found", PathFinderMapper.cpp:4618) after every pin and
every route was accepted.  With the FU0.DP0.T step in the path, the replay
stamps that port with the arrival latency and the comparison succeeds.

The mapper's own routeInfo shows the same rule: sum 13>8 (nextiter=1) is
written "FU0.DP0.T FU0.DP0.I2", the nextiter=0 same-PE edges are a bare sink.
Writing the step on every same-PE edge is harmless (ten native solutions
replay to the same verdict), so the canonical form is always two steps.

Idempotent; marker "# DP_STEP:".
"""
import re
import sys

MARK = "# DP_STEP:"

NEW = '''_SINK_RE = re.compile(r"^(FU\\d+\\.DP\\d+)[._](I1|I2|P)$")


def dp_output_of(sink_step):
    """The datapath output step in front of a same-PE sink, or None."""
    m = _SINK_RE.match(str(sink_step[3]))
    if not m:
        return None
    return type(sink_step)((sink_step[0], sink_step[1], sink_step[2], m.group(1) + ".T"))


def canonical_same_pe(sink_step):
    """A same-PE edge in canonical form: datapath output, then the operand."""
    # DP_STEP: the emitter needs FU0.DP0.T stamped with the arrival latency
    out = dp_output_of(sink_step)
    return [sink_step] if out is None else [out, sink_step]


def validate_collapse(before, after):
    """Prove that collapsing only removed same-PE, same-phase steps.

    The only legal rewrite is a walk that stays in one ``(x, y, phase)`` ->
    its canonical same-PE form (datapath output + sink).  In particular,
    deleting a repeated port name is *not* legal: ``TREG_RO`` and ``TREG_RI``
    on opposite sides of an II boundary carry different cycles.
    """
    before = list(before)
    after = list(after)
    if after == before:
        return after
    if not before:
        raise ValueError("illegal port-path collapse: empty path")
    slots = {(int(st[0]), int(st[1]), int(st[2])) for st in before}
    if len(slots) != 1:
        raise ValueError("illegal port-path collapse across PE/phase boundaries: %s"
                         % sorted(slots))
    if after != canonical_same_pe(before[-1]):
        raise ValueError("illegal port-path collapse: only a full same-slot walk "
                         "may fold to its datapath output and final sink")
    return after


def collapse_single_pe(steps):
    """Rewrite a same-PE/same-phase walk canonically, with an invariant check."""
    steps = list(steps)
    if steps and len({(int(st[0]), int(st[1]), int(st[2])) for st in steps}) == 1:
        folded = canonical_same_pe(steps[-1])
    else:
        folded = steps
    return validate_collapse(steps, folded)


'''


def main():
    path = sys.argv[1]
    s = open(path).read()
    if MARK in s:
        print("already patched")
        return
    a = s.index("def validate_collapse")
    b = s.index("def absolute_cycles")
    s = s[:a] + NEW + s[b:]
    if not re.search(r"^import re$", s, re.M):
        # module docstring first, then the import
        end = s.index('"""', s.index('"""') + 3) + 3
        s = s[:end] + "\nimport re\n" + s[end:]
    open(path, "w").write(s)
    print("patched", path)


if __name__ == "__main__":
    main()
