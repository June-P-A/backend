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

## Endpoints

- `POST /api/v1/chat/ui-stream`: used by the frontend (`useChat`). Body is the AI SDK
  `{ id, messages, trigger, messageId }`; the whole history is resent each turn, so the
  server keeps no state. Streams the
  [AI SDK UI Message Stream](https://ai-sdk.dev/docs/ai-sdk-ui/stream-protocol): reasoning,
  text, tool calls and tool results.
- `POST /api/v1/chat/stream`: original single-message endpoint with custom SSE events
  (`status`, `token`, `done`, `error`).
