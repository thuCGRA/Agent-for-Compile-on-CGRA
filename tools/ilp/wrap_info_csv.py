import sys, os, csv
sys.path.insert(0, "tools"); sys.path.insert(0, "tools/sol")
from ilp import wrap_info
OUT = "/mnt/c/Users/61675/cgra_wrap_gap.csv"
rows = []
for k in ["array_add","array_cond","conv2","fir","gemm","gemm_w1","hpcg","mac",
          "microspeech_1","microspeech_2","microspeech_4","mults1","mults2","sum","trmm"]:
    sol, rs, bad = wrap_info.analyse(os.path.join("out", k))
    extra = [r for r in rs if r[5] is not None and r[5] > r[6]]
    rows.append([k, sol.ii, len(rs), len(extra),
                 max([r[5]-r[6] for r in extra] or [0]), bad,
                 " ".join("%d>%d(b=%d,min=%d)" % (r[0], r[1], r[5], r[6]) for r in extra)])
tmp = "/tmp/cgra_wrap_gap.csv"
with open(tmp, "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["kernel","ii","edges","edges_needing_nonminimal_wrap","max_extra_wrap","unexplained","detail"])
    w.writerows(rows)
print(open(tmp, encoding="utf-8").read())
