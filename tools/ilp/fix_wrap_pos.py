import io, re, sys
P = "tools/ilp/mrrg_router.py"
src = io.open(P, encoding="utf-8").read()
m = re.search(r"\ndef _read_wrap_file\(path\):.*\Z", src, re.S)
if not m:
    print("helper not found"); sys.exit(1)
helper = m.group(0).rstrip("\n") + "\n"
src = src[:m.start()] + "\n"
anchor = "\ndef main("
if anchor not in src:
    anchor = "\ndef main()"
if anchor not in src:
    print("main anchor not found"); sys.exit(1)
src = src.replace(anchor, "\n" + helper.strip("\n") + "\n\n" + anchor, 1)
io.open(P, "w", encoding="utf-8").write(src)
print("moved helper above main")
