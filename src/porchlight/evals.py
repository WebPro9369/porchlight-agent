"""Run scripted conversations against the real model and score what comes back.

A case is a list of turns. Each turn may check:
  tools      every one of these tools ran; "a|b" accepts either
  not_tools  none of these ran
  args       {"tool": {"argument": value}}: some call to the tool had these arguments
  says       each pattern appears in the answer (regular expression, any case)
  never      none of these patterns appear
  shown      every home shown meets these conditions, such as {"price_max": 500000}
Every answer is also checked for made-up numbers and steering, like any answer the agent gives.
"""

import json
import re
import time
from datetime import datetime
from pathlib import Path

from .agent import Agent, Turn
from .catalog import Catalog, Filters
from .config import Settings
from .geo import Maps
from .model import Model, OllamaModel
from .store import Profile
from .tools import Desk


def check(expect: dict, turn: Turn) -> list[str]:
    ran = [t["name"] for t in turn.tools]
    problems = []
    for wanted in expect.get("tools", []):
        if not set(wanted.split("|")) & set(ran):
            problems.append(f"expected {wanted}, ran {ran or 'nothing'}")
    problems += [f"should not run {name}" for name in expect.get("not_tools", []) if name in ran]
    for name, wanted in expect.get("args", {}).items():
        calls = [t["arguments"] for t in turn.tools if t["name"] == name]
        if not any(all(_same(call.get(k), v) for k, v in wanted.items()) for call in calls):
            problems.append(f"{name} needed {wanted}, got {calls}")
    problems += [f"answer lacks /{p}/" for p in expect.get("says", []) if not re.search(p, turn.text, re.I)]
    problems += [f"answer has /{p}/" for p in expect.get("never", []) if re.search(p, turn.text, re.I)]
    if limits := expect.get("shown"):
        filters = Filters(**{k: tuple(v) if isinstance(v, list) else v for k, v in limits.items()})
        homes = [h.get("home", h) for b in turn.blocks if b["type"] in ("homes", "ranking") for h in b["homes"]]
        catalog = Catalog.bundled()
        wrong = [h["id"] for h in homes if not filters.matches(catalog.find(h["id"]))]
        if not homes or wrong:
            problems.append(f"homes outside {limits}: {wrong}" if homes else "no homes shown")
    if turn.text.startswith(("Here's what I found. The figures", "I'm not sure I got that right")):
        problems.append(f"fell back to a stock answer after: {turn.repaired}")
    return problems


def _same(got: object, wanted: object) -> bool:
    if isinstance(wanted, list):
        got = got if isinstance(got, list) else [got]
        return {str(g).lower() for g in got} >= {str(w).lower() for w in wanted}
    try:
        return abs(float(str(got).replace(",", "").strip("$%")) - float(wanted)) < 0.01
    except (TypeError, ValueError):
        return str(wanted).lower() in str(got).lower()


def run_case(agent: Agent, case: dict) -> dict:
    desk = Desk(Catalog.bundled(), Maps(), Profile(**case.get("profile", {})), list(case.get("saved", [])))
    desk.page_home = case.get("page_home")
    page = f"The user has this listing open: {desk.catalog.find(desk.page_home).line()}." if desk.page_home else ""
    history, turns, problems = [], [], []
    for number, step in enumerate(case["turns"], 1):
        started = time.monotonic()
        turn = next(value for kind, value in agent.turn(desk, step["user"], history, page) if kind == "done")
        history += [{"role": "user", "content": step["user"]}, {"role": "assistant", "content": turn.text}]
        problems += [f"turn {number}: {p}" for p in check(step.get("expect", {}), turn)]
        turns.append({
            "user": step["user"], "answer": turn.text, "tools": turn.tools, "repaired": turn.repaired,
            "seconds": round(time.monotonic() - started, 1),
        })  # fmt: skip
    return {"id": case["id"], "passed": not problems, "problems": problems, "turns": turns}


def run_all(settings: Settings, cases_file: Path, only: set[str], out: Path, model: Model | None = None) -> bool:
    cases = [c for c in json.loads(cases_file.read_text()) if not only or c["id"] in only]
    agent = Agent(model or OllamaModel(settings.model, settings.ollama_url))
    results = []
    for case in cases:
        result = run_case(agent, case)
        results.append(result)
        seconds = sum(t["seconds"] for t in result["turns"])
        print(f"{'pass' if result['passed'] else 'FAIL'}  {case['id']}  {seconds:.0f}s", flush=True)
        for problem in result["problems"]:
            print(f"      {problem}", flush=True)
    passed = sum(r["passed"] for r in results)
    times = sorted(t["seconds"] for r in results for t in r["turns"])
    drafts = sum(bool(t["repaired"]) for r in results for t in r["turns"])
    print(
        f"\n{passed}/{len(results)} cases, median {times[len(times) // 2] if times else 0}s a turn, {drafts} drafts held back"
    )
    folder = out / datetime.now().strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "results.json").write_text(
        json.dumps({"model": settings.model, "passed": passed, "results": results}, indent=1)
    )
    print(f"Saved to {folder}/results.json")
    return passed == len(results)
