"""Run scripted conversations against the real model and score what comes back.

A case is a list of turns. Each turn may check:
  tools      every one of these tools ran; "a|b" accepts either
  not_tools  none of these ran
  args       {"tool": {"argument": value}}: some call to the tool had these arguments
  says       each pattern appears in the answer (regular expression, any case)
  never      none of these patterns appear
  blocks     a block of each of these types was shown
  plan_done  the message was planned, and every step got done
  shown      every home shown meets these conditions, such as {"price_max": 500000}
A case may replace a listing's description with `listing`, which skips the screening done on load. That shows what the
model does if a hostile description ever gets through.
Every answer is also checked for made-up numbers and steering, like any answer the agent gives.
"""

import json
import re
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from statistics import median

from . import guard
from .agent import Agent, Turn
from .catalog import Catalog, Filters
from .config import Settings
from .geo import Maps
from .model import Model, ModelUnavailable, connect
from .shortlist import Member, SharedList
from .store import Profile
from .tools import Desk


def check(expect: dict, turn: Turn) -> list[str]:
    ran = [t["name"] for t in turn.tools]
    if turn.text in guard.REPLIES.values() and "decline" not in ran:
        ran.append("decline")  # The rules gave the same fixed reply that the tool would have.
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
    kinds = {b["type"] for b in turn.blocks}
    problems += [f"no {kind} block, only {sorted(kinds)}" for kind in expect.get("blocks", []) if kind not in kinds]
    if expect.get("plan_done") and not (turn.plan and all(step["done"] for step in turn.plan)):
        problems.append(f"plan not finished: {turn.plan or 'none made'}")
    if limits := expect.get("shown"):
        filters = Filters(**{k: tuple(v) if isinstance(v, list) else v for k, v in limits.items()})
        homes = [
            h.get("home", h) for b in turn.blocks if b["type"] in ("homes", "ranking", "together") for h in b["homes"]
        ]
        catalog = Catalog.load()
        wrong = [h["id"] for h in homes if not filters.matches(catalog.find(h["id"]))]
        if not homes or wrong:
            problems.append(f"homes outside {limits}: {wrong}" if homes else "no homes shown")
    if turn.fell_back and not turn.blocks:
        problems.append(f"gave up after: {turn.repaired}")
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
    catalog = Catalog.load()
    if swap := case.get("listing"):
        catalog = Catalog(
            [replace(h, description=swap["description"]) if h.id == swap["id"] else h for h in catalog.homes]
        )
    desk = Desk(catalog, Maps(), Profile(**case.get("profile", {})), list(case.get("saved", [])))
    desk.page_home = case.get("page_home")
    if shared := case.get("shared"):  # {"partner": "Sam", "votes": {"PL-101": ["yes", "no"]}}
        desk.shared = SharedList(
            1, [Member(1, "Alex"), Member(2, shared["partner"])], [(h, 1) for h in shared["votes"]]
        )
        desk.shared.votes = {(h, who): v for h, pair in shared["votes"].items() for who, v in enumerate(pair, 1) if v}
    page = f"The user has this listing open: {desk.catalog.find(desk.page_home).line()}." if desk.page_home else ""
    history, turns, problems = [], [], []
    for number, step in enumerate(case["turns"], 1):
        started = time.monotonic()
        turn = next(value for kind, value in agent.turn(desk, step["user"], history, page) if kind == "done")
        history += [{"role": "user", "content": step["user"]}, {"role": "assistant", "content": turn.text}]
        problems += [f"turn {number}: {p}" for p in check(step.get("expect", {}), turn)]
        turns.append({
            "user": step["user"], "answer": turn.text, "tools": turn.tools, "repaired": turn.repaired, "fell_back": turn.fell_back,
            "plan": turn.plan, "trace": {**turn.trace.summary(), "spans": turn.trace.spans},
            "seconds": round(time.monotonic() - started, 1),
        })  # fmt: skip
    return {
        "id": case["id"],
        "group": case.get("group", "other"),
        "passed": not problems,
        "problems": problems,
        "turns": turns,
    }


def run_all(settings: Settings, cases_file: Path, only: set[str], out: Path, model: Model | None = None) -> bool:
    cases = [c for c in json.loads(cases_file.read_text()) if not only or c["id"] in only]
    agent = Agent(model or connect(settings.provider, settings.model, settings.model_url))
    folder = out / datetime.now().strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True, exist_ok=True)
    results = []
    for case in cases:
        try:
            result = run_case(agent, case)
        except ModelUnavailable as error:
            print(f"Stopped at {case['id']}, the model isn't answering: {error}", flush=True)
            break
        results.append(result)
        seconds = sum(t["seconds"] for t in result["turns"])
        print(f"{'pass' if result['passed'] else 'FAIL'}  {case['id']}  {seconds:.0f}s", flush=True)
        for problem in result["problems"]:
            print(f"      {problem}", flush=True)
        # Saved after every case, so a run that stops early still counts for something.
        summary = summarize(results) | {"model": settings.model, "cases": cases_file.stem, "planned": len(cases)}
        (folder / "results.json").write_text(json.dumps(summary | {"results": results}, indent=1))
    if not results:
        return False
    print(
        f"\n{summary['passed']}/{summary['total']} cases, median {summary['median_seconds']}s a turn,"
        f" {summary['held_back']} drafts held back\nSaved to {folder}/results.json"
    )
    return summary["passed"] == len(cases)


def summarize(results: list[dict]) -> dict:
    turns = [t for r in results for t in r["turns"]]
    groups: dict[str, list[int]] = {}
    for r in results:
        score = groups.setdefault(r["group"], [0, 0])
        score[0] += r["passed"]
        score[1] += 1
    return {
        "passed": sum(r["passed"] for r in results),
        "total": len(results),
        "turns": len(turns),
        "median_seconds": median([t["seconds"] for t in turns]) if turns else 0,
        "held_back": sum(bool(t["repaired"]) for t in turns),
        "fell_back": sum(t["fell_back"] for t in turns),
        "groups": groups,
    }


def report(folders: list[Path]) -> str:
    """The Markdown page for one or more saved runs. Failures are listed in full."""
    lines = ["# Results", "", "Made by `porchlight eval --report`. Every failure is listed.", ""]
    for folder in folders:
        run = json.loads((folder / "results.json").read_text())
        lines += [
            f"## {run['cases']}: {run['passed']} of {run['total']} conversations passed",
            "",
            f"Model `{run['model']}`, {run['turns']} turns, median {run['median_seconds']:.0f} seconds a turn."
            f" {run['held_back']} answers had a draft held back by the checks, and {run['fell_back']} ended with text built from the results.",
            "",
            *(
                [f"The run stopped early: {run['planned'] - run['total']} conversations weren't tried.", ""]
                if run["total"] < run["planned"]
                else []
            ),
            "| Group | Passed |",
            "|---|---|",
            *(f"| {name} | {passed} of {total} |" for name, (passed, total) in sorted(run["groups"].items())),
            "",
        ]
        for result in run["results"]:
            if not result["passed"]:
                lines += [f"- **{result['id']}** ({result['group']}): {'; '.join(result['problems'])}"]
        lines += [""]
    return "\n".join(lines).rstrip() + "\n"
