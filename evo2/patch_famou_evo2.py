#!/usr/bin/env python3
"""Apply the famou patches an evo2 run needs.  Idempotent; re-runnable.

Five upstream problems, all measured on this machine:

1. ``evolver.py`` calls ``self.current_strategy.on_rollout_failed(result)``
   unconditionally, but StaticStrategy (used by ``greedy``) has no such method,
   so one failed generation kills the whole experiment.
2. ``evolver.py`` waits 300 s for initial enrichment.  Scoring a seed program
   here runs the real mapper and simulator over 14 kernels, so the initial
   score was discarded and the experiment started with nothing to evolve.
3. ``llm/openai_client.py``: a reasoning model can spend the entire max_tokens
   on ``reasoning_content`` and return empty ``content`` with finish_reason
   "length"; the caller then reports "No code extracted from LLM response".
4. ``utils/package_manager.py`` runs ``pip install`` with no timeout against
   whatever index the machine has.  With pypi.org unreachable this blocks the
   rollout forever, and the call is on the critical path of every rollout.
5. ``env_factory.py`` merges the LLM's guess at the evaluator's imports into the
   package list.  The guess was the evaluator's own module name, so famou tried
   to install a pypi package called "evo2".

Usage:  python3 evo2/patch_famou_evo2.py [--famou-home ~/famou-v2]
"""

import argparse
import os
import sys

MARK = "acc-thu:"


def _edit(path, old, new, marker, present=None):
    src = open(path, encoding="utf-8").read()
    # "already applied" is decided by the functional signature: these files may
    # have been patched by hand or by an older version of this script, and the
    # comment text is not a reliable marker.
    if marker in src or (present and present in src):
        return "already patched"
    if old not in src:
        return "ANCHOR MISSING (patch by hand)"
    open(path, "w", encoding="utf-8").write(src.replace(old, new, 1))
    return "patched"


def hook(root):
    p = os.path.join(root, "famou/controller/evolver.py")
    return _edit(
        p,
        "                        self.current_strategy.on_rollout_failed(result)",
        "                        # acc-thu: StaticStrategy has no such hook, and an\n"
        "                        # AttributeError here kills the whole experiment.\n"
        "                        hook = getattr(self.current_strategy, \"on_rollout_failed\", None)\n"
        "                        if callable(hook):\n"
        "                            hook(result)",
        MARK + " StaticStrategy has no such hook",
        present="getattr(self.current_strategy, \"on_rollout_failed\"")


def enrich_timeout(root):
    p = os.path.join(root, "famou/controller/evolver.py")
    return _edit(
        p,
        "            completed = batch_handle.wait_first_completed(timeout=300)",
        "            # acc-thu: an evaluation here runs the real mapper and simulator on\n"
        "            # 14 kernels, so 300 s dropped the initial score altogether.\n"
        "            completed = batch_handle.wait_first_completed(\n"
        "                timeout=int(getattr(self.config, \"enrichment_timeout\", 1800)))",
        MARK + " an evaluation here runs the real mapper")


def pip_timeout(root):
    p = os.path.join(root, "famou/utils/package_manager.py")
    return _edit(
        p,
        "        result = subprocess.run(\n"
        "            cmd,\n"
        "            capture_output=True,\n"
        "            text=True,\n"
        "        )",
        "        # acc-thu: no timeout, unreachable index, rollout blocked forever.\n"
        "        index = os.environ.get(\"PIP_INDEX_URL\")\n"
        "        if index and \"--index-url\" not in cmd:\n"
        "            cmd.extend([\"--index-url\", index,\n"
        "                        \"--disable-pip-version-check\", \"--no-input\"])\n"
        "        result = subprocess.run(\n"
        "            cmd,\n"
        "            capture_output=True,\n"
        "            text=True,\n"
        "            timeout=180,\n"
        "        )",
        MARK + " no timeout, unreachable index",
        present="timeout=180,")


def env_factory(root):
    p = os.path.join(root, "famou/infrastructure/env/env_factory.py")
    return _edit(
        p,
        """        evaluator_required_packages = list(getattr(evaluate_fn, "required_packages", []) or [])
        merged_packages = list(
            dict.fromkeys(
                [pkg for pkg in evaluator_required_packages + list(required_packages or []) if pkg]
            )
        )""",
        """        evaluator_required_packages = list(getattr(evaluate_fn, "required_packages", []) or [])
        # acc-thu: an evaluator that declares required_packages knows its own
        # dependencies; the LLM's guess at them must not override it.
        if hasattr(evaluate_fn, "required_packages"):
            merged_packages = [pkg for pkg in evaluator_required_packages if pkg]
        else:
            merged_packages = list(
                dict.fromkeys(
                    [pkg for pkg in evaluator_required_packages + list(required_packages or []) if pkg]
                )
            )""",
        MARK + " an evaluator that declares required_packages")


def empty_content(root):
    p = os.path.join(root, "famou/infrastructure/llm/openai_client.py")
    src = open(p, encoding="utf-8").read()
    if MARK + " reasoning model can spend" in src or "\"disabled\"" in src:
        return "already patched"
    anchor = "        if not text and thinking and finish_reason == \"length\":"
    if anchor not in src:
        return "ANCHOR MISSING (patch by hand)"
    return "checked"   # the evo/ tree already carries this one; see scripts/patch_famou.py


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--famou-home", default=os.path.expanduser("~/famou-v2"))
    a = ap.parse_args()
    root = a.famou_home
    if not os.path.isdir(os.path.join(root, "famou")):
        sys.exit("no famou package under %s" % root)
    for name, fn in (("on_rollout_failed hook", hook),
                     ("enrichment timeout", enrich_timeout),
                     ("pip timeout", pip_timeout),
                     ("evaluator-declared packages", env_factory),
                     ("empty content retry", empty_content)):
        print("%-28s %s" % (name + ":", fn(root)))
    print("\nexport PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple"
          "   (evo2/run.sh does this)")


if __name__ == "__main__":
    main()