# Architecture

## One message

```mermaid
flowchart TD
    A[Message and open page] --> B{Rules}
    B -- blocked --> F[Fixed reply]
    B -- fine --> P[Planner lists steps, if there are several]
    P --> C[Model picks tools]
    C --> D[Tools compute]
    D --> C
    C -- draft --> E{Checks}
    E -- problem or missing step, first time --> C
    E -- problems again --> G[Reply built from results]
    E -- fine --> H[Answer]
```

## Modules

| Module | Job |
|---|---|
| `catalog` | Homes and search. The only place that knows where listings come from |
| `geo` | Places, drive times, what's nearby |
| `money` | Payments, full monthly cost, affordability |
| `decide` | Ranking, trade-offs, tipping points |
| `robust`, `together`, `horizon` | How solid a ranking is, homes for two, rent or buy ([more](decisions.md)) |
| `learn` | What someone's choices say they value ([more](learning.md)) |
| `importer`, `screen` | Listings from a file, and cleaning text from strangers ([more](listings.md)) |
| `tools` | What the model may call. Cleans arguments, returns text for the model and data for the client |
| `guard` | Checks on messages and answers |
| `planner` | Splits a message into steps and tracks them |
| `model` | Ollama, OpenAI-compatible servers and Claude behind one interface ([more](models.md)) |
| `agent`, `trace` | The loop above, and the record of each run |
| `store` | Visitors, chats, saved homes, priorities (SQLite) |
| `api`, `cli`, `evals` | Ways in |

`catalog`, `geo`, `money`, `decide`, `robust`, `together`, `horizon` and `learn` know nothing about language models and can be used on their own.

## Life cost

```
life cost = monthly cost + travel hours × value of an hour + missing wishes × value of a wish
```

Weighted scores ("location 8, price 6") are hard to argue with because the units mean nothing. Dollars a month can be checked.
They also make the tipping point exact: two homes tie where the lines cross, so

```
value of an hour = (difference in monthly cost + difference in missing wishes) / difference in hours
```

## Choices worth knowing

- **No agent framework.** The loop is under two hundred lines, and the checks need to sit inside it.
- **Answers aren't streamed word by word.** A number can't be checked until the sentence is finished, and taking words back is
  worse than waiting. Progress and cards stream instead.
- **Drive times are estimates by default**, fitted to 240 real routes between the bundled areas (median error 1.6 minutes
  without traffic) and then raised by 35% for rush hour, which is an assumption.
- **Follow-up questions are written by rules**, so every suggestion is something a tool can answer.
