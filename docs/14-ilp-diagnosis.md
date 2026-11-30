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
