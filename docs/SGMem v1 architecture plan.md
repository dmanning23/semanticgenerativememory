# SGMem v1 architecture plan

Dec 7, 2026 · @Dan

## Overview

SGMem (Semantic Generative Memory) is a self-hosted memory layer that sits between AI clients and the model server, so any OpenAI-compatible client remembers its user across sessions without the user typing anything in. It applies the Generative Agents memory model (Park et al., 2023) to a real user, and adds what that model lacks for one: consolidation of contradictions, time-bounded facts, forgetting, and reflection with provenance.

**Goals for v1**

- Transparent memory for any OpenAI-compatible client, set up by changing one base URL.
- Facts extracted automatically, ranked by relevance, importance and recency, and injected into context.
- Contradictions resolved, stale and trivial memories forgotten, reflections traceable to their sources.
- Runs fully local by default; cloud models are an explicit opt-in.
- An eval harness that shows whether each mechanism (especially reflection) helps.

**Non-goals for v1**

- Claude Code integration (Anthropic-API proxy or plugin): v2.
- Project scope: the schema carries it; v1 retrieves global memories only.
- Multi-user administration, team or shared memory, and a hosted service (planned for v3).
- Chat commands ("remember X") and MCP tools.

**Project context**

| Area | Decision |
| --- | --- |
| Definition of done | v1 is done when SGMem is the owner's daily driver with LibreChat or Open WebUI for several weeks and clearly better than no memory |
| Team | Solo architect; Claude Code writes most of the implementation. Work is sized as reviewable packages |
| Target hardware | 8–16 GB VRAM: a 7–14B quantized memory model beside or swapped with the chat model |
| Primary platform | Linux, tested first; macOS and Windows (WSL2) documented |
| Dev integrations | Ollama and llama.cpp or vLLM upstreams; LibreChat and Open WebUI clients |
| Eval data | A LongMemEval subset for comparability, plus 20–30 hand-written scenarios for forgetting, off-the-record and sensitivity |
| License | Apache-2.0 |

## User experience

The user points their AI client at SGMem, and from then on facts about them persist across sessions and clients; they can see what SGMem knows, why, and correct or delete anything in a local web UI.

| Area | v1 behaviour |
| --- | --- |
| Audience | Solo self-hoster. Users, keys and per-user isolation are in the design; no admin tooling. |
| Install | `docker compose up` starts SGMem and Postgres, pointed at an existing model server or cloud API. |
| Integration | OpenAI-compatible proxy: change the client's base URL (LibreChat, Open WebUI, any compatible client). |
| Timing | Facts appear in later conversations, after extraction runs on idle; not within the same chat. |
| Scope | Global only. `project_id` exists in the schema for v2. |
| Capture | Automatic. Off-the-record mode skips extraction but still allows recall. A sensitive-data filter never stores secrets and handles health and finance with care. |
| Visibility | Web UI to browse, search, edit and delete memories, with provenance for reflections and a health indicator. Recall decisions are logged for debugging. |
| Reflections | Injected, labelled as inferred, weighted below stated facts. |
| Chat model | Any OpenAI-compatible upstream: Ollama, LM Studio, llama.cpp, OpenAI, OpenRouter, Anthropic's compatibility endpoint. |
| Memory model | Same adapter. Local by default; cloud is opt-in with a warning that conversation content goes to that provider. |
| Embeddings | Built-in ONNX on CPU by default; any OpenAI-compatible embedding endpoint by configuration. |
| Latency | Up to 1–2 s added before the first token, allowing an optional query-rewrite step. |
| Failures | Fail open, quietly: the request is forwarded without memory and the error is logged. |

**Identity.** SGMem owns identity: each person has an SGMem API key, and requests are attributed by key, never by a client-supplied user name. A trusted multi-user front end may forward user IDs under a service key (v2 for LibreChat multi-user).

## System overview

SGMem is one Python image run in two roles beside a Postgres container: `api` handles the hot path and the web UI, `worker` does all memory writes, and both share one database.

&#91;embedded content: system overview · 3 containers, 2 external model servers\]

The api role calls the memory model only for optional query rewrite; extraction, consolidation and reflection run in the worker, so a slow job never delays a chat.

| Area | Decision |
| --- | --- |
| Language | Python 3 and FastAPI |
| Database | Postgres with pgvector, one container |
| Processes | One image, two roles: `api` and `worker` |
| Job queue | Postgres-backed (`SKIP LOCKED`), serialized per user |
| Web UI | Server-rendered Jinja templates and HTMX, served by `api` |
| Upstreams | Pluggable OpenAI-compatible adapter for chat and memory model |
| Embeddings | Built-in ONNX by default, configurable endpoint; model recorded per vector |
| Memory unit | Atomic fact with entity tags, importance, timestamps, validity interval, provenance |
| Raw transcripts | Kept for a retention period (default 30 days), linked to facts |
| Extraction trigger | Idle timeout plus turn cap, new turns only |
| Conversation identity | `X-SGMem-Conversation` header, fingerprint fallback, turn hashes for dedupe |
| Injection | Delimited block before the latest user message, 1,500-token budget |
| Migrations | Alembic |

## Request path

The hot path only reads memory and never writes it: it retrieves, injects, streams the response through, and records the new turns for the worker. Every step after authentication fails open.

1. **Authenticate.** Resolve the SGMem API key to a user. Unknown key: reject with 401 (the only step that fails closed).
2. **Identify the conversation.** Use `X-SGMem-Conversation` when present (LibreChat can send `{{LIBRECHAT_BODY_CONVERSATIONID}}`); otherwise fingerprint the system prompt and first user message.
3. **Check off-the-record.** A header or a dedicated endpoint path marks the conversation as off the record: recall still runs, capture is skipped.
4. **Build the retrieval query.** Take the last few user turns. In auto mode, Laya decides whether the message needs rewriting; if it does, the memory model writes a standalone search query (see Retrieval).
5. **Retrieve and rank.** Embed the query, run vector search filtered to the user and active memories, then score by relevance, importance and recency (see Retrieval).
6. **Inject.** Insert a delimited memory block immediately before the latest user message, within the token budget. Facts and reflections are labelled separately.
7. **Forward and stream.** Send the request to the configured upstream and stream the response back unchanged, tool calls included.
8. **Record.** After the response completes, store new turns (deduplicated by hash) as an episode, record the recall log, and schedule or refresh the conversation's extraction job.

**Latency budget.** Steps 1–3 and 5–6 should take under 100 ms on a local database with built-in ONNX embeddings. Query rewrite adds one memory-model call, which is the only part that approaches the 1–2 s budget.

**Failure behaviour.** If embedding, search or rewrite fails or exceeds its timeout, the request goes upstream without a memory block and the error is logged. If recording fails, the response is unaffected; the turns are recovered from the next request, since clients resend history.

## Background pipeline

All writes to memory happen in the worker role, through a Postgres-backed job queue (`SELECT … FOR UPDATE SKIP LOCKED`, e.g. Procrastinate). Jobs for one user run one at a time, keyed by a per-user lock, so consolidation never races itself. Interactive chat has priority: memory-model calls from jobs back off while the upstream is busy.

| Job | Trigger | What it does |
| --- | --- | --- |
| Extract | Conversation idle for N minutes (default 15), or every M new turns (default 20) | Reads only unprocessed turns. Produces atomic facts with entity tags and an optional validity start. Laya then assigns each fact an importance bucket. Applies the sensitive-data filter. Skipped for off-the-record conversations. |
| Consolidate | After each extract, per new fact | Finds similar active memories (vector and entity overlap) and decides ADD, UPDATE, INVALIDATE (sets `valid_to` on the old fact) or NOOP. Never deletes. |
| Reflect | Accumulated importance of new facts since the last reflection crosses a threshold | Asks the 3 most salient questions about the user, answers them from retrieved memories, stores answers as reflections with links to every source memory. |
| Decay sweep | Nightly | Computes retention from importance, last access and access count. Moves memories below the threshold to the archive tier. Hard-deletes archived memories past a second, longer threshold. |
| Retention sweep | Nightly | Deletes episodes older than the retention period (default 30 days). Facts keep their provenance record without the text. |
| Re-embed | Manual, or when the configured embedding model changes | Re-embeds every memory with the new model and swaps in the new vectors. |
| Forget | User action in the web UI | Immediate hard delete of the memory, its embedding, its source turns and dependent reflections (see Forgetting). Runs in one transaction, not deferred. |

**Importance scoring.** Importance comes from Laya, an open-weight System 1 decision model, not from the memory LLM. Laya answers a typed choice question in a single forward pass with no text generation, and runs on CPU through ONNX inside the worker.

- Each new fact is classified into one bucket: `low`, `medium`, `high` or `critical`, each defined by a short instruction (for example, critical = safety or health facts such as allergies).
- The bucket and Laya's confidence are stored on the memory; retrieval maps the bucket to a value (see Retrieval).
- Scoring stays consistent whatever memory model is configured, costs nothing per call, and keeps fact text local even for cloud users.
- Laya's confidence needs calibrating before use (its probabilities are reported to run overconfident until temperature is refit); calibrate on labelled facts from the eval set.
- Laya's input window is short, so it receives the fact plus at most a sentence of context, not the conversation.

**Other Laya decisions.** Two more yes-or-choice questions go to Laya instead of the memory LLM, using the same in-process model:

- **Sensitivity.** During extraction, after the regex pre-pass removes secrets, Laya labels each fact as not sensitive, health, finance or other personal. The label sets the memory's `sensitivity` flag.
- **Query-rewrite gating.** On the hot path in `auto` mode, Laya answers whether the latest message depends on earlier context to be understood. Only a yes triggers a memory-model rewrite, so most requests skip that call (detailed below).

**Query-rewrite gating in detail.** Retrieval searches with an embedding of the user's words, which fails when a message only makes sense with the conversation behind it. After "what should I cook for my parents this weekend?", the message "Something with seafood, maybe?" embeds near seafood memories but not near "Dad is allergic to shellfish." A rewrite fixes this but costs a memory-model call before the first token, so Laya decides when it is worth paying.

1. **Ask.** Laya receives the latest user message plus the previous user message and one yes-or-no question: does the latest message depend on earlier conversation to be understood?
2. **No (the common case).** A self-contained message such as "What's a good paella recipe for four?" goes straight to retrieval: the raw recent turns are embedded and searched. The only added cost is one Laya pass on CPU, tens of milliseconds.
3. **Yes.** For messages like "Something with seafood, maybe?", "what about the other one?" or "do that again but cheaper", the memory model reads the last few turns and writes one standalone search query, for example "Seafood dinner ideas for the user's parents this weekend; parents' dietary restrictions and preferences." That query is embedded and searched instead.
4. **Use for search only.** The rewritten query never reaches the chat model and never replaces the user's message. The raw and rewritten queries are both written to the recall log.

**Threshold.** Laya answers with a probability; a yes means it is above a configurable threshold (default 0.5 until Laya is calibrated). A lower threshold rewrites more often, trading cost and latency for recall.

**Failures.** If Laya errors or times out, retrieval uses the raw query. If the rewrite errors or exceeds its timeout (default 2 s), retrieval also falls back to the raw query. Neither failure blocks the chat request.

**Measuring it.** The eval harness compares `always`, `auto` and `never` on context-dependent questions, and the recall log records how often gating fires. If `auto` loses noticeable recall against `always`, lower the threshold before changing anything else.

Extraction and consolidation are separate jobs so each can be re-run on its own: improved extraction prompts can be replayed over retained episodes, and the eval harness can test consolidation in isolation.

## Data model

One Postgres database holds everything: memories and their vectors, provenance links, episodes, and the job queue, so a forget or a consolidation is a single transaction. Every table that holds user data carries `user_id`, and all access goes through one data-access module that filters on it.

| Table | Key columns | Purpose |
| --- | --- | --- |
| `users` | id, display\_name, created\_at | The memory owner. |
| `api_keys` | id, user\_id, key\_hash, label, role (`user` / `service`), revoked\_at | Authenticates clients. Keys are stored hashed. |
| `conversations` | id, user\_id, external\_id, fingerprint, off\_record, last\_turn\_at, extracted\_through\_turn | Ties requests to one chat; drives the idle trigger. |
| `turns` | id, conversation\_id, user\_id, seq, role, content, content\_hash, created\_at | Raw episodes. Deleted by the retention sweep. |
| `memories` | id, user\_id, kind (`fact` / `reflection`), content, scope, project\_id, importance\_bucket, importance\_confidence, valid\_from, valid\_to, status (`active` / `archived`), created\_at, last\_accessed\_at, access\_count, sensitivity | The memory stream. `valid_to` set = superseded, kept for history. |
| `memory_vectors` | memory\_id, embedding\_model, dims, embedding | Separate table so a re-embed writes new rows, then swaps. HNSW index per model. |
| `memory_entities` | memory\_id, entity (normalized name), entity\_type | Entity tags for filtering and contradiction checks. |
| `memory_sources` | memory\_id, turn\_id | Fact provenance back to the turns it came from. Turn reference cleared when retention deletes the turn. |
| `reflection_sources` | reflection\_id, source\_memory\_id | Reflection provenance. Foreign keys drive the forget cascade. |
| `recall_log` | id, user\_id, conversation\_id, query, rewritten\_query, memory\_ids, scores, created\_at | Why each memory was injected; for debugging and the eval harness. |

**Postgres row-level security** on every user-data table is the backstop to the data-access module: a query that forgets its `user_id` filter returns nothing instead of another user's rows.

## Retrieval and ranking

Recall combines a small always-on core profile with ranked retrieval, because similarity search alone misses facts that matter but share no words with the question (an allergy when planning dinner).

**Core profile.** Up to \~300 tokens of the highest-importance active facts, included in every request regardless of the query. Users can pin or unpin facts in the web UI.

**Candidates.** Vector search for the top 50 active memories (`status = active`, `valid_to` empty) for the user, using the current embedding model.

**Score.** Each candidate gets a weighted sum, following Generative Agents:

```latex
\text{score} = w_r \cdot \text{sim}(q, m) + w_i \cdot v(\text{bucket}) + w_t \cdot \gamma^{\,\Delta h}
```

sim is cosine similarity, v(bucket) maps the Laya importance bucket to a value from 0 to 1 (starting at low 0.25, medium 0.5, high 0.75, critical 1.0), Δh is hours since the memory was last accessed, and γ is the per-hour decay (the paper used 0.995). Reflections are multiplied by a factor below 1 (default 0.7). Weights start equal and are tuned against the eval set.

**Access updates.** Injected memories get `last_accessed_at` and `access_count` updated asynchronously. This is what keeps useful memories alive in the decay sweep.

**Query rewrite.** Modes `always`, `auto` and `never`. `auto` rewrites only when Laya judges that the latest message depends on earlier context ("what about the other one?"). Default `auto` for both local and cloud memory models: Laya gating keeps the extra call rare.

**Injection.** Selected memories fill a token budget (default 1,500 including the core profile), highest score first, inserted as one block before the latest user message:

```markdown
<memory source="sgmem">
Known facts about the user:
- Prefers concise answers. (stated 2026-11-02)
- Moved to Denver in October 2026. (stated 2026-10-14)
Inferred, may be wrong:
- Values pragmatic over theoretical explanations.
</memory>
```

Placing the block late keeps the earlier prompt identical between turns, so local KV-cache reuse and provider prompt caching keep working.

## Forgetting, deletion, and privacy

SGMem distinguishes three ways a memory stops being used, because each has a different cost when it goes wrong.

| Mechanism | Trigger | Effect | Reversible |
| --- | --- | --- | --- |
| Supersede | Consolidation finds a newer contradicting fact | Old fact gets `valid_to`; excluded from recall, kept as history | Yes |
| Decay | Nightly sweep: low importance, rarely or never retrieved | Moved to the archive tier; excluded from recall; searchable from the UI | Yes, until the hard-delete threshold |
| Forget | User deletes in the web UI | Immediate hard delete of the memory, its vectors, its source turns and dependent reflections | No |

**Decay reinforcement.** Retention depends on last access and access count, not only creation time, so a fact that keeps being recalled survives (the MemoryBank rule). A small set of categories (allergies, names of family members) can be marked never-decay by extraction or by the user.

**Reflection dependencies.** A reflection whose source memories are all archived or deleted is archived too. When a user forgets a fact, every reflection that cites it is deleted in the same transaction, and the UI says how many were removed.

**Sensitive-data filter.** Extraction never stores credentials, keys, tokens or full payment numbers; a regex pre-pass removes them before the memory model sees the text. Laya then classifies each fact as not sensitive, health, finance or other personal; flagged facts are stored with a `sensitivity` flag, shown distinctly in the UI and excluded from the core profile.

**Off-the-record.** Turns from off-the-record conversations are not stored as episodes and never reach extraction.

**Local by default.** Memories, vectors and episodes stay in the local Postgres. Data leaves the machine only if the user configures a cloud chat model (the request itself) or a cloud memory model (the warning names this explicitly). The API binds to localhost unless configured otherwise.

## Configuration and deployment

SGMem ships as one Docker image and a Compose file with three services: `api`, `worker` and `db` (`pgvector/pgvector:pg17` with a named volume). The model server is external: an existing Ollama, LM Studio or llama.cpp, or a cloud API.

**Adapters.** Three slots share one adapter interface, each configured with a base URL, an optional key and a model name:

| Slot | Default | Alternatives |
| --- | --- | --- |
| Chat upstream | Local OpenAI-compatible server (Ollama at `http://host.docker.internal:11434/v1`) | OpenAI, OpenRouter, LM Studio, llama.cpp, Anthropic's OpenAI-compatible endpoint; native Anthropic through LiteLLM later |
| Memory model | Same local server, model chosen separately | Any of the above; cloud requires `SGMEM_MEMORY_MODEL_CLOUD_ACK=true` |
| Embeddings | Built-in ONNX (small English model, e.g. bge-small) | Any OpenAI-compatible `/v1/embeddings` endpoint |

**Configuration** comes from environment variables or a `.env` file: database URL, adapter settings, upstream API keys, token budget, extraction triggers, retention days, decay thresholds and query-rewrite mode. Upstream keys live only there, never in the database.

**Client setup.** The user creates an SGMem key on first run (CLI command or web UI), then sets the client's base URL to `http://localhost:<port>/v1` and its API key to the SGMem key. LibreChat additionally sends `X-SGMem-Conversation: '{{LIBRECHAT_BODY_CONVERSATIONID}}'` through its custom endpoint `headers`.

**Migrations** run with Alembic on `api` start-up. **Health** is exposed at `/healthz` (database, embedding model, upstream reachability, queue depth) and shown in the web UI.

## Build phases and evaluation

SGMem is built in six phases, and no phase starts until the previous phase's eval gate passes. The eval harness is built in phase 1, before any memory feature, so every later change is measured against it.

&#91;embedded content: build phases · 6 phases, each with an exit gate\]

Reflection comes last because it is the riskiest mechanism, and it needs provenance, the web UI and the eval harness in place to catch drift.

**Eval harness.** A LongMemEval subset for comparability with published results, plus 20–30 hand-written multi-session conversations with planted facts, later updates, contradictions, sensitive data and off-the-record sessions, each followed by questions that depend on them.

- Question types follow LongMemEval: information extraction, multi-session reasoning, temporal reasoning, knowledge updates and abstention.
- Scoring penalizes use of superseded or forgotten facts (the idea behind Memora's forgetting-aware accuracy), not only correct recall.
- Every run records the chat model, memory model and embedding model, so results compare across the small local models users actually run.
- Systems metrics ride along: added latency per request, tokens injected, and recall precision from the recall log.
- Answers are scored by exact checks where possible and an LLM judge otherwise; results are stored per commit.

## Risks, open questions, and v2 backlog

The largest risk is memory quality from small local models: extraction, consolidation and reflection all depend on the memory model, and 7–30B models are noticeably less reliable at all three. Importance scoring is separated out to Laya for this reason.

**Risks**

| Risk | Mitigation |
| --- | --- |
| Small memory models extract wrong or invented facts | Eval harness gates every phase; provenance to source turns; easy correction in the UI |
| Reflections drift and compound errors | Labelled as inferred, down-weighted, provenance required, archived when sources go; phase 5 ablation decides whether they stay on by default |
| Laya importance buckets are miscalibrated or misfiled | Temperature calibration on labelled eval facts; buckets editable in the UI; access-based reinforcement carries most of the decay signal |
| GPU contention between chat and memory jobs | Jobs yield to interactive traffic; query rewrite in `auto` mode only |
| Silent degradation under fail-open | Health indicator in the UI; recall log shows empty recalls |
| Mixing data across users | Row-level security plus a cross-user retrieval test that fails the build |

**Open questions**

- Default idle timeout and turn cap: start at 15 minutes and 20 turns, tune with real use.
- Which small ONNX embedding model gives the best recall on the eval set, and whether Qwen3-Embedding is worth recommending to GPU users.
- Whether the core profile should be learned (most often recalled) or purely importance-based.

**v2 backlog**

- Claude Code: Anthropic-compatible proxy and a native plugin with hooks; project scope from the repo root.
- Project scope retrieval and promotion of repeated facts to global.
- LibreChat multi-user through a service key and forwarded user IDs.
- Native Anthropic upstream through LiteLLM.
- Recall log and "why was this recalled" in the web UI; chat commands; MCP tools.
- Import from LibreChat memories and other exports to ease cold start.

**v3: paid hosted service**

A hosted SGMem for people without local hardware or who don't want to self-host. It changes the threat model more than the architecture:

- Per-user isolation becomes a security boundary between paying customers: row-level security, per-tenant encryption at rest, and isolation tests on every release.
- Signup, billing, usage limits and key management replace the single-user setup.
- Memory-model and embedding costs are carried per user, which favours Laya and small models for every step that allows it.
- Deletion and export must be verifiable, including backups, with a published retention policy.

What v1 does now to keep v3 open: `user_id` on every row, no single-user shortcuts in the data-access module, and all model calls behind adapters.
