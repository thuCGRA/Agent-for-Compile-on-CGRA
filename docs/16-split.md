# 16 把映射拆成「放置 + 布线」之后

`docs/15-cases.md` 里那 22 个用例，一直是 Morpher 原生的 PathFinder（`-m 0`）一趟做完放置和布线。
这一章回答：把同一份放置拿出来、布线单独一步做，为什么一开始只有 4/22 通过，差在哪，怎么补到一模一样。

结论：

- 差的不是「布线算法弱」，而是**四件工程上的事**：一遍 vs 多轮协商、A\* 一轮内的 hop 预算剪枝、
  发射器合法性检查没有参与协商、以及一起做上一轮留下的少量拥塞历史。
- 补完前三件，22 个用例 **22/22 通过、II 全部与一起做相同、错值 0**，其中 **13 个比特流逐字节相同**。
- 剩下 9 个不同的，正好是"一起做在最终 II 上协商过两轮"的那些用例；把那一轮留下的 **1–6 个端口的
  历史代价**读回来，**22/22 逐字节相同**，而且在两项新机制都关掉的情况下也是 22/22 逐字节相同
  （§16.6）——历史是这几轮协商唯一的长期记忆，也是"一模一样"缺的最后一块。

## 16.1 一起做（`Map()`）在做什么

`build/ported/mapper/src/mapper/PathFinderMapper.cpp:1743`：

```
sortBackEdgePriorityASAP()            按递推边的环长给节点排序
for iter in 0..maxIter:
    for node in sortedNodeList:       一次放一个节点
        estimateRouting(node)         列出所有候选 (PE, 相位)，逐条估父边/子边能不能布通
        applyPins(node)               --pins 时过滤候选
        Route(node)                   对选中候选真的布边（A\*），失败回溯上一个节点
    if updateCongestionCosts(iter):   没有逐拍端口超用 → 成功
        否则 clearCurrMapping()，带着历史代价重来一轮
```

两个容易忽略的性质：

1. **放置和布线是交错决定的**。`estimateRouting` 返回的候选里带着"这条父边要几跳、代价多少"，
   节点选哪个相位取决于边布不布得通。
2. **失败会重来**。`updateCongestionCosts` 对超用端口的 `Port::increastCongCost()`（历史代价
   10000 → 11000 → …，`Port.cpp:204`），下一轮所有 `estimate`/`Route` 的代价都变，往往就选到
   另一条路、另一个相位。

22 个用例里，**12 个在最终 II 上第 0 轮就成功**，另外 10 个要到第 1 轮；
`microspeech_2` 连同 II 上探一共试了 7 轮。

## 16.2 分开做原来是什么样（`MapInjected()`，`--pins_mode 6`）

`PathFinderMapper.cpp:2099`：pass 1 逐节点 `dp->assignNode(node, pinLat)`；pass 2 按 **DFG XML 顺序**
对每条边调一次 `LeastCostPathAstar`，失败即返回。没有协商、没有回退、没有发射器检查。

同一份放置、同一个 II 喂回去：**4/22** 通过。给 pin 加绝对时刻（`T = t + II·k`）10/22，再加
"跳过别的值占着的端口"（`--inject_busy 1`）13/22。都是给一遍式布线打补丁，补不满——因为一起做的
布线本来就是多轮的。

## 16.3 第一次接近：`--pins_mode 7`（PINONLY）

这个模式是我们之前做 ILP 放置时加的（`PathFinderMapper.cpp:1042`，不是上游的），
当时只用来"钉住 (x,y)"。它不另写通路，而是**照用 `Map()` 的整台机器**，只把每个节点的候选集合
收窄到 pin。这次给它补了绝对时刻（后两行是新加的）：

```cpp
candidateDests = keep;                 // 原有：只留 (x,y)、相位等于 pin 的空闲 DP
pinOnlyLat = itp->second.lat;          // 新加：pin 给了绝对时刻就记下来
...
if (pinOnlyLat >= 0 && minLatDestVal_prime != pinOnlyLat) continue;
```

另外，所有 pin 都带相位时，失败不再 `II++` 重试而是直接给出判定（`FAILFAST`）——否则 mapper 会
悄悄换一个 II 把放置改掉（补之前 `fir`、`gemm` 就是这样"成功"在 II=5、II=10 上的）。

于是 `estimateRouting` 仍逐条估父边/子边、`Route` 仍 A\* 布线、失败仍会带着历史代价重来一轮。
放置由外部决定，布线仍是"固定放置上的、有协商的"布线。补上 §16.4 的三处之后 22/22。

## 16.4 差异清单，逐条实验

放置取自一起做（`runs/casefix/all22/<k>/` 的 routeInfo），`dfg.xml`/`arch.json`/II/trace 完全相同。
每一行是"开关某一项时 22 个用例的战绩"（`runs/casefix/split_ab/`）。

| 配置 | 通过 | 逐字节相同 | 谁挂了 |
| --- | --- | --- | --- |
| 一起做（`-m 0`，无 pin） | 22/22 | — | — |
| 注入 A\*，只给相位（`pins_mode 6`） | 4/22 | — | 8 布不出、5 发射器断言、5 错值 |
| 注入 A\*，给绝对时刻 | 10/22 | — | 1 布不出、10 发射器断言、1 错值 |
| 注入 A\*，绝对时刻 + `--inject_busy 1` | 13/22 | — | 7 布不出、1 发射器断言、1 错值 |
| PINONLY，`SPLIT_HOPSAFE=0 SPLIT_EMITNEG=0` | 20/22 | 13 | fir、gemm 布不出边 |
| PINONLY + hop-safe（`SPLIT_HOPSAFE=1`） | 21/22 | 13 | fir（`EMITCHK` 之后失败） |
| PINONLY + 发射器检查进协商（`SPLIT_EMITNEG=1`） | 21/22 | 13 | gemm |
| **PINONLY 全开** | **22/22** | **13** | — |
| **PINONLY 全开 + 读回一起做的历史** | （未单独仿真） | **22** | — |
| **只读历史，两项新机制都关** | （未单独仿真） | **22** | — |

最后两行只比了比特流：与一起做逐字节相同，仿真结果自然相同，所以没有再跑仿真。
逐用例的明细在 `runs/casefix/split_final/ablation.csv`。

### 差异 1：一遍 vs 协商（4/22 → 20/22 的大头）

`MapInjected` 的每条边只布一次，一起做时同一条边可能被布 2 遍以上。`PINONLY` 复用了这个循环，
这是最大的一步。

### 差异 2：A\* 一轮内的 hop 预算剪枝（gemm）

`gemm`（49 节点，II=9）剩下的唯一障碍：

```
PINONLY: node 23 (LOAD) cannot be routed at its pin, lat = 13
```

它的父边要跨 3 跳（X3→X2→X1→X0），而 `curr_hops_to_port[currPort] > cgra->max_hops`（默认 4）会砍掉
更长的走法。**真正的坑不是预算大小，而是 A\* 对每个 `(端口, 拍)` 只保留当前最便宜的那一条标签**
（`cost_to_port[nextLatPort] > nextPortCost`）：一趟"便宜但绕路"的走法先把 hop 预算用光，合法走法连
被展开的机会都没有。`--hops 5` 立刻成功，说明是有路而搜索看不见。

修法（`SPLIT_HOPSAFE`）：失败后按"**hop 数优先、代价做平手判据**"重搜一遍，并补上上游只在长路径
分支重新入队的问题：

```cpp
if (hopSafe ? (splitNextHops < curr_hops_to_port[nextLatPort] ||
               (splitNextHops == curr_hops_to_port[nextLatPort] && cost_to_port[nextLatPort] > nextPortCost))
            : (cost_to_port[nextLatPort] > nextPortCost)) { ... }
...
else if (hopSafe) q.push(port_heuristic(nextLatPort, end, nextPortCost));
```

只有 `gemm` 触发（`SPLITROUTE: 4 path search(es) needed the hop-safe pass`），其余 21 个用例一条边
都不需要。22 个用例里 79 节点、80 节点的两个没触发，不代表更大的图不会触发。

### 差异 3：发射器合法性检查必须进协商（fir）

关掉 `SPLIT_EMITNEG` 时 `fir` 的日志：

```
Current target II = 4, Iteration = 0
noCongestion!
noConflicts!
EMITCHK: PE_MEM_X0_Y1-T3 SOUTH would carry node 9 through the register and the crossbar in one cycle
### FAILFAST: infeasible at II = 4, not retrying
```

也就是说：布线成功、`noCongestion`、`noConflicts`，但**发射成配置包是非法的**（同一拍一个值既过寄存器
又过交叉开关）。一起做遇到这种情况是**放弃这个 II、去试 II+1**（`Map()` 末尾的 `EMITCHK` 分支；
`gemm_w1`、`microspeech_2` 一起做时各因此升过一次 II）。`fir` 一起做时没碰到它：第 0 轮有拥塞，
第 1 轮带着历史代价布出来的线恰好合法。分开做第 0 轮没有那份历史，布出了另一组线，撞上这条检查；
而分开做不允许换 II（放置是按这个 II 给的），所以原来只能判失败。
修法是**新加的行为，不是照搬一起做**：`emitConfigIsLegal(true)` 给冲突端口 `increastCongCost()`，
这一轮作废、同一个 II 再来一轮 → `fir` 第 1 轮成功。

### 差异 4：绝对时刻（有用，但不必要）

pin 文件第 5 列可以写 `lat = T = t + II·k`，加了它 `minLatDestVal_prime` 必须等于它，把"这个值在第
几个迭代"钉死。实测 **`n-abs`（带绝对时刻）与 `n-phase`（只有相位）的 22 个比特流逐个相同，战绩也
一样**。原因是 `estimateRouting` 的 `i` 从 0 枚举到 29，自己会找到那个布得通的圈。

它的作用是**约束**：希望布线只改走线、不改迭代归属时写 `lat`；想给布线留空间就只写相位。

反过来，只给 `x y`（相位也交给布线，`n-xy`，`runs/casefix/split_xy/`）就不行了：**17/22 在同一 II
通过**，`conv2d_3x3` 出 12 个错值，`fir`/`gemm_w2`/`microspeech_1`/`microspeech_2` 各自升了 II
（5/8/7/11）。相位是放置的一部分。

### 差异 5：拥塞历史（唯一解释"逐字节不同"的因素）

看一遍数据就清楚：**12 个"一起做第 0 轮就成功"的用例，分开做全部逐字节相同；10 个需要第 1 轮的
用例里 9 个不同**（例外是 `gemm_w2`：有 3 个历史端口，但干净布线也得到同一份比特流）。

| 用例 | 一起做被加历史代价的端口 | 值 |
| --- | --- | --- |
| array_add | `PE_MEM_X0_Y2-T1.NORTH_O`、`PE_MEM_X0_Y1-T1.SOUTH_I` | 10000 |
| array_cond | 2 个 | 10000 |
| conv3 | 3 个 | 10000 |
| fir | 3 个 | 10000 |
| conv2d_2x2 | 1 个 | 10000 |
| gemm | `PE_MEM_X0_Y1-T0.SOUTH_XBARI` | 10000 |
| gemm_w3 | 2 个 | 10000 |
| microspeech_2 | 6 个（`PE_X1\|_Y1\|-T8.*`、`PE_X2\|_Y1\|-T8.*`、`PE_MEM_X0_Y1-T8.*`） | 10000 |
| microspeech_4 | 2 个 | 10000 |

`HISTLOAD=<file>` 把这 1–6 条读回来再布线：**22/22 逐字节相同，而且全部一轮成功**——历史已经替它
做完了那轮协商。**把两项新机制都关掉、只读历史，仍然 22/22 逐字节相同**（`runs/casefix/split_hist_only/`）。
协商从一轮带到下一轮的状态只有端口的历史代价（`clearCurrMapping()` 清掉其余的），所以读回它就够了。

## 16.5 结果（22 个用例，`runs/casefix/split_final/table.csv`）

放置取自一起做，`--pins_mode 7`，布线单独一步。

| 用例 | 节点 | II | 一起做轮数 | 一起做耗时 | 布线轮数 | 布线耗时 | trace | 匹配 | 错值 | 比特流相同 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| trmm | 11 | 4 | 1 | 0.4 s | 1 | 0.1 s | 992 | 4960 | 0 | 是 |
| sum | 18 | 4 | 1 | 1.5 s | 1 | 0.1 s | 1 | 87 | 0 | 是 |
| array_add | 20 | 4 | 2 | 2.6 s | 1 | 0.1 s | 1 | 243 | 0 | 否（2 端口） |
| fir | 21 | 4 | 2 | 3.2 s | 2 | 0.2 s | 32 | 12512 | 0 | 否（3） |
| conv2 | 22 | 4 | 1 | 1.4 s | 1 | 0.1 s | 1 | 163 | 0 | 是 |
| mac | 22 | 4 | 1 | 2.4 s | 1 | 0.1 s | 1 | 167 | 0 | 是 |
| hpcg | 24 | 4 | 1 | 3.2 s | 1 | 0.1 s | 4 | 364 | 0 | 是 |
| array_cond | 25 | 4 | 2 | 4.8 s | 2 | 0.3 s | 1 | 243 | 0 | 否（2） |
| gemm_w1 | 26 | 5 | 1 | 34.2 s | 1 | 0.2 s | 64 | 50112 | 0 | 是 |
| microspeech_1 | 26 | 6 | 1 | 23.4 s | 1 | 0.2 s | 2688 | 46660992 | 0 | 是 |
| conv3 | 28 | 4 | 2 | 3.9 s | 2 | 0.2 s | 1 | 163 | 0 | 否（3） |
| mults2 | 34 | 4 | 1 | 5.5 s | 1 | 0.2 s | 1 | 167 | 0 | 是 |
| mults1 | 36 | 6 | 1 | 375.6 s | 1 | 0.1 s | 1 | 87 | 0 | 是 |
| mac2 | 37 | 5 | 1 | 642.3 s | 1 | 0.2 s | 1 | 331 | 0 | 是 |
| conv2d_2x2 | 39 | 4 | 2 | 7.9 s | 2 | 0.3 s | 6 | 3138 | 0 | 否（1） |
| gemm | 49 | 9 | 2 | 51.0 s | 2 | 0.4 s | 1 | 723 | 0 | 否（1） |
| microspeech_4 | 50 | 8 | 2 | 46.7 s | 1 | 0.2 s | 251 | 4354097 | 0 | 否（2） |
| gemm_w2 | 58 | 7 | 2 | 57.1 s | 1 | 0.3 s | 64 | 50112 | 0 | 是 |
| microspeech_2 | 62 | 9 | 2 | 246.6 s | 1 | 0.2 s | 2688 | 46660992 | 0 | 否（6） |
| conv2d_3x3 | 70 | 6 | 1 | 25.6 s | 1 | 0.3 s | 6 | 3162 | 0 | 是 |
| gemm_w3 | 79 | 9 | 2 | 126.8 s | 1 | 0.3 s | 1 | 771 | 0 | 否（2） |
| microspeech_3 | 80 | 8 | 1 | 24.0 s | 1 | 0.3 s | 251 | 4354097 | 0 | 是 |

- "一起做轮数"是最终 II 上的轮数；"一起做耗时"是用同一个二进制不带 pin 重跑一遍的 mapper 用时
  （含 II 从下界上探，`runs/casefix/split_hist/<k>/joint/`；这 22 次重跑的比特流与
  `runs/casefix/all22` 逐字节相同，说明补丁在不带 pin 时不改变行为）。"布线耗时"是只做布线。
- 每格只跑了一次。mapper 在固定输入上是确定的（`docs/15-cases.md` §3.5 的重复实验），没有再做重复。
- microspeech 系跑了全部 trace（2688 / 251 条），匹配数比 `docs/15-cases.md` 的表大（那里只跑前 40 条）。

## 16.6 交接格式：只含放置

第一步交给第二步的只有这份文件（`PLACEDUMP=1` 的输出，`--pins_mode 7` 的输入）：

```
# node x y t lat
0 1 2 3 3
1 1 2 0 4
2 1 2 1 5
```

- `x y`：PE 坐标；
- `t`：**相位**（`0..II-1`）；`-1` 表示这一项交给第二步决定；
- `lat`：**绝对时刻** `T = t + II·k`，可省（§16.4 差异 4）；
- 不含端口、不含走线、不含历史代价。

只给 `x y t`（`n-phase`，连 `lat` 都不给）也是 22/22；只给 `x y`（`n-xy`）是 17/22 —— 相位是
放置的一部分，不能丢。

`HISTLOAD` 是实验开关（`SPLITROUTE` 段），默认关。它不是交接格式的一部分：用它做到逐字节相同，
恰好证明了"差的那一点就是那几轮协商的记忆"（§16.4 差异 5）。要让进化算法在布线层真正独立地跑，
要么接受"通但走线不同"，要么在布线目标里加一条"贴近给定历史代价"——后者没做。

## 16.7 复现

```bash
bash scripts/port_upstream.sh          # 上游新版三件套 → build/ported, runs/casefix/bin_up
bash scripts/cases_all.sh all22        # 一起做 22 个用例 → runs/casefix/all22/
bash scripts/build_split.sh            # 打 §16.4 的补丁 → runs/casefix/bin_split/
.venv/bin/python tools/casefix/split_vs_joint.py --variants n-abs,n-phase \
    --binaries runs/casefix/bin_split --out runs/casefix/split_final --jobs 8
JOBS=8 bash tools/casefix/split_hist.sh runs/casefix/split_hist <22 个用例名>
# 消融（环境变量以 0 开头即关）
.venv/bin/python tools/casefix/split_vs_joint.py --variants n-abs --env SPLIT_HOPSAFE=0 --env SPLIT_EMITNEG=0 ...
```

- `tools/casefix/patch_split_route.py`：§16.3–§16.4 的全部改动（marker `// SPLITROUTE:`），幂等，
  只改 `build/split/mapper`，不动 `build/ported/mapper`。
- `tools/casefix/split_vs_joint.py`：同一放置按 6 种交接方式（`phase`/`abs`/`abs+busy1`/
  `n-xy`/`n-phase`/`n-abs`）重跑布线并仿真，行写 `rows.jsonl`，汇总写 `table.csv`。
- `tools/casefix/split_hist.sh`：一起做 → 打印放置与历史 → 干净布线 vs 带历史布线 → 比比特流。
- 补丁对"一起做"没有影响：用 `runs/casefix/bin_split` 不带 pin 跑一遍 `bash scripts/cases_all.sh`
  → **22/22**（`runs/casefix/all22_split.log`），22 份比特流与 `runs/casefix/all22/` 逐字节相同。
- 不改 `out/` 里的二进制；`bin_split` 只在 `runs/casefix/` 下。

## 16.8 限制

- 22 个用例都是**放置取自一起做**。放置来自别的来源（`CP-SAT`、SA、随机）时 `--pins_mode 7` 一样能用，
  但"22/22"没有验证过——那需要另一轮实验（`tools/pipe/placing.py` 已经能出 L1 解）。
- `microspeech_1/2/4` 的 DFG 生成不确定（`docs/15-cases.md` §8），同一份放置只在同一次 DFG 上成立。
- hop-safe 只在 `gemm` 触发，样本太少。
- 「逐字节相同」依赖 `HISTLOAD`（实验开关）；默认交接格式不提供历史，所以默认结果是"22/22 通过、
  13/22 逐字节相同"。
- 这一章只讲 PathFinder。`CP-SAT 放置 + MRRG 布线` 走另一条路（`docs/14-ilp-diagnosis.md` §17），
  8 个简单算子上能用，大图上布线求解时间不可接受。
