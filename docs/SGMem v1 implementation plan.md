# SGMem v1 implementation plan

Dec 9, 2026 · @Dan

SGMem v1 is built as 23 work packages across six phases, each sized for one Claude Code session and one reviewed pull request. The architecture and its decisions live in the SGMem v1 architecture plan; this doc says what gets built in what order.

## How to work

Each work package (WP) is one branch, one Claude Code session and one pull request you review before merging. A WP is done only when its "done when" checks pass in CI, not when the code is written.

**Per-package workflow**

1. Start Claude Code in plan mode with the WP's row from this doc. The repo's `CLAUDE.md` carries the architecture rules, so the session starts from them.
2. Review Claude Code's plan before it writes code: files touched, interfaces added, tests it will write. Correct it here; it is cheaper than correcting a PR.
3. Tests first for anything behavioural: the WP's "done when" checks become failing tests, then the implementation makes them pass.
4. Claude Code runs `ruff`, `mypy` and the test suite before declaring done; CI runs them again on the PR.
5. You review and merge. Anything that changes an architecture decision goes back into the architecture plan first.

**Review checklist**

- Every query on user data goes through the data-access module and filters by `user_id`.
- Hot-path code never writes memories and never blocks on the memory model beyond its timeout.
- New failure paths fail open, log, and have a test.
- Schema changes come with an Alembic migration and a downgrade.
- No secrets, keys or conversation text in logs.
- The eval harness still runs; a phase's last WP includes a fresh eval report.

**Phase gates.** A phase ends when its gate from the architecture plan passes on the eval harness. The next phase does not start before that.

## Phase 1: pass-through proxy

Phase 1 delivers a proxy that changes nothing about responses but authenticates, identifies conversations, records turns, and has an eval harness measuring a no-memory baseline.

| WP | Scope | Done when |
| --- | --- | --- |
| 1.1 Repo scaffold | `uv` project, FastAPI app factory, pydantic-settings config, ruff, mypy, pytest, Dockerfile, `compose.yaml` (api, worker stub, db), Alembic baseline, GitHub Actions CI | `docker compose up` brings up a healthy api and db on Linux; CI runs lint, types and tests green |
| 1.2 Identity and data access | `users`, `api_keys` tables; hashed keys; data-access module with mandatory `user_id`; row-level security policies; `sgmem users create` and `sgmem keys create` CLI | A cross-user test (user A cannot read user B's rows, even with a query bug) passes in CI |
| 1.3 Upstream adapter and proxy | OpenAI-compatible adapter (base URL, key, model); `/v1/chat/completions` streaming and non-streaming, `/v1/models`; key auth; timeouts; fail-open scaffolding | LibreChat and Open WebUI chat through SGMem to Ollama and to llama.cpp with byte-identical responses, tool calls included |
| 1.4 Conversations and turns | `conversations`, `turns`, `recall_log` tables; `X-SGMem-Conversation` header; fingerprint fallback; turn hashing and dedupe; off-the-record flag | Resending a full history stores no duplicate turns; an edited early message starts a new conversation; off-the-record turns are not stored |
| 1.5 Eval harness | Scenario format (YAML: sessions, planted facts, questions, expected answers); runner that drives sessions through the proxy and asks questions; exact-match plus LLM-judge scoring; LongMemEval subset loader; first 5 hand-written scenarios; report per run with model versions | A no-memory baseline report exists for the target memory and chat models, stored in the repo |

**Gate.** Both clients work unchanged through SGMem, and the cross-user test runs in CI.

## Phase 2: extract and recall

Phase 2 is the first version that remembers: facts are extracted after a conversation goes idle and recalled into later conversations. It is the largest phase and the one that proves the idea.

| WP | Scope | Done when |
| --- | --- | --- |
| 2.1 Embeddings | Embedding adapter: built-in ONNX (fastembed, small English model) and OpenAI-compatible endpoint; `memory_vectors` with model name and dimensions; HNSW index per model | Embedding a query takes under 50 ms on the Linux dev machine's CPU; switching models writes new vector rows |
| 2.2 Laya module | In-process Laya (ONNX, CPU) with three typed questions: importance bucket, sensitivity label, rewrite gating; temperature-calibration hook; timeouts | Each question returns a label and confidence on fixtures; a Laya failure returns "unknown" instead of raising |
| 2.3 Job queue and worker | Postgres-backed queue (Procrastinate); worker role in Compose; per-user lock; idle-timeout and turn-cap scheduling; jobs yield while the upstream is busy | Two overlapping extract jobs for one user run one after the other; a job killed mid-run is retried |
| 2.4 Extraction | Extraction prompt with JSON schema output (facts, entity tags, validity start); regex secret pre-pass; Laya importance and sensitivity; `memories`, `memory_entities`, `memory_sources` | Planted facts from the 5 hand-written scenarios are extracted; no planted secret is ever stored |
| 2.5 Recall and injection | Candidate vector search; score by relevance, bucket value and recency; core profile; token budget; memory block before the latest user message; access updates; recall log; Laya-gated query rewrite | Recall adds under 100 ms without rewrite; database down means the request still succeeds without memory |
| 2.6 Web UI v1 | Jinja and HTMX pages: memory list and search, edit, delete, pin to core profile, health status; served by the api role behind the SGMem key | You can find, edit and delete any memory; health shows database, embeddings, Laya, upstream and queue depth |

**Gate.** The eval harness beats the no-memory baseline from WP 1.5 on the target hardware.

## Phase 3: consolidation

Phase 3 makes memory correct over time: a new fact that contradicts or refines an old one replaces it in recall, and the old one is kept as history.

| WP | Scope | Done when |
| --- | --- | --- |
| 3.1 Candidate finder | Entity name normalization; find existing active memories that share entities or exceed a similarity threshold with a new fact | On fixture pairs ("lives in Austin" / "moved to Denver"), the old fact is always among the candidates |
| 3.2 Consolidation job | Memory-model decision per new fact: ADD, UPDATE, INVALIDATE (sets `valid_to`) or NOOP; runs after each extract under the per-user lock; web UI shows a memory's history | A superseded fact is never injected as current; repeating a known fact does not create a duplicate |
| 3.3 Update scenarios | Hand-written scenarios for moves, job changes, changed preferences, corrections ("actually, it's Tuesday"); LongMemEval knowledge-update questions in the default eval run | Eval report shows knowledge-update accuracy and the duplicate rate per run |

**Gate.** Knowledge-update questions pass and duplicate facts do not accumulate across the scenario set.

## Phase 4: forgetting

Phase 4 adds the three ways memory stops being used: decay into an archive, retention limits on raw turns, and user-driven forgetting that leaves nothing behind.

| WP | Scope | Done when |
| --- | --- | --- |
| 4.1 Decay and archive | Nightly sweep computing retention from bucket, last access and access count; archive tier excluded from recall but searchable in the UI; never-decay flag; hard delete past a second threshold | A memory recalled weekly survives; an unrecalled low-bucket memory is archived on schedule; archived memories can be restored |
| 4.2 Retention sweep | Nightly deletion of turns older than the retention period (default 30 days); provenance rows keep the memory link without the text | No turn older than the retention period remains; memories keep working after their source turns go |
| 4.3 Forget cascade | One-transaction hard delete from the web UI: memory, vectors, source turns, dependent reflections (reflection table may be empty until phase 5, but the cascade is built and tested now); UI reports what was removed | After a forget, a database scan finds no row, vector or turn containing the forgotten fact |

**Gate.** Retrieval precision on the eval set is no worse than after phase 3, and the forget test passes.

## Phase 5: reflection

Phase 5 adds reflection last, behind a config flag, and ends with an ablation that decides whether it ships on by default.

| WP | Scope | Done when |
| --- | --- | --- |
| 5.1 Reflection job | Trigger on accumulated bucket value since the last reflection; three salient questions answered from retrieved memories; reflections stored with `reflection_sources`; labelled inferred and down-weighted (default 0.7) in recall; archived when all sources are gone | Every reflection links to at least one source memory; forgetting a source deletes the reflection |
| 5.2 Provenance UI | Reflection pages listing source memories with dates; delete or demote a reflection; inferred items shown distinctly from stated facts | From any reflection you can reach every fact it came from in one click |
| 5.3 Ablation | Eval runs with reflection on and off on the target memory model; adds questions answerable only by inference; tracks invented or wrong beliefs | A written verdict with numbers: reflection on by default, or off and opt-in |

**Gate.** The ablation verdict is recorded in the architecture plan, and the default is set to match.

## Phase 6: release and daily driver

Phase 6 ends v1: SGMem becomes your daily memory layer for several weeks, and the defaults are tuned from that real use.

| WP | Scope | Done when |
| --- | --- | --- |
| 6.1 Packaging and docs | First-run setup (create user and key); `.env.example` with every setting documented; setup guides for Linux (tested), macOS and Windows WSL2; LibreChat and Open WebUI config examples, including the conversation header | A fresh Linux machine goes from clone to a remembering LibreChat by following the README alone |
| 6.2 Daily-driver period | Use SGMem for all LibreChat and Open WebUI chats; keep a log of wrong, missing and surprising recalls; tune weights, thresholds, idle timeout and token budget from the log and recall data | The definition of done: several weeks of daily use, clearly better than no memory |
| 6.3 Public release (optional) | Public repository under Apache-2.0, eval results, launch write-up with the reflection verdict | Repo public and the write-up posted |

**Gate.** Your own judgment after the daily-driver period, backed by the log. 6.3 can follow later without blocking v1.

## Repository layout and stack

The repository is one Python package with the hot path, memory logic, jobs and adapters in separate modules, so each WP touches a predictable set of files.

```
semanticgenerativememory/
  CLAUDE.md              rules for Claude Code
  compose.yaml           api, worker, db
  Dockerfile
  pyproject.toml         uv-managed
  migrations/            Alembic
  src/sgmem/
    config.py            pydantic-settings
    cli.py               users, keys, maintenance
    app.py               FastAPI app factory
    proxy/               auth, conversation identity, request pipeline, streaming
    memory/              retrieval, ranking, injection format, core profile
    jobs/                extract, consolidate, reflect, decay, retention, reembed, forget
    adapters/            llm (OpenAI-compatible), embeddings, laya
    store/               models, data-access module, row-level security helpers
    ui/                  routes, Jinja templates, HTMX partials
  evals/
    scenarios/           hand-written YAML scenarios
    longmemeval/         subset loader
    runner.py, reports/
  tests/
    unit/, integration/  integration tests run against real Postgres
```

| Concern | Choice |
| --- | --- |
| Runtime | Python 3.12, FastAPI, uvicorn |
| Database access | SQLAlchemy 2 (async) with asyncpg, pgvector extension, Alembic |
| Job queue | Procrastinate on the same Postgres |
| HTTP client | httpx (async, streaming) |
| Embeddings | fastembed (ONNX Runtime) |
| Laya | `laya` Python package, ONNX on CPU |
| Web UI | Jinja2, HTMX, minimal CSS, no JavaScript build |
| Tooling | uv, ruff, mypy, pytest with pytest-asyncio, testcontainers for Postgres |
| CI | GitHub Actions: lint, types, unit and integration tests; evals run manually |
