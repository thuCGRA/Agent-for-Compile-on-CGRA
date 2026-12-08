# evo3 results — run 1 (2026-12-08)

Experiment `cgra_mapper_evo3_pathfinder_20261208_075425_1f91`: 4 islands, 4 workers,
6 iterations, 24 programs, 21 minutes, `CP_SAT_THREADS=1`, `CONC=1`, fit split only.
The holdout was not touched (protocol §7).

## The table

| score | program | kernels routed | gate | t_prog | parent |
|---|---|---|---|---|---|
| **0.4080** | `6_1_1_202612080814` | 13 | 13 | 121.1 s | `init_island_0` |
| 0.4073 | `init_3_island_3` (seed) | 13 | 13 | 130.2 s | — |
| 0.4063 | `init_2_island_2` (seed) | 13 | 13 | 130.2 s | — |
| 0.4057 | `init_island_0` (seed) | 13 | 13 | 132.2 s | — |
| 0.4045 | `init_1_island_1` (seed) | 13 | 13 | 132.0 s | — |
| 0.3880 | `1_0_1_202612080803` | 12 | 12 | 132.3 s | `init_island_0` |
| 0.0538 | `2_1_1_202612080803` | 2 | 2 | 21.7 s | `init_1_island_1` |
| 0.0000 | `3_2_1`, `4_3_1`, `5_0_1` | 0 | 0 | 0.0–0.04 s | seeds |

Best gain: **+0.0007**, which is inside the run-to-run spread of the seeds
themselves (0.4045–0.4073). Nothing was learned. The best mutant is a rewrite of
`seed_pf_native` that still asks PathFinder and replays it, in 121 s instead of
130 s; the 9 s is the fluctuation, not a strategy.

Every program that scored above 0.05 kept the mapper consultation (`t_prog`
≈ 120–132 s). Every program that dropped it — the four at 0.000 and 0.054 —
routed 0 or 2 kernels.

## Why there was no gradient

**1. A static placement is almost never routable, so the feasible set is a point
set, not a region.** In evo2 and again here, a placement not produced by
PathFinder is refused at `stage=route` on nearly every kernel: the four static
mutants routed 0, 0, 0 and 2 of 14. Meanwhile replaying PathFinder's *own*
placement through the same mode succeeds on all 22 kernels in 0.06–3 s. So on
this backend "routable" is very nearly "is exactly what PathFinder would have
chosen", and there is no neighbourhood to hill-climb: a one-node change anywhere
takes you off the feasible set, which is why every mutation in the run lost
between 1 and 14 kernels.

That is not a property of the search, it is a property of the interface: mode 7
demands all 14×n phases agree with the router's own estimate, and any placement
that does not is refused *whole*, with no credit for the part that was right.

**2. The II axis is closed.** `bound` is `ResMin`, which ignores routing. Asked
directly for the bound, PathFinder fails: `gemm_w1 -i 4` → "Map Success with
II = 5" after failing 4 for 28 s, `microspeech_1 -i 4` → "route estimation
failed" repeatedly. So the reference IIs are already at the practical optimum,
and `ii_term` can never move. The only axis in the score is time, and time is
dominated by the consultation that buys the routing.

**3. `mac2` sits above the budget.** PathFinder-native on `mac2` costs 45 s+ in
the form the harness invokes it, so every consulting policy times out there and
the ceiling is 13/14 for anything that asks.

Together: the score rewards asking PathFinder (0.41) over placing yourself
(0.00–0.05), and evolution found exactly that, in six iterations, confirming the
seeds it started from. A negative result, and a clean one.

## What this does *not* say

It does not say a learned placement cannot work on CGRA — it says this interface
cannot measure it. The gate is all-or-nothing per kernel and the router's
agreement is all-or-nothing per node, so the signal available to a search is
"14 fine / 13 fine / 12 fine / 0", which is not a gradient.

## The change that would give it one

Allow a policy to pin *some* nodes and leave the rest to PathFinder
(`--pins_mode 2`: restrict where a pin exists, do not restrict where it does
not). Then:

* a policy can express a real, checkable claim — "the two memory ops of bank 1 go
  to `(0,2)` and `(0,3)`" — and be credited for it even if it does not solve the
  other 20 nodes;
* the kernel still routes, because PathFinder finishes the job, so the gate stops
  being binary;
* the contribution is still isolated, because the baseline is PathFinder with the
  same freedom;
* and the search gets a per-kernel signal that moves when a policy gets *closer*
  — routes with fewer bounced pins, or at a smaller II, or faster.

It is ~20 lines in `PinnedMapper::restrictDestinations` and a new mode number,
plus a protocol amendment because it changes the interface a policy is judged
under. That is the next run, not this one.
## Run 2 — partial pins, coverage as the objective (2026-12-08 09:56)

`cgra_mapper_evo3_pathfinder_20261208_095602_f4e4`: 4 islands, 4 workers, 6
iterations, 24 programs, ~4 minutes of search, fit split (13 kernels after three
were excluded for backend reasons, see `split.UNAVAILABLE`).

The ladder exists now. Every score below is reproducible from the per-kernel
table, and the four seeds span it:

| score | program | coverage | honoured/nodes | gate |
|---|---|---|---|---|
| **0.8347** | `init_3_island_3` (seed: ask PathFinder) | 0.9185 | 293/319 | 12/13 |
| 0.8346 | `init_2_island_2` (seed: ask + probe) | 0.9185 | 293/319 | 12/13 |
| 0.5874 | `init_1_island_1` (seed: chain geometry) | 0.7022 | 224/319 | 10/13 |
| 0.2642 | `2_1_1_202612080957` (mutant) | 0.2508 | 80/319 | 10/13 |
| 0.2289 | `3_2_1_202612080957` (mutant) | 0.2132 | 68/319 | 12/13 |
| 0.1358 | `init_island_0` (seed: memory nodes only) | 0.1191 | 38/319 | 10/13 |
| 0.0000 | four mutants | 0 | 0 | 0 |

No mutant beat the best seed, and none came close to the chain seed's 0.5874.

**What the mutants did.** Two produced a weak static geometry (25% and 21%
coverage). Four returned *no pins at all* for any kernel, which the harness now
records as `policy pinned no node` rather than scoring it as a silent zero. None
kept the mapper consultation that makes the top seeds score, and so none could
hold the kernels they could not place.

**What this says.** The measurement problem is solved — a policy is now credited
per node, the seed scores are 0.14 / 0.59 / 0.83 / 0.83 instead of 14/13/12/0, and
a change that moves a placement closer to the mapper's own shows up as a number.
What is *not* solved is the search: six iterations of one mutation per island is
not enough to climb from "memory nodes only" to "the mapper's own placement", and
the model's edits reliably strip the consultation that gets it there.

The ceiling is also visible: even PathFinder's own answer, pinned back and routed
by itself, honours 293 of 319 nodes (mac2 asserts under strict replay), so
coverage 1.0 is not attainable on this backend. The reachable band is roughly
0.14 to 0.92.

**Next, if the track continues.** Two changes with evidence behind them:

1. **A hybrid seed.** Consult PathFinder only for the kernels whose native II is
   above the bound (gemm_w1, microspeech_1, mac2 — the three where a static
   geometry failed outright) and place the other ten statically. That is a policy
   the score can reward and a mutant can improve on, and it is the shape the
   mutants keep failing to find on their own.
2. **More iterations, not more islands.** Each rollout costs ~100 s and the four
   islands are exploring the same "drop the consultation" failure mode; 12
   iterations on two islands buys twice the lineage for the same wall clock.

What should not be repeated: raising the iteration count while the seed set is
unchanged. Run 1 and run 2 both spent their budget rediscovering that the model,
left alone, writes a simpler policy than the seed it started from.