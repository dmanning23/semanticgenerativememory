# SGMem: Semantic Generative Memory

**A self-hosted memory layer for AI chat clients.** Point any OpenAI-compatible
client at SGMem instead of your model server, and the assistant starts
remembering you across sessions and across clients. You don't type anything
extra, and nothing leaves your machine unless you choose to send it.

> [!WARNING]
> **Pre-alpha.** SGMem is in Phase 1 of 6. The service skeleton, database and
> CI run today, but it does not proxy chat or remember anything yet. See
> [Status](#status) for what works.

---

## Why

Chat assistants forget you when a session ends. The memory features that do
exist are tied to one vendor's app, hidden from you, and stored on someone
else's servers. SGMem puts memory in the network path instead:

- **Works with any client.** LibreChat, Open WebUI, or anything that speaks
  the OpenAI API. Setup is one base-URL change.
- **Works with any model.** Ollama, llama.cpp, vLLM, LM Studio, or a cloud API.
- **Yours to inspect.** A local web UI shows what SGMem knows, where each fact
  came from, and lets you edit or permanently delete it.

## How it works

SGMem is an OpenAI-compatible proxy that sits between a chat client and a
model server. One Python image runs in two roles beside Postgres:

```
┌─────────────┐        ┌──────────────── SGMem ────────────────┐        ┌──────────────┐
│ Chat client │  chat  │ api  (request path)                   │  chat  │ Model server │
│ LibreChat,  │───────▶│ auth → recall → inject → stream       │───────▶│ Ollama, vLLM,│
│ Open WebUI… │◀───────│ → record turns                        │◀───────│ cloud API    │
└─────────────┘ stream │      │ reads memories                 │ stream └──────────────┘
                       │      │ writes turns, queues jobs      │                ▲
                       │      ▼                                │                │
                       │ Postgres + pgvector                   │                │
                       │ memories · vectors · turns ·          │                │
                       │ provenance · job queue                │                │
                       │      ▲                                │                │
                       │      │ all memory writes              │  memory model  │
                       │ worker  (background)                  │────────────────┘
                       │ extract · consolidate · reflect ·     │
                       │ decay · retention · forget            │
                       └───────────────────────────────────────┘
```

**On each request (`api`):** authenticate the SGMem key, find the relevant
memories (vector search ranked by relevance, importance and recency, plus a
small always-on core profile), insert them as a labelled block just before
your latest message, stream the model's reply back unchanged, and record the
new turns.

**In the background (`worker`):** once a conversation goes idle, extract
atomic facts from it, reconcile them with what is already known, and
periodically reflect, decay and clean up.

### What it adds to Generative Agents

SGMem builds on the memory model from
[Generative Agents](https://arxiv.org/abs/2304.03442) (Park et al., 2023): a
stream of memories scored by relevance, importance and recency, plus higher-level
reflections. That model was built for simulated characters. A real person's
memory also needs:

| Problem | SGMem's answer |
| --- | --- |
| Facts change ("moved to Denver") | **Consolidation** decides ADD / UPDATE / INVALIDATE / NOOP for each new fact. Superseded facts get a `valid_to` date and stay as history. They are never overwritten. |
| Facts expire | **Validity intervals** on every memory, so a past fact is never offered as a current one. |
| Memory grows without bound | **Forgetting**: unused, low-importance memories decay to an archive. Raw transcripts expire after a retention period. |
| Inferences can be wrong | **Reflection with provenance**: every inferred belief links to the facts it came from, is labelled "inferred", is weighted below stated facts, and is deleted when its sources are. |
| Importance scores vary from model to model | Importance, sensitivity and query-rewrite decisions come from **Laya**, a small classifier running locally on CPU, not from the chat model. |

## Design principles

- **Chat always works.** Every memory step on the request path has a
  timeout. If one fails, SGMem logs the error and forwards the request without
  memory. Authentication is the only step that can reject a request.
- **The request path never writes memories.** All writes happen in the
  worker, so a slow extraction never delays a reply.
- **Prompts stay cacheable.** Memories go immediately before the latest user
  message, never into the system prompt. Earlier tokens don't change between
  turns, so KV-cache and provider prompt caching keep working.
- **Local by default.** Embeddings and Laya run locally. Using a cloud
  memory model needs an explicit opt-in.
- **Privacy by construction.** Conversation text, memories and keys are never
  logged. A secret-stripping pass runs before any text reaches the memory
  model. Off-the-record conversations are never stored. Forgetting a memory
  removes its vectors, source turns and dependent reflections in one
  transaction.
- **Isolation by default.** Every user-data query goes through one
  data-access layer that filters by user. Postgres row-level security backs
  it up.
- **Measured, not guessed.** An eval harness (a LongMemEval subset plus
  hand-written scenarios) gates each phase. Scoring weights and thresholds
  change only with an eval run that shows the effect.

## Status

v1 is built in six phases. Each phase ends at a gate measured by the eval
harness.

| Phase | Delivers | Status |
| --- | --- | --- |
| 1. Pass-through proxy | Repo scaffold, identity and per-user data access, streaming proxy, conversation tracking, eval baseline | **In progress**: scaffold done, identity next |
| 2. Extract and recall | Embeddings, Laya, job queue, fact extraction, recall and injection, web UI | Planned |
| 3. Consolidation | Contradiction handling and fact history | Planned |
| 4. Forgetting | Decay and archive, transcript retention, the forget cascade | Planned |
| 5. Reflection | Reflections with provenance, plus an ablation to decide the default | Planned |
| 6. Release | Packaging, setup guides, several weeks as a daily driver | Planned |

The full design is in the [architecture plan](docs/SGMem%20v1%20architecture%20plan.md),
and the work packages are in the [implementation plan](docs/SGMem%20v1%20implementation%20plan.md).

## Quick start

What runs today is the service skeleton: an `api` with a health check, a
`worker` stub, and Postgres with pgvector. You need Docker with Compose.

```bash
git clone https://github.com/dmanning23/semanticgenerativememory.git
cd semanticgenerativememory
cp .env.example .env          # optional: set POSTGRES_PASSWORD
docker compose up --build
```

Once it's up, in another terminal:

```bash
curl http://127.0.0.1:8000/healthz
# {"status":"ok","database":"ok"}
```

The `api` container runs database migrations on start. It binds to localhost
only.

## Configuration

Settings come from environment variables prefixed `SGMEM_`, or from a `.env`
file. [`.env.example`](.env.example) lists the current ones. Under Docker
Compose, only `POSTGRES_PASSWORD` is read from `.env`. The `SGMEM_*` values
apply when you run SGMem directly with `uv run sgmem …`.

## Development

Requirements: Python 3.12, [uv](https://docs.astral.sh/uv/), and Docker for
the integration tests.

```bash
uv sync                                            # install dependencies
uv run ruff check . && uv run ruff format --check .
uv run mypy src
uv run pytest tests/unit
uv run pytest tests/integration                    # starts Postgres via testcontainers
uv run alembic upgrade head                        # apply migrations to SGMEM_DATABASE_URL
uv run sgmem --help                                # api | worker | migrate
```

CI runs lint, type checks, unit and integration tests, and a Compose smoke
test on every pull request.

**How the work is organised.** The implementation plan is split into work
packages (WP). Each WP gets one branch and one pull request, starts from a
written design in [`docs/superpowers/`](docs/superpowers/), and writes its
"done when" checks as failing tests first. Most of the implementation is
written with Claude Code, working from those plans. The architecture plan is
the source of truth.

**Stack.** Python 3.12, FastAPI, httpx, SQLAlchemy 2 (async) with asyncpg,
Postgres 17 with pgvector, Alembic. Later phases add Procrastinate (job
queue), fastembed (ONNX embeddings), Laya (ONNX classifier), and Jinja2 with
HTMX for the web UI. There is no JavaScript build step.

## Repository layout

```
src/sgmem/
  app.py       FastAPI app factory           ✓
  cli.py       sgmem api | worker | migrate  ✓
  config.py    settings (env vars / .env)    ✓
  store/       database and data access      ✓ (started)
  proxy/       auth, request pipeline, streaming
  memory/      retrieval, ranking, injection
  jobs/        extract, consolidate, reflect, decay, forget
  adapters/    chat, memory model, embeddings, Laya
  ui/          web UI
migrations/    Alembic                       ✓
tests/         unit/ and integration/        ✓
evals/         scenarios and runner
docs/          architecture and implementation plans, WP designs
```

✓ = exists today. The rest is planned.

## License

[Apache 2.0](LICENSE)
