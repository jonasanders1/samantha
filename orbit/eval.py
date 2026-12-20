"""Tool-accuracy and LLM-latency evaluation on evals/commands.yaml.

  python -m orbit.eval                       # default model from config.yaml
  python -m orbit.eval --model qwen3:4b      # compare another Ollama model
  python -m orbit.eval --repeat 3            # repeat each command (temperature > 0)

Tools run in dry-run mode, so nothing happens on the Mac.
"""

from __future__ import annotations

import argparse
import csv
import statistics
import time
from datetime import datetime
from pathlib import Path

import yaml

from . import config as config_mod
from .tools import macos


def check(expect: dict, calls: list) -> tuple[bool, str]:
    if "tools" in expect:  # multi-action: every listed tool must be called, in this order
        names = [c.name for c in calls]
        it = iter(names)
        if all(t in it for t in expect["tools"]):
            return True, "ok"
        return False, f"called {names or 'nothing'}, wanted {expect['tools']}"
    want = expect.get("tool", "none")
    if want == "none":
        return (not calls, "no tool" if not calls else f"called {calls[0].name}")
    if not calls:
        return False, "no tool called"
    call = calls[0]
    if call.name not in (want if isinstance(want, list) else [want]):
        return False, f"wrong tool {call.name}"
    args = call.arguments if isinstance(call.arguments, dict) else {}
    for key, wanted in (expect.get("args") or {}).items():
        got = args.get(key)
        options = wanted if isinstance(wanted, list) else [wanted]
        ok = False
        for opt in options:
            if isinstance(opt, (int, float)) and not isinstance(opt, bool):
                try:
                    ok |= float(got) == float(opt)
                except (TypeError, ValueError):
                    pass
            else:
                ok |= got is not None and str(opt).lower() in str(got).lower()
        if not ok:
            return False, f"{key}={got!r}, wanted {wanted!r}"
    return True, "ok"


def main(argv: list[str] | None = None) -> None:
    from .llm import Brain

    p = argparse.ArgumentParser(prog="orbit.eval")
    p.add_argument("--model")
    p.add_argument("--file", default=str(config_mod.ROOT / "evals" / "commands.yaml"))
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--config")
    args = p.parse_args(argv)

    cfg = config_mod.load(args.config)
    llm_cfg = dict(cfg["llm"])
    if args.model:
        llm_cfg["model"] = args.model
    # Loaded between commands, but never left in memory: unloaded at the end, and a run that is killed frees it
    # a few minutes later.
    llm_cfg["keep_alive"] = "2m"
    macos.DRY_RUN = True
    cases = yaml.safe_load(Path(args.file).read_text())
    brain = Brain(llm_cfg, enabled_tools=cfg["tools"].get("enabled"))
    print(f"Model: {llm_cfg['model']}  |  {len(cases)} commands x {args.repeat}")
    rows, latencies, passed, total = [], [], 0, 0
    try:
        brain.warm_up()
        for case in cases:
            for _ in range(args.repeat):
                brain.history = []  # every command on its own
                t = time.perf_counter()
                res = brain.respond(case["say"], confirm=lambda q: False)
                ms = (time.perf_counter() - t) * 1000
                ok, why = check(case["expect"], res.tool_calls)
                total += 1
                passed += ok
                latencies.append(res.timings.get("llm_ms", ms))
                first = res.tool_calls[0] if res.tool_calls else None
                shown = " + ".join(c.name + str(c.arguments) for c in res.tool_calls) or "(no tool)"
                print(f"{'PASS' if ok else 'FAIL'}  {ms:6.0f}ms  {case['say']!r:52} {shown}" + ("" if ok else f"  <- {why}"))
                rows.append({"say": case["say"], "multi": "tools" in case["expect"], "pass": ok, "why": why, "ms": round(ms),
                             "tool": first.name if first else "", "args": first.arguments if first else "",
                             "reply": res.reply})
    finally:
        brain.unload()

    print(f"\nTool accuracy: {passed}/{total} = {passed / total:.0%}")
    for label, group in (("single-action", [r for r in rows if not r["multi"]]),
                         ("multi-action", [r for r in rows if r["multi"]])):
        if group:
            ok = sum(r["pass"] for r in group)
            print(f"  {label}: {ok}/{len(group)} = {ok / len(group):.0%}, "
                  f"median {statistics.median(r['ms'] for r in group):.0f}ms (whole command)")
    print(f"LLM latency (first call): median {statistics.median(latencies):.0f}ms, "
          f"p90 {sorted(latencies)[int(0.9 * (len(latencies) - 1))]:.0f}ms")
    out = config_mod.logs_dir(cfg) / f"eval-{llm_cfg['model'].replace(':', '_').replace('/', '_')}-{datetime.now():%Y%m%d-%H%M}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"Saved {out}")


if __name__ == "__main__":
    main()
