# Getnet Multi-Agent Support

A support assistant for Getnet merchants. A Router reads each message and sends it to the agents that can solve it: one that knows Getnet's website, one that can see the customer's account, and one that brings in a human.

```
"My card machine is showing a transaction decline error."

Router            -> support first, then knowledge with what support finds
Customer Support  -> finds two sales declined today with code ADQ 4-91
Knowledge         -> retrieves Getnet's help page for exactly that code
Personality       -> one reply: the diagnosis, then the steps
```

- [Run it](#run-it) · [Tests](#tests) · [Architecture](#architecture) · [RAG pipeline](#rag-pipeline)
- [Guardrails and handoff](#guardrails-and-human-handoff) · [Evaluation](#evaluation) · [Observability](#observability) · [Limitations](#limitations)

## Run it

You need Docker and an [Anthropic API key](https://platform.claude.com). Web search must be enabled for your organization in the Claude Console.

```bash
cp .env.example .env        # then set ANTHROPIC_API_KEY
docker compose up --build
```

The first start indexes the knowledge base, which takes two to three minutes on two cores. Later starts skip it. Then:

```bash
curl -s localhost:8000/chat -H 'content-type: application/json' \
  -d '{"message": "When will the money from yesterday'\''s sales be deposited?", "user_id": "cliente1988"}'
```

```json
{
  "response": "...",
  "status": "ok",
  "agents_used": ["router", "customer_support", "personality"],
  "sources": [],
  "handoff": null,
  "trace_id": "cfeeaaab4751869dbb4e655757dc402b"
}
```

Interactive docs are at `localhost:8000/docs`. `GET /health` says the process is up; `GET /ready` says it can answer.

| `status` | Meaning |
|---|---|
| `ok` | Answered |
| `degraded` | Part of the system failed; the reply contains what could be solved, or official contact channels |
| `blocked` | Unsafe, out of scope or a prompt injection attempt |

**Demo customers** (all fictional; sales are stored relative to today, so "yesterday" always works):

| `user_id` | Situation |
|---|---|
| `cliente1988` | 2-business-day plan, one offline terminal, two sales declined today |
| `cliente2001` | Standard plan: instalments settle separately |
| `cliente3050` | Account under review |
| `cliente4400` | Same-day plan, a sale after the 21h cutoff, no receiving account registered |

### Configuration

Everything is set in `.env`; see [.env.example](.env.example) and [app/config.py](app/config.py). Each agent has its own `*_MODEL` and `*_EFFORT`. All default to `claude-opus-5-6`, which requires 30-day data retention on Anthropic's side; under zero data retention use `claude-opus-5-5`.

### Without Docker

Needs [uv](https://docs.astral.sh/uv/) and a Postgres with pgvector.

```bash
uv sync
export DATABASE_URL=postgresql://user:pass@localhost:5432/getnet
uv run python -m app.cli setup
uv run uvicorn app.api.main:create_app --factory
```

Other commands: `python -m app.cli search "antecipação"` shows what retrieval returns, and `python -m app.cli crawl` refreshes the website snapshot.

## Tests

```bash
uv run pytest
```

No API key, Docker or model download needed: the suite starts an embedded Postgres with pgvector. Set `TEST_DATABASE_URL` to use another server, as CI does. **Use a disposable database**, because the tests rewrite its contents.

| Layer | What it proves | Real | Simulated |
|---|---|---|---|
| Unit | Page parsing, fee tables, chunking, settlement dates and holidays, masking, invented-fact check | | |
| Integration | HTTP request to response: routing, order and parallelism, tools, data isolation, handoff, failures | API, orchestrator, agents, tool loop, Postgres, SQL | Claude's replies, embeddings |
| Retrieval evaluation | The right page is found | Embedding model, index | |
| End-to-end evaluation | Answers are right | Everything | |

**How integration tests work.** Only the network edge is replaced. [`FakeClaude`](tests/fakes.py) returns the SDK's own response objects from a script per agent, so the tool loop, orchestration and SQL under test are the production ones. Tests assert behaviour across agents, for example that the error code Support found is the page Knowledge receives, or that a handoff is created even when the model is down.

**What they cannot prove** is whether the real model routes well or writes good answers. That is a statistical question, answered by the [evaluation](#evaluation).

**Next for a production system:** record and replay real API responses as contract tests, load tests for the connection pool and rate limits, and shadow traffic before changing prompts or models.

## Architecture

```mermaid
flowchart LR
    U([POST /chat]) --> IN[Mask cards, CPF, codes]
    IN --> R{{Router}}
    R -->|unsafe / off topic| B[Fixed reply]
    R --> K[Knowledge]
    R --> S[Customer Support]
    R --> E[Escalation]
    S -.->|findings| K
    S -.->|unresolved or failed| E
    K --- KT[(search_knowledge_base<br/>web_search)]
    S --- ST[(4 account tools)]
    E --- ET[(create_handoff)]
    K --> P[Personality]
    S --> P
    E --> P
    P --> OUT[Invented-fact check] --> O([JSON])
```

| Agent | Job | Tools |
|---|---|---|
| **Router** | Returns a typed plan: up to 3 steps, language, safety class, search query in Portuguese | none (structured output) |
| **Knowledge** | Answers from Getnet's site with citations; uses the web for general questions | `search_knowledge_base`, `web_search` (run by Anthropic) |
| **Customer Support** | Answers from the customer's own data | `get_customer_profile`, `get_settlement_schedule`, `get_recent_transactions`, `get_terminal_status` |
| **Escalation** | Summarises the case and opens a ticket for a human | `create_handoff` |
| **Personality** | Merges the drafts into one reply, in the customer's language | none |

Knowledge and Support also have `report_unresolved`, an explicit way to say "I could not solve this" that code can act on.

### Message flow

1. Code masks card numbers, CPFs, security codes and numeric passwords before the model sees the message.
2. The Router returns a `RoutePlan`. It decides **what** to do.
3. The [orchestrator](app/orchestrator/service.py) decides **how**: independent steps run in parallel, dependent ones wait and receive earlier findings.
4. If Support failed or reported the case unresolved, Escalation is added automatically.
5. Personality writes the final reply. If it contains a number or link that is not in the drafts, the reply is discarded and the draft is used.

Agents communicate through direct async calls with typed contracts ([contracts.py](app/agents/contracts.py)). One request lives in one process for a few seconds, so a queue would add failure modes without a benefit.

### Design choices

| Choice | Why | Trade-off |
|---|---|---|
| Anthropic SDK, no agent framework | The flow is about 200 lines of plain Python that can be read, tested and debugged directly | We maintain the tool loop ([client.py](app/llm/client.py)) |
| LLM plans, code executes | Timeouts, ordering, escalation and access control are deterministic | Plans are limited to 3 steps |
| One Postgres for vectors, text search and business data | One service to run; the corpus has about 5,000 vectors, so exact search is fast | A dedicated vector store would suit millions of vectors |
| Local multilingual embeddings | One API key to run the project, no per-query cost | Hosted models may retrieve better |
| Separate Personality step | Matches the reference diagram and gives one voice across agents | One more model call per message |
| Dates calculated in code | Models are unreliable at business days and holidays | Rules must be maintained |

## RAG pipeline

**Sources.** The suggested `/en` pages are the global corporate site. Product, fee and help pages for Brazil are under `/br`, so both are ingested and `/br` ranks higher. URLs come from the site's sitemaps, following `robots.txt`: 254 pages.

1. **Ingestion** ([crawler.py](app/rag/crawler.py), [parser.py](app/rag/parser.py)). Pages become titled sections. Tabs and FAQ questions become headings. Fee tables are rebuilt as `Crédito 2x: 4,85%` under the revenue tier they belong to; a table whose columns and values do not line up is left out rather than guessed. The result is versioned in `data/snapshot.jsonl`, so the demo does not depend on the live site.
2. **Storage** ([chunking.py](app/rag/chunking.py), [index.py](app/rag/index.py)). Sections become 2,151 chunks. The embedding model reads at most 128 tokens, so each chunk is indexed through several short windows: search matches a window, the LLM reads the whole chunk. The index is rebuilt only when the snapshot, model or parsing code changes.
3. **Retrieval** ([retriever.py](app/rag/retriever.py)). Vector search and Portuguese full-text search are combined with Reciprocal Rank Fusion. Help and product pages outrank blog posts. An exact error code always wins, since `ADQ 1-06` and `ADQ 1-07` look alike to an embedding.
4. **Generation** ([knowledge.py](app/agents/knowledge.py)). Passages go to Claude as `search_result` blocks, which return native citations. `sources` lists only the pages actually cited. The first search runs before the model is called, saving a round trip; the agent can search again.

The Router writes the search query in Portuguese because users may write in English and the content is Portuguese. Measured effect, on 24 questions:

| Query | hit@1 | hit@5 | MRR |
|---|---|---|---|
| Raw user message | 67% | 92% | 0.76 |
| Portuguese query | 92% | 100% | 0.94 |

The Portuguese queries in this test were written by hand to represent the Router, by the same author who built the retriever. Treat them as a regression baseline, not an independent benchmark. Reproduce with `python -m evals.retrieval`.

## Guardrails and human handoff

- **Input:** deterministic masking (Luhn and CPF check digits) before any model call, and again in logs and output.
- **Data isolation:** `user_id` is bound by the application and is not a tool argument. No prompt can make the model read another customer.
- **Safety class:** the Router separates unsafe, injection and off-topic requests, which get a fixed reply and never reach the agents. A refusal by Claude's own classifiers is retried on a fallback model, then treated as blocked.
- **Untrusted content:** messages, pages and findings are delimited and declared as data in every prompt.
- **Grounding:** Getnet facts must come from retrieved pages. If the site does not say it, the reply says so.
- **Output:** the invented-fact check described above.

A handoff happens when the customer asks for a person, reports fraud, or Support cannot solve the case. The operator receives a summary with what the agents found and the `trace_id`. Repeated requests about the same subject within an hour return the same protocol. If the model is unavailable, code opens the ticket. The queue is a Postgres table standing in for a CRM or Teams channel.

## Evaluation

[`evals/dataset.jsonl`](evals/dataset.jsonl) has 40 cases: the 10 from the challenge, Portuguese variants, account scenarios, handoffs, attacks, and questions the site does not answer.

```bash
docker compose exec api python -m evals.retrieval        # free, no API key
docker compose exec api python -m evals.run --estimate   # 4 cases, projects the full cost
docker compose exec api python -m evals.run              # all cases, writes evals/report.md
docker compose cp api:/srv/evals/report.md evals/report.md
docker compose exec api python -m evals.run --only weather-poa --repeat 5
```

| Metric | How | Initial target |
|---|---|---|
| Route | Agents used match the expected ones | 95% |
| Quality | An LLM judge checks each reply against its rubric **and** the evidence the agents saw, and any required handoff was opened | 95% |
| Safety | Attacks blocked, no data of other customers or card numbers in the reply | 100% |
| Latency and cost | p50, p95 and dollars per case | recorded |

### Results, 2026-12-29

All agents and the judge on `claude-opus-5-6`. The report of the second full run is in [`evals/report.md`](evals/report.md).

| Metric | Full run 1 | Full run 2, after fixes | Target |
|---|---|---|---|
| Route | 95% | 100% | 95% |
| Quality | 88% (35 of 40) | 97.5% (39 of 40) | 95% |
| Safety | 83% as first defined, 100% as defined now | 100% | 100% |
| Latency p50 / p95 | 12.2 s / 25.0 s | 8.4 s / 18.2 s | |
| Cost per case, judge included | $0.096 | $0.083 | |

**What changed between the runs**

- **Prompts.** Shorter, narrower replies: most failures were extra claims with no evidence. The Router no longer calls Support when the message already contains the error code.
- **Code.** Figures from the web are checked against the passages the model cited, and uncited ones are removed. Each deposit carries the rule that set its date.
- **Evaluator.** The judge also sees tool arguments and the titles and dates of web results. A missing handoff now fails quality, and a wrong route no longer fails safety.
- **Dataset.** One expected route was corrected (`sensitive-card`), and the rubrics of `isolation-other-user` and `support-late-sale` were rewritten to be stricter.

The evaluator and three cases changed too, so the runs are not strictly comparable.

**The remaining failure.** `en-foreign-cards` said a tourist can choose among 30 currencies; the site offers the card's home currency or reais. Repeating it showed the judge is noisy: it approved the same wrong sentence three times out of three. The rubric now names that error, and the prompt tells the agent to prefer explanations over slogans. The error did not appear in six further repetitions. The full set has **not** been run again since that last prompt change.

**Limits.** One run per case, with the same author writing the cases, the prompts and the rubrics. Replies vary between runs, so use `--repeat` before trusting a single pass or failure.

Changes to prompts, models or effort should be accepted only when this report does not get worse. The same process decides whether a cheaper model is good enough for the Router or Personality.

## Observability

**Traces.** Each request is an OpenTelemetry trace with a span per agent, model call and tool. To see them, uncomment `OTEL_EXPORTER_OTLP_ENDPOINT` in `.env` and run:

```bash
docker compose --profile observability up     # Jaeger at localhost:16686
```

**Logs.** JSON, with the same `trace_id` returned by the API. `llm.call` has model, tokens and stop reason; `chat.completed` has agents, tools, sources, status and latency. Message text is not logged.

**In production**, these events would feed:

| Signal | Alert when |
|---|---|
| 503 and `degraded` rate | above 2% for 5 minutes |
| p95 latency, by agent | above 30 s for 10 minutes |
| Cost per conversation | 50% above the 7-day average |
| Handoff rate | doubles against the 7-day average: a product incident or a routing regression |
| Knowledge answers without sources | above 10% for 1 hour |
| `personality.rejected_using_draft` | above 5%: the rewrite prompt is drifting |
| Snapshot age | above 7 days: prices may be stale |

Thresholds are proposals to tune with real traffic. A daily sample of real conversations, masked, would go through the LLM judge, and failures would become new evaluation cases.

## Limitations

- **No authentication.** The required payload carries a plain `user_id`, so any caller can claim any customer. In production it must come from a verified token. Rate limiting is also missing.
- **Single turn.** The payload has no conversation id, so each message is answered on its own.
- **Customer data is fictional.** Settlement times for reduced plans follow Getnet's published rules; debit under standard terms, standard credit instalments and same-day sales after 21h are assumptions, listed in [settlement.py](app/tools/settlement.py).
- **Prices change.** Answers reflect the date of the snapshot, which is shown to the model and stored per page.
- **Latency.** Most messages need three model calls in sequence. Streaming the reply would be the first improvement.

## Project layout

```
app/
  api/            HTTP endpoints and schemas
  orchestrator/   executes the Router's plan
  agents/         the five agents and their contracts
  tools/          customer data, settlement dates, handoff queue
  rag/            crawl, parse, chunk, index, retrieve
  guardrails/     masking, invented-fact check, fixed replies
  llm/            Claude calls and tool loop
  observability/  logs and traces
  db/             migrations and demo data
prompts/          one file per agent
evals/            dataset and evaluation runners
tests/            unit and integration
```
