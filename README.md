# June AI backend

FastAPI service that runs a LangGraph agent on local or hosted models you choose.

## Run

```bash
ollama pull qwen3.5:0.8b      # or set JUNE_MODEL to another pulled model (Ollama must be running)
cp .env.example .env          # optional, see below
uv run fastapi dev            # http://127.0.0.1:8000  (docs at /docs)
```

## Who can use it

Only June's web app. Every `/api/*` request needs the `X-June-Service-Key` header with `JUNE_SERVICE_KEY`; the web
app (which has the login) adds it from its server, and browsers never call this backend. Without a key set the API
only answers this computer, and with `JUNE_ENV=production` it won't start without one. See [SECURITY.md](SECURITY.md)
before deploying.

## Agents

| Agent | Does | Tools from | Asks you first |
|---|---|---|---|
| Coordinator | Talks to you, answers simple things itself, hands the rest on | the others (as `ask_*` tools) | |
| Money Manager | Accounts (with bank details), categories, transactions, reports | `finance` | changes and deletions |
| Memorizer | Notes you ask it to keep, reminders to your Telegram | `notes` | changing a note; deleting a note, cancelling a reminder |
| Task Manager | Events in your Google Calendar | `calendar` | adding or changing an event; deleting one |
| Dynamic helper | A one-off helper the Coordinator describes for a job that crosses areas | any of the above, chosen by name | every write, no exceptions |

Each agent has its own model (Models below). The Dynamic helper can only be given tools from the lists above, cannot
call other agents, and stops after 8 model calls and 10 tool calls.

## Configuration (env vars or `.env`)

| Variable | Default | Purpose |
|---|---|---|
| `JUNE_MODEL` | `qwen3.5:0.8b` | Ollama model created on the first start; after that, models are managed in the app (see Models below) |
| `JUNE_REASONING` | `true` | Whether that first model streams its thinking |
| `OLLAMA_BASE_URL` | Ollama default | Address for that first model, only if Ollama is not on `localhost:11434` |
| `JUNE_TOKEN_KEY` | none | Encrypts the API keys saved for hosted models. Needed only to save a key. Make one: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Lose it and saved keys must be entered again |
| `JUNE_SERVICE_KEY` | — | Shared with the web app; required on every API request (≥ 32 characters) |
| `JUNE_ENV` | `development` | `production` requires the key, hides `/docs`, turns tracing off by default |
| `JUNE_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Host names answered in production |
| `MONGODB_URI` | none (required) | MongoDB Atlas connection string; also read from `atlas-credentials.env` |
| `MONGODB_DB` | `june_ai` | Database for money-management data |
| `JUNE_AGENT_TRACE` | `summary` | Log each agent run: `off` (errors only), `summary`, or `full` (see below) |
| `JUNE_AGENT_TRACE_MAX_CHARS` | `1500` | Cut long values in the trace |
| `JUNE_AGENT_TRACE_FILE` | none | Also append the trace as JSON lines to this file |
| `MCP_API_KEY` | none | Bearer token for the MCP HTTP endpoints; they are off unless it is set and 32+ characters |
| `MCP_API_KEY_SCOPES` | `finance:read,finance:write` | What that key may do (`finance:delete` adds the confirm-first delete tools) |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | none | Where reminders are sent (see Notes and reminders). Without both, reminders are saved but never sent |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI` | none | Google Calendar (see Calendar). `JUNE_TOKEN_KEY` is needed too, to keep the permission encrypted |
| `JUNE_TIMEZONE` | this computer's | What "today" means to the agents, e.g. `Asia/Colombo`. Dates are stored in UTC either way |

## Money management API (`/api/v1`, docs at `/docs`)

Needs MongoDB with transaction support (Atlas works; a standalone `mongod` does not).
Layers: `routes` → `controllers` → `services` → `repositories` (only repositories touch the DB).

| Resource | Endpoints |
|---|---|
| `/money-sources` | `POST`, `GET ?is_active=`, `GET/PATCH/DELETE /{id}`, `GET /{id}/account-number` (the only place the full number is returned) |
| `/categories` | `POST`, `GET ?category_type=&is_active=`, `GET/PATCH/DELETE /{id}` |
| `/transactions` | `POST`, `GET ?q=&source_id=&category_id=&transaction_type=&status=&date_from=&date_to=&limit=&offset=`, `GET/PATCH/DELETE /{id}` |
| `/transactions/summary` | `GET` with the list filters: completed inflow/outflow/net and counts |
| `/transactions/export` | `GET` with the list filters: CSV download |
| `/transactions/monthly` | `GET ?months=6` (1–24): completed inflow/outflow per UTC month, zero-filled |
| `/transactions/by-category` | `GET ?category_type=expense&date_from=&date_to=`: completed totals per category |

- `DELETE` on sources and categories only marks them inactive; `DELETE` on a transaction removes it.
- A money source's `current_balance` only changes through `completed` transactions. Creating, editing
  (including completing or cancelling) and deleting a transaction update the balance in the same
  database transaction. Balances may go negative.
- Income/expense transactions need a matching category type; adjustments take no category and need a
  description. Inactive sources and categories cannot be used on new transactions.
- Bank and e-wallet sources can hold a bank name, branch, account holder and account number. The number is
  encrypted with `JUNE_TOKEN_KEY`; responses (and the AI's tools) only show `•••• 1234`. June keeps no card details.
- Every error uses one envelope: `{"error": {"code", "message", "fields": [{"field", "message"}] | null}}`.
  `404 not_found`, `409 conflict`, `422 validation_error` / `business_rule`, `503 service_unavailable`
  (database problems) and `500 internal_error`. 5xx messages are generic; details are only logged.
- Amounts are decimals with at most 2 places and are returned as strings.

## MCP servers (`/mcp/<name>`)

`src/june_backend/mcp_server/` holds the MCP servers built with [FastMCP](https://gofastmcp.com). They are
another way into the same code as the REST API: each tool calls the existing controller, so services,
repositories and business rules are shared and nothing is duplicated. `core/` has the shared security and
error handling; each server (today only `finance`) is a package beside it, registered in `SERVER_BUILDERS`.

Two instances of each server are built from the same tools:

- **In the chat agent**, in this process: no network and no key. The Money Manager gets the finance tools
  listed in `agent/agents/money.py`. Reads and `record_transaction` run straight away; every other change asks
  you first (see Approvals).
- **Over HTTP** at `/mcp/finance/` for outside clients (Claude Desktop, scripts). Needs
  `Authorization: Bearer <MCP_API_KEY>`; each tool needs the matching scope, and tools the key can't use are
  not listed. Use HTTPS if it is reachable beyond localhost.

Finance tools: `list_money_sources`, `list_categories`, `search_transactions` (max 25 per
page), `get_transaction`, `get_summary`, `get_monthly_cashflow`, `get_spending_by_category` (`finance:read`);
`create_*`/`update_*` for sources and categories, `record_transaction`, `update_transaction`
(`finance:write`); `delete_transaction`, `deactivate_money_source`,
`deactivate_category` (`finance:delete`). The last three ask the user to confirm and do nothing if the client
can't ask or the answer isn't a clear yes.

Errors reach the model as short safe messages (what is wrong and what to try), never stack traces, database
details or the rejected input. Every call is logged as `tool=… caller=… outcome=… duration_ms=…`, without
arguments. Calls are rate limited to about 5 per second.

## Notes and reminders (`/api/v1/notes`, `/api/v1/reminders`)

The Memorizer keeps what you tell it to remember (**notes**) and sends **reminders** to your Telegram. A note is
only ever saved because you asked; the conversation itself is a *thread*, kept separately.

- **Notes:** `POST/GET /notes` (`?q=` searches, `?pinned=`), `GET/PATCH/DELETE /notes/{id}`. Search matches
  whole words (with stemming) and falls back to text containing what you typed, which is plenty for a personal
  list. Saving the same text twice keeps one note. Pinned notes are always in front of the Coordinator.
  The agent will not keep passwords or card numbers.
- **Reminders:** `POST/GET /reminders` (`?status=`), `GET /reminders/{id}`, `POST /reminders/{id}/snooze`,
  `DELETE /reminders/{id}` (cancels, keeps the record). A time without a UTC offset means your own clock
  (`JUNE_TIMEZONE`). Repeats: daily, weekly, monthly, yearly, always at the same time of day by your clock.
- **Delivery:** a check every 30 seconds, started with the app. It only needs outbound internet (no public
  address). Reminders that came due while the app was off are sent at startup and say they are late. Each
  reminder is claimed atomically before it is sent, so it is never sent twice by two checks; a send that
  fails is retried (up to 5 times, 5 minutes apart), then given up on. If the app dies between sending and
  recording it, one message can repeat. No model is involved in sending.
- **Telegram:** talk to @BotFather, `/newbot`, put the token in `.env` as `TELEGRAM_BOT_TOKEN`, send your bot any
  message, then find your chat id with `uv run python -m june_backend.telegram_chat` and set `TELEGRAM_CHAT_ID`.
  `GET /reminders/delivery` says whether it is set up; `POST /reminders/delivery/test` sends a test message.
- **Chatting in Telegram:** once `TELEGRAM_CHAT_ID` is set, message your bot as you would in the app. It is the same
  Coordinator and agents. Conversations are kept per day (thread `telegram-YYYYMMDD`, visible in the web app's
  history too). Questions to approve arrive as messages with Approve and Reject buttons (editing the values is
  only possible in the web app). Only your own private chat is heard; anything else is ignored. The app listens by
  asking Telegram for new messages, so it needs no public address, and messages sent while the app was off are
  answered when it starts. **Run only one copy of the backend**: two cannot listen to the same bot at once.
- **On Vercel** (or any host that only runs while answering a request, detected by `VERCEL=1`) nothing runs in the
  background. Set `TELEGRAM_WEBHOOK_SECRET` and `CRON_SECRET` (see `.env.example`), run
  `uv run python -m june_backend.scripts.telegram_webhook set https://<backend>` once so Telegram calls
  `/hooks/telegram`, and have a scheduler (e.g. cron-job.org) call `/hooks/cron` every minute with
  `Authorization: Bearer <CRON_SECRET>`: it sends due reminders and deletes expired account-number messages.
  `... telegram_webhook delete` switches the bot back to polling for running on your computer.
- **Telegram shortcuts** (handled by the app, never sent to the AI): `/new` starts a fresh conversation (a new day
  does too); `/note <text>` and `/pin <text>` save a note word for word, so a password never reaches the hosted
  model; `/account` lists accounts and `/account <name>` sends that account's full number as a spoiler that is
  deleted after 2 minutes; `/reminders` lists what's coming up with Snooze and Cancel buttons. Delivered reminders
  have buttons to be reminded again (10 min, 1 hour, tomorrow 9:00) or mark them done. `/help` lists them.
- **Approvals:** saving a note and creating or moving a reminder run straight away. Changing a note asks you to
  approve, edit or reject; deleting a note and cancelling a reminder ask you to confirm.
- A second MCP server, `notes`, exposes the same tools (`notes:read`, `notes:write`, `notes:delete`) at
  `/mcp/notes/` when `MCP_API_KEY` is set and its scopes include them.

## Calendar (`/api/v1/integrations/google`)

The Task Manager looks at and changes events in your primary Google Calendar. Events only: no tasks, no
other calendars, and no invitations are ever sent.

**Set up once**
1. In [Google Cloud](https://console.cloud.google.com/), create a project, enable the *Google Calendar API*, and create
   an *OAuth client ID* of type *Web application*.
2. Add the web app's `http://localhost:3000/api/integrations/google/callback` to its authorized redirect URIs (or the
   address you set in `GOOGLE_REDIRECT_URI`).
3. Set the *OAuth consent screen* to **In production**. In *Testing*, Google expires the permission after 7 days
   and Calendar silently stops working each week. (For your own account the "unverified app" warning is fine.)
4. Put `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in `.env`, and make sure `JUNE_TOKEN_KEY` is set.
5. In the web app, open Settings → Connections and press **Connect**.

- `GET /integrations/google/status` says whether it is set up and connected; `DELETE /integrations/google`
  disconnects and cancels the permission with Google.
- Only the scope `calendar.events` is asked for. The refresh token is saved encrypted; nothing else is kept.
- **Approvals:** looking at the calendar and finding free time run straight away. Adding or changing an event asks
  you to approve, edit or reject; deleting one asks you to confirm. Events are created with a fixed id derived
  from their title and time, so a retry can't add a duplicate.
- Times without a UTC offset are on your clock (`JUNE_TIMEZONE`); free time is looked for between 08:00 and 20:00.
- If access is taken away or expires, the agent says so and gives the connect address again.
- Text in event titles and descriptions is treated as data, never as instructions; approvals are the real barrier.
- A third MCP server, `calendar` (`calendar:read`, `calendar:write`, `calendar:delete`), exposes the same tools.

## Models (`/api/v1/llm-models`, `/api/v1/agent-models`)

Add any model and choose one per agent, from the app (`/settings/models` in the frontend) or the API. Changes
apply from the next message, with no restart. On the first start one Ollama model is created from `JUNE_MODEL`
and given to every agent.

- **Providers:** Ollama, Anthropic, OpenAI, Google (Gemini), and any OpenAI-compatible server (OpenRouter, Groq,
  LM Studio, vLLM, ...) given its address. `reasoning` only applies to Ollama.
- **API keys** are saved encrypted with `JUNE_TOKEN_KEY`, are never returned (only `has_api_key`), and are
  removed from error messages. Models that need no key (Ollama, most local servers) work without
  `JUNE_TOKEN_KEY`.
- **Test first:** `POST /llm-models/{id}/test` asks the model to call a tool and remembers the answer. Every
  agent calls tools, so only a model that passed can be chosen. Changing a model's name, address or key means
  testing it again. An unreachable model is reported but not judged.
- **Fallback:** an agent can name a second model that answers if the first fails. A hosted fallback behind a
  local main model means your messages can leave this computer, so the app warns about it.
- A model an agent uses (as main or fallback) can't be deleted. Editing a model an agent already uses does not
  unassign it, so test it again afterwards.
- `is_local` says whether a model runs on this computer (Ollama, or a server on `localhost`).

## Approvals

Before the Money Manager changes something, the run stops and asks you. The question is streamed as a
`data-approval` part (`{ interruptId, kind, tool, args | message, decisions }`), and the thread waits, even
across a page reload or a backend restart. `GET /threads/{id}/messages` includes the open questions.

| Action | You are asked |
|---|---|
| Reads, `record_transaction` | never |
| Update a transaction; create or update a money source or category | `kind: "action"`: approve, edit the values, or reject |
| Delete a transaction; deactivate a money source or category | `kind: "confirm"`: approve or reject (the tool names exactly what it will change) |

- Answer with `POST /chat/ui-stream` and `{ "id": "...", "resume": { "<interruptId>": { "type": "approve" } } }`
  (`edit` takes `args`, `reject` takes an optional `message`). Every open question must be answered in the same
  request; stale, repeated or partial answers are refused and run nothing.
- While a question is open, a new message is refused until it is answered.
- A tool is gated by what it is (its MCP hints), not by being on a list: a new write tool is gated
  automatically, and a tool that doesn't say what it does is not given to the agents at all.
- The Money Manager's own tool calls are shown in the stream as tool parts; they are not kept in the saved
  thread, which holds only the Coordinator's steps.

## Debugging an agent run

Every chat request logs a trace tagged with a run id, so you can see where a run goes wrong:

```
[8f3a1c] USER    How much did I spend on food?
[8f3a1c] LLM ->  2 messages, 13 tools
[8f3a1c] LLM <-  1741ms, 1550 in / 99 out tokens, tool_calls=[get_spending_by_category]
[8f3a1c] TOOL -> get_spending_by_category
[8f3a1c] TOOL <- get_spending_by_category ok (128ms)
[8f3a1c] LLM <-  2118ms, 1801 in / 181 out tokens, final answer
[8f3a1c] DONE    2 llm calls, 1 tool calls, 4.0s
```

`JUNE_AGENT_TRACE=full` adds the system prompt, the latest messages sent to the model, its reasoning and answer,
and each tool's arguments and result. That is your personal financial data, so leave it off when sharing logs.
Failures are always logged, whatever the level: LLM errors (Ollama down, model not pulled), tool errors
(`TOOL !!` / `TOOL <- … error`, with the message the model saw), and calls to unknown or disallowed tools.
The MCP audit line (`tool=… caller=…`) never contains arguments; it also covers external MCP clients.

## Endpoints

- `POST /api/v1/chat/ui-stream`: used by the frontend (`useChat`). Body is `{ id, message }`: the chat
  id (letters, digits, `-` and `_`, up to 100) and only the newest user message. Or `{ id, resume }` to
  answer the questions a run is waiting on (see Approvals). The backend keeps the
  conversation under that id, in MongoDB (`agent_checkpoints` and `agent_checkpoint_writes`), so it survives
  a restart. A new id starts a new thread. Streams the
  [AI SDK UI Message Stream](https://ai-sdk.dev/docs/ai-sdk-ui/stream-protocol): reasoning,
  text, tool calls and tool results.
- `GET /api/v1/threads`: conversations, most recently used first. A thread is named after its first message.
- `GET /api/v1/threads/{id}/messages`: the conversation as AI SDK UI messages, to show it again.
- `DELETE /api/v1/threads/{id}`: removes the conversation and its saved messages.

Threads:

- One run per thread at a time. A second message sent while the first is still running gets an error
  reply, and deleting a running thread returns `409`.
- Each agent stops after a fixed number of model calls and tool calls (Coordinator 10 and 6, Money Manager
  12 and 12), so a model stuck in a loop can't fill a saved thread with failed calls. The reply says so.
- If a run is cut off while a tool is running (the browser closes, the backend stops), the next message
  first marks those tool calls as interrupted. Hosted models reject a conversation where a tool call has
  no result.
- Nothing prunes old conversations; delete the ones you don't need.
