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

## Endpoints

- `POST /api/v1/chat/ui-stream`: used by the frontend (`useChat`). Body is the AI SDK
  `{ id, messages, trigger, messageId }`; the whole history is resent each turn, so the
  server keeps no state. Streams the
  [AI SDK UI Message Stream](https://ai-sdk.dev/docs/ai-sdk-ui/stream-protocol): reasoning,
  text, tool calls and tool results.
- `POST /api/v1/chat/stream`: original single-message endpoint with custom SSE events
  (`status`, `token`, `done`, `error`).
