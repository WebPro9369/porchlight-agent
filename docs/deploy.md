# Putting a copy online

The repository has a `Dockerfile` and a `fly.toml` for one small server on [Fly.io](https://fly.io). The web client is deployed
[from its own repository](https://github.com/WebPro9369/porchlight-ui). Any host that runs a container and keeps a disk at `/data`
will do.

## Before anyone else can reach it

Without these settings the API has no limits at all. Each is off when unset or `0`, and a value that isn't a number stops the
server from starting.

| Variable | In `fly.toml` | What it does |
|---|---|---|
| `PORCHLIGHT_DAILY_ANSWERS` | 100 | Answers a day for the whole site. This is what bounds the model bill |
| `PORCHLIGHT_VISITOR_ANSWERS` | 20 | Answers a day for one visitor key |
| `PORCHLIGHT_ADDRESS_ANSWERS` | 30 | Answers a day for one internet address, since anyone can ask for a new key |
| `PORCHLIGHT_ADDRESS_REQUESTS` | 240 | Requests a minute of any kind for one address |
| `PORCHLIGHT_ADDRESS_HEADER` | `Fly-Client-IP` | The header in which the proxy puts the visitor's address |
| `PORCHLIGHT_KEEP_DAYS` | 7 | Deletes a chat this long after its last message, a shared list this long after its last change, and a visitor once they have neither |

Days start at midnight UTC. When an allowance is used up, sending a message returns `429` with a sentence to show and a `Retry-After`
header. Browsing, saved homes and the dials keep working.

Set the address header only behind a proxy that fills it in. Without a proxy, a visitor could write anything there and avoid the
address limits. The limit for the whole site holds either way.

An answer is counted when it starts, even if the model then fails. One answer can take several model calls, so set a spending limit
with the model's provider as well. For Claude, that is a
[workspace limit](https://platform.claude.com/docs/en/manage-claude/workspaces#setting-workspace-limits).

## On Fly.io

1. Install [flyctl](https://fly.io/docs/flyctl/install/) and sign in with `fly auth login`.
2. Change `app` in `fly.toml` to a name nobody has taken, and `PORCHLIGHT_ORIGINS` to the site that will call the API.
3. Create the app:

   ```bash
   fly apps create your-app-name
   ```

4. Add the model key. This waits for you to paste `ANTHROPIC_API_KEY=...`, press Return and then Ctrl-D, so the key stays out of your
   shell history:

   ```bash
   fly secrets import --stage
   ```

5. Start it. `--ha=false` makes one server instead of two, which the single database file needs:

   ```bash
   fly deploy --ha=false
   ```

6. Open `https://your-app-name.fly.dev/v1/health`.

The published [eval results](evals.md) are for a local model. Before you share the link, run them with the model you deploy, since
every model fails in its own way:

```bash
PORCHLIGHT_PROVIDER=anthropic PORCHLIGHT_MODEL=claude-haiku-5-5 .venv/bin/porchlight eval
```

To take the site down, run `fly scale count 0`. `fly apps destroy` also deletes the data.

## Why it is set up this way

- **One server that never sleeps.** SQLite lives on one disk, and old chats are only deleted while the server runs.
- **No disk snapshots.** Fly takes one every day by default, and those would keep chats after they were deleted here.
- **No hard spending cap at Fly.** It warns but doesn't stop. One server of a fixed size keeps the bill predictable.
- **Addresses aren't kept.** They are stored as hashes with a secret that changes daily, and yesterday's are deleted with the first
  message of a new day.
- **The model's provider keeps its own records.** Deleting a chat here doesn't delete what was sent to it. `GET /v1/options` says which
  company gets the messages and how long chats are kept, so that a client can tell its visitors.
