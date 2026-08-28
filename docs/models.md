# Choosing a model

| `PORCHLIGHT_PROVIDER` | Talks to | Needs |
|---|---|---|
| `ollama` (default) | A local Ollama | `PORCHLIGHT_MODEL`, by default `qwen3:8b` |
| `openai` | Any server with `/v1/chat/completions`, such as vLLM, llama.cpp or LM Studio | `PORCHLIGHT_MODEL`, and usually `PORCHLIGHT_MODEL_URL` and `OPENAI_API_KEY` |
| `anthropic` | The Claude API | `PORCHLIGHT_MODEL` and `ANTHROPIC_API_KEY` |

The model must support tool calling. Keys are read from the environment and never stored or logged. With a hosted model, messages,
priorities and tool results leave your machine.

The [published results](evals.md) are for `qwen3:8b`. If you switch, run `porchlight eval` and look at the failures.

## Seeing what it did

Every answer keeps a record of each model call, tool and check, with times and token counts. Drafts that were held back are kept
with the reason. Read it at `GET /v1/chats/{id}/messages/{message}/trace`, or in the eval results under `var/evals`.
