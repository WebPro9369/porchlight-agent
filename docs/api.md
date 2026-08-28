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
| `block` | A block, see below | A tool finished |
| `answer` | `{"id", "text", "blocks", "sources", "follow_ups"}` | Once, last. Its blocks replace those already sent |
| `error` | `{"text": "..."}` | Instead of `answer` |

The text arrives whole, not word by word, because it is checked before it is sent. A chat answers one message at a time and
returns `409` in the meantime.

## Blocks

A block is plain data with a `type`. Clients decide how it looks and should ignore types they don't know.

| Type | Holds |
|---|---|
| `homes` | A list of homes, with the total that matched |
| `empty` | What was searched for, and changes that would give results |
| `home` | One home, its monthly cost and trips |
| `ranking` | Homes in order, with cost parts, travel, trade-offs and the tipping point |
| `comparison` | Two to four homes, with the best marked |
| `cost`, `affordability`, `rates` | Money figures, with the assumptions behind them |
| `travel`, `nearby`, `area` | Drive times, places and area figures |
| `profile`, `saved` | What a message changed |

## Without the model

`POST /v1/rank` reranks homes with other settings and saves nothing, which is what sliders need. `GET /v1/homes`,
`/v1/homes/{id}`, `/v1/saved`, `/v1/profile` and `/v1/options` don't use the model either.
