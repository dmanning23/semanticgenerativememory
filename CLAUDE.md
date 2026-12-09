# SGMem

SGMem (Semantic Generative Memory) is a self-hosted memory layer for AI chat clients. It runs as an
OpenAI-compatible proxy between clients (LibreChat, Open WebUI, any
OpenAI-compatible client) and a model server (Ollama, llama.cpp, vLLM, or a
cloud API). It extracts facts about the user from conversations, stores them
in Postgres + pgvector, and injects relevant memories into later requests.

The memory model follows Generative Agents (Park et al., 2023), extended with
consolidation, validity intervals, forgetting, and reflection with provenance.

The architecture plan and implementation plan are the source of truth. If a
task conflicts with them, stop and ask; do not silently change an
architecture decision.

## Architecture rules (non-negotiable)

1. **Two roles, one image.** `api` serves the proxy and web UI. `worker` runs
   all background jobs. Both are the same codebase, selected by command.
2. **The hot path never writes memories.** The proxy reads memory, injects it,
   streams the response, and records turns. Extraction, consolidation,
   reflection, decay and forgetting run only in the worker.
3. **Fail open.** After authentication, every hot-path step (embedding,
   search, Laya, query rewrite, recording) has a timeout. On failure, log it
   and forward the request without memory. Chat must always work. The only
   step that fails closed is authentication (401).
4. **Every user-data query goes through `store/` and filters by `user_id`.**
   No raw SQL against user tables outside the data-access module. Postgres
   row-level security is the backstop, not the primary control.
5. **All model calls go through `adapters/`.** Chat upstream, memory model,
   embeddings and Laya each sit behind an adapter. No direct HTTP calls to a
   model provider anywhere else.
6. **Memories are never deleted by consolidation.** Superseded facts get
   `valid_to`; decay moves memories to the archive tier. Only the forget job
   and the decay hard-delete threshold remove rows.
7. **Forget is one transaction.** Deleting a memory removes its vectors,
   source turns and every reflection that cites it, atomically.
8. **Inject before the latest user message.** The memory block goes
   immediately before the newest user turn, never into the system prompt,
   so prompt prefixes stay cacheable.
9. **Jobs for one user run one at a time** (per-user lock in the queue).
10. **Store the embedding model with every vector.** Vectors from different
    models are never compared.

## Privacy rules

- Never log conversation text, memory content, API keys or upstream keys.
  Log IDs, counts, timings and error types.
- The regex secret pre-pass runs before any text reaches the memory model.
  Credentials, keys, tokens and full payment numbers are never stored.
- Off-the-record conversations: no turns stored, no extraction. Recall still
  runs.
- Upstream API keys live only in environment configuration, never in the
  database.
- Cloud memory models require an explicit opt-in setting. Embeddings and
  Laya run locally by default.

## Stack

- Python 3.12, FastAPI, uvicorn, httpx (async, streaming)
- SQLAlchemy 2 async + asyncpg, pgvector, Alembic
- Procrastinate (Postgres-backed job queue)
- fastembed (ONNX) for default embeddings; `laya` (ONNX, CPU) for importance,
  sensitivity and rewrite gating
- Jinja2 + HTMX for the web UI; no JavaScript build step
- uv, ruff, mypy, pytest + pytest-asyncio, testcontainers (Postgres)

## Repository layout

```
src/sgmem/
  config.py    settings (pydantic-settings, env vars / .env)
  cli.py       users, keys, maintenance commands
  app.py       FastAPI app factory
  proxy/       auth, conversation identity, request pipeline, streaming
  memory/      retrieval, ranking, injection format, core profile
  jobs/        extract, consolidate, reflect, decay, retention, reembed, forget
  adapters/    llm, embeddings, laya
  store/       models, data-access module, RLS helpers
  ui/          routes, templates, HTMX partials
migrations/    Alembic
evals/         scenarios (YAML), LongMemEval subset, runner, reports
tests/         unit/ and integration/ (real Postgres)
```

## Commands

```bash
uv sync                                  # install dependencies
uv run ruff check . && uv run ruff format --check .
uv run mypy src
uv run pytest tests/unit
uv run pytest tests/integration          # needs Docker for testcontainers
docker compose up --build                # api + worker + db
uv run alembic upgrade head
uv run python -m evals.runner --help
```

## How to work in this repo

- Work comes from the implementation plan as work packages (WP). One WP =
  one branch = one pull request. Name branches `wp-<n.n>-<short-name>`.
- Start in plan mode. Propose files to touch, interfaces to add, and tests to
  write before writing code.
- Write the WP's "done when" checks as failing tests first, then implement.
- Before declaring a WP done, run ruff, mypy and the full test suite, and
  report the results.
- Schema changes always include an Alembic migration with a working
  downgrade.
- Every new failure path in the hot path needs a test proving it fails open.
- Keep changes inside the WP's scope. Note anything else you find as a
  follow-up instead of fixing it in the same PR.

## Conventions

- Async throughout the request path; no blocking calls in route handlers.
- Type hints on all public functions; mypy must pass.
- Pydantic models for every external payload (API requests, LLM JSON output,
  config).
- LLM outputs are parsed against a schema; invalid output is logged and the
  job item is skipped or retried, never partially written.
- Time is UTC everywhere; store `timestamptz`.
- Tests never call real model providers. Use fakes for the LLM adapter, a
  fixture model or stub for embeddings and Laya, and a fake upstream server
  for proxy tests.

## Don't

- Don't add dependencies without saying why in the PR description.
- Don't write to memory tables from `proxy/` or `memory/`.
- Don't put the memory block in the system prompt.
- Don't bypass `store/` "just for a quick query".
- Don't change scoring weights, thresholds or defaults without an eval run
  showing the effect.
