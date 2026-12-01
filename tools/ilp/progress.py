#!/usr/bin/env python3
"""Record how a CP-SAT solve progresses, so "it timed out" becomes a curve.

A solve that ends UNKNOWN after 30 s says nothing about what 20 minutes would
have bought.  This recorder keeps one point per incumbent:

    [wall seconds, objective, best bound, deterministic time, process CPU seconds]

and, at the end, the status, the final gap and the model size.  The file is
rewritten while the solve runs, so a killed process still leaves its trace.

Wall time depends on who else is using the machine.  Two fields say how much:
deterministic time (CP-SAT's own load-independent work counter) and cpu_share,
the process CPU time divided by wall * workers.  CP-SAT's `user_time` is not
used: it tracks wall time, not CPU.

Enabled by environment: MRRG_PROGRESS=<file> for mrrg_router.py,
ILP_PROGRESS=<file> for ilp_mapper.py.
"""
import json
import os
import time

SCHEMA = "cgra-solve-progress/1"


def _cpu():
    t = os.times()
    return t[0] + t[1]


class Recorder(object):
    def __init__(self, path, label="", workers=0, limit=0.0, model=None):
        self.path = path
        self.t0 = time.time()
        self.c0 = _cpu()
        self._last = 0.0
        self.data = {"schema": SCHEMA, "label": label, "workers": int(workers),
                     "time_limit": float(limit), "status": "RUNNING", "points": []}
        if model is not None:
            try:
                proto = model.Proto()
                self.data["variables"] = len(proto.variables)
                self.data["constraints"] = len(proto.constraints)
            except Exception:  # model size is a nicety, never a reason to fail
                pass
        self.flush()

    def callback(self, cp_model):
        rec = self

        class _Callback(cp_model.CpSolverSolutionCallback):
            def __init__(self):
                cp_model.CpSolverSolutionCallback.__init__(self)

            def on_solution_callback(self):
                rec.point(self)

        return _Callback()

    def point(self, cb):
        pt = [round(time.time() - self.t0, 2)]
        for name in ("ObjectiveValue", "BestObjectiveBound", "DeterministicTime"):
            try:
                pt.append(round(float(getattr(cb, name)()), 3))
            except Exception:
                pt.append(None)
        pt.append(round(_cpu() - self.c0, 2))
        self.data["points"].append(pt)
        now = time.time()
        if len(self.data["points"]) == 1 or now - self._last > 5.0:
            self._last = now
            self.flush()

    def finish(self, solver, status):
        d = self.data
        d["status"] = status
        d["wall"] = round(time.time() - self.t0, 2)
        d["cpu_time"] = round(_cpu() - self.c0, 2)
        try:
            resp = solver.ResponseProto()
        except Exception:
            resp = None
        for key in ("deterministic_time", "objective_value", "best_objective_bound",
                    "num_conflicts", "num_branches", "num_booleans"):
            try:
                d[key] = float(getattr(resp, key))
            except Exception:
                d[key] = None
        pts = d["points"]
        d["solutions"] = len(pts)
        d["first_solution_at"] = pts[0][0] if pts else None
        d["last_improvement_at"] = pts[-1][0] if pts else None
        d["gap"] = None
        if status in ("OPTIMAL", "FEASIBLE") and d["objective_value"] is not None \
                and d["best_objective_bound"] is not None:
            obj, bound = d["objective_value"], d["best_objective_bound"]
            d["gap"] = round(abs(obj - bound) / max(1.0, abs(obj)), 6)
        if d["wall"] and d["workers"]:
            d["cpu_share"] = round(d["cpu_time"] / (d["wall"] * d["workers"]), 3)
        self.flush()

    def flush(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(self.data, fh)
        os.replace(tmp, self.path)
