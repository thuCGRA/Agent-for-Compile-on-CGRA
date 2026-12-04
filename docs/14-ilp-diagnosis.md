# ILP 映射链路的问题定位

这一页只回答一件事：CP-SAT 给出的放置为什么布线布不出来，以及哪些坑是模型缺的、哪些是搜索不到。
结论都来自可复现的命令，见 §6。

## 1. 工具

`tools/ilp/diag_ilp.py` 吃一个 `dfg.xml + arch.json + pins`，打印：

- 放置结构：用了几个 PE、`x/y` 跨度、每个 PE 挂几个节点、`same-PE` 边与跨 PE 边、hops 分布；
- **数据边的相位残差**：对照 mapper 自己的规则 `t_v = (t_u + L_u + d) mod II`（`d ∈ {0,1}`，
  `L_u` 是源算子延迟，放 PE_MEM 列时是 2）；
- 谓词（PS）边的残差——谓词不走数据通路，单独统计；
- 每拍负载：同一个 PE 同一拍上在执行的算子个数（每个都占住那 4 个输入交叉开关）。

## 2. 结构对比（II=4，全部 PASS 的 native 放置做参照）

| kernel | placing | PEs | x 范围 | hops 均值/最大 | same-PE 边 | 每拍负载 | 数据边 `d>=2` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| array_add | ilp | 6 | 0..1 | 0.61 / 1 | 9/23 | 5,4,5,6 | 1 |
| array_add | astar | 8 | 0..2 | 1.13 / 3 | 8/23 | 6,5,5,4 | 0 |
| conv2 | ilp | 7 | 0..1 | 0.56 / 1 | 11/25 | 5,5,6,6 | 0 |
| conv2 | astar | 7 | 0..2 | 1.24 / 3 | 7/25 | 7,6,6,3 | 1 |
| fir | ilp | 7 | 0..1 | 0.62 / 1 | 10/26 | 5,5,6,5 | 4 |
| fir | astar | 9 | 0..2 | 1.27 / 4 | 8/26 | 6,6,5,4 | 1 |
| mac | ilp | 8 | 0..1 | 0.79 / 3 | 9/28 | 5,5,7,5 | 4 |
| mac | astar | 11 | 0..3 | 1.50 / 4 | 6/28 | 7,5,8,2 | 0 |

两件事一眼可见：

1. **ILP 把所有算子压在 `x∈{0,1}` 两列**（贴着 x=0 的 memory 列），跨 PE 边全部 hop=1；
   A\* 铺到 `x∈{0..2}` 甚至 `0..3`，hops 均值 1.1–1.5。目标函数是
   `10 * hops + delay`（`tools/ilp/ilp_mapper.py:470`），压到内存列旁边自然最省 hops，
   但那正好是布线最拥塞的地方。
2. **ILP 的放置把时序排得更满**：需要 `d>=2`（即额外寄存器打拍）的数据边在 fir 是 4/26、
   mac 是 4/28，而 A\* 的放置是 1/26、0/28。寄存器在 HyCUBE 上是每 PE 每拍一个 TREG，
   是稀缺资源。

## 3. 决定性实验：端口独占性

`mrrg_router.py` 的 `MRRG_CAP` 决定"同一个 `(x,y,t,port)` 每拍允许几个值通过"，
物理值是 1（一个 `<DIR>_XBARI` 一拍只能出一个结果）。同一个路由器、同一套约束：

| 放置 | CAP=1（物理） | CAP=2 | CAP=3 |
| --- | --- | --- | --- |
| array_add / ilp | **INFEASIBLE** | OPTIMAL | OPTIMAL |
| mac / ilp | **INFEASIBLE** | OPTIMAL | OPTIMAL |
| array_add / astar | FEASIBLE | — | — |
| mac / astar | FEASIBLE | — | — |
| fir / ilp | FEASIBLE（20 个寄存器步） | FEASIBLE | FEASIBLE |

把 `--slack` 从 1 加到 3（允许绕远路）仍然是 INFEASIBLE —— 因为 `slack` 只放大候选弧的
包围盒，时间预算 `sum(regs) == (dt - st) % ii + w*ii` 是由钉死的相位决定的，绕路改变不了
"两个值必须同一拍过同一个端口"这件事。

**所以 ILP 的放置不是一个"布线算法差一点能找到"的解，而是一个物理上无解的解。**
放置阶段完全不知道端口独占这回事。

## 4. 问题清单（按严重度）

1. **目标函数选错**：`min Σhops` 等价于"把所有东西挤到内存列旁边"，与布线资源的分布正好相反。
   证据 §2（只占 2 列）+ §3（CAP=1 无解）。
2. **放置不建模端口 / 交叉开关 / 寄存器占用**：`ilp_mapper.py` 里只有 hops、相位、
   bank、算子支持、SELECT colocation（`select_coloc="exactly"`，已建模，不是问题），
   没有任何 `(pe, cycle, port)` 容量项。
3. **时序预算乐观**：见 §2 的 `d>=2` 一列。ILP 把迭代塞满，代价是路由必须插寄存器，
   而寄存器步数一旦超过 `II-1` 就会让 `--port-path` 的相位重建失败。
4. **两阶段没有回灌**：注入失败即 fail-fast（`CGRA_xml_compiler.cpp` 的 `FAILFAST`），
   没有"解不出来 → 松弛 → 重排"的回路。布线层 CEGIS（走廊）已验证是负结果，因为淘汰发生在
   `estimateRouting` 内部的逐边估通，早于 A\*；**在放置层做闭环才有意义**。
5. **单块 CP-SAT 不 scale 且不确定**：20 节点、1 线程要 60–90 s；8 线程时解不唯一
   （同参两轮 6 个格子翻转）。
6. **语义缺口**：谓词（PS）边的相位规则我们和 mapper 都没写成公式（ILP 与 A\* 的
   `ps_other` 都是 3–7，属共同盲区，不是 ILP 独有）；ADL 里没有 `ALU_I`（同 PE 组合反馈）。

## 5. 修法（按性价比排序）

1. **给放置加拥塞项**：目标改成 `Σ hops + λ * Σ_{p,t} max(0, in(p,t) - cap(p))`，
   或者直接把"每个 PE 每拍最多 4 个到达、同侧最多 1 个"写成硬约束。先做这个，成本最低。
2. **放置层 CEGIS**：place → route → 失败则把冲突的 `(PE, cycle, side)` 加进禁止/惩罚集 → 重解。
   比布线层 CEGIS 有希望，因为约束加在了真正的原因上。
3. **分解**：按 SCC / 基本块切块求解 + warm start；或放置用 CP-SAT、布线换成 PathFinder 式
   协商（rip-up & reroute），把"不可布"变成"多迭代"。
4. **先把确定性钉死**：`CP_SAT_THREADS=1 CP_SAT_SEED=0 SA_SEED=0`，报告只信 CAP=1 的结果。

## 6. 复现

```bash
export CP_SAT_THREADS=1 CP_SAT_SEED=0

# 1) 拿两个放置
.venv/bin/python - <<'PY'
import sys; sys.path.insert(0, "tools")
from pipe.problem import Problem
from pipe import placing
p = Problem("out/mac")
for name, fn in (("ilp", placing.ilp), ("astar", placing.astar)):
    sol = fn(p, ii=0) if name == "ilp" else fn(p, ii=0, timeout=180)
    open("/tmp/mac.%s.pins" % name, "w").write(
        "".join("%d %d %d %d\n" % (n["node"], n["x"], n["y"], n["t"])
                for n in sol.placement))
PY

# 2) 结构对比
.venv/bin/python tools/ilp/diag_ilp.py --dfg out/mac/dfg.xml --arch out/mac/arch.json \
    --pins /tmp/mac.ilp.pins --ii 4 --label mac/ilp

# 3) 端口独占性
MRRG_CAP=1 .venv/bin/python tools/ilp/mrrg_router.py --dfg out/mac/dfg.xml \
    --arch out/mac/arch.json --pins /tmp/mac.ilp.pins --ii 4 -o /tmp/r1.json   # INFEASIBLE
MRRG_CAP=2 .venv/bin/python tools/ilp/mrrg_router.py --dfg out/mac/dfg.xml \
    --arch out/mac/arch.json --pins /tmp/mac.ilp.pins --ii 4 -o /tmp/r2.json   # OPTIMAL
```

## 7. 加约束之后（本轮实测，含对 §3 的修正）

### 7.1 §3 的说法要收窄

§3 说"ILP 的放置要求两个值同一拍走同一个端口"。把放置逐点检查一遍后，这个机制描述**不准确**：

| kernel | 源端口多播 | 目标端口冲突 | 同拍输出冲突 |
| --- | --- | --- | --- |
| array_add | 4 组（都是同一个生产者扇出，合法） | 0 | 0 |
| mac | 5 组（同上） | 0 | 0 |
| conv2 | 4 组 | 0 | 0 |
| fir | 5 组 | 0 | 0 |

也就是说**没有一处局部的"两个值抢同一个端口"**。真正的无解来自整体：20 个算子被压进 6 个 PE（`x∈{0,1}` 两列），
所有跨 PE 的边都只能在同一个两列窗口里穿越，路径之间彼此抢中间跳的交叉开关，`CAP=1` 下不存在无冲突路径集。
结论方向（放置不知道端口资源）是对的，但触发点不是某一条边的端点，而是**空间分布的集中**。

### 7.2 加一条便宜的硬约束就能救回来

在 `tools/ilp/ilp_mapper.py` 里加了三个放置侧硬约束（都由环境变量控制，默认关闭，旧结果逐字节可复现）：

| 变量 | 含义 |
| --- | --- |
| `ILP_MIN_COLUMNS=k` | 至少有一个算子必须落在第 `k` 列及之后（把放置从内存列旁拉开） |
| `ILP_MAX_PER_PE=k` | 单个 PE 上最多挂 `k` 个算子（所有相位合计） |
| `ILP_OUT_EXCL=1` | 同一 PE 同一拍只能有一个算子驱动输出（`(phase+latency)%II` 相同即冲突） |
| `ILP_ARRIVAL_CAP=k` | 同一 PE 同一拍最多 `k` 个跨 PE 到达（同 PE 边不经过交叉开关，除外） |

`mrrg_router` 在 `MRRG_CAP=1`（物理值）下的实测（II=4，ILP 时间上限 25 s，路由时间上限 25 s）：

| kernel | 配置 | x 范围 | 用到的 PE | hops | CAP=1 |
| --- | --- | --- | --- | --- | --- |
| array_add | 关闭（默认） | 0..1 | 6 | 14 | **INFEASIBLE** |
| array_add | `OUT_EXCL` | 0..1 | 6 | 14 | **INFEASIBLE**（放置完全没变） |
| array_add | `MAX_PER_PE=3` | 0..2 | 9 | 22 | FEASIBLE |
| array_add | `MIN_COLUMNS=3` | 0..3 | 9 | 21 | **FEASIBLE** |
| array_add | `MIN_COLUMNS=3`+`MAX_PER_PE=3` | 0..3 | 9 | 26 | FEASIBLE |
| array_add | `MAX_PER_PE=2` | 0..3 | 11 | 29 | FEASIBLE |
| array_add | `MIN_COLUMNS=2`+`MAX_PER_PE=2` | 0..2 | 11 | 29 | FEASIBLE |
| mac | 关闭（默认） | 0..1 | 8 | 22 | **INFEASIBLE** |
| mac | `MIN_COLUMNS=3` | 0..3 | 9 | 26 | **FEASIBLE** |
| mac | `MIN_COLUMNS=3`+`MAX_PER_PE=3` | 0..3 | 11 | 36 | UNKNOWN（25 s 超时） |
| mac | `MAX_PER_PE=2` | 0..3 | 12 | 40 | UNKNOWN（25 s 超时） |
| mac | `MIN_COLUMNS=2`+`MAX_PER_PE=2` | 0..3 | 12 | 38 | FEASIBLE |

读法：

1. **一条 `ILP_MIN_COLUMNS=3` 就让两个原本 `CAP=1` 无解的 case 都可布**，代价是 hops 14→21（array_add，+50%）与 22→26（mac，+18%）。
   这正是"少走线"与"走得出去"之间的真实交换，之前目标函数只算了前者。
2. `ILP_OUT_EXCL` 单独开启时**放置一个字节都没变**，与 §7.1 的检查一致：输出拍冲突本来就不存在，这条约束是冗余的安全带，保留但默认关闭。
3. `MAX_PER_PE` 与 `MIN_COLUMNS` 作用重叠（都靠拉开分布生效），`MAX_PER_PE=2` 更激进但更慢。
4. 三个 `UNKNOWN` 是**超时**，不是无解——见 §7.3。

### 7.3 现在能分清"真无解"和"没算完"

`INFEASIBLE` 与 `UNKNOWN`（CP-SAT 时间上限到期）之前落到同一个分支，都被当成"这个 II 不行"，于是升 II 重试——
对超时来说这是纯浪费。现在：

```
II = 4   FAILED  [base] UNKNOWN (time limit 0.5s exhausted, not a proof)
         the time limit ran out, so this II is unproven, not impossible: raise --time-limit before raising --max-ii
```

### 7.4 硬约束 vs 启发式规则：可松弛阶梯

`--relax auto` 把三类**从基线反推出来的经验规则**做成阶梯，只在 `INFEASIBLE` 时逐级尝试，
每级只放松一条，并把用到的级别记进输出和 pin 文件头：

| 级别 | 放松了什么 | 代价 |
| --- | --- | --- |
| `base` | 不放松 | — |
| `select:atleast` | SELECT 双亲里"恰好一个本地" → "至多一个本地" | 第二个操作数可能被迫走网络，多一跳 |
| `select:off` | 完全不约束 SELECT 同 PE | 同上，且 mapper 可能拒绝 |
| `hops:+2` | 跳数上限 4 → 6 | 更长走线、更多交叉开关占用 |
| `select:off+hops:+2` | 两者同时 | — |

**物理规则永不放松**：算子支持、bank 归属、每 PE 每拍一个算子、以及 §7.2 的拥塞约束。实测：

```
# 启发式规则不可满足 -> 阶梯救回，并如实记下用了哪一级
II = 4   bypass FEASIBLE  hops=18  route_cycles=23  selcoloc=2 wall=10.06s  relaxed=hops:+2
# pin 文件头里同样写着：
# relaxed=hops:+2

# 物理限制不可满足 -> 五级全部 INFEASIBLE，绝不放宽
II = 4   FAILED  [base] INFEASIBLE  [select:atleast] INFEASIBLE  [select:off] INFEASIBLE
                 [hops:+2] INFEASIBLE  [select:off+hops:+2] INFEASIBLE
no feasible placement up to II = 4
```

这条分离很重要：**进化算法拿到的解必须能区分"模型自己产生的"与"放宽规则后凑出来的"**，
否则会在一个靠 `select:off` 换来的解上学到错误的规律。

### 7.5 复现

```bash
# 放置：默认（会挤到 x=0..1）
.venv/bin/python tools/ilp/ilp_mapper.py --dfg out/mac/dfg.xml --arch out/mac/arch.json \
    --ii 4 --time-limit 25 -o /tmp/mac.off.pins

# 放置：要求至少一个算子在第 3 列
ILP_MIN_COLUMNS=3 .venv/bin/python tools/ilp/ilp_mapper.py --dfg out/mac/dfg.xml \
    --arch out/mac/arch.json --ii 4 --time-limit 25 -o /tmp/mac.cols3.pins

# 布线：物理容量
MRRG_CAP=1 .venv/bin/python tools/ilp/mrrg_router.py --dfg out/mac/dfg.xml \
    --arch out/mac/arch.json --pins /tmp/mac.off.pins --ii 4 -o /tmp/r_off.json     # INFEASIBLE
MRRG_CAP=1 .venv/bin/python tools/ilp/mrrg_router.py --dfg out/mac/dfg.xml \
    --arch out/mac/arch.json --pins /tmp/mac.cols3.pins --ii 4 -o /tmp/r_cols3.json # FEASIBLE

# 一整张表
.venv/bin/python tools/ilp/exp_cong2.py array_add,mac
```

### 7.6 还没做

- `ILP_MIN_COLUMNS` 是"至少一个"的弱形式；更合适的是把**拥塞代价**放进目标（`Σ hops + λ·Σ 每 PE 负载²`），
  让求解器自己决定在哪一列花掉 hops，而不是靠一个布尔开关。
- 布线失败的**局部**禁止条件（nogood）还没接：现有 `tools/ilp/cegis.py` 排除的是整份放置，等于没排除。
  下一步应该从 `mrrg_router` 的冲突资源反推"禁止某两个算子在同一个 PE 或同一列"，再回到放置层。
- `ILP_ARRIVAL_CAP` 已实现但未评估（§7.2 的表里没有它的单独一列）。

## 8. Congestion in the objective, and the two bugs that hid it

§7 的结论"一条 `ILP_MIN_COLUMNS=3` 就能救回两个 case"是**单次运行**得出的，而本节 §8.4 的重复实验表明时间上限内的 CP-SAT 结果会随机器负载抖动，单点对比不可信。下面用**可布率**（同一配置跑多个 seed，看多少比例能在 `MRRG_CAP=1` 下解出合法布线）重新给结论。

### 8.1 把拥塞写进目标函数（`tools/ilp/patch_cong_cost.py`）

目标函数从 `min 10·Σhops + Σd` 扩展为

```
min 10·Σhops + Σd + ILP_CONG_WEIGHT·Σ_c (列 c 的节点数)² + ILP_ARR_WEIGHT·Σ_(pe,cycle) max(0, 到达数 − ILP_ARR_BUDGET)
```

- 列负载平方项：每列一个 `_cl` IntVar，平方用 `model.AddMultiplicationEquality(_sq, [_cl, _cl])`（**CP-SAT 没有 IntVar 的 `%` 和乘法运算符**，`pe % xdim` 会直接把进程搞崩，这是 §7 的 `MIN_COLUMNS` 已经踩过的坑）。
- 到达拥塞项：每个 `(pe, cycle)` 一个 `_arr` 计数与 `_over` 松弛，`model.Add(_over >= sum(_arr) - budget)`，最小化时自动压到底。
- `ILP_CONG_DEBUG=1` 打印 `CONGDBG ... objective / col_loads`，用来确认这一项**真的进了模型**。

### 8.2 Bug A（我自己的）：列负载项其实是个常数

第一版写成

```python
_here = [at[(n.idx, (p, t))] for p in pes if p[0] == _c for t in range(ii)]
```

**漏掉了 `for n in nodes.values()`**，于是 `n` 是上一层循环遗留的变量，`_cl` 只数"某一个节点在列 c 占的槽位数"，恒为 1；`Σ cl² ≡ 1`，整项是常数。症状极具迷惑性：`ILP_CONG_WEIGHT` 从 0.2 调到 1000，得到的放置**逐字节相同**。修复后 `col_loads=[(0,6),(1,5),(2,4),(3,5)]`、`Σcl²=102`、objective 2557 = 10×49 + 20×102 + Σd，行为立刻正常。

**推论**：在此之前所有"目标函数怎么调都没用"的观测，根因都是这一行，而不是"CP-SAT 不敏感"。

### 8.3 Bug B（上游既有）：CEGIS 的 nogood 子句从来没生效

```python
x, y, t = fb[n.idx]
if (x, y, t) in slot_index:            # slot_index 的键是 ((x, y), t)
    lits.append(at[(n.idx, (x, y, t))].Not())
```

3 元组永远查不到 2 元组键 → `lits` 恒空 → `if lits:` 不成立 → **每条 nogood 都被静默丢弃**。也就是说 `tools/ilp/cegis.py` 的 place → route → forbid 循环从建立起就学不到任何东西。

修复（`tools/ilp/patch_cegis_key.py`）：`if ((x, y), t) in slot_index: lits.append(at[(n.idx, ((x, y), t))].Not())`。

A/B 证据（把 node 0 的 `(2,3,2)` 作为单节点 nogood，3 个 seed，15 s，`CP_SAT_THREADS=1`）：

| 版本 | seed 0 | seed 1 | seed 2 | 结论 |
| --- | --- | --- | --- | --- |
| 修复前（3 元组查表） | `(2,3,2)` SAME | `(2,3,2)` SAME | `(2,3,2)` SAME | 0/3，nogood 是死的 |
| 修复后（2 元组查表） | `(2,1,0)` MOVED | `(2,1,0)` MOVED | `(2,1,0)` MOVED | 3/3，nogood 生效 |

### 8.4 可布率（`MRRG_CAP=1`，II=4，2 kernel × 8 配置 × 2 seed，ILP 与路由各 40 s）

数据：`runs/cong_rate/sweep2.tsv`；本机汇总：`C:\Users\61675\cgra_cong_rate.csv`。

| kernel | 配置 | 可布率 | 放置列分布 | ILP 目标 zigzag 长 | 总寄存器步 |
| --- | --- | --- | --- | --- | --- |
| array_add | `off`（默认） | **0/2** | `0:14;1:6`（6 PE） | 14–15 | — |
| array_add | `col0.02` | 0/2 | `0:14;1:6` | 14–15 | — |
| array_add | `col0.05` | 0/2 | `0:14;1:6` | 14 | — |
| array_add | `col0.1` | **2/2** | `0:9;1:5;2:4;3:2`（10–11 PE） | 29 | 37–39 |
| array_add | `col0.2` | 2/2 | `0:7;1:5;2:4;3:4` | 29–30 | 36–60 |
| array_add | `col0.5` | 2/2 | `0:7;1:5;2:4;3:4` | 31–33 | 58–70 |
| array_add | `arr1.0` | **2/2**（1 OPTIMAL） | `0:14;1:6` → `0:11;1:6;2:2;3:1` | 18–19 | 26–28 |
| array_add | `mincols3` | 2/2 | `0:10;1:6;2:3;3:1` | 21–22 | 30–35 |
| mac | `off` | **1/2** | `0:16;1:6`（8 PE） | 23 / 29 | 40 |
| mac | `col0.02` | 1/2 | `0:16;1:6` | 23 | — |
| mac | `col0.05` | 1/2 | 同上 | 27 | 47 |
| mac | `col0.1` | 1/2 + 1 UNKNOWN | `0:9;1:8;2:4;3:1`（11–12 PE） | 34–37 | 84 |
| mac | `col0.2` | 1/2 + 1 UNKNOWN | `0:8;1:6;2:5;3:3` | 34–40 | 65 |
| mac | `col0.5` | 1/2 + 1 UNKNOWN | `0:6..7;1:4..6;2:5..6;3:5` | 41–44 | 71 |
| mac | `arr1.0` | **0/2** | `0:12..15;1:7..8`（7–8 PE） | 26–34 | — |
| mac | `mincols3` | **2/2** | `0:12..13;1:4..8;2:4;3:1` | 26–28 | 43–68 |

读法：

1. **默认目标（min hops）是系统性不可布的，不是运气问题**：array_add 前 6 次运行（`off`/`col0.02`/`col0.05`）放置一律是 `0:14;1:6`，`MRRG_CAP=1` 一律 INFEASIBLE。
2. **加拥塞项就能把它变成可布**：列负载权重有一个明显的门槛，`0.02`/`0.05` 完全没效果（放置逐字节不变），`0.1` 就到了拐点；代价是目标 zigzag 长度 14→29（+107%）。
3. **最便宜的修法不是加列惩罚**：array_add 上用**到达拥塞**（`arr1.0`）只要 14→18（+29%）就 2/2 可布，因为它只打散"同一拍同一 PE 的到达"，不必把整个图摊到四列上；mac 上则相反，`arr1.0` 是 0/2，只有 `mincols3`（硬要求占满到第 3 列）达到 2/2。
4. mac 的 `col0.1/0.2/0.5` 出现 UNKNOWN（40 s 未证完），所以它的 1/2 是下界，不是结论——**时间上限内 CP-SAT 的结论随机器负载抖动，必须用比率而不是单点**。
5. **可布 ≠ 正确**：这里只统计 `MRRG_CAP=1` 下布线器能否解出合法路径集，还没有跑仿真。历史上"能布但仿真错值"是常态（§5 的 array_add 223/20），所以下一步必须先固定"能布"的配置，再回到仿真口径。

### 8.5 复现

```bash
# 单点：看目标函数是否真的变了
ILP_CONG_WEIGHT=0.1 ILP_CONG_DEBUG=1 .venv/bin/python tools/ilp/ilp_mapper.py --dfg out/array_add/dfg.xml \
    --arch out/array_add/arch.json --ii 4 --hops 4 --time-limit 20 -o /tmp/p.txt
# 可布率：每个配置多个 seed
.venv/bin/python tools/ilp/exp_cong_rate.py array_add,mac 0 2 4 20 20 > runs/cong_rate/sweep2.tsv
.venv/bin/python tools/ilp/exp_cong_report.py runs/cong_rate/sweep2.tsv
```

### 8.6 还没做

- `ILP_ARRIVAL_CAP`（硬上限）只做了软版本，未评估。
- 权重与 `10·Σhops` 的量纲关系是手工试出来的；`col` 项与 `hops` 项应改成"超线性惩罚 + 可布性硬约束"两级，而不是加权和。
- nogood 修好之后，`tools/ilp/cegis.py` 应该接**端口级局部 nogood**（只禁冲突的那几个 `(node, pe, t)`，而不是整份放置），这是下一步。

## 9. Local cuts in CEGIS, and the hang that was hiding behind a timeout

### 9.1 为什么"整份放置"的 nogood 没用

`tools/ilp/cegis.py` 的反馈是"这一整份放置不可布"，20 个节点在 6–16 个 PE 槽位上的组合是天文数字，禁掉一个点等于让求解器随机走一步——而且 §8.3 的那个键 bug 让它连这一步都没走成。真正缺的信号是**哪个资源被抢了**。

`tools/ilp/cegis_local.py`（新）在 CAP=1 判 INFEASIBLE 之后做一件事：

```
把端口容量放松到 2 再解一次路由  ->  找出被两个以上生产者共用的 (x, y, cycle, port)
                                ->  对这条端口上的生产者生成一条小子句
                                    not (u 在它的槽位 AND v 在它的槽位)
```

这是**有指导的割**，不是可证明的 nogood：容量 2 的解只是"被迫共享了这个端口"，换一种路由未必一定要共享，所以子句可能割掉一个本来可布的放置。这是有意的折中——可证明的割学不到东西，有指导的割学得快，而且**正确性由最后那次 CAP=1 求解来判定**（循环只在 CAP=1 解出时才报 ROUTABLE）。

### 9.2 效果：1–2 轮就收敛

| kernel | `--route-cycles` | 第 1 轮放置 | CAP=1 | CAP=2 诊断 | 割 | 收敛 |
| --- | --- | --- | --- | --- | --- | --- |
| array_add | -1（d 任意） | hops=14 | INFEASIBLE | OPTIMAL，3 条争用端口 | 2 条子句 | 第 2 轮 hops=15 → **CAP=1 OPTIMAL**，71.9 s |
| mac | -1 | hops=23 | INFEASIBLE | OPTIMAL，30 条争用端口 | 3 条子句 | 第 2 轮 hops=20 → **CAP=1 OPTIMAL**，87.8 s |
| array_add | 1（d∈{0,1}） | hops=23 | **FEASIBLE** | — | 0 | 第 1 轮即可布，52.1 s |
| mac | 1 | hops=24 | **OPTIMAL** | — | 0 | 第 1 轮即可布，41.6 s |

争用端口的形态很具体，例如 array_add 第 1 轮：

```
(0,1,cycle 3,ER_RO) 被生产者 9 和 13 共用
(0,1,cycle 0,ER_RI) 被生产者 9 和 13 共用
```

也就是节点 9 和 13 的两个值挤在同一个 PE 的同一个东向输入寄存器上——这正是"20 个节点压进 `x∈{0,1}` 两列"的具体后果，和 §8 的可布率结论对得上。

顺带一个重要现象：**`d∈{0,1}` 的紧时序模型反而更容易布**（第 1 轮就 FEASIBLE/OPTIMAL），因为每多一个 wrap 选择，路由模型就多一堆"合法但会抢寄存器"的路径。

### 9.3 然后撞上了第二个墙：仿真器永不返回

把 §9.2 的解送进 `tools/sol/evaluate.py`，array_add 与 mac 都是

```
FAIL  no Matches/Mismatches line: timeout after 300s
```

300 s 超时既不告诉你是 mapper 卡住还是仿真器卡住，也不告诉你卡在哪里。**给仿真器加一个周期上限**（`tools/pins/patch_sim_cap.py`）：`SIMCAP=200000` 或新加的 `-N 200000`，命中时打印

```
SIMCAP: cycle cap 200000 reached, the loop-end sentinel was never written
```

并 `return 3`。原因在 `src/simulator/hycube_sim.cpp` 的终止条件：

```cpp
while(cgraInstance.dmem[MEM_SIZE/2-1]==0){   // loopend 哨兵（4x4 / 2 bank 时是地址 2047）
    cgraInstance.executeCycle(count++);
}
```

发出的配置如果**从来没执行到写 loop-end 哨兵的那条 STORE**，这个循环就永远不退出。

回归验证：加 cap 之后基线仍然 4/4 通过（array_add L2/L0 243/0、mac L2/L0 167/0），说明 cap 不影响正常仿真。

### 9.4 责任归属：是放置，不是我们的路由

同一个放置，把布线交给 mapper 自己的 A\*（`freedom=L1` 投影，`--pins_mode 6`），结果**一样挂死**：

| kernel | L2（我们的端口级路由） | L1（mapper 的 A\*） |
| --- | --- | --- |
| array_add（`d` 任意） | SIMCAP 挂死 | SIMCAP 挂死 |
| mac（`d` 任意） | SIMCAP 挂死 | SIMCAP 挂死 |
| array_add（`d∈{0,1}`） | 223/20（能结束，值错） | — |
| mac（`d∈{0,1}`） | SIMCAP 挂死 | — |

所以"永不写回 loop-end 哨兵"是**放置/相位**的性质，不是布线器选路的问题。它和 `d` 的取值强相关：`d` 放开到 `manhattan+1` 时，ILP 给出一些"模 II 合法、但发射器实现不了"的相位差，于是整条 loop-exit 的谓词链失效、STORE 一次都不发。

这与 §8 里"ILP 的时序模型乐观（`d>=2` 的边 1/0/4/4 vs A\* 0/1/1/0）"是同一个病：**`d` 的自由度必须与发射器真正能实现的集合对齐**，否则放置层会系统性地产生"能布、但语义上跑不完"的解。

### 9.5 现状与下一步

- 可布性这件事**已经在 1–2 轮内解决**，代价是 hops +7%…+64%（14→15、23→20），而不是 §7 那种把图摊平到四列的代价。
- array_add 用 `d∈{0,1}` 时已经能终止，剩下的是历史遗留的 20 个错值（端口级布线的最后一公里，见 §5）。
- mac 用 `d∈{0,1}` 仍然挂死：下一步先做 **II 扫描（4/5/6/8）× `d` 两档**，定位 mac 的哪个 STORE 没发；用 `SIMULATOR=1` 的逐周期指令流看 loop-exit 那一拍。
- 之后才是把"可布 + 能终止 + 值正确"三个门都接进 `evaluate.py` 的判据里（现在"能终止"这一条只能靠 cap 变成显式失败，还没有正向判据）。

## 10. "Never terminates" is now a verdict, not a timeout

§9 的 SIMCAP 只加在仿真器里，调用方还得自己记得设环境变量。这一节把它接进唯一判定入口。

### 10.1 `tools/sol/evaluate.py` 的改动（`tools/sol/patch_eval_simcap.py`）

- `evaluate(..., simcap=200000)`，CLI `--simcap`；子进程环境里注入 `SIMCAP=<n>`。
- 如果仿真输出里出现 `SIMCAP:`，报告变成 `stage="hang"`、`ok=false`、退出码 **2**，错误文本是
  `simulation never terminated within 200000 cycles: SIMCAP: cycle cap ...`
- `--simcap 0` 恢复旧行为（不限周期，靠 `--timeout-sim` 兜底）。

基线回归：五 kernel × {L2, L0} = **10/10 PASS**，说明 cap 不影响正常仿真。
拿 §9 那个 mac 的挂死解对比：

| 版本 | 结果 | 耗时 |
| --- | --- | --- |
| 旧 | `no Matches/Mismatches line: timeout after 300s` | 300 s，且不区分阶段 |
| 新 | `stage=hang`，`simulation never terminated within 200000 cycles` | **8.0 s**，退出码 2 |
| `--simcap 0` | 旧行为（`timeout after 20s`） | — |

### 10.2 mac 的 II × `d` 扫描：挂死只发生在 II=4 + `d∈{0,1}`

| II | `d∈{0,1}` | `d` 任意（≤manhattan+1） |
| --- | --- | --- |
| 4 | **hang（loop-end 哨兵从未写入）** | 165/2 |
| 5 | 165/2 | 165/2 |
| 6 | 165/2 | mapper refused the placement |
| 8 | 165/2 | 165/2 |

- mac 的基线（A\*）在 II=4 是 `167/0 PASS`，所以 II=4 本身不是不可能，而是**ILP 在 II=4 且在紧时序模型下给出的相位，发射出来跑不完**。
- 注意同一放置改用 mapper 的 A\* 布线（L1）也照样挂死（§9.4），所以责任在相位，不在我们的布线器。
- 图省事的解释"`d` 太紧"并不成立：`d` 紧时只有 II=4 挂，`d` 松时 II=4 反而不挂。真正的分界是"**递推环在 II=4 时零松弛**"——此时任何一点相位偏差都会让 loop-exit 谓词链永远不成立。

### 10.3 放置差异（mac，II=4）

基线 vs ILP：22 个节点只有 2 个相同，loop-end 的 `STOREB` 从 `(0,1,3)` 变成 `(0,0,3)`（同一 bank 列，t 相同）。

- 数据边残差：`d∈{0,1}` 模型下 ILP 的 `d>=2` 为 0（模型自洽），但 `d` 松时会出现 6 条。
- 谓词边残差：基线 **7** 条、ILP 也是 **7** 条 → 谓词残差数**不能**区分挂死与正常，说明 PS 的时序规则两边都没建模（`ilp_mapper` 里 PS 边不参与相位约束，路由里直接跳过），目前的"能跑"是碰巧。

### 10.4 用 cap 重跑 mac / fir 矩阵

`CP_SAT_THREADS=1 CP_SAT_SEED=0 SA_SEED=0`，`--timeout-sim 60`：

| kernel | placing | routing | 结果 | 耗时 |
| --- | --- | --- | --- | --- |
| mac | mapper | own | 167/0 **PASS** | 0.2 s |
| mac | astar | delegate | 165/2 | 3.2 s |
| mac | astar | mrrg | RouteError UNKNOWN | 31.3 s |
| mac | sa | delegate | 165/2（II=5）| 6.7 s |
| mac | sa | mrrg | RouteError UNKNOWN | 35.4 s |
| mac | ilp | delegate | 165/2 | 25.8 s |
| mac | ilp | mrrg | RouteError INFEASIBLE | 29.5 s |
| fir | mapper | own | 391/0 **PASS** | 0.2 s |
| fir | astar | delegate | infeasible at II=4 | 3.3 s |
| fir | astar | mrrg | RouteError: edge 10→11 uses 5 reg > II-1 | 30.9 s |
| fir | sa | delegate | infeasible at II=4 | 1.0 s |
| fir | sa | mrrg | RouteError: edge 0→17 uses 4 reg > II-1 | 28.7 s |
| fir | ilp | delegate | 391/0 **PASS** | 25.7 s |
| fir | ilp | mrrg | 391/0 **PASS** | 44.4 s |

对比 §8.3 那张表：同样的格子以前有多个 `仿真超时`（125 s 量级）、`mapper refused`、`UNKNOWN` 混在一起且不可复跑；现在**最慢一格 44 s，每个失败都带自己的阶段和原因**（`infeasible at II=4` / `RouteError ...` / `N wrong value(s)` / `hang`）。

### 10.5 下一步

1. **把 `hang` 变成反馈**：现在是"判死"，还没进 CEGIS 的割集。可用的信号是"II=4 + 紧 `d`"这个组合本身，最简单的做法是把 `hang` 当一个不可布点喂回局部割循环。
2. **PS 时序规则要公式化**：7 条谓词边在基线与 ILP 上残差都非 0，说明现在能跑是运气；在 `ilp_mapper` 里给它一条和发射器一致的规则，才谈得上稳定。
3. mac 的 II=4 需要单独看：用 `SIMULATOR=1` 的逐周期流确认 loop-exit 那一拍到底缺哪个操作数。

## 11. 谓词边：上一节的判断需要修正

§10.5 我说"PS 时序规则没被任何一方建模，能跑是运气"。这一节是实测，结论要改。

### 11.1 测量方法

`tools/ilp/ps_edges.py`：解析 DFG，取基线解（`adapt.from_baseline`）的放置与 routeInfo，对每条边算 `d = (t_dst − t_src − L_src) mod II`（`L_src` = 源算子在它所落那一列的延迟：`PE_MEM` 列 2，ALU 列 1），并从 route 的端口序列里数寄存器步数。

### 11.2 五 kernel 全部 25 条谓词边的实测

| kernel | 谓词边 | type | t_src→t_dst | hops | regs | d | 目的算子 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| array_add | 11>12 | P | 0→2 | 1 | 0 | 0 | CMERGE |
| array_add | 11>19 | P | 0→2 | 0 | 0 | 0 | STOREB |
| array_add | 2>13 | P | 1→2 | 1 | 0 | 0 | CMERGE |
| array_add | 2>20017 | P | 1→2 | 2 | 0 | 0 | STOREB |
| mac | 12>13 / 12>15 / 12>21 | P | 0→2 | 2/1/1 | 0 | 0 | CMERGE/CMERGE/STOREB |
| mac | 8>0 | **PS** | 2→0 | 3 | **无 route** | 0 | SELECT |
| mac | 5>14 | P | 2→2 | 2 | **4**（w=1） | 0 | CMERGE |
| mac | 5>16 | P | 2→2 | 1 | 0 | 0 | CMERGE |
| mac | 5>20019 | P | 2→3 | 2 | 1 | 1 | STOREB |
| fir | 13>14 / 13>20 / 2>15 / 2>20018 | P | 0→2 / 1→2 | 1/0/1/3 | 0 | 0 | CMERGE/STOREB |
| fir | 5>12 / 12>8 | **PS** | 2→1 / 1→0 | 1 | 0 | 1 | LOAD/STORE |
| conv2 | 13>14 / 13>21 / 4>15 / 4>20019 | P | 0→2 / 1→2 | 1/0/1/2 | 0 | 0 | CMERGE/STOREB |
| trmm | 5>6 / 5>10 / 2>7 / 2>20008 | P | 0→2 / 1→2 | 1/0/1/2 | 0 | 0 | CMERGE/STOREB |

**结论 1：谓词边和普通数据边遵循完全相同的相位规则** `t_dst = (t_src + L_src + d) mod II`，`d ∈ {0,1}`（25 条里 23 条 `d=0`，2 条 `d=1`）。所以"PS 是伪边、不参与相位约束"并不成立——它参与，只是规则相同。

**结论 2：`type="P"` 与 `type="PS"` 不是同一类。** `P` 边在基线里被真实布线（`5>14` 甚至用了 4 个寄存器步、绕了整整一个 II），终点是 `FU0.DP0_P` / `FU0.DP0.P`；`PS` 边在基线里**没有 route**（`8>0` 的 steps=0），因为目标是 SELECT 的谓词，由同 PE 的旁路给出。

**结论 3：我们的路由器行为与基线一致。** `mrrg_router.build_specs` 里 `typ == "PS"` 被跳过（注释写明依据 `PathFinderMapper.cpp:878` 与 routeInfo 的空链），而 `typ == "P"` 正常布线到 `DP0_P`。所以 §10.5 的"PS 未建模导致 mac 挂死"这条归因是错的。

### 11.3 真正的缺口是绝对寄存器延迟

`tools/ilp/wrap_class.py` 换个角度量：`regs` = route 里的寄存器步数，`d = regs % II`，`w = regs // II`。

| kernel | 分组 | regs 分布（写成 d,w:条数） |
| --- | --- | --- |
| array_add | PS/nxt=0 | 0,0:4 |
| array_add | data/nxt=0 | 0,0:12 0,1:1 1,0:4 1,1:1 |
| array_add | data/nxt=1 | 0,0:1 |
| mac | data/nxt=0 | 0,0:15 1,0:2 1,1:2 |
| mac | data/nxt=1 | 0,0:1 1,0:1 |
| fir | data/nxt=0 | 0,0:11 0,1:2 1,0:5 **3,1:1** |
| conv2 | data/nxt=0 | 0,0:12 0,1:1 1,0:6 **3,1:1** |
| trmm | data/nxt=0 | 0,0:3 0,1:1 1,0:2 **3,0:1** |

三点发现：

1. **`w` 与 `nextiter` 没有对应关系**：递推边（`nxt=1`）既有 `w=0` 也有 `w=1`，普通边也两个都有。所以"递推边必须恰好晚一个 II"这条猜想不成立，不能直接当约束加。
2. **`d` 不止 0/1**：fir/conv2/trmm 各有一条边 `regs=7 → d=3`。也就是说 placement 层的 `d ∈ {0,1}` 模型**比现实更窄**，会排除基线自己在用的解。
3. 反过来，router 的 `max_wrap` **比发射器能实现的更松**：它允许任意多整圈等待，而 §10 证明"多绕一圈"在 array_add 上是 20 个错值（TREG 停车圈数实验），在 mac 上表现为永不退出。

一句话：**相位（mod II）这一层我们已经建模，缺的是"这一个值在寄存器里等了几拍"这一层**，而它是路由器决定的、发射器会照做的、仿真器会因此改变行为的。

### 11.4 单旋钮实验：想只动 comparator 的相位，失败了（负结果）

mac 挂死解与能终止解的最大结构差异只有 comparator（node 5, CMP）落在 `(0,1,t=1)` 还是 `(1,2,t=2)`，而它的谓词正好喂给 loop-end 的 `STOREB`（node 20019，写哨兵地址）。所以想只挪它的相位：

```
保留挂死放置，只把 node 5 的 t 依次设为 0/1/2/3 →
  t=0 refused (rc=1)   t=1 hang (rc=2)   t=2 refused   t=3 refused
对照（能终止的那份放置，node 5 在 (1,2,*)）→
  t=0 refused          t=1/t=2/t=3 都终止但 165/2
```

改一个节点的相位就让整个注入不可布（mapper 的 A\* 得按新相位重布所有边），所以**相位与可布性是耦合的，单点隔离这条路走不通**。这与 array_add 那次"单边隔离"不同：那里换的是路径、放置不动。

### 11.5 新增工具

| 工具 | 作用 |
| --- | --- |
| `tools/ilp/ps_edges.py` | 列谓词边的 `d`、hops、regs，并给出 PS/data 的分布直方图 |
| `tools/ilp/ps_routes.py` | 打印每条谓词边的完整端口序列（看它绕了哪些 PE、几圈） |
| `tools/ilp/ps_compare.py` | 同一 kernel 多个放置（基线 / 各 ILP 变体）的谓词边并排对比 |
| `tools/ilp/wrap_class.py` | 按 `(类型, nextiter)` 统计 `d = regs % II`、`w = regs // II` |
| `tools/ilp/place_diff.py` | 两份放置逐节点 diff，并列出每个 STORE 的谓词来源 |
| `tools/ilp/knob_phase.py` | 单节点相位扫描（保留其余放置，逐个 `t` 评估） |

### 11.6 下一步

1. **把 `regs` 变成显式约束**：在 `mrrg_router` 里试验两种 wrap 策略——(a) `w == 0` 只允许不跨整圈；(b) `w == nxt`——看能不能在保持基线的可布率同时消掉 array_add 的 1 个残差和 mac 的挂死。这比继续猜"PS 语义"更有据。
2. 单点隔离改为**成组隔离**：把 comparator 和它喂的 STOREB、以及 comparator 的输入链一起平移相位，而不是只动一个节点。
3. 若还要定位 mac 的挂死，走 `SIMULATOR=1` + `SIMCAP` 的逐周期流：找出 `CMP` 第一次算出"退出"的那一拍，看 `STOREB` 那拍收到的是哪条谓词。

## 12. Wrap 策略实验：禁止绕圈不是答案（§11.6 的第一项）

§11 的结论是"缺的是绝对寄存器延迟（`w = regs // II`）这一层"。于是最直接的假设是：我们的路由器绕了基线不绕的整圈，把它禁掉就好了。实验否掉了这个假设。

### 12.1 加了三个策略

`tools/ilp/patch_wrap_policy.py`（marker `# WRAP_POLICY:`）在 `mrrg_router.solve` 已有的 `wv`（整圈等待数）上加一行：

| `MRRG_WRAP_POLICY` | 约束 | 含义 |
| --- | --- | --- |
| `free`（默认） | `wv ∈ [0, max_wrap]` | 现状 |
| `zero` | `wv == 0` | 值永远不跨 II 边界 |
| `nxt` | `wv == nextiter` | 只有递推边可以晚一个 II |

`build_specs` 现在把 `nextiter` 带进 spec（原来丢掉了）。

### 12.2 三个策略 × 五个基线的放置（`tools/pipe/run.py --placer baseline --router mrrg`）

| kernel | free | zero | nxt |
| --- | --- | --- | --- |
| array_add | 拒绝（`edge 0→14 uses 4 reg > II-1`） | **INFEASIBLE** | INFEASIBLE |
| trmm | 拒绝（`edge 2→7 uses 4 reg`） | **PASS 5/0** | 拒绝（`edge 7→0 uses 4 reg`） |
| mac | 拒绝（`edge 12→13 uses 4 reg`） | **INFEASIBLE** | INFEASIBLE |
| fir | 拒绝（`edge 10→11 uses 5 reg`） | **INFEASIBLE** | INFEASIBLE |
| conv2 | INFEASIBLE（CAP=1） | INFEASIBLE | INFEASIBLE |

第一列那些"拒绝"是 `tools/pipe/routing.py` 的保护：`regs > II-1` 时不把解交出去（提示 `--allow-long`）。

**结论 1：`w == 0` 让 4/5 个基线放置直接不可布。** 也就是说这些放置**必须**有整圈等待才布得通——"禁止绕圈"不是修复方向，绕圈是必要的。

**结论 2：`w == nextiter` 更糟**（4/5 INFEASIBLE，trmm 也不行）。§11.3 已经量到基线的 `w` 与 `nextiter` 无关，这里得到同样的结论。

**结论 3：唯一跨策略都 PASS 的是 trmm**（11 个节点、12 条边），它的放置近乎全在一列，属于特例。

### 12.3 放开保护再看一遍（`--allow-long`）

| kernel | 结果 |
| --- | --- |
| trmm | **PASS 5/0** |
| array_add | `mapper refused the placement`（端口链回放被拒） |
| mac | `mrrg_router UNKNOWN`（30 s 超时） |
| fir | **hang**（`SIMCAP: cycle cap 200000`） |
| conv2 | INFEASIBLE |

这说明 `free` + 长边时，路由器给出的东西**发射器根本接不住**：要么端口链被判非法（array_add），要么发出来的机器码永不退出（fir）。所以"放开限制"不是解法，只是把拒绝点从路由器挪到了仿真器。

### 12.4 真正的结论

`regs > II-1` 这个保护不是保守，而是**在替发射器说话**：`--port-path` 回放依赖逐步的周期差，而我们的 `routes.json` 里那条"绕了一圈"的路径，`buildPath` 重建出来的绝对延迟与路由器以为的不一致。两边对"一个 wrap 意味着什么"没有共同定义：

- 路由器：`sum(regs) = need + w·II`，只要 mod II 对上就行，`w` 是自由的；
- 发射器：按端口链逐步推周期，`w` 是从路径里**推出来**的，不是被指定的。

这把问题从"placement 该加什么约束"变成了"**router 与 emitter 之间缺一次 latency 审计**"：把路由器对每条边预测的绝对延迟（`need + w·II`）与从端口链回放推出来的绝对延迟逐边比，不一致的边就是 bug 的位置。这比继续在放置层调参数更接近根因。

### 12.5 复现

```bash
export CP_SAT_THREADS=1 CP_SAT_SEED=0
for pol in free zero nxt; do
  for k in array_add trmm mac fir conv2; do
    MRRG_WRAP_POLICY=$pol .venv/bin/python tools/pipe/run.py \
        --kernel out/$k --placer baseline --router mrrg --ii 0 \
        --time-limit 30 --max-wrap 2 --timeout-map 120 --timeout-sim 60
  done
done
```
加 `--allow-long` 得到 §12.3 那张表。
## 13. 延迟审计：路由器的账 vs 发射器的账（`tools/ilp/latency_audit.py`）

§12 的结论是"`regs > II-1` 的保护是在替发射器说话"：路由器认为一个值在寄存器里等了几拍是自由的
（`need + w*II`），发射器却是从端口链一步步重算绝对周期。两边对同一件事有没有共同定义，直到现在
都只是推断。这一节把它变成测量。

### 13.1 做法

```
placement ──mrrg_router──▶ routes.json ──adapt.to_portpath──▶ port path
          ──cgra_xml_mapper --pins_mode 6 --port-path──▶ 发射器自己的逐边时间线
```

`tools/ilp/latency_audit.py --kernel out/<k> [--pins P] [--ii N] [--sim]` 一次跑完五步：

1. 取放置：`--pins` 给文本就照用，否则用 `adapt.from_baseline()` 读回的参考解（连同它的 II）。
2. 把 `dfg.xml` / `arch.json` / `trace_0.txt` / `mem_alloc.txt` 复制进临时目录——**mapper 的产物写在
   dfg 所在目录，不是 cwd**，不隔离就会污染 `out/`。
3. `mrrg_router.py` 解布线 → `routes.json`。
4. `adapt.to_portpath()`（**必须折叠同 PE 同拍的多步**）→ `--port-path` 注入 mapper。
5. 读回发射器逐边的寄存器拍数，与路由器报的 `regs` 逐边对比；`--sim` 再加一步跑仿真器给 PASS/HANG/值错。

### 13.2 为什么需要一个 INJECTDBG 补丁

**inject 模式（`--pins_mode 6`）根本不写 `routeInfo.log`。** 那个文件来自 `printMappingLog2()`
（`HeuristicMapper.cpp:2100`），只在正常 `Map()` 流程里被调用；端口回放路径在它之前就返回了。
所以发射器对每条边的时间线默认是不可见的。

`tools/pins/patch_inject_dbg.py` 在端口回放成功、`assignPath()` 之前插入一段打印，`INJECTDBG=1` 时输出：

```
### EDGEDBG  <src> <dst> <nsteps> <first-cycle> <last-cycle> <n-registers>
### EDGESTEP <src> <dst> <cycle> <port full name>
```

幂等，anchor 用的是"`PORTPATH: could not replay edge` 那段 if(!ok){...} + `assignPath`"这块唯一文本
（只锚 `assignPath(...)` 会命中两次：端口回放和 BUILDPATH 回放各一处）。

### 13.3 度量口径（这里我自己先错了一次）

第一版把"路径里以 `_RO` 结尾的端口个数"当作寄存器拍数，结果三条边报 DIFF（`2>7`、`3>2`、`11>10`）。
错的：**一次寄存器访问是 `_RO → _RI`，端口名出现两次但只花一拍**，所以数 `_RO` 会多算 1。
正确口径是"相邻两步的相位恰好前进一格（`(b-a) mod II == 1`）"的个数——这正是发射器在回放时
`delta = (st[k+1].t - st[k].t) mod II`、`delta > 1` 即失败的那套规则，也正是路由器 `regs` 的定义
（`mrrg_router.py:479` 数 cost 为 1 的弧）。

### 13.4 结果：逐边完全一致

| kernel | 边数 | 路由器 vs 发射器 | 仿真 |
| --- | --- | --- | --- |
| trmm | 12 | **0 处不一致** | `matches=5 mismatches=0` **PASS** |
| array_add | 23 | **0 处不一致** | 撞 `CGRATile.cpp:184` 断言 `!(I1isvalid && I2isvalid)` |
| fir | 24 | **0 处不一致** | **HANG**：`SIMCAP` 200000 拍内 loop-end 哨兵从未写入 |
| mac | 27 | 路由器 `UNKNOWN`（40 s） | 未进入审计 |
| conv2 | 25 | 路由器 `INFEASIBLE`（6.3 s） | 未进入审计 |

`2>7` 那条边（trmm）是个好例子：路由器报 `regs=4`，端口链里 `_RO` 出现 5 次（`ER_RO` 一次、
`WR_RO` 四次），发射器按相位 +1 数出来也是 4 拍，两边一致。

### 13.5 结论：§12 的假设被证伪

**路由器与发射器对"这条边晚几拍"的记账是一致的，包括绕满 II 的 wrap。** 所以：

- 不是"路由器以为 `w` 自由、发射器另算一个 `w`"；
- 不是"两边对 wrap 的定义不同"；
- `regs > II-1` 的保护确实是多余的——真正该做的是**让两侧共用这套时间线**（现在共用的是同一个
  端口链，只是路由器多算了一个从不被读的数字）。

### 13.6 那失败在哪

三条边的延迟全部对齐，仿真却一个 PASS、一个断言、一个挂死 → **仅仅延迟正确并不充分**。
剩下的两个失败点都不在时间记账上：

- **array_add**：`!(I1isvalid && I2isvalid)` —— SELECT 的两个操作数在同一拍都有效。这是操作数*有效性*
  语义（`prevIns`/`I1isvalid`/predicate），不是值*到达时刻*。
- **fir**：loop-end 哨兵从未写入 → 退出循环的那条谓词链没有执行。同样是谓词/控制语义。
- 附带证据：不做同 PE 折叠时，发射器会在 `PathFinderMapper.cpp:4699` 断言
  `pe->getSingleRegPort("SR_RI")->getNode() != pe->getInternalPort("SOUTH_XBARI")->getNode()`
  失败——**同一个寄存器端口不能既装一条边的值又当交叉开关的输入节点**。折叠是发射器的硬契约。

### 13.7 复现

```bash
cd ~/acc-thu-ilp
CP_SAT_THREADS=1 CP_SAT_SEED=0 .venv/bin/python tools/ilp/latency_audit.py \
    --kernel out/fir --time-limit 40 --sim
```

### 13.8 未做项

- 把"逐边延迟一致"做成前置检查（不一致就不必再花 40 s 仿真）；
- mac 的 `UNKNOWN` 与 conv2 的 `INFEASIBLE` 是路由可行性问题，与本节的记账无关（§7/§8 的拥塞与 CEGIS 那条线）；
- 谓词/操作数有效性语义仍缺一个和 `ps_edges.py` 同等级的工具：现在只能靠仿真器断言报出来。
## 14. 绝对周期是一等数据：port-path v2（2026-12-01）

§13 的审计证明了“路由器与发射器对同一条端口链算出的延迟相同”，但这仍然
不是硬编码：文件里只有 `t = cycle mod II`，wrap 数要由发射器从相位差倒推。
两份实现现在碰巧一致，任何折叠或端口解析改动都可能让它们再次漂移。

### 14.1 文件格式

新 writer 统一输出：

```text
# cgra-portpath/2
# src dst nsteps x y t cycle port ...
11 12 6  0 2 2 2 FU0.DP0_T  0 2 2 2 EAST_O  ...
```

`t` 仍是模 II 相位，`cycle` 是该条边内部的绝对周期。发射器以消费者拍对齐：

```text
shift = destLat - last.cycle
actual_cycle[k] = cycle[k] + shift
```

随后校验 `t == actual_cycle mod II`，相邻绝对周期差只能是 0 或 1。这样绕几圈
不再由发射器猜，也不再需要路由器“模拟发射器会怎么推”。旧的无 header /
`cgra-portpath/1` 文件仍保留原 modulo-II 回放路径，用于兼容性回归。

三个 writer 共用 `tools/sol/portpath.py`：

- `tools/sol/adapt.py::to_portpath()`：始终写 v2；
- `tools/ilp/routes_to_portpath.py`：要求 `--ii`，写 v2；
- `tools/ilp/routeinfo_to_portpath.py`：传 `--ii` 写 v2，不传保留 v1，方便
  `scripts/sweep_portpath.sh` 继续验证旧路径。

### 14.2 折叠不变量

`collapse_single_pe()` 现在经过 `validate_collapse()`：一个完整 same-slot
walk 只能整体折成最后的 sink 端口；禁止删除不同 PE 或不同相位的步。自测包含
合法折叠、wrap、非法两拍跳变和 v2 字段数。这个守卫是为了防止以后有人把折叠
改成“按端口名去重”——那会静默丢掉周期边界。

### 14.3 确定性回归与负对照

```bash
.venv/bin/python tools/ilp/latency_audit.py --check --sim
```

`--check` 回放五份确定性参考解，不再调用限时 CP-SAT。限时会随机器负载改变
incumbent，不能作为逐边回归输入。最终实测：

| kernel | 边数 | 延迟不一致 | 仿真 |
| --- | ---: | ---: | --- |
| trmm | 12 | 0 | 5/0 PASS |
| array_add | 23 | 0 | 243/0 PASS |
| fir | 24 | 0 | 391/0 PASS |
| mac | 27 | 0 | 167/0 PASS |
| conv2 | 25 | 0 | 163/0 PASS |

另外做负对照：只把某一步 `cycle` 加 1、`t` 不动，mapper 必须报
`PORTPATH: could not replay edge ...`。实测通过，证明 emitter 确实读取绝对
周期，而不是把新字段忽略后按旧规则重算。同一 array_add 基线的 v1/v2 回放
还做过逐字节比较：两个 binary 完全相同。

本轮不是“修复某个仿真残差”，而是把 §13 发现的隐式协议变成带版本、带不变量、
带负对照的显式接口。剩余 array_add/conv2 的值错误仍要查谓词与操作数有效性，
不能再归因于 wrap 记账。

## 15. 拆分放置与布线会损失什么：三次实验（2026-12-01）

§14 让绝对周期变成显式数据之后，还剩下一个更基本的问题：把 native 的
"放置 + 布线"拆成两步，到底丢了什么？下面三个实验都只跑 array_add（20 节点，
II=4），因为它是唯一一个"单边就能复现全部 20 个错值"的样本。

### 15.1 拆分本身没有改动放置

把 `tools/pipe/placing.py` 的 `astar` 后端输出与 native 的 routeInfo 逐点比对：

| kernel | native II | PF placer II | 放置 (x,y,t) 相同 |
| --- | ---: | ---: | ---: |
| array_add | 4 | 4 | 20/20 |
| conv2 | 4 | 4 | 22/22 |
| mac | 4 | 4 | 22/22 |
| gemm | 9 | 9 | 49/49 |
| sum | 4 | 4 | 18/18 |
| fir | 4 | 4 | 21/21 |

所以 `PF+PF` 与 `native` 的差别**全部**在布线阶段，不是放置质量。原因是
native 的 `t` 本身是布线的产物：`estimateRouting` 在挑候选 DataPath 时就带
布线前视（`minLatDestVal_prime = minLatDests[dest] + ii * i`），而注入模式把
`t` 当输入，只能反推延迟。

### 15.2 L1 丢失的信息可以量化

`tools/ilp/wrap_info.py` 对每条边算出 native 实际花了几个整 II 的寄存器等待，
和"注入模式必然取的最小值"比较：

```text
kernel            II  edges  需要非最小 wrap 的边  最大多绕
array_add          4    23            2              1
array_cond         4    32            3              2
conv2              4    25            2              1
fir                4    24            3              1
gemm               9    68            0              0
gemm_w1            4    29            3              2
hpcg               4    29            3              1
mac                4    27            3              1
microspeech_1      4    29            3              2
microspeech_2      8    74            3              2
microspeech_4      8    69            0              0
mults1             4    31            3              2
mults2             4    43            3              2
sum                4    22            0              0
trmm               4    12            1              1
```

9 个 kernel、32 条边携带 `(x,y,t)` 表达不了的信息。`array_add` 的两条正是
`4>5(b=1, 最小 0)` 与 `20018>20017(b=1, 最小 0)`。

### 15.3 把参考延迟钉回去，不够

> 更正（见 §16）：这一小节的实验只钉了一两条边的延迟，其余边仍然自由，
> 整体并不平衡。“延迟不是根因”这个推论不成立；缺的是全图一致的绝对调度。

`MRRG_WRAP_FILE`（`tools/ilp/wrap_file.py` 生成）让路由器按参考解的每边 wrap
求解 `sum(regs) == need + w*ii`：

| 设置 | 结果 |
| --- | --- |
| 全部 23 条边都钉住 | `INFEASIBLE`（1.8 s） |
| 只钉 `4>5` | `FEASIBLE 33 regs`，仿真撞 `CGRATile.cpp:184 Assertion '!(I1isvalid && I2isvalid)'` |
| 钉 `4>5` + `20018>20017` | `FEASIBLE 25 regs`，仿真 `223/20` |
| 不钉（对照组） | `224/19` |

**延迟对不上不是根因。** 钉住延迟之后错值照旧，说明真正起作用的不是"等几拍"，
而是"在哪个 PE 的寄存器里等、经过谁的交叉开关"。

### 15.4 冻结 + 修复：把问题缩到一条边

新增 `MRRG_FREEZE_SOL`（`tools/ilp/patch_freeze.py`）：读一份 L2 参考解，把其中
的边从模型里摘掉、并把这些边占用的 `(x, y, t, port)` 硬预留，只对剩下的边求解。
输出是"参考边 + 新边"的合并结果。这是给进化算法/agent 用的修复原语——改一个
节点时，其余部分必须逐字节不变。

用参考解冻结 22 条边，只放开 1 条：

| 放开哪条 | 路由结果 | 仿真 |
| --- | --- | --- |
| `20018 -> 20017` | 25 regs，0.9 s | **`243/0` PASS** |
| `4 -> 5` | 9 regs，0.9 s | `223/20` |
| 两条都放开 | 9 regs，0.9 s | `223/20` |

**这是本轮最重要的结果**：给足上下文，路由器能正确修复一条边（`20018>20017`
从"参考的 20 步 8 regs"换成"26 步"仍然 `243/0`）；而 `4 -> 5` 无论怎么解都错。

对照 §15.2：`4 -> 5` 是 `b=1` 的边（参考在生产者 `(2,0)` 的 TREG 里连停 4 拍）。
模型允许寄存器等待，但 `MRRG_REG_COST=50` 让它偏好更短的解，且它选择的替代
路线语义上是坏的。所以缺的不是"能否等"，而是"必须在哪里等"这条约束——它对应
的硬件事实还没有被建模出来。

### 15.5 复现命令

```bash
# 量化 L1 丢失的 wrap
.venv/bin/python tools/ilp/wrap_info.py array_add conv2 mac gemm
# 生成参考 wrap 并钉住
.venv/bin/python tools/ilp/wrap_file.py out/array_add /tmp/wrap_aa.txt
MRRG_WRAP_FILE=/tmp/wrap_aa.txt .venv/bin/python tools/pipe/run.py \
    --kernel out/array_add --placer baseline --router mrrg --ii 4 --allow-long
# 冻结除一条边以外的全部，修复那一条
MRRG_FREEZE_SOL=/tmp/aa_fz_4_5.json .venv/bin/python tools/ilp/mrrg_router.py \
    --dfg out/array_add/dfg.xml --arch out/array_add/arch.json \
    --pins /tmp/aa.pins --ii 4 --max-wrap 2 -o /tmp/aa_r_4_5.json
.venv/bin/python tools/pipe/apply_routes.py --sol /tmp/aa_l1b.json \
    --routes /tmp/aa_r_4_5.json -o /tmp/aa_s_4_5.json
.venv/bin/python tools/sol/evaluate.py --kernel out/array_add --sol /tmp/aa_s_4_5.json
```

### 15.6 顺带确认：L1 重解是确定性的

同一份 L1 解让 mapper 的 A* 重布五次，`*_binary.bin` 的 sha256 前 16 位五次
都是 `2101c11aa96a3ded`。所以 §5 的表里 `PF+PF` 的数值可以复现，`native` 与
`PF+PF` 之间的差距是结构性的，不是随机噪声。这一点必须先确认，否则后面任何
对比都没有意义。

## 16. 缺的那条约束：绝对调度（2026-12-01）

§15 的结论是“把 native 的延迟钉回去不够”。那个结论是错的，错在只钉了一条边。
这一节给出正确的表述、它在布线器和放置器里各自的实现，以及它仍然解决不了
什么。

### 16.1 约束本身

静态调度的 CGRA 没有握手。相位 `t(n) ∈ [0, II)` 只保证两个操作数在同一个
相位到达，不保证它们属于同一次迭代。映射要正确，必须存在一组绝对时刻

```
T(n) = t(n) + II * k(n)
```

使得每条布过线的边 `u → v` 的寄存器步数满足

```
regs(u→v) = T(v) + nextiter * II − T(u) − L(u)        L(u) = 2（PE_MEM 列）或 1
```

也就是说，每条边绕几圈不是自由变量，而是两端 `k` 的差。之前的模型写的是
`regs = need + w * II`，`w` 每条边各取各的，所以一个节点的两个操作数可以来自
不同的迭代。

证据（`tools/ilp/balance_check.py`）：

| 对象 | 边数 | 不满足的边 |
| --- | --- | --- |
| 15 个 kernel 的 native 映射 | 517 | 0 |
| §15 里产生错值的四份布线器输出 | 各 23 | 每份 1–3 条（`8>5`；`2>13`、`7>8`、`10>8`；…） |
| §15.4 里唯一通过的那份 | 23 | 0 |

§15.3 只钉 `4>5` 一条边，其余边仍然自由，整体照样不平衡，所以“钉了也不行”。

### 16.2 布线器里的实现

`tools/ilp/patch_balance.py`（`MRRG_BALANCE`，默认开）：

- 每个节点一个整数 `k`，每条边 `base + II * (k[dst] − k[src] + nextiter) == Σ regs`；
- 冻结的边按它实际的寄存器步数参与同一组方程；
- `REG_HOLD`：同一个值在同一个物理寄存器上最多停 `II − 1` 拍，再多就会被自己的
  下一次迭代覆盖；
- `PATH_CHECK`：解出来以后沿路径重数一遍寄存器步，和模型付的数对不上就报
  `INVALID`（防止寄存器步落在脱离路径的环上）。

array_add，native 放置，II=4：

| 放开的边 | 加约束前 | 加约束后 |
| --- | --- | --- |
| `4>5`（其余 22 条冻结） | 223/20 | **243/0** |
| `4>5` 与 `20018>20017` | 223/20 | **243/0** |
| 前 4 / 8 / 18 条 | — | 243/0 |
| 前 12 条 | — | 223/20 |
| 前 16 条 | — | mapper 拒绝 |
| 全部 23 条 | 223/20 | 可行解 hang 或 SELECT 断言 |

约束是必要的，不是充分的（见 16.5）。

### 16.3 顺带查出的四处模型偏差

把 native 的 23 条路径逐条钉进模型（`MRRG_PIN_SOL`，`tools/ilp/patch_pin.py`），
看模型是否承认它。这一步查出四处我们的模型与 mapper 不一致的地方：

| 偏差 | 现象 | 处理 |
| --- | --- | --- |
| 输出口预留是硬删 | native 23 条边里 9 条走了被删的弧（例：`6>7` 经 `(1,2,t3) EAST_XBARI → WEST_O`） | 改成软惩罚，`MRRG_OUT_RESERVE=soft|hard|off` |
| 一拍内的跳数不设上限 | 平衡但出错的解一拍走 6–9 跳，同拍重访同一个 PE；native 最多 4 跳 | `MRRG_MAX_HOPS=4`，与 `PathFinderMapper.cpp:240` 的 `max_hops` 一致 |
| 冻结按端口禁用 | 多播的值（`0>14`、`0>15`、`0>16`）不能共用自己的出口主干 | 按生产者禁用（`patch_freeze_owner.py`） |
| 路径可以带脱离的环 | 寄存器步数对，路径不连通 | 每条边一个 `AddCircuit`（`MRRG_CIRCUIT`） |

改完以后 native array_add 的 23 条路径全部可表达，钉住求解 0.7 s 得 OPTIMAL。
这是以后每次改模型都该先跑的自检。

### 16.4 放置器里的同一条约束

CP-SAT 放置器的时序表只写了 `t_v = (t_u + L + d + nextiter * II) mod II`。
模 II 成立不等于有绝对调度：递推环上各边跨的周期数加起来可以超过环的迭代
距离。`tools/ilp/place_balance.py` 在布线之前检查这一点：

| kernel（II=4） | 不带约束的 CP-SAT 放置 | 带约束 |
| --- | --- | --- |
| trmm | 环 `1>2>7>0>1` 跨 3 个周期，距离 1 | 可调度 |
| sum | 环 `8>6>13>8` 跨 3 个周期 | 可调度 |
| array_add | 环 `1>13>0>1` 跨 2 个周期 | 可调度 |
| fir | 环 `15>0>1>2>15` 跨 2 个周期 | 可调度 |
| mac | 环 `14>0>1>14` 跨 3 个周期 | 可调度 |
| conv2 | 环 `15>0>3>15` 跨 2 个周期 | 可调度 |

六个 kernel 的 CP-SAT 放置此前**全部**不可调度；15 个 native 放置全部可调度。
之前 `CP-SAT + MRRG` 一列大面积 INFEASIBLE，一部分原因在这里：放置本身就没有
解，布线器是对的。

`tools/ilp/patch_place_balance.py`（`ILP_BALANCE`，默认开；`ILP_MAX_WRAP` 默认 2）
给每个节点加 `k`、每条边加 `w ≥ 0`：

```
t_v − t_u − L − d + II * (k_v − k_u + nextiter − w) == 0
```

`L` 取决于生产者落在哪一列，所以作为第七列进了 allowed-assignment 表。

一个需要记住的反例：trmm 不带约束的放置不可调度，仿真却是 5/0 通过。trmm 只
比对 5 个值，判据太弱，**trmm 通过不能当作映射正确的证据**。同样的情况在 sum
上表现为 mapper 拒绝（带约束后 87/0 通过）。

### 16.5 仍然不充分

平衡 + 每拍 ≤4 跳 + 简单路径，全部满足，仍然出错。把一份这样的解（全自由，
37 个寄存器步）逐条边换进 native 布线：

| 换入的边 | 寄存器步 native → 我们 | 结果 |
| --- | --- | --- |
| `12>0` `13>0` `16>9` `0>1` `9>10` `7>8` `14>4` `1>2` `11>19` | 相同 | 243/0 |
| `0>14` | 0 → 8 | 223/20 |
| `6>7` `8>5` | 0 → 4 | 223/20 |
| `4>5` | 5 → 5 | 223/20 |
| `1>13` | 1 → 1 | 仿真不终止 |
| `2>20017` | 0 → 0 | mapper：II=4 不可行 |
| `20>19` | 1 → 5 | SELECT 断言 |

`1>13` 与 `2>20017` 的延迟、端点都和 native 相同，只是绕了另一侧的 PE。所以
还有一条与延迟无关的规则没有建模。

已经排除的三个假设（工具都留在 `tools/ilp/`）：

| 假设 | 工具 | 结果 |
| --- | --- | --- |
| 同一根线上同一个值以两种延迟到达 | `share_check.py` | native 与全部布线器输出都是 0 |
| 源节点起始周期 / 循环门控 / 排空时刻不同 | `sched_check.py` | 有相关性，不能区分（drain −9 的解既有通过也有失败） |
| 发射器按“端口上是哪个节点”选 mux，同一拍同一个值出现在两个输入源上会选错 | `ambig_check.py` | 通过的解有 1–3 处，失败的解有 0–5 处，不能区分 |

剩下没有验证的嫌疑：仿真器按 `y`、`x` 顺序逐个 tile 求值，同拍多跳的结果可能
依赖求值顺序（`CGRATile.cpp:722` `passData` 递归转发）。

另一个实际问题是求解时间：加上这些约束后，array_add 全自由布线 8 线程 87 s
才出第一个可行解，求最优 150 s 不出解。冻结 + 局部修复（放开 ≤8 条边）是 21 s
以内。

### 16.6 全量矩阵：加约束前后（15 个 4×4 kernel × 7 种方法）

对照是上一轮矩阵（提交 `bd0dd1f`，每个求解器 20 s）。本轮每个求解器 30 s、
布线器 8 线程，其余相同（最多两次 II 尝试，`CP_SAT_SEED=0`、`SA_SEED=0`），
布线器与放置器都带上了本节的约束。时间上限放宽了，所以下面“变慢”的结论
是保守的。通过数：

| 方法 | 之前 | 之后 |
| --- | --- | --- |
| native（参考解回放） | 10/15 | 10/15 |
| PathFinder + PathFinder | 3/15 | 3/15 |
| PathFinder + MRRG | 1/15 | 1/15 |
| SA + PathFinder | 3/15 | 3/15 |
| SA + MRRG | 2/15 | 1/15 |
| CP-SAT + PathFinder | 1/15 | **4/15** |
| CP-SAT + MRRG | 2/15 | 2/15 |

读法：

1. 放置器一侧的约束有效。`CP-SAT + PathFinder` 新增 sum（86/1 → 87/0）、
   fir（hang → II=5 391/0）、gemm_w1（hang → II=5 783/0）。
2. 布线器一侧在 30 s 内没有收益。MRRG 三列里原来的 `INFEASIBLE` 几乎全部变成
   `UNKNOWN`（超时），原来给出错值的格子（sum 86/1、array_add 223/20）现在不出
   解；`SA + MRRG` 的 fir 从通过变成超时。也就是说约束把错解挡掉了，但模型变慢
   到 30 s 内找不到解。trmm（12 条边）16–23 s，是目前 30 s 内能解的上限。
3. 49 个节点以上（gemm、microspeech_4）带约束的 CP-SAT 放置 45 s 内不出解，
   之前能出（但 mapper 不接受）。
4. `PF+PF` 与 `SA+PF` 不经过我们的求解器，数值不变，可作为这一轮没有其它变动的
   对照。

结果文件：`runs/place_route_bal3/{summary,attempts}.csv`；对比脚本
`tools/pipe/compare_summaries.py <before.csv> <after.csv>`。

## 17. 发射器与启动规则：让 ILP 布线的解真的能跑（2026-12-02）

§16 的结论是"绝对调度必要但不充分"：平衡、每拍 ≤4 跳、简单路径都满足，换一条等延迟的路径仍然出错。
这一节找到了剩下的规则。它们都不在 `arch.json` 里，而在发射器 `printHyCUBEBinary` 和仿真器的
启动/收尾逻辑里。

### 17.1 先放宽时间：20 分钟上限（`runs/long20`）

30 s 上限下 MRRG 几乎全是 UNKNOWN，无法区分"无解"和"没算完"。`tools/pipe/long_solve.py`
把每次求解放到 1200 s、4 worker，`tools/ilp/progress.py` 记录每个 incumbent 的时间、目标值和下界。
机器同时被另一位用户的 24 个满载进程占用，CPU 份额只有 0.23–0.55，下面的墙钟时间都偏慢。

| 规模 | MRRG 首个可行解 | 20 分钟内 |
|---|---|---|
| 11–18 节点（trmm、sum） | 1–2 分钟 | 证明最优（71–160 s） |
| 20–21 节点（array_add、fir） | 2–5 分钟 | 自由并行搜索证明最优（849 s、909 s）；确定性搜索没收敛 |
| 22–34 节点 | 3–13 分钟 | 只有可行解，gap 47–99% |
| 49–62 节点（gemm、microspeech_4、microspeech_2） | 无 | 一个可行解都没有 |

CP-SAT 放置：≤22 节点 23–749 s 证明最优；24–62 节点 20 分钟内只有可行解（首解 27–150 s）。
gap 被目标函数里 1e6 级的惩罚项放大，只能粗看。

关键是仿真结果：48 行里 PASS 的只有 trmm、fir（两种放置）、sum（CP-SAT→MRRG）、
conv2（CP-SAT→A\*）、gemm_w1（PathFinder→MRRG）。**array_add 证明了最优仍然撞 SELECT 断言**，
所以问题不在求解时间，在模型。完整数据 `cgra_long_solve_20min.csv`（48 行）。

### 17.2 同 PE 边少写一步（`tools/sol/portpath.py`，`DP_STEP`）

sum 的 OPTIMAL 布线被"拒绝"并不是布线错：mapper 已经 `INJECT: placed 18 node(s), routed 22 edge(s)`，
随后发射器在找 `FU0.DP0.I2` 的来源时 `assert(false)`。那条边 `13>8` 是跨迭代的同 PE 边，
我们的折叠把它写成一个裸 sink；native 的 routeInfo 写的是两步 `FU0.DP0.T FU0.DP0.I2`。
只给这一条边补上 `FU0.DP0.T` → 87/0。给所有同 PE 边都补，10 个 PASS 的 native 结论不变。

现在同 PE 边的规范形是 `FU0.DP0.T` + sink 两步，`validate_collapse` 只允许"同槽整段 → 规范两步"，
`latency_audit` 的 self-test 相应更新。

### 17.3 发射器按节点身份推断配置位

发射器看不到路由。每个端口只记**最后一个**落在它上面的 DFG 节点和**一个** latency，
所有配置位都由"节点相等"推断：

| 配置位 | 判据 |
|---|---|
| `treg_we` | `TREG_RO.node == FU0.DP0_T.node` |
| `<dir>_reg_we` | `<R>_RO.node == <DIR>_I.node`（R = NR/ER/WR/SR） |
| `<dir>_reg_bypass` | `<DIR>_I.node == <DIR>_XBARI.node` 且 lat 相等；此时若 `<R>_RI` 上是同一节点则 `assert` |
| 输出 mux / 操作数 | 依次比 NORTH、EAST、WEST、SOUTH 的 `_XBARI`、`TREG_RI`、`FU0.DP0_T`，取第一个相等的；都不等则 `source not found` + `assert(false)` |

由此得到路由必须满足、而 MRRG 图本身不表达的规则。`tools/ilp/emit_rules.py` 逐条统计：

| 规则 | 含义 | 违反的后果 |
|---|---|---|
| U | 同一生产者在同一 (PE, 相位, 端口) 只能以一种延迟到达 | 一根线上叠了两个迭代 |
| H | 方向寄存器正在保持某生产者时，该方向输入口同相位不能也是它 | 寄存器被重写 |
| T | TREG 正在保持某生产者时，FU 输出同相位不能也是它 | TREG 被重写 |
| B | 值从 `<DIR>_I` 直通进 `<DIR>_XBARI` 时，该方向寄存器读侧不能挂着同一生产者 | 发射器断言 |
| xsrc | 同一生产者同一相位在一个 PE 的四个 `_XBARI` 上最多出现一次 | mux 选错来源，可能连成组合环 |

**15 个 native 映射对 U/H/T/B 全部 0 违反**。20 分钟长跑的 22 份 router 输出里 7 份违反，
并且与发射器自己打印的冲突一一对上（例：mac `pe=PE_MEM_X0_Y3-T2 dir=north node=12 in_lat=2 reg_lat=6`，
两份拷贝正好差一个 II）。

xsrc 是用逐边替换找到的（`tools/ilp/edge_swap.py`：同一放置下把 router 的每条边单独换进 native 再仿真）。
mac 的边 `10>11`，延迟和端点都与 native 相同：

```
0,1,2:EAST_XBARI -> NORTH_O -> 0,0,2:SOUTH_XBARI -> SOUTH_O -> 0,1,2:NORTH_XBARI -> FU0.DP0.I2
```

值在 (0,1) 同一拍出现在 EAST 和 NORTH 两个交叉开关输入上。发射器先比 NORTH，于是把 `NORTH_O`
接到 `NORTH_XBARI`，而 `NORTH_XBARI` 的值来自 (0,0)，(0,0) 的值又来自这个 `NORTH_O`：一个组合环，
值永远到不了，结果 165/2。只换这一条边进 native 就能复现这两个错值。

### 17.4 启动与收尾

静态调度没有握手，循环靠三个特殊节点驱动：`LOADB loopstart` 开门，`STOREB loopstart` 关门，
`STOREB loopend` 让仿真器停。§16 的平衡约束只确定了 `k(n)` 的相对值，对这三件事没有约束：

| 规则 | 含义 | native 的取值 | 违反的后果 |
|---|---|---|---|
| src | 没有数据输入的节点（常量、`LOADB loopstart`）`k` 全部相等 | 15 个 native 全是 0 | 消费者等的是源节点的"第 −1 次迭代"，首迭代错位 |
| gate | `1 <= T(STOREB loopstart) − T(LOADB loopstart) <= II−1` | 2（gemm_w1 是 3） | ≥II 时循环被进入两次，SELECT 两个操作数同时有效 → 断言 |
| drain | `T(数据 STORE) − T(STOREB loopend) <= 14` | 简单 kernel ≤10 | 仿真器在 loopend 落地后只再跑 20 拍，更晚的 STORE 不会发生 |

`tools/ilp/startup_check.py` 与 `sched_check.py` 给出这些量。两条旁证：

- native 里 gate ≥ II 的只有 microspeech_1（7，II=4）和 microspeech_4（9，II=8），
  恰好是 native 自己就撞 SELECT 断言的两个。
- array_add 的一份解 242/1，错的是 `C[19]`（最后一个元素没写）。它的 `T(STORE C)` 比 native 晚 16 拍。
  把仿真器的尾声从 20 拍改成 40 拍，同一份 bin 变成 243/0。

### 17.5 一条我们自己加错的约束：REG_HOLD

§16.2 加过一条"同一个 net 在同一物理寄存器上的寄存器弧 ≤ II−1"。当时只在 array_add 上做了
`MRRG_PIN_SOL` 自检。这次对 8 个 kernel 都做，结果 fir、conv2、mac、array_cond、gemm_w1 的
native 路由被模型判 INFEASIBLE，而且新规则全关也一样。逐个关旧约束，只有 `MRRG_BALANCE=0` 能恢复，
根因就是这一条：这 5 个 kernel 的 native 里都有一个值在同一寄存器里停满整个 II（4 步）。

所以提交 `38a55b9` 之后这 5 个 kernel 的 MRRG 结果，都是在排除了真解的模型上跑出来的。
现在 REG_HOLD 改为 `MRRG_REG_HOLD=1` 才启用。

教训与 §8 的两个 bug 相同：**每加一条约束，都要把全部参考解钉进模型自检一遍**。
现在 8 个 native 路由在"全部规则开"和"逐条关"下都是 OPTIMAL。

### 17.6 已否定的假设：注入帧缺绝对时刻

曾怀疑注入模式下节点的 latency 是相位而不是绝对时刻 `T(n)`，导致多扇出主干被盖上不一致的 latency。
给 pin 文件加第 5 列绝对 latency（`tools/pins/patch_pin_lat.py`，未合入）后，7 个 native 和 15 份长跑解，
两种写法的判定完全相同。假设不成立，C++ 改动已撤回。

**更正（2026-12-02）**：这只对带 `--port-path` 的 L2 解成立。对只给放置的 L1 注入，假设成立，见 §19.2；第 5 列已合入。

### 17.7 起始相位：仿真器的第一个周期从相位 II−1 开始

17.4 的 `src` 规则（"所有源节点的 k 相等"）是错的，两头都错。加上它以后，CP-SAT 放置 → MRRG 布线在
sum、array_add、conv2 上仍然撞 `CGRATile.cpp:184` 的 `!(I1isvalid && I2isvalid)`，而且三者都已证明最优。

**仿真器事实。** 相位 t 的节点在 `PC = (t+2) mod II`（取 1..II）执行，运行从 PC=1 开始，所以首次执行的顺序是
t = II−1, 0, 1, …, II−2。放在相位 II−1 的源节点比 `T = t + II·k` 所示早一整个周期启动。

**conv2 的逐周期证据**（CP-SAT 放置：`LOADB loopstart` 在 t3，`STOREB loopstart` 在 t1，它的常量在 t2）：

| kII | 发生了什么 |
| --- | --- |
| 1 | `LOADB loopstart` 读到 1（相位 3 最先执行） |
| 3 | `STOREB loopstart` 谓词已到，但数据操作数无效（常量在 kII=4 才首次发出），不执行 |
| 5 | `LOADB loopstart` **再次读到 1**，循环被进入第二次 |
| 7 | `STOREB loopstart` 才写入 0 |
| 9 | SELECT 的 I1（第二次进入）与 I2（回边）同时有效，断言 |

native conv2 的 `LOADB loopstart` 在 t0（kII=2 首发），`STOREB` 在 kII=4 就写入 0，循环只进一次。
8 个简单算子的 native 映射里 `LOADB loopstart` 全部在 `(0,2,t0)`。

**修正后的规则。** 令 `e(s) = −k(s) − [t(s) = II−1]` 为源节点 s 首次发射所在的迭代。任何源都不得晚于
`LOADB loopstart` 启动：

```
k(s) + [t(s) = II−1]  >=  k(L) + [t(L) = II−1]        对每个源节点 s
```

早启动无害（源节点没有输入，只是重复同一个值）。旧规则误拒了 fir 一份能通过的路由（常量早三个周期），
又放过了上面三个放置。

- 布线器：`tools/ilp/patch_start_phase.py`，`MRRG_SE_OFF=src` 可关；找不到 `LOADB loopstart` 时退回旧规则。
- 放置器：同一个补丁，`k(L) = 1`，每个源一个 `early` 布尔；`ILP_STARTUP=0` 可关。
- 检查器：`tools/ilp/realtime_check.py`，按上式算 `real gate = [T(S)+II·e(S)] − [T(L)+II·e(L)]`，
  不在 `[1, II−1]` 内报 `DOUBLE`。15 个 native 里只有 microspeech_1（7）和 microspeech_4（9）是 `DOUBLE`，
  正是 native 自己就断言的两个。trmm 只比对 5 个值，`DOUBLE` 也能通过，不能当证据。

### 17.8 结果：8 个简单算子，CP-SAT 放置 + MRRG 布线

`runs/se3`，每求解 900 s 上限、4 worker、`CP_SAT_SEED=0`，II 固定为 native 的 II=4。机器被他人占用，
CPU 份额 0.20–0.70，墙钟时间偏慢。

| 算子（节点） | CP-SAT 放置 | MRRG 布线 | 放置 + MRRG | 同一放置交给 A\* |
| --- | --- | --- | --- | --- |
| trmm（11） | 最优，35 s | 最优，47 s | 5/0 通过 | 5/0 通过 |
| sum（18） | 最优，455 s | 最优，244 s | 87/0 通过 | 86/1 |
| array_add（20） | 最优，98 s | 最优，153 s | 243/0 通过 | 223/20 |
| fir（21） | 最优，172 s | 最优，132 s | 391/0 通过 | 391/0 通过 |
| conv2（22） | 最优，174 s | 最优，151 s | 163/0 通过 | 153/10 |
| mac（22） | 最优，883 s | 最优，130 s | 167/0 通过 | 165/2 |
| array_cond（25） | 可行（差距 19.4%），900 s | 最优，621 s | 243/0 通过 | 223/20 |
| gemm_w1（26） | 最优，831 s | 最优，123 s | 783/0 通过 | mapper 拒绝 |

- 8 份解用 `tools/sol/evaluate.py` 独立重评，8/8 通过；`emit_rules` 0 份违规；全部平衡。
- 同一放置交给 mapper 的 A\* 只过 2/8，所以差别在布线器，不在放置。
- 加规则之前同一流程（`runs/se2`）是 4/8，20 分钟长跑（17.1）是 3/8。
- 这是单次运行的结果（一个种子，并行搜索不确定），没有做多种子重复。
- native 放置 → MRRG（`runs/se1`、`runs/se2`）：7 个在 900 s 内通过，array_cond 用了 2401 s 才出可行解并通过。

回归：`latency_audit --check --sim` 5/5；`scripts/eval.sh` 8 个算子 × L2/L0 = 16/16；
8 个 native 路由钉进模型后全部规则打开仍是 OPTIMAL。

### 17.9 与 CGRA-ME ILP 的对应，以及还差什么

| 我们的规则 | CGRA-ME `ILPMapper` 的对应约束 | 说明 |
| --- | --- | --- |
| 每个端口每拍一个生产者（`MRRG_CAP=1`） | RouteExclusivity | 相同 |
| `tree`：每生产者每节点至多一条入弧 | MuxExclusivity | 相同 |
| BALANCE：`regs = T(v) − T(u) − L(u) + nextiter·II` | LinePathBalance / CyclePathBalance | 相同的想法，我们用整数势 `k` 表达 |
| 放置：每节点一个槽、每槽一个节点、算子支持 | OpsMustBeMapped / FunctionUnitExclusivity / OpSupported | 相同 |
| 每拍最多 4 跳组合直通 | 无 | CGRA-ME 的 HyCUBE 模型每跳至少 1 拍（`LOWER_BOUND_NETWORK_LATENCY ≥ 1`） |
| `hold` / `thold` / `bypass` / `xsrc` | 无 | Morpher 发射器按"端口上的节点身份"推断配置位才需要 |
| `src` / `gate` / `drain` | 无 | Morpher 的 loopstart/loopend 哨兵协议才需要 |

CGRA-ME 是单体 ILP，放置和布线一起解；我们是两阶段，放置器看不到端口。目前靠放置器里的平衡和起始相位约束
让两阶段对得上，没有反馈回路（布线不可行时不会回头改放置）。

还差的：

- 求解时间是分钟级，26 节点以内 2–15 分钟；49 节点以上 20 分钟内布线无解。
- II 是照抄 native 的，没有验证 ILP 能否做到更小的 II，也没有从 MII 起搜索。
- hpcg、mults1、microspeech_1/2/4 的 native 映射自己就不通过，没有纳入。
- 规则是从 15 个 native 映射和失败样本里归纳的，不是从 RTL 推出来的；通过只说明对这 8 个算子够用。
## 18. 多种子重复与 II 下界

§17 的 8/8 只跑了一次（`CP_SAT_SEED=0`、4 线程并行搜索），II 也一直照抄 native 的 4。本节补两件事：换种子重复，以及 II 能不能更小。本节没有改任何代码，只有实验与数据。

### 18.1 多种子：48 行

8 个算子 × 3 个新种子（`CP_SAT_SEED` = 1、2、3）。每次先做 CP-SAT 放置，再把同一份放置分别交给 MRRG 和 mapper 的 A\*。两个求解器各 900 s 上限、4 线程、`interleave 0`，II 固定 4。逐行数据 `runs/ms1/multiseed.csv`，原始行 `runs/ms1/report.csv`。

| 算子 | CP-SAT 放置 + MRRG | 同一放置交给 A\* |
|---|---|---|
| trmm | 3/3 | 3/3 |
| sum | 3/3 | 0/3（每次 86/1） |
| array_add | 3/3 | 0/3（每次 223/20） |
| fir | 3/3 | 1/3（另两次 mapper 拒绝，`infeasible at II = 4 (no retry)`） |
| conv2 | 3/3 | 0/3（153/10、153/10、154/9） |
| mac | 3/3 | 0/3（每次 165/2） |
| array_cond | 3/3 | 0/3（每次 223/20） |
| gemm_w1 | 3/3 | 3/3 |
| 合计 | 24/24 | 12/24 |

求解状态：

- 布线 24 次里 23 次 OPTIMAL，1 次 FEASIBLE（array_cond 种子 1，跑满 900 s，gap 3.2%），该次仿真仍通过。
- 放置 24 次里 18 次 OPTIMAL，6 次 FEASIBLE：array_cond 三次（gap 16–19%）和 gemm_w1 三次（gap 约 5%）都跑满 900 s。

样本量是每个算子 3 个种子，加上 §17 的种子 0 共 4 次。这能排除"8/8 是某一次运气"，但不足以给出通过率的置信区间。

### 18.2 种子确实产生了不同的解

4 次运行（种子 0 取自 `runs/se3`，种子 1–3 取自 `runs/ms1`）按放置和路由分别去重：

| 算子 | 不同放置数 | 不同路由数 | 相对种子 0 被挪动的节点数（种子 1 / 2 / 3） |
|---|---|---|---|
| trmm | 3 | 4 | 3 / 3 / 3 |
| sum | 2 | 4 | 0 / 0 / 18 |
| array_add | 2 | 4 | 0 / 20 / 0 |
| fir | 4 | 4 | 21 / 17 / 21 |
| conv2 | 2 | 3 | 0 / 0 / 22 |
| mac | 2 | 4 | 0 / 0 / 22 |
| array_cond | 4 | 4 | 23 / 17 / 24 |
| gemm_w1 | 4 | 4 | 24 / 24 / 22 |

sum、array_add、conv2、mac 的 4 次运行里有 3 次放置相同，只有 1 次不同；路由除 conv2 外每次都不同。所以这 24 次不是同一个解的重复，但在这四个算子上放置侧的多样性有限。

### 18.3 II 下界

`runs/ms1/mii_table.csv` 列了 23 个有 `m0` 日志的算子（16 个 4×4，7 个 8×8）。mapper 自己打印的起始 II 是 `max(ResMinII, RecMinII)`，下表的"mapper 下界"就是它；"我们的下界"取 `rec_min_ii`、节点数/PE 数、访存节点数/PE_MEM 数三者最大。

| 算子 | 网格 | 节点 | mapper 下界 | 我们的下界 | native II | 余量（对 mapper 下界） |
|---|---|---|---|---|---|---|
| trmm | 4×4 | 11 | 4 | 4 | 4 | 0 |
| sum | 4×4 | 18 | 4 | 4 | 4 | 0 |
| array_add | 4×4 | 20 | 4 | 4 | 4 | 0 |
| fir | 4×4 | 21 | 4 | 4 | 4 | 0 |
| conv2 | 4×4 | 22 | 4 | 4 | 4 | 0 |
| mac | 4×4 | 22 | 4 | 4 | 4 | 0 |
| array_cond | 4×4 | 25 | 4 | 4 | 4 | 0 |
| gemm_w1 | 4×4 | 26 | 4 | 4 | 4 | 0 |
| hpcg、mults1、microspeech_1、mults2 | 4×4 | 24–34 | 4 | 4 | 4 | 0 |
| conv3、mac2、conv2d_2x2 | 8×8 | 28–39 | 4 | 4 | 4 | 0 |
| pb_2mm | 4×4 | 24 | 5 | 4 | 6 | +1 |
| microspeech_2 | 4×4 | 62 | 4 | 4 | 8 | +4 |
| gemm_w2 | 8×8 | 58 | 4 | 3 | 7 | +3 |
| conv2d_3x3 | 8×8 | 70 | 5 | 4 | 6 | +1 |
| gemm | 4×4 | 49 | 9 | 6 | 9 | 0 |
| microspeech_4 | 4×4 | 50 | 8 | 6 | 8 | 0 |
| gemm_w3 | 8×8 | 79 | 8 | 6 | 8 | 0 |
| microspeech_3 | 8×8 | 80 | 8 | 6 | 无 native 解 | — |

两点说明：

- 本节目标的 8 个算子，两种下界都是 4，native II 也是 4。它们没有 II 余量，"从最小 II 搜起"在这里就是 II = 4。
- 我们的 `rec_min_ii` 在 gemm、gemm_w3、microspeech_3、microspeech_4、pb_2mm 上比 mapper 的 RecMinII 小（6 对 9、6 对 8、4 对 5）。差异的原因没有查。在查清之前，这几个算子应以 mapper 的数为准，不能据我们的数说"还有余量"。

### 18.4 II=3：完整模型给出的是不可行证明

对 8 个算子把 II 钉在 3（`--ii 3 --max-ii 3`，其余默认，时间上限 600 s）：全部返回 INFEASIBLE，用时 3–6 s（`runs/ms_ii3/results.txt`）。这是求解器证明无解，不是超时。它与 mapper 的 RecMinII = 4 一致。

所以对这 8 个算子，ILP 能达到的最小 II 是 4，等于 native，也等于下界。

### 18.5 证明来自绝对时间约束

为了知道是哪条约束排除了 II=3，做了对照。所有对照都带 `ILP_STARTUP=0 --select-coloc off --hops 8`，只切换 `ILP_BALANCE`（每个节点的绝对迭代号 `T = 相位 + II·k`）：

| 算子 | II | `ILP_BALANCE=1` | `ILP_BALANCE=0` |
|---|---|---|---|
| trmm | 3 | INFEASIBLE | OPTIMAL，hops 5，58 s |
| array_add | 3 | INFEASIBLE | FEASIBLE，hops 15，跑满 300 s |
| trmm | 4 | OPTIMAL，hops 7，17 s | 未跑 |

另外六个算子只跑了 `ILP_BALANCE=0` 那一侧（240 s 上限，全部 FEASIBLE，hops 17–27），没有单独跑 `ILP_BALANCE=1` 且其余放松的那一格。

能确定的是：在 trmm 和 array_add 上，其他放松条件相同时，是否带绝对时间约束决定了 II=3 有没有解。关掉它，模型在模 II 的相位空间里能凑出一个 II=3 的放置，而递推下界说 II=3 不存在真实调度。这些 II=3 的放置没有拿去布线或仿真，"不可用"是由下界推出的，不是测出来的。

### 18.6 哪些算子值得做 II 搜索

对 mapper 下界还有余量的是 microspeech_2（+4）、gemm_w2（+3）、pb_2mm（+1）、conv2d_3x3（+1）。本轮都没有尝试：

- pb_2mm 只有 24 节点、4×4，规模在 ILP 能力之内，但它没有 trace，无法仿真验证。
- microspeech_2 是 4×4 但有 62 节点；§16 的记录是 49 节点以上布线 20 分钟无解。
- gemm_w2、conv2d_3x3 是 8×8，本工程的 8×8 回放链路本身还不通（§12）。

### 18.7 复现

```bash
# 多种子
bash runs/ms1/one.sh <kernel> <seed>

# II=3，完整模型
.venv/bin/python tools/ilp/ilp_mapper.py --dfg out/<k>/dfg.xml --arch out/<k>/arch.json \
    --ii 3 --max-ii 3 --hops 4 --time-limit 600 -o pins.txt

# 对照：只切换 ILP_BALANCE
ILP_BALANCE=0 ILP_STARTUP=0 .venv/bin/python tools/ilp/ilp_mapper.py --dfg out/<k>/dfg.xml \
    --arch out/<k>/arch.json --ii 3 --max-ii 3 --hops 8 --select-coloc off --time-limit 300 -o pins.txt
```

### 18.8 结论

1. 换 3 个种子后，CP-SAT 放置 + MRRG 布线在 8 个算子上 24/24 通过；同一批放置交给 A\* 是 12/24。
2. 这 8 个算子的 II 下界是 4，ILP 达到 4，与 native 相同；II=3 在完整模型下几秒内被证明不可行。
3. 这个证明依赖绝对时间约束（在 trmm、array_add 上做了对照）。
4. 有 II 余量的算子本轮没有做；其中 pb_2mm 规模够小但缺 trace。
5. 两个下界函数在 5 个算子上不一致，原因未查。


## 19. 注入模式的 A\*：绝对时刻进 pin 格式，可选的端口占用检查（2026-12-02）

### 19.1 PathFinder / SA 放置 + MRRG 布线（`runs/pm1`）

8 个算子，PathFinder 放置种子 0/1、SA 放置种子 0，每次求解上限 900 s（array_cond 2700 s），
8 个作业并行、每个 4 线程，机器过载（求解器 CPU 占比 0.18–0.70）。

| 放置 | 交 MRRG 通过 | 同一放置交注入 A\*（只给相位） |
|---|---|---|
| PathFinder（16 次） | 15 | 4（trmm、sum） |
| SA（8 次） | 7 | 2（trmm、sum） |

- 未通过的两次：array_add PathFinder 种子 0（900 s 的未收敛可行解被 mapper 拒绝；种子 1 证最优后通过）；
  mac 的 SA 放置（II=5）900 s 无解。SA 自己的原生结果在该放置上是 167/0，所以这是超时，不是不可布。
- SA 放置在 7/8 算子上与 PathFinder 放置逐点相同（三个种子都一样），只有 mac 不同。SA 行基本不是独立数据。
- 24 次布线里 10 次证最优，其余跑满时限。

### 19.2 native 与"注入 A\*"为什么不同

注入模式（`--pins_mode 6`）把节点的 latency 记成相位 `t`，A\* 逐边取最早可达的 `destLat`。
`tools/ilp/inject_vs_native.py` 在同一份 native 放置上逐边对比：每个算子有 2–4 条边的延迟与 native 差整数个 II，
`balance_check` 对 7/8 的注入链报不平衡。给 pin 加上绝对时刻后，8 个算子所有边的延迟都与 native 相同。

§17.6 的结论要收窄：那次验证的是带 `--port-path` 的 L2 解，路径已显式给出，所以两种写法无差别。
对只给放置的 L1 注入，缺绝对时刻是错值的主因。

### 19.3 合入的改动

- pin 文件可选第 5 列：`node x y t [lat]`，要求 `lat % II == t`（`tools/pins/patch_pin_lat.py`，mapper 侧）。
- `cgra-solution/1` 的 placement 条目可选 `lat`；`validate()` 检查同余，L0 不允许带 `lat`。
- `adapt.from_baseline` 用 `attach_lat()`（`balance_check.potentials`）从路由反推 `lat`；
  `ilp_mapper.py` 直接写出 `t + II·k`；`adapt.to_pins_text` 在所有节点都有 `lat` 时写第 5 列，`PIN_LAT=0` 关闭。
- `--inject_busy {0,1,2}`（`tools/pins/patch_inject_busy.py`，默认 0）：注入 A\* 展开时跳过已被别的生产者占用的端口，
  1 = 同一绝对周期，2 = 同一相位。只在注入布线时生效，原生搜索不受影响。`evaluate.py` 读环境变量 `INJECT_BUSY`。

### 19.4 对比（`tools/ilp/inject_matrix.py`，`runs/inject_matrix/report.csv`）

放置固定，丢掉路由，让注入 A\* 重布。PathFinder 放置 8 份，CP-SAT 放置 23 份（`runs/se3`、`runs/ms1` 去重后）。

| 放置 | pin | busy=0 | busy=1 | busy=2 |
|---|---|---|---|---|
| PathFinder | 相位 | 2/8 | 2/8 | 2/8 |
| PathFinder | 绝对时刻 | 7/8 | 7/8 | 6/8 |
| CP-SAT | 相位 | 8/23 | 8/23 | 8/23 |
| CP-SAT | 绝对时刻 | 14/23 | 14/23 | 15/23 |

- 绝对时刻是主要因素；占用检查的净效果接近零。
- 占用检查有得有失：conv2（PathFinder 放置）busy=1 时从被拒变为通过；gemm_w1（PathFinder 放置）busy=1/2 时从通过变为被拒。
  检查是贪心的，没有拆线重布，先布的边会堵住后布的边。
- 给绝对时刻后 fir、gemm_w1 的 CP-SAT 放置反而全部失败（0/4，相位 pin 时是 2/4、3/4）。
  失败的边是 `fir 9>8`、`gemm_w1 12>11`，两者都需要 7 个周期的延迟（MRRG 用 5 个寄存器步）。A\* 为什么布不出这种边没有查清。
- 同样的放置交 MRRG 是 24/24（§18.1）。

### 19.5 没做的

- 没有给注入 A\* 加拆线重布，所以 busy 开关不等于原生流程的协商。
- §19.4 没有重复种子；CP-SAT 放置来自旧运行，不是用新代码重新求的。
- `fir 9>8` 类长延迟边 A\* 失败的原因未查。
