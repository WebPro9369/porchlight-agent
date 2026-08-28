"""porchlight serve | chat | eval"""

import argparse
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
    evals = commands.add_parser("eval", help="run conversations against the real model and score them")
    evals.add_argument("--cases", default="evals/cases.json")
    evals.add_argument("--only", nargs="*", default=[], help="ids of the cases to run")
    evals.add_argument("--out", default="var/evals")
    args = parser.parse_args()
    settings = Settings.from_env()

    if args.command == "serve":
        import uvicorn

        from .api import create_app

        uvicorn.run(create_app(settings), host=args.host, port=args.port)
    elif args.command == "chat":
        chat(settings)
    else:
        from .evals import run_all

        sys.exit(0 if run_all(settings, Path(args.cases), set(args.only), Path(args.out)) else 1)


def chat(settings: Settings) -> None:
    from .agent import Agent
    from .catalog import Catalog
    from .geo import Maps
    from .model import ModelUnavailable, OllamaModel
    from .store import Profile
    from .tools import Desk

    agent = Agent(OllamaModel(settings.model, settings.ollama_url))
    desk = Desk(Catalog.bundled(), Maps(settings.live_maps), Profile(), [])
    history: list[dict] = []
    print("Ask about homes around Austin. An empty line ends the chat.")
    while text := input("\n> ").strip():
        try:
            for kind, value in agent.turn(desk, text, history):
                if kind == "status":
                    print(f"  {value}...")
                elif kind == "done":
                    print(f"\n{value.text}")
                    history += [{"role": "user", "content": text}, {"role": "assistant", "content": value.text}]
        except ModelUnavailable as error:
            print(f"The model isn't reachable: {error}")
