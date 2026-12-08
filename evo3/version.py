"""Everything that can change a verdict, hashed into one string.

The evo2 cache keyed on the program source, the kernel and the two binaries.  It
missed the thread count of the solver and the code that runs around it, and a
placement produced by an 8-worker solve was scored against a 1-worker reference
-- two runs of the same program disagreed.  A cache entry is only reusable if
every input that can change the answer is in the key, so this lists them.
"""

import hashlib
import os
import subprocess
import sys

from . import paths

# Bumped by hand whenever the pin format or the judged stage changes.
SCHEMA = "evo3.v2"


def _sha_file(p, n=16):
    try:
        h = hashlib.sha256()
        with open(p, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()[:n]
    except OSError:
        return "?"


def _sha_tree(d):
    h = hashlib.sha256()
    for root, dirs, files in os.walk(d):
        dirs[:] = sorted(x for x in dirs if x not in ("work", "__pycache__", "data", "famou_data"))
        for f in sorted(files):
            if not f.endswith(".py"):
                continue
            p = os.path.join(root, f)
            h.update(os.path.relpath(p, d).encode())
            try:
                h.update(open(p, "rb").read())
            except OSError:
                pass
    return h.hexdigest()[:16]


def git_commit(root=None):
    try:
        return subprocess.run(["git", "-C", root or paths.ROOT, "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True, timeout=10).stdout.strip() or "?"
    except Exception:
        return "?"


def stamp():
    """One string; any change to the judged pipeline must change it."""
    import platform
    return "|".join([
        SCHEMA,
        _sha_tree(paths.HERE),
        _sha_file(os.path.join(paths.ROOT, "tools", "ilp", "ilp_mapper.py")),
        _sha_file(paths.MAPPER), _sha_file(paths.SIM),
        os.environ.get("CP_SAT_THREADS", "-"),
        os.environ.get("PYTHONHASHSEED", "-"),
        "%d.%d" % sys.version_info[:2],
        platform.machine(),
        git_commit(),
    ])