"""The pin file, and the handful of shapes a placer is allowed to return.

Text format the mapper reads (``--pins``)::

    # node x y t lat
    0 1 0 0
    7 2 1 -1 -1

``t`` is the phase in ``[0, II)``, ``-1`` meaning "you choose".  A fifth column
is the absolute latency ``lat = t + II*k``; ``--pins_mode 7`` uses it when it is
present and non-negative, and without it the mapper takes the earliest latency
that routes (docs/16.3).  In the archived grid run, letting CP-SAT supply that
column moved 7/22 to 10/22, so the interface has to carry it.

A placer may return any of::

    {node: (x, y)}            {node: (x, y, t)}      {node: (x, y, t, lat)}
    [(node, x, y, t), ...]    [(node, x, y, t, lat)]
    [{"node": n, "x": x, "y": y, "t": t, "lat": l}, ...]
"""


class PinError(Exception):
    pass


def normalise(placement, nodes=None):
    """-> list of (node, x, y, t, lat) with lat = None when absent."""
    if isinstance(placement, dict):
        rows = []
        for k, v in placement.items():
            if not isinstance(v, (list, tuple)):
                raise PinError("node %r: expected a tuple, got %r" % (k, type(v).__name__))
            rows.append([int(k)] + [int(q) for q in v])
    elif isinstance(placement, (list, tuple)):
        rows = []
        for item in placement:
            if isinstance(item, dict):
                rows.append([int(item["node"]), int(item["x"]), int(item["y"]),
                             int(item.get("t", -1))] +
                            ([int(item["lat"])] if item.get("lat") is not None else []))
            else:
                rows.append([int(q) for q in item])
    else:
        raise PinError("placement must be a dict or a list, got %r" % type(placement).__name__)

    out, seen = [], set()
    for r in rows:
        if len(r) == 2:                       # (node, x)? never valid, but say why
            raise PinError("row %r has no y" % (r,))
        node, x, y = r[0], r[1], r[2]
        t = r[3] if len(r) > 3 else -1
        lat = r[4] if len(r) > 4 else None
        if lat is not None and lat < -1:
            raise PinError("node %d: lat %d < -1" % (node, lat))
        if node in seen:
            raise PinError("node %d appears twice" % node)
        seen.add(node)
        out.append((node, x, y, t, lat))
    if nodes is not None:
        want = set(nodes)
        if seen != want:
            missing = sorted(want - seen)[:8]
            extra = sorted(seen - want)[:8]
            raise PinError("placement covers %d of %d nodes%s%s"
                           % (len(seen), len(want),
                              ("; missing %s" % missing) if missing else "",
                              ("; unknown %s" % extra) if extra else ""))
    out.sort()
    return out


def write(path, rows):
    """rows as produced by normalise().  Header line starts with '#'."""
    with_lat = any(r[4] is not None for r in rows)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("# node x y t%s\n" % (" lat" if with_lat else ""))
        for node, x, y, t, lat in rows:
            if with_lat:
                fh.write("%d %d %d %d %d\n" % (node, x, y, t, -1 if lat is None else lat))
            else:
                fh.write("%d %d %d %d\n" % (node, x, y, t))
    return path


def read(path):
    rows = []
    for line in open(path, encoding="utf-8"):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        f = line.split()
        rows.append(tuple(int(q) for q in f[:5]) +
                    ((None,) if len(f) < 5 else ()))
    return rows
