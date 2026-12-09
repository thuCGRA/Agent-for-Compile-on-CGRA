# evo3 protocol — placement evolution on a fixed PathFinder backend

Written before the first run and not edited afterwards.  Anything that changed
later belongs in a new section with a date, so a reader can tell what was
decided in advance from what was decided after seeing the numbers.

## 1. What is being asked

Given a DFG and an ADL, produce the `(x, y, t)` of every node so that

* PathFinder routes it at an II no worse than its own, and
* `hycube_simulator` reports zero mismatches,

in less wall time than PathFinder's own placement takes, and ideally at a
smaller II.

Only the placement policy is evolved.  The router is PathFinder, the judge is
the simulator, and neither is a variable: this track exists to measure whether a
learned policy can replace the *heuristic* half of the compiler while leaving the
*search* half intact.  A second track (MRRG as the router, for quality rather
than speed) is deliberately out of scope here; mixing the two would make every
number incomparable.

## 2. Why the backend cannot be swapped

evo2 pinned `(x, y, t)` and let `--pins_mode 7` route edge by edge with no global
repair, which produced false negatives: `fir` was refused by that pipeline but is
391/0 PASS when the same placement is routed by MRRG.  So evo2's failure rate
measured the quality of the *pair*, not of the placement.

evo3 keeps mode 7 but compares only against PathFinder's own placement on the
same kernels, so the paired comparison isolates what the policy contributes.  A
placement that PathFinder refuses is still a failure here — but it is a
*relative* failure, and the reference point moves with the backend instead of
being an artifact of the harness.

## 3. Frozen

| item | value |
|---|---|
| placement backend | PathFinder only; mode 7 for pinned, mode 0 to consult it |
| router | PathFinder's bidirectional router; no MRRG, no CP-SAT routing, no hybrids |
| judge | `hycube_simulator`, traces at NTR=40 |
| fit / holdout | the evo2 partition, unchanged |
| II reference | PathFinder-native at `-i 0`, median of 3 runs |
| time reference | same run, wall clock of the mapper process |
| CP-SAT threads | `CP_SAT_THREADS=1`, `CP_SAT_INTERLEAVE=0` |
| hash seed | `PYTHONHASHSEED=0` |
| placement budget | 60 s per kernel (fit), 120 s (holdout) |
| mapper / sim caps | 120 s each |
| cache key | program sha + kernel + II + NTR + `version.stamp()` |

`version.stamp()` mixes in the sha of the mapper, the simulator, `ilp_mapper.py`
and the whole evo3 tree, so a rebuilt binary or an edited helper invalidates every
verdict rather than silently inheriting one.

## 4. Gate and score

Per kernel:

```
gate      : routed AND mismatches == 0 AND matches > 0 AND ii <= ii_ref
ii_term   : 1.0 if ii < ii_ref else 0.5
time_term : 2 * t_ref / (t_ref + t_prog)          in (0, 2]
value     : 0.5 * ii_term + 0.5 * time_term        if gate, else 0.0
```

`combined_score` is the mean over the 14 fit kernels; `validity` is the fraction
that cleared the gate.  `t_prog` is the wall time of the candidate program
*including* any mapper call it makes, measured in the same run, so trading time
for quality is visible instead of free.

Anchors:

| score | meaning |
|---|---|
| 0.000 | nothing routes, or routes wrong |
| 0.500 | same II, twice the time of PathFinder |
| 0.750 | same II, same time (the baseline itself) |
| 1.000 | same II, a third of the time |
| 1.250 | same II, negligible time |
| 1.000+ | one II better at baseline speed, or better |

`time_term` saturates: it cannot pay more than 2.0, so a policy that is
infinitely fast caps at 1.25 per kernel.  II is the only axis that can push a
kernel value above 1.25, and it is only available where `ii_ref > bound`.

## 5. Reference table (measured, not assumed)

PathFinder-native, median of 3, `evo3/reference.json`:

| kernel | split | nodes | bound | ii_ref | t_ref |
|---|---|---|---|---|---|
| trmm | fit | 11 | 4 | 4 | 0.45 s |
| sum | fit | 18 | 4 | 4 | 1.38 s |
| array_add | fit | 20 | 4 | 4 | 2.37 s |
| fir | fit | 21 | 4 | 4 | 2.82 s |
| conv2 | fit | 22 | 4 | 4 | 1.31 s |
| mac | fit | 22 | 4 | 4 | 2.17 s |
| hpcg | fit | 24 | 4 | 4 | 2.82 s |
| array_cond | fit | 25 | 4 | 4 | 4.44 s |
| conv3 | fit | 28 | 4 | 4 | 3.46 s |
| mults2 | fit | 34 | 4 | 4 | 4.77 s |
| conv2d_2x2 | fit | 39 | 4 | 4 | 6.80 s |
| gemm_w1 | fit | 26 | 4 | **5** | 31.08 s |
| microspeech_1 | fit | 26 | 4 | **6** | 21.28 s |
| mac2 | fit | 37 | 4 | **5** | 636.02 s |
| mults1 | holdout | 36 | 6 | 6 | 367.91 s |
| conv2d_3x3 | holdout | 70 | 5 | **6** | 24.22 s |
| gemm | holdout | 49 | 9 | 9 | 45.41 s |
| microspeech_2 | holdout | 62 | 7 | **9** | 245.70 s |
| microspeech_3 | holdout | 80 | 8 | 8 | 19.74 s |
| microspeech_4 | holdout | 50 | 8 | 8 | 41.40 s |
| gemm_w2 | holdout | 58 | 7 | 7 | 52.80 s |
| gemm_w3 | holdout | 79 | 8 | **9** | 120.65 s |

Replaying PathFinder's own pins through mode 7 succeeds on all 22 kernels and
takes 0.06–2.98 s, versus 0.45–636 s for its own search.  So the reference
placement is *self-consistent*: the mapper never refuses its own answer.  That is
the headroom this track measures.

Three fit kernels have an II margin (`gemm_w1`, `microspeech_1`, `mac2`); the
other eleven sit at their bound.  The realistic win is therefore speed first, II
where available — a policy claiming II=3 everywhere is claiming something the
bound forbids.

## 6. Seeds (each island starts from one)

| seed | idea | 3-kernel anchor |
|---|---|---|
| `seed_pf_native` | ask PathFinder, replay it | 0.7167 |
| `seed_verify` | propose geometry, probe once, fall back | 0.7115 |
| `seed_chain` | children next to parents; phase from hop count | 0.7054 |
| `seed_column_t` | column = phase, row = slot within the phase | 0.7157 |

All four fall back to the backend when their proposal is refused, so no island
starts at zero and the only thing left to earn is whether the geometry is
accepted *without* the fallback.  `seed_cpsat_spatial` exists but is not seeded:
at a budget small enough to be worth its time, CP-SAT found nothing on the three
probe kernels, and a 10 s solver call per kernel costs more than it can recover.

## 7. Decision rules, fixed in advance

* A run is reported by its fit score.  The holdout is evaluated **once**, on the
  single best program of the run, and reported as one line.
* A difference of less than 0.02 in `combined_score` is not a result; the
  reference table itself moves by more than that between days on a shared box.
* Any program scoring above the best seed is audited: run two kernels twice,
  compare the pins md5, and re-run with `--no-cache`.  Non-identical verdicts
  disqualify the run, not just the program.
* Timing is measured on the same box under the same load; the run records the
  load in `metrics`.  A policy that wins only by being measured on an idle box
  is not a win.
* A program that names a kernel, or ships a table of placements, is rejected by
  audit even if it scores well.

## 8. Threats this protocol does not remove

1. **Reference times are noisy on a shared machine.** `mac2` took 636 s once;
   part of that is PathFinder's II search, part is other people's jobs.  The
   score uses a ratio, which damps but does not remove it.
2. **A policy may learn the backend's quirks rather than placement.** The probe
   seed shows that one mapper call is a cheap oracle; a policy that probes
   repeatedly is not cheating but is buying answers, and its cost is charged.
3. **14 kernels is a small sample.** A 0.02 difference is inside the noise; the
   holdout exists precisely so we do not tune to it.
4. **PathFinder's timing depends on build flags.** `-O2`, Debug asserts and the
   conda GCC 7.5 toolchain are frozen in `toolchain/`, and `version.stamp()`
   includes the binary hash, but a rebuild from a different directory yields a
   different hash and a fresh cache.
---

## 9. Amendment, 2026-12-08: the time axis no longer uses PathFinder's runtime

Recorded after seeing the first numbers, and before the first evolution run.

**What went wrong.** §4 scored time as `2 * t_ref / (t_ref + t_prog)` with `t_ref`
measured from PathFinder-native. That assumes `t_ref` is a property of the
kernel. It is not. With the flags this pipeline uses, the mapper writes its
artefacts next to the `-d` argument and reads them back on the next invocation,
so the same kernel, the same binary and the same inputs cost:

| invocation | II | lat | elapsed |
|---|---|---|---|
| absolute `-d`, artefacts already present in that directory | 5 | 15 | 9.4 s |
| absolute `-d`, clean directory | 5 | 16 | 16.0 s |
| relative `-d dfg.xml` in a fresh temp dir | 5 | 13 | 635.7 s |
| the same, repeated | 5 | 13 | 634.8 s |

Deterministic per directory, an order of magnitude apart between directories,
and the routes differ (`lat` 13 vs 15 vs 16), so this is not measurement noise —
it is the tool's behaviour depending on the state of its output directory. The
reference table in §5 was produced under four-way parallelism in a temp-dir form,
which is why `mac2` reads 636 s there while the same kernel completes in 9–16 s
elsewhere. A score divided by that number measures the filesystem.

**What changed.** `time_term = TAU / (TAU + t_prog)` with `TAU = 2.0 s`, an
absolute stopwatch, and PathFinder's runtime is reported beside the score rather
than inside it. `ii_ref` is unchanged: II is stable across directories and runs.

New landmarks (fit split, per kernel):

| t_prog | same II | one II better |
|---|---|---|
| 0.05 s | 0.738 | 0.955 |
| 0.20 s | 0.705 | 0.921 |
| 1.0 s | 0.583 | 0.800 |
| 16 s | 0.306 | 0.522 |

**Measured seed anchors under the new scale** (fit, all 14 kernels):

| seed | combined | validity | note |
|---|---|---|---|
| `seed_pf_native` | 0.4094 | 0.929 | 126 s of mapper calls; `mac2` times out at 45 s |
| `seed_verify` | 0.4099 | 0.929 | same, plus one rejected probe per kernel |
| `seed_column_t` | 0.4063 | 0.929 | same |

So the seeds now sit at 0.41, and the 0.70–0.74 band belongs to a *static* policy
that gets phases right. That gap is the thing the run has to close, and it is a
much sharper question than the old scale asked.

**Unchanged.** Gate, split, II reference, NTR, cache key, 45 s placement budget
(lowered from 60 s so a rejected consultation is bounded), decision rules, and
the rule that the holdout is evaluated once.

**One consequence worth stating plainly.** Consulting the backend is now
expensive by construction: the placement budget is 45 s, and `gemm_w1`,
`microspeech_1` and `mac2` each burn tens of seconds if a policy calls
PathFinder there. Any policy that calls it on all 14 kernels scores ~0.41
regardless of quality. That is intended — the track is about placing well, not
about asking well — but it does mean a run that merely learns "stop consulting
the backend" and nothing else will show a large score rise for a weak reason. The
report must separate those two effects: the per-kernel table shows which kernels
route, so a score rise with no new routed kernel is not a placement result.
## 10. Amendment: partial pins, and coverage as the objective

**What changed and why.** Run 1 (`RESULTS.md`) produced +0.0007 over six
iterations. The cause was the interface, not the search: with every node pinned
(`--pins_mode 7`) a placement is either exactly routable or worth nothing, so the
per-kernel signal was 14 / 13 / 12 / 0 and carried no gradient. Three measurements
settled it:

* A static geometry that is not PathFinder's own is refused on nearly every
  kernel, while PathFinder's own placement replayed is accepted on 22 of 22.
* The bound II is `ResMin`, which ignores routing: `gemm_w1 -i 4` fails and then
  succeeds at 5; `microspeech_1 -i 4` never routes. The II axis is closed.
* Partial pinning behaves usefully. With `-m 3 --pins_mode 2` the mapper restricts
  the nodes named, finishes the rest, and drops pins it cannot honour: six memory
  pins on mac give three honoured and the kernel still routes at II=4, while a
  chain geometry gets 9 of 11 on trmm and 17 of 20 on array_add.

**The interface a policy is judged under from this amendment on.**

* Backend: this repository's `out/cgra_xml_mapper`, `-m 3 --pins_mode 2
  --report`. No other router (unchanged rule, different binary: the earlier
  `runs/casefix/bin_split` had no `--report` and a different `--pins_mode`
  dialect, so its verdicts are not comparable with these).
* A policy returns `{node: (x, y, t)}` with `t = -1` for "any cycle". Any subset
  is legal, including the empty set, which scores 0.
* A pin is honoured when the final placement has that node at (x, y), and at cycle
  t when one was named. It is computed from the reported placement, never from the
  mapper's `pins_applied` counter, which counts at restrict time and does not
  survive backtracking.
* A pinned run does not escalate II (by design: a pin was computed for one II), so
  a policy that names an II the mapper cannot reach at those pins fails the gate.

**The score.**

    gate := routed at the requested ii AND ii <= ii_ref AND mismatches == 0
            AND at least one pin was honoured
    cov  := honoured / n_nodes            (all nodes, not the pinned ones)
    v_k  := 0.85 * cov + 0.15 * TAU/(TAU + t_prog),   TAU = 2 s

Coverage is over all nodes on purpose: measured over the pinned ones, naming a
single easy node would score 1.0. The ordering the weights produce:

| policy | cov | seconds | value |
|---|---|---|---|
| pins nothing | 0 | - | 0.00 |
| one node of 22 | 0.05 | 0.02 | 0.19 |
| memory nodes only | 0.14 | 0.02 | 0.27 |
| chain geometry, array_add | 0.85 | 0.02 | 0.87 |
| PathFinder's answer repinned | 1.00 | 120 | 0.85 |
| owns the whole placement | 1.00 | 0.02 | 1.00 |

The last pair is the point of the weighting: owning the placement beats buying it,
but only just, so buying it stays worthwhile while a policy has nothing better.
`t_prog` includes everything the policy itself spends, so solver time cannot be
purchased.

**What does not change.** The fit/holdout split, `NTR = 40`, the single holdout
evaluation, the forbidden-router rule, the freedom of a policy's internals, and
the requirement that the fit row appears next to the seed rows.
## 11. Amendment, 2026-12-08: Pure static placement evolution (Route 1 / Run 4)

Recorded after Run 3 (`RESULTS.md`) and before Run 4.

**Why.** Run 3 showed that under `W_COVER=0.85, W_TIME=0.15, TAU=2.0 s`,
consulting PathFinder inside `place()` costs only 0.4–5.0 s on 12 of 13 fit
kernels (earning 0.87–0.96 per kernel), whereas a zero-time static placement at
82% coverage scores 0.823. Every winning lineage in Run 3 (`3_0_1`, `7_0_1`,
`12_1_1`) therefore rationally converged toward full PathFinder consultation
(`0.9023` fit, `0.5713` holdout, 4/6 gate).

**What changed for Run 4.**
* `harness.FORBIDDEN` now rejects `call_mapper`, `subprocess`, `cgra_xml_mapper`,
  `ilp_mapper`, `os.spawn`, `os.exec`, and `map_and_sim`. Candidates must be
  pure-Python static placement policies (zero router/solver consultation).
* `_lib.parse_dfg` is fixed to populate `var` from `<BasePointerName>` (which
  was previously always `None`), along with `alap`, `nextiter_outs`, and
  `rec_parents`.
* `harness.py` now includes a hash of `version.stamp()` in the `place_` cache
  key so helper changes always invalidate stale placement caches.
* Four strictly static seeds are provided across 2 islands × 15 iterations:
  `seed_static_balanced` (0.8458, 12/13), `seed_static_sa` (0.7751, 11/13),
  `seed_pin_chain` (0.6244, 9/13), and `seed_pin_mem` (0.3064, 12/13).

**Unchanged.** `scoring.py` (`0.85 * cov + 0.15 * 2/(2 + t_prog + map_s)`),
`split.py` (13 fit / 6 holdout), `runner.py` (`-m 3 --pins_mode 2`), `NTR = 40`,
and §7 audit and single-holdout rules.

## 12. Amendment (Run 5 — stratified split v2 & syntax-retry gate)

Run 4 proved pure-static evolution works on `FIT_V1` (12/13, 0.8559) while
exposing a structural size/II distribution shift between `FIT_V1` (11–39 nodes,
II ∈ {4, 5}) and `HOLDOUT_V1` (36–80 nodes, II ∈ {6, 8, 9}).  Under `evo3.v2`:

* **Stratified split (`evo3/split.py`, `SPLIT_VERSION = "stratified_v2"`)**:
  the 19 available kernels are stratified across all four `(II, n_nodes)`
  regimes while keeping the exact 13 fit / 6 holdout ratio:
  - `FIT` (13): `trmm`, `sum`, `array_add`, `fir`, `conv2`, `mac`, `hpcg`,
    `gemm_w1`, `microspeech_1`, `mac2`, `mults1`, `microspeech_4`, `gemm`
    (11–50 nodes, II ∈ {4, 5, 6, 8, 9}).
  - `HOLDOUT` (6): `array_cond`, `conv3`, `conv2d_2x2`, `conv2d_3x3`,
    `gemm_w2`, `microspeech_3` (25–80 nodes, II ∈ {4, 6, 8, 9}).
  `FIT_V1` and `HOLDOUT_V1` remain in `evo3/split.py` for traceability.
  `HOLDOUT` is never evaluated until the single §7 audit run on the winning
  Run 5 candidate.
* **Docstring-safe forbidden check (`evo3/harness.py`)**: comments and
  module/class/function docstrings are stripped before scanning `FORBIDDEN` so
  prose like `"no subprocess calls"` does not falsely reject a clean candidate
  (all executable code and runtime string literals remain scanned).
* **Stable version stamp (`evo3/version.py`)**: `SCHEMA` bumped to `"evo3.v2"`
  and `famou_data/` excluded from `_sha_tree(paths.HERE)` so archiving mutants
  no longer invalidates the evaluation cache between iterations.
* **Generation syntax gate (`famou-v2/famou/modules/generate/base.py`)**:
  extracted Python code is verified with `compile()` in `post_process()`; a
  truncated/malformed LLM response raises `RuntimeError` so `famou`'s built-in
  3x retry handles it without burning an evolution iteration.

## 13. Amendment, 2026-12-09: Upstream Morpher fixes (patches 0003 & 0004) and `multi_agent` block wrapper fix

Recorded after Run 5 audit exposed two upstream Morpher bugs and one `famou-v2`
generation wrapper bug, and before Run 6.

**What went wrong in Run 5.**
* `conv2d_3x3` failed simulation with 24/3162 mismatched bytes on `4_1_1` despite
  a valid schedule (`lat=35, II=6`):
  1. `PathFinderMapper::printHyCUBEBinary` emitted `JUMPL` starting at `PC=1`
     (which executes MRRG phase `t_op = II-1` first because `InsFArr[t+1]`
     executes `prev_t = (t-1) mod II`), firing `LOADB loopstart` (`t=5`) ahead
     of `OLOAD` (`t=3`) on cold start (12 bytes lost across 6 traces).
  2. `hycube_simulator` hardcoded a 20-cycle epilogue after `loopend`,
     truncating the final `STORE` (`lat=35`) when `lat(STORE) - lat(loopend) = 24 > 20`
     (12 bytes lost across 6 traces).
* `microspeech_1` aborted with `SIGABRT` at `PathFinderMapper.cpp:4804`
  (`SR_RI->getNode() != SOUTH_XBARI->getNode()`) when a multi-iteration live
  value (`latDiff >= II`) simultaneously held a register (`SR_RI`) and bypassed
  (`SOUTH_I -> SOUTH_XBARI`) in the same `(PE, t)`: the register write-enable
  checks (`TREG`/`NR`/`ER`/`WR`/`SR`) and bypass asserts omitted `getLat()`,
  and `LeastCostPathAstar` had an inner-loop `continue` bug in its
  `getConflictPorts` check.
* `famou-v2`'s `BlockTargetGenerate` did not unwrap JSON-fenced responses,
  allowed unclosed/truncated `EVOLVE-BLOCK` responses to overwrite the whole
  file via `fallback_to_full`, and bypassed Python `compile()` checks.

**What changed.**
* Added `toolchain/patches/0003-mapper-hycube-binary-and-conflict.patch`
  (fixes `getConflictPorts` outer-loop skip, adds `getLat()` to `*_reg_we` and
  bypass assertions, starts `JUMPL` at `PC=(II>1)?2:1` so `t_op=0` runs first).
* Added `toolchain/patches/0004-simulator-epilogue-cycles.patch`
  (replaces hardcoded 20-cycle epilogue with configurable `epilogueCycles=64`,
  overridable via `-e <N>` or `SIMEPI`).
* Registered both patches in `scripts/build.sh` and rebuilt:
  `cgra_xml_mapper` = `ed062dbdf6cb7b42`, `hycube_simulator` = `041cfb7f230900a2`.
* Rebuilt `evo3/reference.json`: all 19 split kernels retain identical `ii_ref`
  and pass `replay_ok=True` (19/19); all 21 mappable kernels in `evo2/data`
  pass native `-m 0` + full-trace simulation with 0 mismatches.
* Hardened `famou-v2/famou/modules/generate/block_generate.py` and
  `famou-v2/famou/modules/planning/block_detection.py` (JSON unwrap, strict
  `EVOLVE-BLOCK` integrity, `finish_reason=="length"` + `compile()` rejection
  to trigger `RolloutStatus.FAILED` retry).

**Unchanged.** Split (`stratified_v2`, 13 fit / 6 holdout), `scoring.py`
(`W_COVER=0.85, W_TIME=0.15, TAU=2.0 s`), `FORBIDDEN` pure-static rule,
`NTR=40`, and §7 audit / single-holdout rules.
