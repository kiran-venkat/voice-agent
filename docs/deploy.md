# Deploying the public demo (free tiers)

The live demo runs on four free plans. Nothing here needs a card.

| Piece | Host | Built from |
|---|---|---|
| Voice agent worker (`backend/agent.py`) | LiveKit Cloud hosted agent (Build plan) | `backend/Dockerfile`, `backend/.dockerignore` |
| API (`backend/main.py`: token, calls, bookings) | Vercel Python function (framework `fastapi`) | `index.py`, `pyproject.toml`, `.python-version`, `vercel.json`, `.vercelignore` (uploads only the API) |
| Database (calls, bookings, knowledge base with pgvector) | Neon Postgres (free) | `backend/scripts/migrate.py` |
| Frontend (Next.js) | Vercel (Hobby) | `frontend/` |

The LLM is **Gemini (free tier) with Claude Haiku 4.5 as fallback**. Speech is Deepgram.
Warm transfer (Twilio) is **off** in the demo.

## What `DEMO_MODE=true` changes

With `DEMO_MODE` unset or `false`, the app behaves exactly as in local development.

| Area | Demo behaviour | Code |
|---|---|---|
| Bot check | `POST /api/token` for a caller needs a valid Cloudflare Turnstile token (`turnstile_token`), checked server-side; otherwise 403 | `services/demo.py` `verify_turnstile` |
| Caps | 3 calls per visitor IP and 30 calls in total, per rolling 24 hours; otherwise 429 with a friendly message. Stored in Postgres (`demo_call_grants`), IPs only as salted SHA-256 | `grant_call`, `hash_ip` |
| Kill switch | `DEMO_CALLS_ENABLED=false` → 503 "The live demo is paused" | `main.py` `_demo_caller_room` |
| Rooms | The server picks the room (`demo-<16 hex>`); a client-sent room name is ignored | `new_room_name` |
| Own data only | The caller gets a signed, one-hour demo session token (HMAC, `DEMO_SESSION_SECRET`). The watcher token, `/api/calls`, `/api/calls/{room}/lookups`, `/api/calls/{room}/end`, `/api/appointments` and `/api/appointments/{id}` need it (`X-Demo-Session` header) and only show that call. `/api/knowledge/docs` stays public | `get_viewer`, `require_room` |
| Admin | `Authorization: Bearer <ADMIN_SECRET>` sees every call and may take over. In the browser, open any page once with `#admin=<ADMIN_SECRET>` (the fragment is never sent to a server) | `is_admin`, `lib/livekit.ts` |
| Take over | Only admins' watcher tokens may publish data; visitors watch listen-only | `/api/token` grants |
| Call length | The agent says "This demo call is limited to three minutes — thanks for trying it!" after `DEMO_MAX_CALL_SECONDS` (180), writes the summary, and deletes the room | `services/call_limit.py`, `agent.py` |
| Transfer | `request_human_transfer` answers that transfer isn't available in the demo and never dials. Twilio TwiML endpoints return 404 | `agent.py`, `main.py` |
| Agent tools | Look-up, reschedule and cancel only reach bookings made from the same visitor's calls (same IP hash) | `demo_rooms_for` |
| Webhook | `POST /api/webhook` only accepts events signed by LiveKit | `main.py` |
| Retention | Calls, bookings and knowledge lookups older than `DEMO_RETENTION_HOURS` (24) are deleted (grants are kept 24 h so the caps hold) | `purge_expired` |

### Retention trigger

`purge_expired` runs at the start of every demo call request (a handful of DELETEs on tiny
tables), and Vercel Cron calls `GET /api/cron/cleanup` once a day (04:00 UTC, `vercel.json`) as a
backstop for quiet days. The endpoint needs `Authorization: Bearer <CRON_SECRET>` (Vercel sends
it when `CRON_SECRET` is set) and refuses to delete anything when `DEMO_MODE` is off.
Data can outlive 24 hours only until the next call or the next daily run, whichever comes first.

## Environment variables

Generate the random secrets locally, for example `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`.
Never commit them.

### Vercel: API project (Root Directory = repository root)

| Variable | Value |
|---|---|
| `APP_ENV` | `production` (skips `create_tables` on cold start; run the migrate script instead) |
| `DATABASE_URL` | Neon connection string, pasted as is (`postgresql://…?sslmode=require&channel_binding=require` is normalised for asyncpg) |
| `DB_NULL_POOL` | `true` (no pooled connections in a serverless function) |
| `LIVEKIT_URL` / `LIVEKIT_API_KEY` / `LIVEKIT_API_SECRET` | LiveKit Cloud project keys |
| `DEMO_MODE` | `true` |
| `DEMO_SESSION_SECRET` | random, 32+ characters |
| `DEMO_IP_SALT` | random |
| `TURNSTILE_SECRET_KEY` | Cloudflare Turnstile secret key |
| `ADMIN_SECRET` | random, 32+ characters |
| `CRON_SECRET` | random, 16+ characters |
| Optional | `DEMO_CALLS_ENABLED` (default `true`), `DEMO_CALLS_PER_IP_PER_DAY` (3), `DEMO_CALLS_PER_DAY` (30), `DEMO_MAX_CALL_SECONDS` (180, also drives the caller's countdown), `DEMO_RETENTION_HOURS` (24), `DEMO_SESSION_TTL_SECONDS` (3600), `LOG_LEVEL` |

The API does not need Deepgram, Gemini, Anthropic or Twilio keys; leave them out.

### Vercel: frontend project (Root Directory = `frontend`)

| Variable | Value |
|---|---|
| `NEXT_PUBLIC_BACKEND_URL` | the API project's URL, e.g. `https://<api-project>.vercel.app` |
| `NEXT_PUBLIC_DEMO_MODE` | `true` |
| `NEXT_PUBLIC_TURNSTILE_SITE_KEY` | Cloudflare Turnstile site key (public). Add the frontend's domain to the widget's hostnames |

### LiveKit Cloud: agent secrets

LiveKit Cloud injects `LIVEKIT_URL`, `LIVEKIT_API_KEY` and `LIVEKIT_API_SECRET`; don't set them.

| Variable | Value |
|---|---|
| `DEEPGRAM_API_KEY` | Deepgram key |
| `GOOGLE_API_KEY` | Google AI Studio key (Gemini free tier) |
| `GEMINI_MODEL` | optional, default `gemini-3.5-flash-lite` |
| `GEMINI_THINKING_BUDGET` | optional, default `-1` (no thinking config; Gemini 3.5 rejects a budget of 0); `>= 0` sends `thinking_budget` for older models |
| `ANTHROPIC_API_KEY` | Claude key, used only when Gemini fails (set a monthly spend limit in the Anthropic console) |
| `ANTHROPIC_MODEL` | optional, default `claude-haiku-4-5` |
| `DATABASE_URL` | same Neon connection string |
| `APP_ENV` | `production` |
| `DEMO_MODE` | `true` |
| `DEMO_MAX_CALL_SECONDS` | optional, default 180 (keep it equal to the API's) |
| `AGENT_IDLE_PROCESSES` | `1` (each idle job process loads the embedding model; keeps memory low) |

Leave `GROQ_API_KEY`, `OPENAI_API_KEY` and every `TWILIO_*` / `LIVEKIT_SIP_TRUNK_ID` unset. With no
Groq key the post-call summary uses the same Gemini → Haiku chain.

At startup the worker logs the active chain, e.g. `LLM chain: gemini(gemini-3.5-flash-lite) -> anthropic(claude-haiku-4-5)`.

## One-off steps after the Neon database exists

From `backend/` on a laptop with the full dev venv (`pip install -r requirements.txt`). This
creates the pgvector extension and every table, then loads the clinic knowledge base with local
embeddings (fastembed, no API calls):

```bash
cd backend
DATABASE_URL='<Neon connection string>' PYTHONPATH=. .venv/bin/python scripts/migrate.py --ingest
```

It logs the pgvector version (needs ≥ 0.8) and the tables. Both steps are idempotent; re-run
`scripts/migrate.py` (without `--ingest`) after any schema change, because the API skips
`create_tables` in production. To reload the knowledge base only:
`DATABASE_URL='…' PYTHONPATH=. .venv/bin/python -m knowledge.ingest` (it needs LiveKit values in
the environment or `.env`; `migrate.py` fills placeholders itself).

## Deploying

**API.** Import the repository into Vercel with the repository root as Root Directory. Vercel
detects FastAPI from `pyproject.toml` (`[tool.vercel] entrypoint = "index:app"`), installs only
the light runtime dependencies listed there (no livekit-agents, fastembed or ONNX), and uses
Python from `.python-version`. Check `https://<api>/health`.

**Frontend.** A second Vercel project from the same repository with Root Directory `frontend`.

**Agent.** With the LiveKit CLI logged in (`lk cloud auth`), from the repository root:

```bash
lk agent create backend --region us-east --secrets-file <path-to-secrets.env>   # first time; writes backend/livekit.toml
lk agent deploy backend                                                         # later updates
```

Keep the secrets file outside the repository (or make sure it is git-ignored). The build context is `backend/` (the root `pyproject.toml` is the slim Vercel API list, so `lk`
must point at `backend/`, whose `requirements.txt` names `livekit-agents`); it
installs `backend/requirements.txt` and bakes the turn-detector and embedding weights into the
image so a cold start doesn't download them. Commit the generated `livekit.toml`. On the Build
plan an idle agent scales to zero, so the first call after a quiet spell waits 10–20 seconds;
the caller page says so while it waits.

**LiveKit webhook (optional).** Point the project's webhook at `https://<api>/api/webhook`. The
API already marks calls active when it issues the token and the agent marks them ended.

## Kill switch and caps

Change the variable in the Vercel API project's settings and redeploy (Vercel applies
environment changes on the next deployment: **Deployments → … → Redeploy**):

- Pause all new calls: `DEMO_CALLS_ENABLED=false` (callers see "The live demo is paused").
- Change caps: `DEMO_CALLS_PER_IP_PER_DAY`, `DEMO_CALLS_PER_DAY`.

Calls already in progress still end at `DEMO_MAX_CALL_SECONDS`. To stop the agent entirely,
scale it down or delete it in LiveKit Cloud.
