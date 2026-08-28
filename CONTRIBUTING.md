# Contributing

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/ruff format . && .venv/bin/ruff check . && .venv/bin/pytest
```

- Facts come from tools. If the model needs a new number, add it to a tool's text, not to the prompt.
- A change to `guard.py` needs tests on both sides: what must be stopped, and similar wording that must not be.
- A change to the prompt, the tools or the loop needs an eval run. Say what the score was before and after.
  Use `evals/cases.json` while you work. Don't tune on `evals/heldout.json`: write new cases if you need a fresh fair score.
- No interface code here. Tools return data, and clients draw it.
- Don't add listings you aren't licensed to publish.
