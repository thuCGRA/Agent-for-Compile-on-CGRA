"""The single writer-side definition of a ``--port-path`` chain.

Version 2 stores *four* integers per step: ``x y phase cycle``.  ``phase`` is
``cycle mod II`` and is kept for the mapper's PE lookup; ``cycle`` is the route's
absolute cycle relative to an arbitrary per-edge origin.  The emitter aligns the
last cycle with its consumer and then uses these numbers directly, instead of
re-deriving register wraps from a modulo-II sequence.

Keeping this logic here matters: every writer (baseline routeInfo, mrrg routes,
canonical Solution) must encode time in exactly the same way.
"""
import re



_SINK_RE = re.compile(r"^(FU\d+\.DP\d+)[._](I1|I2|P)$")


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


def absolute_cycles(steps, ii):
    """Return ``(x, y, phase, cycle, port)`` steps for port-path v2.

    The first cycle is the first phase, so the chain is self-contained but its
    origin is arbitrary.  Consecutive router steps may only stay in the same
    cycle or advance by one; anything else was never replayable and is rejected
    here rather than silently "repaired" by the emitter.
    """
    steps = list(steps)
    if not steps:
        raise ValueError("cannot encode an empty port path")
    ii = int(ii)
    if ii <= 0:
        raise ValueError("absolute port-path cycles need II > 0")
    out = []
    prev_t = None
    cycle = None
    for index, st in enumerate(steps):
        if len(st) < 4:
            raise ValueError("a port-path step needs x, y, phase and port")
        x, y, t, port = int(st[0]), int(st[1]), int(st[2]), str(st[3])
        if not 0 <= t < ii:
            raise ValueError("phase %d is outside II=%d at step %d" % (t, ii, index))
        if index == 0:
            cycle = t
        else:
            delta = (t - prev_t) % ii
            if delta not in (0, 1):
                raise ValueError("phase jump %d at step %d is not a bypass/register arc"
                                 % (delta, index))
            cycle += delta
        if cycle % ii != t:
            raise AssertionError("internal error: cycle and phase disagree")
        out.append((x, y, t, cycle, port))
        prev_t = t
    return out


def format_edge(src, dst, steps, ii, collapse=False):
    """Format one v2 line; this is the only line-format implementation."""
    steps = collapse_single_pe(steps) if collapse else list(steps)
    timed = absolute_cycles(steps, ii)
    parts = [str(int(src)), str(int(dst)), str(len(timed))]
    for x, y, t, cycle, port in timed:
        parts += [str(x), str(y), str(t), str(cycle), port]
    return " ".join(parts)


HEADER = "# cgra-portpath/2\n# src dst nsteps x y t cycle port ...\n"
