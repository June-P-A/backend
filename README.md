# June AI backend

FastAPI service that runs a LangGraph calculator agent on a local Ollama model.

## Run

```bash
ollama pull qwen3.5:0.8b      # or set JUNE_MODEL to another pulled model
cp .env.example .env          # optional, see below
uv run fastapi dev            # http://127.0.0.1:8000  (docs at /docs)
```

## Configuration (env vars or `.env`)

| Variable | Default | Purpose |
|---|---|---|
| `JUNE_MODEL` | `qwen3.5:0.8b` | Ollama model for the agent |
| `JUNE_REASONING` | `true` | Stream the model's thinking (thinking-capable models only) |
| `OLLAMA_BASE_URL` | Ollama default | Only if Ollama is not on `localhost:11434` |
| `CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | Browser origins allowed to call the API |
| `MONGODB_URI` | none (required) | MongoDB Atlas connection string; also read from `atlas-credentials.env` |
| `MONGODB_DB` | `june_ai` | Database for money-management data |
| `JUNE_AGENT_TRACE` | `summary` | Log each agent run: `off` (errors only), `summary`, or `full` (see below) |
| `JUNE_AGENT_TRACE_MAX_CHARS` | `1500` | Cut long values in the trace |
| `JUNE_AGENT_TRACE_FILE` | none | Also append the trace as JSON lines to this file |
| `MCP_API_KEY` | none | Bearer token for the MCP HTTP endpoints; they are off unless it is set and 32+ characters |
| `MCP_API_KEY_SCOPES` | `finance:read,finance:write` | What that key may do (`finance:delete` adds the confirm-first delete tools) |
| `MCP_AGENT_TOOLS` | reads + `record_transaction` | Tools the in-app chat agent may use (`*` = all that need no confirmation) |

## Money management API (`/api/v1`, docs at `/docs`)

Needs MongoDB with transaction support (Atlas works; a standalone `mongod` does not).
Layers: `routes` → `controllers` → `services` → `repositories` (only repositories touch the DB).

| Resource | Endpoints |
|---|---|
| `/money-sources` | `POST`, `GET ?is_active=`, `GET/PATCH/DELETE /{id}` |
| `/cards` | `POST`, `GET ?source_id=&is_active=`, `GET/PATCH/DELETE /{id}` |
| `/categories` | `POST`, `GET ?category_type=&is_active=`, `GET/PATCH/DELETE /{id}` |
| `/transactions` | `POST`, `GET ?q=&source_id=&card_id=&category_id=&transaction_type=&status=&date_from=&date_to=&limit=&offset=`, `GET/PATCH/DELETE /{id}` |
| `/transactions/summary` | `GET` with the list filters: completed inflow/outflow/net and counts |
| `/transactions/export` | `GET` with the list filters: CSV download |
| `/transactions/monthly` | `GET ?months=6` (1–24): completed inflow/outflow per UTC month, zero-filled |
| `/transactions/by-category` | `GET ?category_type=expense&date_from=&date_to=`: completed totals per category |

- `DELETE` on sources, cards and categories only marks them inactive; `DELETE` on a transaction removes it.
- A money source's `current_balance` only changes through `completed` transactions. Creating, editing
  (including completing or cancelling) and deleting a transaction update the balance in the same
  database transaction. Balances may go negative.
- Income/expense transactions need a matching category type; adjustments take no category and need a
  description. A card must belong to the transaction's money source. Inactive sources, cards and
  categories cannot be used on new transactions.
- Cards can only be linked to bank or e-wallet sources; a source with active cards can't become `cash`.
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

- **In the chat agent**, in this process: no network and no key. The agent only gets the tools listed in
  `MCP_AGENT_TOOLS`, and never a tool that deletes or deactivates anything (it can't ask you to approve yet).
- **Over HTTP** at `/mcp/finance/` for outside clients (Claude Desktop, scripts). Needs
  `Authorization: Bearer <MCP_API_KEY>`; each tool needs the matching scope, and tools the key can't use are
  not listed. Use HTTPS if it is reachable beyond localhost.

Finance tools: `list_money_sources`, `list_cards`, `list_categories`, `search_transactions` (max 25 per
page), `get_transaction`, `get_summary`, `get_monthly_cashflow`, `get_spending_by_category` (`finance:read`);
`create_*`/`update_*` for sources, cards and categories, `record_transaction`, `update_transaction`
(`finance:write`); `delete_transaction`, `deactivate_money_source`, `deactivate_card`,
`deactivate_category` (`finance:delete`). The last four ask the user to confirm and do nothing if the client
can't ask or the answer isn't a clear yes.

Errors reach the model as short safe messages (what is wrong and what to try), never stack traces, database
details or the rejected input. Every call is logged as `tool=… caller=… outcome=… duration_ms=…`, without
arguments. Calls are rate limited to about 5 per second.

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

- `POST /api/v1/chat/ui-stream`: used by the frontend (`useChat`). Body is the AI SDK
  `{ id, messages, trigger, messageId }`; the whole history is resent each turn, so the
  server keeps no state. Streams the
  [AI SDK UI Message Stream](https://ai-sdk.dev/docs/ai-sdk-ui/stream-protocol): reasoning,
  text, tool calls and tool results.
- `POST /api/v1/chat/stream`: original single-message endpoint with custom SSE events
  (`status`, `token`, `done`, `error`).
