#!/usr/bin/env python3
"""EXIT_ANCHOR: report live-outs and loopEnd at the top of each loop-exit block.

Upstream inserts LiveOutReport*/loopEnd before the exit block's terminator.  Whatever the
exit block does before that (hpcg: `x[i] = sum`, which belongs to the outer loop, not to the
mapped inner loop) is then recorded as part of the loop's expected post-run data, and the
simulator reports a mismatch on memory the CGRA was never asked to write.

The DFG is not affected: only the instrumented IR (the trace) changes.
Idempotent; marker `EXIT_ANCHOR:`.
"""
import io
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "src/dfggen/src/common/dfg.cpp"
src = io.open(path, encoding="utf-8", errors="surrogateescape").read()
if "EXIT_ANCHOR:" in src:
    print("already applied")
    sys.exit(0)

start = src.index("void DFG::InstrumentInOutVars(")
end = src.index("void DFG::UpdateSPMAllocation(", start)
body = src[start:end]

# 1. remember, before anything is inserted, where each exit block's own code starts
key = "\tfor(auto trans : loopentryBB){\n"
assert body.count(key) >= 1
anchor = (
    "\t// EXIT_ANCHOR: the mapped loop ends on the exit edge.  Live-outs and loopEnd are reported\n"
    "\t// at the top of each exit block; the rest of that block runs after the loop and must not\n"
    "\t// leak into the loop's expected post-run data.\n"
    "\tstd::map<BasicBlock*, Instruction*> exitAnchor;\n"
    "\tfor(auto trans : loopexitBB){\n"
    "\t\tBasicBlock* exitBB = trans.second;\n"
    "\t\tif(exitAnchor.find(exitBB) == exitAnchor.end()) exitAnchor[exitBB] = exitBB->getFirstNonPHI();\n"
    "\t}\n\n"
)
i = body.index(key)
body = body[:i] + anchor + body[i:]

# 2. live-out reports
a = "builder.SetInsertPoint(exitBB->getTerminator());"
assert body.count(a) == 1, body.count(a)
body = body.replace(a, "builder.SetInsertPoint(exitAnchor[exitBB]); // EXIT_ANCHOR:")

# 3. only an LCSSA phi can be reported from the top of the block (anything else is defined later)
b = "if(I.getOperand(0)==ptr){"
assert body.count(b) == 1, body.count(b)
body = body.replace(b, "if(isa<PHINode>(&I) && I.getOperand(0)==ptr){ // EXIT_ANCHOR:")

# 4. loopEnd
c = "IRBuilder<> builder(exitBB->getTerminator());"
assert body.count(c) == 1, body.count(c)
body = body.replace(c, "IRBuilder<> builder(exitAnchor[exitBB]); // EXIT_ANCHOR:")

io.open(path, "w", encoding="utf-8", errors="surrogateescape").write(src[:start] + body + src[end:])
print("patched", path)
