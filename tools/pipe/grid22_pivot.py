#!/usr/bin/env python3
"""Pivot runs/grid22/table.csv into one line per kernel and a per-combination summary.

    grid22_pivot.py <table.csv> [<out.md>]
"""
import csv
import io
import sys

COMBOS = [("pf", "pf"), ("pf", "mrrg"), ("sa", "pf"), ("sa", "mrrg"),
          ("cpsat", "pf"), ("cpsat", "mrrg")]
NAME = {"pf": "PF", "sa": "SA", "cpsat": "CP-SAT", "mrrg": "MRRG", "joint": "joint"}


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def secs(v):
    v = num(v)
    if v is None:
        return "-"
    return ("%.0f" % v) if v >= 10 else ("%.1f" % v)


def cell(r):
    if r is None:
        return "-"
    if r["verdict"] == "PASS":
        res = "PASS"
    elif r["fail_stage"] == "sim":
        res = ("%s/%s" % (r["matches"], r["mismatches"])) if r["no_result"] in ("", "0") \
            else "sim abort"
    elif r["fail_stage"] == "place":
        res = "no place (%s)" % r["place_status"]
    elif r["fail_stage"] == "route":
        res = "no route (%s)" % (r["route_status"] or "FAIL")
    else:
        res = "emit fail"
    ii = r["ii"] or "-"
    rt = num(r["route_s"])
    em = num(r["emit_s"]) or 0.0
    return "II %s, %s, %s+%s=%s s" % (
        ii, res, secs(r["place_s"]),
        secs(None if rt is None else rt + em), secs(r["map_total_s"]))


def main():
    rows = list(csv.DictReader(io.open(sys.argv[1], encoding="utf-8")))
    by = {}
    order = []
    for r in rows:
        if r["kernel"] not in by:
            order.append(r["kernel"])
        by.setdefault(r["kernel"], {})[(r["placer"], r["router"])] = r
    out = []
    head = " | ".join("%s + %s" % (NAME[p], NAME[q]) for p, q in COMBOS)
    out.append("Table A: II and simulation result")
    out.append("")
    out.append("| kernel | nodes | bound | " + head + " |")
    out.append("|---|---|---|" + "---|" * len(COMBOS))
    for k in order:
        d = by[k]
        any_row = next(iter(d.values()))
        out.append("| %s | %s | %s | %s |" % (
            k, any_row["nodes"], any_row["mii_mapper"] or "-",
            " | ".join(cell(d.get(c)).rsplit(", ", 1)[0].replace(",", "") for c in COMBOS)))
    out.append("")
    out.append("Table B: seconds, placement + routing = total")
    out.append("")
    out.append("| kernel | " + head + " |")
    out.append("|---|" + "---|" * len(COMBOS))
    for k in order:
        out.append("| %s | %s |" % (k, " | ".join(
            cell(by[k].get(c)).rsplit(", ", 1)[-1].replace(" s", "") for c in COMBOS)))
    out.append("")
    out.append("| combination | pass | no placement | no routing | emit fail | wrong values / sim abort "
               "| median place s | median route s | median total s | max total s |")
    out.append("|---|---|---|---|---|---|---|---|---|---|")

    def med(vs):
        vs = sorted(v for v in vs if v is not None)
        return "-" if not vs else secs(vs[len(vs) // 2])

    for c in [("pf", "joint"), ("sa", "joint")] + COMBOS:
        rs = [by[k][c] for k in order if c in by[k]]
        n = {"PASS": 0, "place": 0, "route": 0, "emit": 0, "sim": 0}
        for r in rs:
            n["PASS" if r["verdict"] == "PASS" else r["fail_stage"]] += 1
        tot = [num(r["map_total_s"]) for r in rs]
        out.append("| %s + %s | %d/%d | %d | %d | %d | %d | %s | %s | %s | %s |" % (
            NAME[c[0]], NAME[c[1]], n["PASS"], len(rs), n["place"], n["route"],
            n["emit"], n["sim"], med(num(r["place_s"]) for r in rs),
            med(num(r["route_s"]) for r in rs), med(tot),
            secs(max([t for t in tot if t is not None] or [0]))))
    out.append("")
    have = [k for k in order if ("sa", "pf") in by[k]]
    same = [k for k in have if by[k][("sa", "pf")].get("placement_same_as_pf") == "True"]
    out.append("SA placement identical to PathFinder's: %d/%d; different on: %s" % (
        len(same), len(have), ", ".join(k for k in have if k not in same) or "none"))
    diff_ii = ["%s (%s vs %s)" % (k, by[k][("sa", "pf")]["ii"], by[k][("pf", "pf")]["ii"])
               for k in have if ("pf", "pf") in by[k]
               and by[k][("sa", "pf")]["ii"] != by[k][("pf", "pf")]["ii"]]
    out.append("SA II differs from PathFinder's on: %s" % (", ".join(diff_ii) or "none"))
    text = "\n".join(out) + "\n"
    if len(sys.argv) > 2:
        io.open(sys.argv[2], "w", encoding="utf-8").write(text)
    if len(sys.argv) > 3:
        wide(by, order, sys.argv[3])
    sys.stdout.write(text)


def result_of(r):
    if r["verdict"] == "PASS":
        return "PASS"
    if r["fail_stage"] == "sim":
        return "wrong values" if r["no_result"] in ("", "0") else "sim abort"
    return {"place": "no placement", "route": "no routing", "emit": "emit failed"}[r["fail_stage"]]


def wide(by, order, path):
    """One line per kernel, five columns per combination."""
    cols = [("pf", "joint"), ("sa", "joint")] + COMBOS
    head = ["kernel", "nodes", "ii_lower_bound_mapper"]
    for p, q in cols:
        tag = "%s+%s" % (NAME[p], NAME[q])
        head += [tag + " " + c for c in ("II", "result", "matches", "mismatches",
                                         "place_s", "route_s", "total_s")]
    with io.open(path, "w", encoding="utf-8", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(head)
        for k in order:
            d = by[k]
            any_row = next(iter(d.values()))
            line = [k, any_row["nodes"], any_row["mii_mapper"]]
            for c in cols:
                r = d.get(c)
                if r is None:
                    line += [""] * 7
                    continue
                rt, em = num(r["route_s"]), num(r["emit_s"]) or 0.0
                line += [r["ii"], result_of(r), r["matches"], r["mismatches"], r["place_s"],
                         "" if rt is None else round(rt + em, 2), r["map_total_s"]]
            wr.writerow(line)


if __name__ == "__main__":
    main()
