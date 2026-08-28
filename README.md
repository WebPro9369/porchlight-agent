# Porchlight agent

A home-shopping chat agent that ranks homes by what they cost you **in money and in time**.

Most listing sites sort by price. Porchlight works out what a month in each home would really take: the loan, tax,
insurance, upkeep, utilities and driving, plus the hours you'd spend getting to the places you go. It puts all of that in
one unit, dollars a month, so it can explain any trade-off and say exactly when the answer changes:

> 4417 Juniper Bell Ct costs $310 less a month, with 11 more hours of travel. It takes the lead if an hour is worth less
> than $28 to you.

This repository is the agent and its HTTP API. It contains no interface code. [porchlight-ui](https://github.com/WebPro9369/porchlight-ui)
is a web client for it.

**The listings are made up.** Mortgage rates, housing figures and places are real public data for Austin, Texas.

## Quick start

You need Python 3.11 or later and [Ollama](https://ollama.com).

```bash
ollama pull qwen3:8b
git clone https://github.com/WebPro9369/porchlight-agent && cd porchlight-agent
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/porchlight chat
```

`porchlight serve` starts the API on http://127.0.0.1:8100, with a reference page at `/docs`.

## What it can do

| Ask about | Example |
|---|---|
| Finding homes | "3-bed houses under $600k with a yard, within 20 minutes of UT" |
| The best one for you | "I work at the Capitol four days a week. Which should I pick?" |
| What-ifs | "What if I only go in once a week?" "What if I put 10% down?" |
| Costs | "What would this cost me each month on a 15-year loan?" |
| Budget | "We make $140k, owe $450 a month and have $90k saved" |
| Places | "What groceries are near PL-118?" "How long is the drive to the airport?" |
| Areas | "How do prices in East Austin and Pflugerville compare?" |

It declines legal, tax and investment questions, won't value a home, and never describes an area by who lives there.

## How it stays honest

A small local model makes mistakes, so the agent doesn't trust it with facts:

- **Tools do every calculation.** The model only chooses tools and writes one to three sentences.
- **Every number is checked** against the tool results before an answer goes out. So are the features it says a home has.
- **Invented inputs are dropped.** If the model fills in an income you never gave, the agent asks you instead.
- **A failed draft goes back once.** If the second fails too, the reply is built from the results without the model.

[docs/architecture.md](docs/architecture.md) follows a message through the system. [docs/safety.md](docs/safety.md) covers
fair housing and other limits, and [docs/api.md](docs/api.md) describes the API.

## Settings

All are environment variables, and all are optional.

| Variable | Default | |
|---|---|---|
| `PORCHLIGHT_MODEL` | `qwen3:8b` | Model name |
| `PORCHLIGHT_OLLAMA_URL` | `http://127.0.0.1:11434` | Where Ollama runs |
| `PORCHLIGHT_DATABASE` | `var/porchlight.db` | Chats, saved homes and priorities |
| `PORCHLIGHT_LIVE_MAPS` | `0` | `1` sends addresses to Nominatim and routes to OSRM, both outside servers |
| `PORCHLIGHT_ORIGINS` | `http://localhost:5180,http://127.0.0.1:5180` | Sites allowed to call the API |

## Tests and evals

```bash
.venv/bin/pytest           # no model or network needed
.venv/bin/porchlight eval  # conversations with the real model
```

## Data

| What | Source |
|---|---|
| Mortgage rates | Freddie Mac Primary Mortgage Market Survey, via FRED |
| House price index | Federal Housing Finance Agency, via FRED |
| Home values and rents by ZIP code | U.S. Census Bureau, American Community Survey, via Census Reporter |
| Places and landmarks | © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), under the ODbL |

`python scripts/refresh_public_data.py` fetches them again. `python scripts/make_listings.py` rebuilds the listings.

## License

The code is [MIT](LICENSE). `src/porchlight/data/places.json` comes from OpenStreetMap and stays under the
[ODbL](https://opendatacommons.org/licenses/odbl/). Nothing here is financial, legal or tax advice.
