"""The input side of both stages: one kernel, parsed once."""

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

from sol import adapt          # noqa: E402
from sol.evaluate import mem_from_arch   # noqa: E402

# <Node idx=...> opens a block that runs to the next <Node (or the end of the
# file): there is no closing tag, and the attributes may be missing their spaces.
NODE_START_RE = re.compile(r"<Node\s+([^>]*)>", re.S)
ATTR_RE = re.compile(r'idx\s*=\s*"?(\d+)"?')
OP_RE = re.compile(r"<OP>\s*([^<\s]+)\s*</OP>")
MEM_OPS = ("LOAD", "STORE")


def is_mem_op(op):
    """HyCUBE's PartPred DFGs spell it OLOAD/OSTORE."""
    return any(k in (op or "").upper() for k in MEM_OPS)


class Problem(object):
    """Paths are absolute on purpose: every solver runs in its own temp
    directory (so its ``result.txt``/``*.bin`` land somewhere harmless), and a
    relative path would then point at the wrong tree."""

    def __init__(self, kernel_dir, dfg=None, arch=None, trace=None,
                 mem_alloc=None, mem=None):
        self.dir = os.path.abspath(kernel_dir)
        self.kernel = os.path.basename(self.dir)
        self.dfg = os.path.abspath(dfg or os.path.join(self.dir, "dfg.xml"))
        self.arch = os.path.abspath(arch or os.path.join(self.dir, "arch.json"))
        self.trace = os.path.abspath(trace or os.path.join(self.dir, "trace_0.txt"))
        self.mem_alloc = os.path.abspath(mem_alloc or os.path.join(self.dir, "mem_alloc.txt"))
        if not os.path.isfile(self.dfg):
            raise IOError("no dfg.xml under %s" % self.dir)
        if not os.path.isfile(self.arch):
            raise IOError("no arch.json under %s" % self.dir)
        self.xdim, self.ydim = adapt.arch_dims(self.arch)
        self.nodes, self.ops = self._read_nodes()
        self.mem = mem if mem is not None else mem_from_arch(self.arch)

    def _read_nodes(self):
        text = open(self.dfg, encoding="utf-8", errors="replace").read()
        starts = list(NODE_START_RE.finditer(text))
        ids, ops = [], {}
        for i, m in enumerate(starts):
            a = ATTR_RE.search(m.group(1))
            if not a:
                continue
            idx = int(a.group(1))
            if idx in ops:
                continue
            end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
            o = OP_RE.search(text, m.end(), end)
            ids.append(idx)
            ops[idx] = o.group(1) if o else ""
        return sorted(ids), ops

    def grid(self):
        return [(x, y) for x in range(self.xdim) for y in range(self.ydim)]

    def mem_ops(self):
        return [n for n in self.nodes if is_mem_op(self.ops.get(n, ""))]

    def alu_ops(self):
        return [n for n in self.nodes if not is_mem_op(self.ops.get(n, ""))]

    def __repr__(self):
        return "<Problem %s %dx%d nodes=%d mem=%d memops=%d>" % (
            self.kernel, self.xdim, self.ydim, len(self.nodes), self.mem,
            len(self.mem_ops()))
