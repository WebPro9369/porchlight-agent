# API

`porchlight serve` publishes the full reference at `/docs` and the schema at `/openapi.json`. This page covers what those
can't: how the pieces fit.

## Visitors

`POST /v1/visitors` returns a `key`. Send it as `Authorization: Bearer <key>` with every other request. Losing it means losing
access to those chats.

## Sending a message

`POST /v1/chats` makes a chat. `POST /v1/chats/{id}/messages` takes:

```json
{ "text": "What would this cost me?", "page": { "kind": "home", "home": "PL-118" } }
```

`page` says what the person is looking at, so "this" has a meaning. The reply is a stream of server-sent events:

| Event | Data | When |
|---|---|---|
| `status` | `{"text": "Searching homes"}` | A step started |
| `plan` | `{"steps": [{"goal", "done"}]}` | The message holds several requests, and again as each is done |
| `block` | A block, see below | A tool finished |
| `answer` | `{"id", "text", "blocks", "sources", "follow_ups", "plan"}` | Once, last. Its blocks replace those already sent |
| `error` | `{"text": "..."}` | Instead of `answer` |

The text arrives whole, not word by word, because it is checked before it is sent. A chat answers one message at a time and
returns `409` in the meantime.

A copy with limits returns `429` when they are used up, with a sentence to show in `detail` and the seconds to wait in `Retry-After`.
See [deploy.md](deploy.md).

## Blocks

A block is plain data with a `type`. Clients decide how it looks and should ignore types they don't know.

| Type | Holds |
|---|---|
| `homes` | A list of homes, with the total that matched |
| `empty` | What was searched for, and changes that would give results |
| `home` | One home, its monthly cost and trips |
| `ranking` | Homes in order, with cost parts, travel, trade-offs, the tipping point and how often the winner still wins |
| `together` | Homes for two people, with what each gives up, and the fairest |
| `horizon` | Renting against buying, year by year, for three rates of price growth |
| `offer` | The most a home for sale is worth to someone, its range, the best other option, and what money from the seller would do |
| `tour` | Homes to visit in order, with times, drives and checks for each, and the homes left out with reasons. Times are minutes after midnight |
| `report` | The decision on one page: up to three homes, what would change the answer, what to check and when to visit. `worth` is the price at which a home comes first, and `asked` holds the ids to send for the same report again |
| `shortlist` | A list two people vote on: both votes, who still has to vote, and what sets a disputed home apart. Comments are only counted |
| `learning` | What someone's choices show, with ranges |
| `comparison` | Two to four homes, with the best marked |
| `cost`, `affordability`, `rates` | Money figures, with the assumptions behind them |
| `travel`, `nearby`, `area` | Drive times, places and area figures |
| `profile`, `saved` | What a message changed |

## A list for two

A visitor can share one list with one other visitor.

| Request | Does |
|---|---|
| `GET /v1/shared` | The list as this visitor sees it, or `{"list": null}` |
| `POST /v1/shared` | Starts one, with `{"name", "homes"}` |
| `POST /v1/shared/invite` | Returns `{"invite", "until"}`. It lets one person in, once, within 7 days, and replaces the last invite |
| `POST /v1/shared/preview` | Who sent an invite, before joining. Takes `{"invite"}` |
| `POST /v1/shared/join` | Joins, with `{"invite", "name"}` |
| `PUT`, `DELETE /v1/shared/homes/{id}` | Adds a home, or takes off one that this visitor added |
| `PUT /v1/shared/homes/{id}/vote` | `{"vote": "yes"}`, `"maybe"`, `"no"` or `null` |
| `POST /v1/shared/homes/{id}/comments` | Adds `{"text"}`, up to 500 characters |
| `DELETE /v1/shared/comments/{id}` | Deletes one's own comment |
| `DELETE /v1/shared/me` | Leaves. The last person out deletes the list |
| `DELETE /v1/shared/partner` | Takes the other person off. Only for whoever started the list |

Every change except leaving and inviting returns the list. `theirs` is `null` until the visitor has voted, even when `they_voted` is true. A change that
isn't possible returns `409` with a sentence to show. Put the invite after a `#` in a link, so that it never reaches a server's logs.

## Learning from choices

`GET /v1/learning/question` returns the two homes worth asking about. `POST /v1/choices` with `{"chosen", "over"}` records the
answer and returns what is known so far, as does `GET /v1/learning`. `DELETE /v1/choices` forgets them.

## How an answer was made

`GET /v1/chats/{id}/messages/{message}/trace` returns every model call, tool and check in order, with milliseconds and token counts.

## Without the model

`POST /v1/rank` reranks homes with other settings and saves nothing, which is what sliders need. `POST /v1/offer` does
the same for `{"home", "against", "price", "credit", "rate"}`, where only `home` is required. Pass the other option's id in `against` to
keep comparing with the same home. `POST /v1/tour` plans visits for
`{"homes", "start", "begin", "each", "minutes"}`, where only `homes` is required. `GET /v1/homes`,
`/v1/homes/{id}`, `/v1/saved`, `/v1/profile` and `/v1/options` don't use the model either.

`POST /v1/report` compares `{"homes", "about"}`, or the saved homes when `homes` is empty. `about` is one of them that must be on the
page. `POST /v1/report.pdf` takes the same and returns one Letter page. Both use the visitor's priorities and votes as they are at that
moment.

## What to tell visitors

`about` in `GET /v1/options` holds `sample_homes`, `model_host` (the company that gets the messages, or `null` when none does) and
`keep_days` (or `null` when chats are kept until deleted).
