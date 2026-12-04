"""The canonical solution record (``cgra-solution/1``).

Three freedom levels, because the existing approaches genuinely disagree about
who owns *time*:

``L0``  placement is spatial only (``t = -1``); the mapper's own
        ``estimateRouting()``/``Route()`` decide the phase, and the mapper also
        owns the II (it retries ``II++`` until something maps).
``L1``  placement carries the phase; the mapper may not move a node in time, so
        the II is an *input* and a failed injection is final.
``L2``  L1 plus an explicit port-level wire for every data edge; the mapper
        only materialises the configuration.

Why the level has to be written down: a genotype at L0 is a pair ``(x, y)``, at
L2 it is a triple plus a wire, and recombining individuals from different levels
is undefined.  Every producer therefore declares its level, and ``evaluate.py``
derives the injection flags from it -- not from an informal agreement.

``routing`` is ``null`` for L0/L1.  That is the machine-readable form of the
statement "this solution does not say how the value travels".
"""

import io
import json

SCHEMA = "cgra-solution/1"
FREEDOMS = ("L0", "L1", "L2")

FREEDOM_DOC = {
    "L0": "spatial placement only; mapper owns phase and II",
    "L1": "placement with phase; mapper owns wires, solver owns II",
    "L2": "placement with phase plus port-level wires for every data edge",
}


class SolutionError(Exception):
    """A record that cannot be handed to a mapper without lying to it."""


def _int(value, what):
    try:
        return int(value)
    except (TypeError, ValueError):
        raise SolutionError("%s is not an integer: %r" % (what, value))


class Solution(object):
    def __init__(self, kernel="", arch="arch.json", xdim=4, ydim=4,
                 freedom="L0", ii=4, placement=None, routing=None,
                 metrics=None, provenance=None):
        self.kernel = kernel
        self.arch = arch
        self.xdim = _int(xdim, "xdim")
        self.ydim = _int(ydim, "ydim")
        self.freedom = freedom
        self.ii = _int(ii, "ii")
        self.placement = list(placement or [])
        self.routing = None if routing is None else list(routing)
        self.metrics = dict(metrics or {})
        self.provenance = dict(provenance or {})

    # -- placement access ---------------------------------------------------
    def slots(self):
        """-> {node: (x, y, t)}"""
        return dict((int(p["node"]), (int(p["x"]), int(p["y"]), int(p["t"])))
                    for p in self.placement)

    def lats(self):
        """-> {node: absolute latency} when EVERY node carries one, else {}."""
        if not self.placement or any(p.get("lat") is None for p in self.placement):
            return {}
        return dict((int(p["node"]), int(p["lat"])) for p in self.placement)

    def spatial(self):
        """-> {node: (x, y)} -- what an L0 consumer actually needs."""
        return dict((int(p["node"]), (int(p["x"]), int(p["y"])))
                    for p in self.placement)

    def edges_routed(self):
        return len(self.routing or [])

    # -- validation ---------------------------------------------------------
    def validate(self):
        """Structural checks only.  Whether the array can execute it is the
        simulator's job -- see the docstring of evaluate.py."""
        if self.freedom not in FREEDOMS:
            raise SolutionError("freedom must be one of %s, got %r"
                                % ("/".join(FREEDOMS), self.freedom))
        if not self.placement:
            raise SolutionError("%s: empty placement" % (self.kernel or "solution"))
        if self.xdim <= 0 or self.ydim <= 0:
            raise SolutionError("non-positive dimensions %dx%d"
                                % (self.xdim, self.ydim))
        seen = set()
        for p in self.placement:
            if "node" not in p:
                raise SolutionError("placement entry without node: %r" % (p,))
            n = _int(p["node"], "node")
            if n in seen:
                raise SolutionError("node %d placed twice" % n)
            seen.add(n)
            x = _int(p.get("x"), "x of node %d" % n)
            y = _int(p.get("y"), "y of node %d" % n)
            t = _int(p.get("t", -1), "t of node %d" % n)
            if not (0 <= x < self.xdim and 0 <= y < self.ydim):
                raise SolutionError("node %d falls outside the %dx%d array at (%d,%d)"
                                    % (n, self.xdim, self.ydim, x, y))
            if self.freedom == "L0":
                if t >= 0:
                    raise SolutionError(
                        "node %d has t=%d but the solution declares L0 (spatial "
                        "only); say L1 if the phase is yours" % (n, t))
            else:
                if t < 0:
                    raise SolutionError(
                        "node %d has t<0 but the solution declares %s; the mapper "
                        "would have to invent the phase" % (n, self.freedom))
            # PIN_LAT: optional absolute time T = t + II*k of the node
            if p.get("lat") is not None:
                lat = _int(p["lat"], "lat of node %d" % n)
                if self.freedom == "L0":
                    raise SolutionError("node %d has lat but the solution declares L0" % n)
                if lat < 0 or lat % int(self.ii) != t:
                    raise SolutionError(
                        "node %d: lat=%d is not congruent to its phase t=%d modulo II=%d"
                        % (n, lat, t, int(self.ii)))
        if self.freedom == "L2":
            if not self.routing:
                raise SolutionError("L2 solution without any routing")
            for r in self.routing:
                for field in ("src", "dst", "path"):
                    if field not in r:
                        raise SolutionError("routing entry without %s: %r"
                                            % (field, r))
                steps = r["path"]
                if not steps:
                    raise SolutionError("edge %s->%s has an empty wire"
                                        % (r["src"], r["dst"]))
                for st in steps:
                    if len(st) != 4:
                        raise SolutionError(
                            "wire step of edge %s->%s is not (x, y, t, port): %r"
                            % (r["src"], r["dst"], st))
        return self

    # -- (de)serialisation --------------------------------------------------
    def to_dict(self):
        return {
            "schema": SCHEMA,
            "kernel": self.kernel,
            "arch": self.arch,
            "xdim": self.xdim,
            "ydim": self.ydim,
            "freedom": self.freedom,
            "freedom_doc": FREEDOM_DOC[self.freedom],
            "ii": self.ii,
            "placement": [dict({"node": int(p["node"]), "x": int(p["x"]),
                                "y": int(p["y"]), "t": int(p.get("t", -1))},
                               **({"lat": int(p["lat"])} if p.get("lat") is not None else {}))
                          for p in self.placement],
            "routing": self.routing,
            "metrics": self.metrics,
            "provenance": self.provenance,
        }

    def save(self, path):
        with io.open(path, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(self.to_dict(), indent=1, sort_keys=True))
            fh.write(u"\n")

    @classmethod
    def from_dict(cls, data):
        if data.get("schema") != SCHEMA:
            raise SolutionError("expected schema %r, got %r"
                                % (SCHEMA, data.get("schema")))
        return cls(kernel=data.get("kernel", ""),
                   arch=data.get("arch", "arch.json"),
                   xdim=data.get("xdim", 4), ydim=data.get("ydim", 4),
                   freedom=data.get("freedom", "L0"),
                   ii=data.get("ii", 4),
                   placement=data.get("placement"),
                   routing=data.get("routing"),
                   metrics=data.get("metrics"),
                   provenance=data.get("provenance"))

    @classmethod
    def load(cls, path):
        with io.open(path, encoding="utf-8") as fh:
            return cls.from_dict(json.load(fh))
