"""porchlight serve | chat | import | eval"""

import argparse
import json
import sys
from pathlib import Path

from .config import Settings


def main() -> None:
    parser = argparse.ArgumentParser(prog="porchlight", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8100)
    commands.add_parser("chat", help="talk to the agent in the terminal")
    importer = commands.add_parser("import", help="turn a RESO listings file (CSV or JSON) into homes for the agent")
    importer.add_argument("file", type=Path)
    importer.add_argument("--out", type=Path, default=Path("var/listings.json"))
    evals = commands.add_parser("eval", help="run conversations against the real model and score them")
    evals.add_argument("--cases", default="evals/cases.json")
    evals.add_argument("--only", nargs="*", default=[], help="ids of the cases to run")
    evals.add_argument("--out", default="var/evals")
    evals.add_argument(
        "--report", nargs="+", type=Path, metavar="RUN", help="print a results page for saved runs instead"
    )
    args = parser.parse_args()
    settings = Settings.from_env()

    if args.command == "serve":
        import uvicorn

        from .api import create_app

        uvicorn.run(create_app(settings), host=args.host, port=args.port)
    elif args.command == "chat":
        chat(settings)
    elif args.command == "import":
        sys.exit(import_file(args.file, args.out))
    else:
        from .evals import report, run_all

        if args.report:
            print(report(args.report), end="")
            return

        sys.exit(0 if run_all(settings, Path(args.cases), set(args.only), Path(args.out)) else 1)


def chat(settings: Settings) -> None:
    from .agent import Agent
    from .catalog import Catalog
    from .geo import Maps
    from .model import ModelUnavailable, connect
    from .store import Profile
    from .tools import Desk

    agent = Agent(connect(settings.provider, settings.model, settings.model_url))
    desk = Desk(Catalog.load(settings.listings), Maps(settings.live_maps), Profile(), [])
    history: list[dict] = []
    print("Ask about homes around Austin. An empty line ends the chat.")
    while text := input("\n> ").strip():
        try:
            for kind, value in agent.turn(desk, text, history):
                if kind == "status":
                    print(f"  {value}...")
                elif kind == "plan":
                    print("\n".join(f"  [{'x' if step['done'] else ' '}] {step['goal']}" for step in value))
                elif kind == "done":
                    print(f"\n{value.text}")
                    history += [{"role": "user", "content": text}, {"role": "assistant", "content": value.text}]
        except ModelUnavailable as error:
            print(f"The model isn't reachable: {error}")


def import_file(source: Path, out: Path) -> int:
    from .importer import import_listings

    report = import_listings(source)
    print(f"{len(report.homes)} homes ready, {len(report.skipped)} left out")
    for key, reason in report.skipped:
        print(f"  {key}: {reason}")
    for key, sentences in report.screened:
        print(f"  {key}: removed text that addressed an assistant: {' | '.join(sentences)}")
    if not report.homes:
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps([home.stored() for home in report.homes], indent=0) + "\n")
    print(f"Saved to {out}. Use it with PORCHLIGHT_LISTINGS={out}")
    return 0
