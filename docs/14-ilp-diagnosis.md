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
