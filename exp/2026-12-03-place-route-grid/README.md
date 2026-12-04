# 布局 × 布线：六种组合在 22 个用例上的结果

> 实验记录（原 docs/17-grid.md）。汇总表同时保存在本目录，便于直接下载与比较。

2026-12-03，提交 `468679d` 之上只加了两个脚本，没有改任何算法。

## 17.1 测了什么

| 阶段 | 名字 | 实际执行的东西 |
|---|---|---|
| 布局 | PF | 原生 PathFinder（`-m 0`），从它自己的 II 下界起，失败就 II+1 |
| 布局 | SA | mapper 自带的模拟退火（`-m 1`，`SA_SEED=0`） |
| 布局 | CP-SAT | `tools/ilp/ilp_mapper.py`，从 mapper 的 II 下界起，最多试 3 个 II，每个 II 上限 900 s |
| 布线 | PF | `--pins_mode 7`：mapper 的估计 + 布线 + 协商循环，每个节点只剩给定位置（见 docs/16） |
| 布线 | MRRG | `tools/ilp/mrrg_router.py`（上限 900 s），再由 mapper 按端口链回放（`--pins_mode 6 --port-path`）写比特流 |

- II 由布局决定，布线拿到这个 II 后不能改。
- 交给布线的只有放置，每行 `节点 x y 相位`，不含走线，也不含绝对时刻。
- PF 和 SA 不会"只布局"：它们布局时就把线布了。所以表里它们的布局时间是整次 mapper 运行（含试 II）的时间；它们自己那份比特流也仿真了一遍，记成 `router = joint` 的参照行。
- 同一个用例上 SA 的放置若与 PF 逐点相同（8 个用例），布线结果直接复用 PF 那一行，CSV 的 `reused_from` 列标了 `pf`。
- 输入是 `runs/casefix/all22/<kernel>/` 的 `dfg.xml`、`arch.json`、trace（全部 4×4）；二进制是 `runs/casefix/bin_split`（mapper `21f9d8e55ae8cfeb`，仿真器 `319273c3100b4c1a`）。
- 仿真：microspeech 四个用例只跑前 40 条 trace，其余跑全部 trace；`SIMCAP=2000000`。同一个用例里所有通过的行，匹配数都相同。
- CP-SAT 4 线程、种子 0；6 个用例并行跑（24 核机器，负载约 22）。每格只跑了 1 次。

判定只有一个：映射成功且仿真 0 错值才算 PASS。"no route (UNKNOWN)" 是求解器到时间还没有解，不是证明无解；"no route (INFEASIBLE)" 是布线器在这份放置上证明无解；"no route (FAIL)" 是 PF 布线在给定位置上布不通。

## 17.2 结果

Table A: II and simulation result

| kernel | nodes | bound | PF + PF | PF + MRRG | SA + PF | SA + MRRG | CP-SAT + PF | CP-SAT + MRRG |
|---|---|---|---|---|---|---|---|---|
| trmm | 11 | 4 | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS |
| sum | 18 | 4 | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS | II 4 no route (FAIL) | II 4 PASS |
| array_add | 20 | 4 | II 4 PASS | II 4 PASS | II 5 PASS | II 5 PASS | II 4 PASS | II 4 PASS |
| fir | 21 | 4 | II 4 PASS | II 4 PASS | II 5 PASS | II 5 PASS | II 4 no route (FAIL) | II 4 PASS |
| conv2 | 22 | 4 | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS | II 4 no route (FAIL) | II 4 PASS |
| mac | 22 | 4 | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS |
| hpcg | 24 | 4 | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS |
| array_cond | 25 | 4 | II 4 PASS | II 4 PASS | II 5 PASS | II 5 no route (UNKNOWN) | II 4 no route (FAIL) | II 4 PASS |
| gemm_w1 | 26 | 4 | II 5 PASS | II 5 PASS | II 5 PASS | II 5 PASS | II 4 no route (FAIL) | II 4 PASS |
| microspeech_1 | 26 | 4 | II 6 PASS | II 6 PASS | II 5 PASS | II 5 PASS | II 4 no route (FAIL) | II 4 694259/101 |
| conv3 | 28 | 4 | II 4 PASS | II 4 PASS | II 5 PASS | II 5 PASS | II 4 no route (FAIL) | II 4 PASS |
| mults2 | 34 | 4 | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS | II 4 no route (FAIL) | II 4 PASS |
| mults1 | 36 | 6 | II 6 PASS | II 6 PASS | II 6 PASS | II 6 PASS | II 6 PASS | II 6 PASS |
| mac2 | 37 | 4 | II 5 PASS | II 5 no route (UNKNOWN) | II 6 PASS | II 6 no route (UNKNOWN) | II 4 PASS | II 4 PASS |
| conv2d_2x2 | 39 | 4 | II 4 PASS | II 4 no route (UNKNOWN) | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS |
| gemm | 49 | 9 | II 9 PASS | II 9 no route (UNKNOWN) | II 9 PASS | II 9 no route (UNKNOWN) | II 9 no route (FAIL) | II 9 no route (INFEASIBLE) |
| microspeech_4 | 50 | 8 | II 8 PASS | II 8 no route (UNKNOWN) | II 8 PASS | II 8 no route (UNKNOWN) | II 8 no route (FAIL) | II 8 no route (INFEASIBLE) |
| gemm_w2 | 58 | 7 | II 7 PASS | II 7 no route (UNKNOWN) | II 8 PASS | II 8 no route (UNKNOWN) | II 7 no route (FAIL) | II 7 no route (UNKNOWN) |
| microspeech_2 | 62 | 7 | II 9 PASS | II 9 no route (UNKNOWN) | II 10 PASS | II 10 no route (UNKNOWN) | II 7 no route (FAIL) | II 7 no route (INFEASIBLE) |
| conv2d_3x3 | 70 | 5 | II 6 PASS | II 6 no route (UNKNOWN) | II 6 PASS | II 6 no route (UNKNOWN) | II 6 3126/36 | II 6 no route (INFEASIBLE) |
| gemm_w3 | 79 | 8 | II 9 PASS | II 9 no route (UNKNOWN) | II 9 PASS | II 9 no route (UNKNOWN) | II 8 no route (FAIL) | II 8 no route (INFEASIBLE) |
| microspeech_3 | 80 | 8 | II 8 PASS | II 8 no route (UNKNOWN) | II 8 PASS | II 8 no route (UNKNOWN) | II 8 no route (FAIL) | II 8 no route (UNKNOWN) |

Table B: seconds, placement + routing = total

| kernel | PF + PF | PF + MRRG | SA + PF | SA + MRRG | CP-SAT + PF | CP-SAT + MRRG |
|---|---|---|---|---|---|---|
| trmm | 0.9+0.1=1.0 | 0.9+32=33 | 1.1+0.1=1.2 | 1.1+32=33 | 17+0.1=17 | 17+18=36 |
| sum | 3.2+0.1=3.3 | 3.2+112=115 | 3.3+0.1=3.4 | 3.3+112=115 | 150+0.3=150 | 150+104=253 |
| array_add | 5.1+0.1=5.2 | 5.1+169=174 | 26+0.2=26 | 26+577=603 | 29+0.2=29 | 29+60=88 |
| fir | 6.7+0.4=7.1 | 6.7+910=917 | 29+0.3=30 | 29+909=938 | 46+0.1=46 | 46+44=90 |
| conv2 | 2.8+0.2=3.0 | 2.8+334=337 | 2.7+0.2=2.9 | 2.7+334=337 | 175+0.1=176 | 175+80=255 |
| mac | 3.6+0.2=3.8 | 3.6+351=355 | 5.0+0.2=5.2 | 5.0+351=356 | 824+0.4=824 | 824+151=974 |
| hpcg | 7.0+0.3=7.3 | 7.0+348=355 | 6.9+0.3=7.2 | 6.9+348=355 | 901+0.4=902 | 901+105=1006 |
| array_cond | 9.9+0.5=10 | 9.9+915=925 | 39+0.3=39 | 39+917=956 | 903+0.1=903 | 903+325=1228 |
| gemm_w1 | 68+0.5=69 | 68+914=982 | 34+0.4=34 | 34+913=947 | 901+0.2=901 | 901+107=1009 |
| microspeech_1 | 35+0.4=35 | 35+497=532 | 37+0.4=37 | 37+326=363 | 902+0.3=902 | 902+147=1048 |
| conv3 | 4.8+0.3=5.1 | 4.8+753=757 | 26+0.3=26 | 26+917=943 | 901+0.0=901 | 901+388=1290 |
| mults2 | 7.3+0.3=7.6 | 7.3+913=920 | 6.7+0.3=7.0 | 6.7+913=920 | 902+0.5=902 | 902+372=1274 |
| mults1 | 518+0.2=519 | 518+894=1413 | 613+0.2=613 | 613+894=1507 | 930+0.9=931 | 930+919=1848 |
| mac2 | 1093+0.4=1093 | 1093+922=2015 | 50+0.4=51 | 50+928=978 | 902+4.2=906 | 902+668=1570 |
| conv2d_2x2 | 13+0.3=13 | 13+912=924 | 5.5+0.2=5.7 | 5.5+912=917 | 910+1.8=912 | 910+911=1821 |
| gemm | 100+0.4=100 | 100+962=1061 | 56+0.3=56 | 56+953=1009 | 903+0.4=903 | 903+77=980 |
| microspeech_4 | 46+0.2=46 | 46+940=986 | 25+0.4=25 | 25+954=978 | 903+0.1=904 | 903+66=969 |
| gemm_w2 | 53+0.3=53 | 53+929=982 | 67+0.7=68 | 67+962=1029 | 913+0.8=914 | 913+941=1854 |
| microspeech_2 | 288+0.5=289 | 288+948=1236 | 250+0.6=250 | 250+958=1207 | 903+0.5=904 | 903+96=999 |
| conv2d_3x3 | 24+0.3=25 | 24+926=951 | 61+0.5=62 | 61+937=999 | 1804+17=1821 | 1804+77=1881 |
| gemm_w3 | 130+0.3=131 | 130+952=1082 | 71+0.3=71 | 71+968=1038 | 904+0.2=904 | 904+150=1054 |
| microspeech_3 | 23+0.3=23 | 23+960=982 | 23+0.3=23 | 23+960=983 | 903+0.8=904 | 903+953=1856 |

| combination | pass | no placement | no routing | emit fail | wrong values / sim abort | median place s | median route s | median total s | max total s |
|---|---|---|---|---|---|---|---|---|---|
| PF + joint | 22/22 | 0 | 0 | 0 | 0 | 23 | 0.0 | 23 | 1093 |
| SA + joint | 22/22 | 0 | 0 | 0 | 0 | 29 | 0.0 | 29 | 613 |
| PF + PF | 22/22 | 0 | 0 | 0 | 0 | 23 | 0.3 | 23 | 1093 |
| PF + MRRG | 13/22 | 0 | 9 | 0 | 0 | 23 | 913 | 925 | 2015 |
| SA + PF | 22/22 | 0 | 0 | 0 | 0 | 29 | 0.3 | 30 | 613 |
| SA + MRRG | 13/22 | 0 | 9 | 0 | 0 | 29 | 913 | 947 | 1507 |
| CP-SAT + PF | 7/22 | 0 | 14 | 0 | 1 | 902 | 0.4 | 903 | 1821 |
| CP-SAT + MRRG | 14/22 | 0 | 7 | 0 | 1 | 902 | 147 | 1048 | 1881 |

SA placement identical to PathFinder's: 8/22; different on: array_add, fir, array_cond, gemm_w1, microspeech_1, conv3, mac2, conv2d_2x2, gemm, microspeech_4, gemm_w2, microspeech_2, conv2d_3x3, gemm_w3
SA II differs from PathFinder's on: array_add (5 vs 4), fir (5 vs 4), array_cond (5 vs 4), microspeech_1 (5 vs 6), conv3 (5 vs 4), mac2 (6 vs 5), gemm_w2 (8 vs 7), microspeech_2 (10 vs 9)

通过数按规模分：

| 节点数 | 用例数 | PF+PF | PF+MRRG | SA+PF | SA+MRRG | CP-SAT+PF | CP-SAT+MRRG |
|---|---|---|---|---|---|---|---|
| ≤26 | 10 | 10 | 10 | 10 | 9 | 4 | 9 |
| 28–39 | 5 | 5 | 3 | 5 | 4 | 3 | 5 |
| ≥49 | 7 | 7 | 0 | 7 | 0 | 0 | 0 |

## 17.3 读表时要知道的几件事

1. **PF 布线接住了 PF 和 SA 的全部放置（44/44），耗时 0.1–0.7 s。** 这两种放置都是"边放边布"得到的，本来就布得通。
2. **MRRG 的失败几乎都是超时。** PF/SA 放置上 18 个失败全部是 900 s 内没有解（UNKNOWN）；≥49 节点的 7 个用例一个也没解出来。CP-SAT 放置上的 7 个失败里 5 个是证明无解、2 个超时。
3. **CP-SAT 放置交给 PF 布线只过 7/22。** 14 个是布不通（`cannot be routed at its pin`），1 个（conv2d_3x3）布通但有 36 个错值。CP-SAT 的放置是按 MRRG 的规则求的，同一批放置交给 MRRG 过 14/22。
4. **CP-SAT 放置大多没求到最优。** 22 个里 6 个 OPTIMAL，其余 16 个是跑满 900 s 的可行解（gap 1%–96%）。
5. **II：有三个用例通过的最小 II 不是 PF 给的。** gemm_w1（CP-SAT+MRRG 4，PF 5）、mac2（CP-SAT 两种布线都是 4，PF 5、SA 6）来自 CP-SAT；microspeech_1 来自 SA（5，PF 是 6）。CP-SAT 在 microspeech_1 上给了 II 4，但仿真有 101 个错值，不算。microspeech_2、gemm_w3 上 CP-SAT 放置的 II（7、8）比 PF（9、9）小，但都没布出来。
6. **SA 与 PF 的 II 互有高低。** SA 在 array_add、fir、array_cond、conv3、mac2、gemm_w2、microspeech_2 上比 PF 大 1，在 microspeech_1 上小 1，其余相同。
7. **时间的量级。** PF、SA 的中位数是 23 s、29 s（最慢 1093 s、613 s）；CP-SAT 布局中位数 902 s，即大多数跑满上限；MRRG 布线中位数在 PF/SA 放置上是 913 s（跑满），在 CP-SAT 放置上是 147 s。

## 17.4 多记的一组：交接时带绝对时刻

CSV 里 `router = pf+lat` 的行是同一份放置多给一列绝对时刻（`节点 x y 相位 时刻`）再交给 PF 布线。它不在"只含放置"的六种组合里，只作对照：

- PF、SA 放置：22/22，与不带时刻相同。
- CP-SAT 放置：10/22（不带时刻 7/22）。sum、conv2、array_cond、mults2 由布不通变成通过；conv2d_2x2 反过来，不带时刻通过、带时刻有 18 个错值。

## 17.5 局限

- 每格 1 次、种子 0。CP-SAT 在时间上限内的结果随机器负载变化，这次负载很高（约 22）；跑满上限的格子换一次可能不同。
- 所有时间都是在 6 个用例并行、CPU 基本占满的情况下量的，只能比量级。PF 在 mac2 上这次用了 1093 s，docs/16 那次是 642 s。
- CP-SAT 布局每个 II 只给 900 s，且只从下界往上试 3 个 II。实际只有 conv2d_3x3 走到了第二个 II（II 5 超时，II 6 有解），其余都在第一个 II 就有可行解。
- 失败的原因没有逐个查。按用户要求，这一轮只测量，不改算法。
- DFG 用的是 `runs/casefix/all22` 里现成的那一份，所以 microspeech 的 DFG 不确定性（docs/15）不影响各组合之间的比较。

## 17.6 复现与文件

```bash
bash scripts/port_upstream.sh && bash scripts/build_split.sh   # 二进制 runs/casefix/bin_split
MEM_ORDER=1 bash scripts/cases_all.sh all22                    # 输入 runs/casefix/all22
.venv/bin/python tools/pipe/grid22.py run <kernel> --out runs/grid22 \
    --time-limit 900 --ii-span 2 --threads 4 --seed 0          # 一个用例一个进程
.venv/bin/python tools/pipe/grid22.py report --out runs/grid22 # -> runs/grid22/table.csv
.venv/bin/python tools/pipe/grid22_pivot.py runs/grid22/table.csv \
    runs/grid22/pivot.md runs/grid22/table_wide.csv
```

| 文件 | 内容 |
|---|---|
| `tools/pipe/grid22.py` | 实验脚本：三个布局、两个布线、仿真、逐用例缓存 |
| `tools/pipe/grid22_pivot.py` | 把长表转成每用例一行的宽表和汇总 |
| `runs/grid22/table.csv` | 长表，242 行 = 22 用例 × 11（6 种组合 + 2 行 joint 参照 + 3 行 pf+lat 对照） |
| `runs/grid22/table_wide.csv` | 宽表，每用例一行，每种组合 7 列（II、结果、匹配、错值、布局秒、布线秒、总秒） |
| `runs/grid22/pivot.md` | 上面的两张表和汇总 |
| `runs/grid22/<kernel>/rows.json` | 该用例的原始行；同目录下 `place_*`、`route_*` 是各步的日志与比特流（未入库） |

长表的列：`kernel, nodes, placer, router, mii_mapper, ii, place_status, place_s, route_status, route_s, emit_s, map_total_s, sim_s, traces, matches, mismatches, no_result, verdict, fail_stage, error, placement_same_as_pf, route_rounds, place_first_solution_s, place_gap, route_first_solution_s, route_gap, reused_from, mapper_sha, sim_sha`。`route_s` 是布线求解，`emit_s` 是 MRRG 之后 mapper 回放写比特流的时间，`map_total_s = place_s + route_s + emit_s`（不含仿真）。
