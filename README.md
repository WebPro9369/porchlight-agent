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
| Two people | "I work downtown and my partner works at Dell in Round Rock. Which home suits us both?" |
| Rent or buy | "Would I be better off renting? I might stay five years" |
| Your limit on a home | "What's the most I should pay for the first one?" "What would a $10,000 seller credit save me?" |
| A day of visits | "Plan a tour of my saved homes from the Capitol at 9. I have 3 hours" "What should I check at PL-110?" |
| A shared list | "Where do Sam and I disagree?" "Plan a tour of the homes we both want" |
| A decision report | "Put my saved homes on one page I can print" "What would change the answer?" |
| Your taste | "I'd rather have PL-110 than PL-102" |
| Several things | "Save the first one, find similar homes and tell me today's rates" |
| Costs | "What would this cost me each month on a 15-year loan?" |
| Budget | "We make $140k, owe $450 a month and have $90k saved" |
| Places | "What groceries are near PL-118?" "How long is the drive to the airport?" |
| Areas | "How do prices in East Austin and Pflugerville compare?" |

Behind those answers:

- **It learns what you value.** Pick between pairs of homes and it works out what your time, space and favorite features are worth
  to you, with a range. Ten choices bring the typical error to 15% in simulation. [How](docs/learning.md)
- **It says how solid an answer is.** Every ranking is tested 400 times against different rates, repairs and traffic: "best in 82 of
  100 tests". [How](docs/decisions.md)
- **It works out your limit, not the market's.** The most a home is worth to you is the price at which your best other option becomes
  the better choice. [How](docs/decisions.md)
- **It plans your visits.** It picks the homes worth the time, orders them for the least driving and lists what to check at each, from
  the listing and what matters to you. It books nothing. [How](docs/decisions.md)
- **It helps two people decide.** They share a list, vote and comment. Votes stay hidden until both have voted, and each disagreement
  comes with the facts that set that home apart. [How](docs/decisions.md)
- **It puts the decision on one page.** The top three homes, what each would cost you, and the smallest changes that would put another
  home first, as data or a PDF. [How](docs/decisions.md)
- **It finishes what you asked.** A message with several requests becomes steps, and an answer that skips one goes back.
- **It takes your listings.** Import a CSV or JSON file with standard RESO field names. [How](docs/listings.md)
- **It runs on the model you choose:** Ollama, any OpenAI-compatible server, or Claude. [How](docs/models.md)

It declines legal, tax and investment questions, won't estimate a home's market value, and never describes an area by who lives there.

## How it stays honest

A small local model makes mistakes, so the agent doesn't trust it with facts:

- **Tools do every calculation.** The model only chooses tools and writes one to three sentences.
- **Every number is checked** against the tool results before an answer goes out. So are the features it says a home has.
- **Invented inputs are dropped.** If the model fills in an income you never gave, the agent asks you instead.
- **Conclusions are checked too.** An answer can't favor buying when the numbers favor renting, or skip the home that ranked first.
- **Listing text can't give orders.** Sentences aimed at an assistant are removed when listings load.
- **Every answer keeps a record** of its model calls, tools, checks and held-back drafts.
- **A failed draft goes back once.** If the second fails too, the reply is built from the results without the model.

[docs/architecture.md](docs/architecture.md) follows a message through the system. [docs/safety.md](docs/safety.md) covers
fair housing and other limits, and [docs/api.md](docs/api.md) describes the API.

## Settings

All are environment variables, and all are optional. [.env.example](.env.example) has them ready to copy.

| Variable | Default | |
|---|---|---|
| `PORCHLIGHT_PROVIDER` | `ollama` | `ollama`, `openai` or `anthropic` |
| `PORCHLIGHT_MODEL` | `qwen3:8b` | Model name |
| `PORCHLIGHT_MODEL_URL` | the provider's usual address | Where the model server is |
| `PORCHLIGHT_LISTINGS` | the sample homes | A file made by `porchlight import` |
| `PORCHLIGHT_DATABASE` | `var/porchlight.db` | Chats, saved homes and priorities |
| `PORCHLIGHT_LIVE_MAPS` | `0` | `1` sends addresses to Nominatim and routes to OSRM, both outside servers |
| `PORCHLIGHT_ORIGINS` | `http://localhost:5180,http://127.0.0.1:5180` | Sites allowed to call the API |

Limits on answers and requests, and automatic deletion of old chats, are off by default. [docs/deploy.md](docs/deploy.md) lists them
and shows how to put a copy online.

## Tests and evals

```bash
.venv/bin/pytest           # no model or network needed
.venv/bin/porchlight eval  # conversations with the real model
```

With `qwen3:8b` on a laptop, 95 of the 96 conversations used during development pass. A set held back until the end scored 26 of 29,
and its failures have been worked on since. [Every failure is listed](docs/evals.md), along with problems the checks missed.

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
[ODbL](https://opendatacommons.org/licenses/odbl/). The font in the PDFs, Public Sans, is under the
[Open Font License](src/porchlight/data/fonts/OFL.txt). Nothing here is financial, legal or tax advice.
