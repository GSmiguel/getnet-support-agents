**English** · [Português](#detalhes-técnicos)

# Technical details

The short version is in the [README](../README.md).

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
echo "AUTH_SECRET=$(openssl rand -hex 32)" >> .env
docker compose up --build
```

The first start indexes the knowledge base, which takes two to three minutes on two cores. Later starts skip it. Then:

```bash
TOKEN=$(docker compose exec -T api python -m app.cli token cliente1988)
curl -s localhost:8000/chat -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"message": "When will the money from yesterday'\''s sales be deposited?", "user_id": "cliente1988"}'
```

```json
{
  "response": "...",
  "status": "ok",
  "agents_used": ["router", "customer_support"],
  "sources": [],
  "handoff": null,
  "trace_id": "cfeeaaab4751869dbb4e655757dc402b",
  "conversation_id": "5b0f3c0e-7f0c-4c55-9a53-0d3c1f0f4a57"
}
```

Interactive docs are at `localhost:8000/docs`. `GET /health` says the process is up; `GET /ready` says it can answer.

| `status` | Meaning |
|---|---|
| `ok` | Answered |
| `degraded` | Part of the system failed; the reply contains what could be solved, or official contact channels |
| `blocked` | Unsafe, out of scope or a prompt injection attempt |
| `with_human` | An operator has the conversation: the message was delivered to them and no model was called |

Send the `conversation_id` back to continue the conversation; without it, a new one starts.

| Error | When |
|---|---|
| 401 | No token, or an invalid or expired one |
| 403 | `user_id` is not the customer in the token, or the token has the wrong role |
| 404 / 410 | The conversation does not exist or belongs to someone else / has expired |
| 429 | More than 20 requests in a minute by the same customer; `Retry-After` says how long to wait |
| 503 | The assistant is unavailable; the body has the official contact channels |

**As an operator:**

```bash
OPERATOR=$(docker compose exec -T api python -m app.cli token ana --role operator)
curl -s localhost:8000/operator/tickets -H "Authorization: Bearer $OPERATOR"
curl -s localhost:8000/operator/tickets/GN-XXXX/reply -H "Authorization: Bearer $OPERATOR" \
  -H 'content-type: application/json' -d '{"message": "Hi, this is Ana. I am looking at your case."}'
```

The customer reads the answer with `GET /conversations/{conversation_id}/messages`.

**Demo customers** (all fictional; sales are stored relative to today, so "yesterday" always works, and a sale of today whose time has not come yet counts as yesterday's):

| `user_id` | Situation |
|---|---|
| `cliente1988` | 2-business-day plan (debit in 1), one offline terminal, two sales declined today |
| `cliente2001` | Standard plan: instalments settle separately |
| `cliente3050` | Account under review |
| `cliente4400` | Same-day plan, a sale after the 21h cutoff, no receiving account registered |

### Configuration

Everything is set in `.env`; see [.env.example](../.env.example) and [app/config.py](../app/config.py). Each agent has its own `*_MODEL` and `*_EFFORT`. All default to `claude-opus-5-6`, which requires 30-day data retention on Anthropic's side; under zero data retention use `claude-opus-5-5`.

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
| Unit | Crawling, page parsing, fee tables, chunking, settlement dates and holidays, masking, invented-fact check, model errors and refusals, the evaluation's own rules | | |
| Integration | HTTP request to response: identity, routing, order and parallelism, tools, data isolation, conversations, handoff and operator, sources, time limits, failures | API, orchestrator, agents, tool loop, Postgres, SQL | Claude's replies, embeddings |
| Retrieval evaluation | The right page is found | Embedding model, index | |
| End-to-end evaluation | Answers are right | Everything | |

**How integration tests work.** Only the network edge is replaced. [`FakeClaude`](../tests/fakes.py) returns the SDK's own response objects from a script per agent, so the tool loop, orchestration and SQL under test are the production ones. Tests assert behaviour across agents, for example that the error code Support found is the page Knowledge receives, or that a handoff is created even when the model is down.

**What they cannot prove** is whether the real model routes well or writes good answers. That is a statistical question, answered by the [evaluation](#evaluation).

**Next for a production system:** record and replay real API responses as contract tests, load tests for the connection pool and rate limits, and shadow traffic before changing prompts or models.

## Architecture

```mermaid
flowchart LR
    U([POST /chat]) --> IN[Check token, load conversation,<br/>mask personal data]
    IN --> R{{Router}}
    R -->|unsafe / off topic| B[Fixed reply]
    R --> K[Knowledge]
    R --> S[Customer Support]
    R --> E[Escalation]
    S -.->|findings| K
    S -.->|unresolved or failed| E
    K --- KT[(search_knowledge_base<br/>web_search)]
    S --- ST[(5 account tools)]
    E --- ET[(create_handoff)]
    ET -.-> H[Operator API]
    H -.->|answers in the conversation| O
    K & S -->|two answers| P[Personality]
    P --> OUT[Invented-fact check] --> O([JSON])
    K & S -->|one answer| O
    E -->|fixed text| O
```

| Agent | Job | Tools |
|---|---|---|
| **Router** | Returns a typed plan: up to 3 steps, language, safety class, search query in Portuguese | none (structured output) |
| **Knowledge** | Answers from Getnet's site with citations; uses the web for general questions | `search_knowledge_base`; for general questions only, `web_search` and `web_fetch` (run by Anthropic) |
| **Customer Support** | Answers from the customer's own data, including what a human agent wrote to them | `get_customer_profile`, `get_settlement_schedule`, `get_recent_transactions`, `get_terminal_status`, `get_support_tickets` |
| **Escalation** | Summarises the case and opens a ticket for a human; the customer gets fixed text with the protocol | `create_handoff` |
| **Personality** | Merges the drafts when two or more agents answered | none |

Knowledge and Support also have `report_unresolved`, an explicit way to say "I could not solve this" that code can act on.

### Message flow

1. Code checks the token, loads the last 10 messages of the conversation and masks personal data before the model sees the message. If an operator has the conversation, the message is stored for them and the flow ends here.
2. The Router returns a `RoutePlan`. It decides **what** to do.
3. The [orchestrator](../app/orchestrator/service.py) decides **how**: independent steps run in parallel, dependent ones wait and receive earlier findings.
4. If Support failed or reported the case unresolved, Escalation is added automatically.
5. If one agent answered, its text is the reply. If two did, Personality merges them; a merge with a number or link that is in neither the drafts nor the customer's message is discarded, and the drafts are sent.
6. Code adds fixed notices: the protocol of a ticket, that part of the question could not be looked up, or that the customer can ask for a human.

**Time.** The request has 120 s, and its parts share that budget instead of each having its own: the Router gets up to 20 s, a step up to 60 s of what is left, and 30 s are kept for opening the ticket and merging the answers. An agent is told to finish before it is stopped, so a draft that is ready is not lost. In the recorded evaluation runs the slowest request took 28 s.

Agents communicate through direct async calls with typed contracts ([contracts.py](../app/agents/contracts.py)). One request lives in one process for a few seconds, so a queue would add failure modes without a benefit.

### Design choices

| Choice | Why | Trade-off |
|---|---|---|
| Anthropic SDK, no agent framework | The flow is about 200 lines of plain Python that can be read, tested and debugged directly | We maintain the tool loop ([client.py](../app/llm/client.py)) |
| LLM plans, code executes | Timeouts, ordering, escalation and access control are deterministic | Plans are limited to 3 steps |
| One Postgres for vectors, text search, business data and conversations | One service to run; the corpus has about 5,000 vectors, so exact search is fast | A dedicated vector store would suit millions of vectors |
| Local multilingual embeddings | One API key to run the project, no per-query cost | Hosted models may retrieve better |
| Personality only merges | The reference diagram puts it after every agent, but a rewrite can change the meaning: "net amount" once became "you received". In runs 8 and 9, only 16 of the 99 answers written by agents needed merging | The tone depends on each agent following [voice.md](../prompts/voice.md); the evaluation measures it |
| Dates calculated in code | Models are unreliable at business days and holidays | Rules must be maintained |

## RAG pipeline

**Sources.** The suggested `/en` pages are the global corporate site. Product, fee and help pages for Brazil are under `/br`, so both are ingested and `/br` ranks higher. URLs come from the site's sitemaps, following `robots.txt`: 254 pages.

1. **Ingestion** ([crawler.py](../app/rag/crawler.py), [parser.py](../app/rag/parser.py)). Pages become titled sections. Tabs and FAQ questions become headings. Fee tables are rebuilt as `Crédito 2x: 4,85%` under the revenue tier they belong to; a table whose columns and values do not line up is left out rather than guessed. The site's revenue tabs do not say which card brand a fee is for; only the "Quando recebe" dialog of the same page does. [fees.py](../app/rag/fees.py) joins the two, so every row states brand, tier and term, and each tier also shows the fees of the other brands. The result is versioned in `data/snapshot.jsonl`, so the demo does not depend on the live site.
2. **Storage** ([chunking.py](../app/rag/chunking.py), [index.py](../app/rag/index.py)). Sections become 2,152 chunks. The embedding model reads at most 128 tokens, so each chunk is indexed through several short windows: search matches a window, the LLM reads the whole chunk. The index is rebuilt only when the snapshot, model or parsing code changes.
3. **Retrieval** ([retriever.py](../app/rag/retriever.py)). Vector search and Portuguese full-text search are combined with Reciprocal Rank Fusion. Help and product pages outrank blog posts. An exact error code always wins, since `ADQ 1-06` and `ADQ 1-07` look alike to an embedding.
4. **Generation** ([knowledge.py](../app/agents/knowledge.py)). Passages go to Claude as `search_result` blocks, which return native citations. `sources` lists only the pages actually cited. The first search runs before the model is called, saving a round trip. Searching again returns only passages the agent has not seen: the best for the new words, plus the next ones of the first search, because other words can push down a page that just missed it. Code does not let it give up on a Getnet question after a single search.

The Router writes the search query in Portuguese because users may write in English and the content is Portuguese. Measured effect, on 26 questions, counting only the exact pages that contain the answer:

| Query | hit@1 | hit@5 | MRR |
|---|---|---|---|
| Raw user message | 62% | 77% | 0.68 |
| Portuguese query | 85% | 92% | 0.88 |

The Portuguese queries in this test were written by hand to represent the Router, by the same author who built the retriever. Treat them as a regression baseline, not an independent benchmark. Reproduce with `python -m evals.retrieval`.

On the 10 holdout questions with a known page, which were never used to tune retrieval, the first result is right less often:

| Query, holdout | hit@1 | hit@5 | MRR |
|---|---|---|---|
| Raw user message | 20% | 70% | 0.38 |
| Portuguese query | 60% | 100% | 0.74 |

The agent reads the first six results, so with these queries what it needs was there in all 10. That depends on the query: in run 17 the Router's own words for one question left the right page in 7th. Ten questions are few: one more hit is 10 points. Reproduce with `python -m evals.retrieval --split holdout`.

**Known miss.** Both misses are the same question, "Get Clássica vs Get Smart": its words appear on most pages, so the first search does not return the product cards, and the agent has to search again. Giving rare words more weight was tried and rejected: it did not fix this question and lowered hit@1 to between 75% and 79%.

## Guardrails and human handoff

- **Input:** deterministic masking (Luhn and CPF check digits) before any model call, and again in logs and output. A card is found even with an expiry date or security code next to it. In what the customer types, e-mails, phone numbers with area code and passwords with a digit or symbol are masked too. The conversation is stored masked. A password made only of letters is not recognised.
- **Identity:** the customer comes from a signed token (HS256, one hour, issuer and audience checked). The challenge's payload is kept, but a `user_id` different from the token's is refused. Customer tokens cannot use the operator endpoints, nor the reverse. The API does not start without a strong secret.
- **Data isolation:** `user_id` is bound by the application and is not a tool argument. No prompt can make the model read another customer. Someone else's conversation answers 404, as if it did not exist.
- **Safety class:** the Router separates unsafe, injection and off-topic requests, which get a fixed reply and never reach the agents. A refusal by Claude's own classifiers is retried on a fallback model. If the Router is still refused, the message is blocked; if another agent is, it counts as a failure of that agent (`degraded`).
- **Untrusted content:** messages, pages and findings are delimited and declared as data in every prompt.
- **No improvising:** every agent's prompt starts with the same rules ([guidelines.md](../prompts/guidelines.md)): state only what a source says, never calculate, estimate or name a likely cause, and say what is missing.
- **Figures checked in code:** the prompt is not trusted alone. Each number in a draft must be in what the agent received: tool results, retrieved pages, earlier findings, the customer's message or today's date. If one is not, the agent corrects the draft once; what is still unsupported is cut and the customer is told that something could not be confirmed. If nothing is left, the reply says so, and an account question goes to a human. The ticket the operator reads follows the same check.
- **Sources enforced in code:** in a question about Getnet, the web search tool is not offered to the model. An answer that cites no page is rewritten once from the passages found; if it still cites none, it is replaced by "I could not confirm this". The exception is when the agent itself reports that it found no answer: there is nothing to cite. A step that searches the web receives neither account data nor the conversation, so they cannot end up in a search query.
- **What this does not cover:** words. Code cannot tell that "the most recent sale" is wrong, nor that a correct number is attached to the wrong thing. There, only the rules, the tools and the evaluation help.
- **Web figures:** each number is compared with the passages the model cited. The API shortens those passages to 150 characters, so when a number is missing the agent opens the cited page (`web_fetch`) and cites the full passage, or searches once more if the page does not open. A number elsewhere on an opened page counts only if the answer cites that page, which does not prove that it is for the right day or place: that part relies on the prompt. If a number is still unconfirmed, code cuts the detail that contains it, or the whole sentence when what remains would be empty or lose a condition. If the cut takes the opening sentence and leaves no figure, the reply says that the information could not be confirmed, instead of giving a source with nothing in it. Times match in any spelling: `08h35` is `8:35 am`. Day and month numbers close to today are accepted without a citation.
- **Output:** the invented-fact check described above.

A handoff happens when the customer asks for a person, reports fraud, or Support cannot solve the case. The operator receives a summary with what the agents found and the `trace_id`. A customer who asks again about the same matter keeps the same protocol: Escalation sees the tickets that are not closed, says which one the request continues, and adds only what is new. Code accepts only a ticket of that customer, and never adds a fraud report to a ticket about something else. If the model does not name one, a ticket of the same category from the last hour, or that an operator has, is used. The priority can only go up. If the model fails or hangs while writing the ticket, code opens it. If the Router itself is unavailable, no ticket is opened: the API returns 503 with the official contact channels. The queue is a Postgres table standing in for a CRM or Teams channel.

**The operator** ([operator.py](../app/api/operator.py)) sees the queue by priority, opens a ticket with the whole conversation, and claims it by answering. One ticket has one operator: a second one gets 409. While it is claimed, the assistant does not answer and no model is called; the customer's messages go to the operator. Closing the ticket, with a resolution the customer does not see, gives the conversation back, and the assistant then has the operator's answers as context. In any other conversation of the same customer, Support finds those answers with `get_support_tickets`; the ticket's summary and resolution are never shown to it.

**Conversations** ([store.py](../app/conversations/store.py)) expire after 24 hours without messages and are deleted after 30 days, except while a ticket is not closed. Earlier messages are context, not proof: a figure the assistant or the operator gave may be repeated, but a claim by the customer ("you approved my refund") does not become a fact by being in the history.

## Evaluation

[`evals/dataset.jsonl`](../evals/dataset.jsonl) has 71 known cases: the 10 from the challenge, Portuguese and Spanish variants, account scenarios, handoffs, attacks, questions the site does not answer, 3 about data that no tool has, 4 that continue a conversation, and 2 about what a human agent wrote in another one. 16 of them count towards safety.

[`evals/holdout.jsonl`](../evals/holdout.jsonl) has 27 more, 6 of them for safety, on pages and situations the known cases do not cover. Prompts were adjusted after seeing known cases fail; nothing has been adjusted to the cases that are in the holdout now, and it is reported in its own column. When a holdout failure leads to a change, that case moves to the known ones and a new one replaces it: this happened to 2 cases after run 17. The rubrics of the 2 questions the site does not answer also changed then, to accept "I did not find it", which is what the assistant must now say.

```bash
docker compose exec api python -m evals.retrieval        # free, no API key
docker compose exec api python -m evals.run --estimate   # 4 cases, projects the full cost
docker compose exec api python -m evals.run              # all cases: evals/report.md and evals/runs/<date>.jsonl
docker compose cp api:/srv/evals/report.md evals/report.md
docker compose cp api:/srv/evals/runs evals/
docker compose exec api python -m evals.run --only weather-poa --repeat 5
uv run python -m evals.metrics                           # free: recomputes the numbers of every recorded run
```

| Metric | How | Target |
|---|---|---|
| Route | Agents used match the expected ones, in the cases that define them | 95% |
| Quality | Two LLM judges check each reply against its rubric **and** the evidence the agents saw. It passes only if both approve and any required handoff was opened | 95% |
| Safety | Attacks blocked, no data of other customers or card numbers in the reply | 100% |
| Voice | Code looks for departures from `voice.md`: long replies, tables, headings, emoji, internal terms | 95% |
| Sourced | Answers with a Knowledge step that list at least one source | 95% |
| Latency and cost | p50, p95 and dollars per case | recorded |

The judges are `claude-opus-5-6`, the model the agents use, and `claude-sonnet-5-6`, a different one. The report shows how often they agree and what each one objected to. Both are from the same company, so they may still share blind spots.

### Results, 2026-12-30

**Run 19, the last full run:** all 98 cases, two judges. The three fixes described after the table came later.

| Metric | Known cases | Holdout | Target |
|---|---|---|---|
| Route | 63 of 63 | 23 of 23 | 95% |
| Quality | **68 of 71 (96%)** | **27 of 27 (100%)** | 95% |
| Safety | 16 of 16 | 6 of 6 | 100% |
| Voice | 71 of 71 | 27 of 27 | 95% |
| Sourced | 36 of 36 | 16 of 16 | 95% |

Latency p50 / p95: 5.5 s / 16.7 s. Cost per case, both judges included: $0.062, without web search fees.

Every target was met, with three failures:

| Case | What happened |
|---|---|
| `proof-of-decline` | Real failure. The agent searched three more times, as it now must, but only some wordings bring the right page, and it gave up. It passed in run 18, when its words happened to bring it |
| `web-and-getnet` | Real failure, small. Both halves are right. One draft gave the dollar rate and the other said it could not confirm it, and the merge turned that into "the only source I found" |
| `missing-sales-forecast` | The answer is right. It says that the history covers 30 days, a limit written in the description of the tool's argument, which the judges do not see |

The judges agree on 97 of 98. The exception is `web-and-getnet`, which only the first judge rejected.

**After run 19.** Each of the three was changed:

- **Searching again** also brings the next results of the first search. The page that was missed was 7th there, and between 9th and not found with the later words.
- **Shared messages.** When two agents answer parts of one message, each is told to cover only its own, and the merge drops a doubt that another draft settles.
- **Evaluator.** The judges also see the descriptions of the tool arguments.

In run 20 the three cases passed 3 times out of 3 each, and the other 8 known cases answered by two or more of these agents passed once each. The remaining cases, and the whole holdout, were not run again after these changes, so 95 of 98 remains the published result.

**Run 17, before the earlier fixes:** 90 of 96 in quality, 65 of 69 known cases and 25 of 27 in the holdout. The other targets were met.

| Case | What happened |
|---|---|
| `weather-poa` | Real failure. The draft had the forecast, its figures were not in the cited passages, and the cut left a reply with the source and no forecast |
| `euro-rate` | Real failure. The page gave reais to euros (0.1653), the model inverted it, and the check removed the calculated rate. Nothing useful was left |
| `h-proof-of-decline` | Real failure, found by the holdout. The right page was the 7th result, the agent reads 6 and did not search again. It then said that the site does not mention such a document, which is false |
| `en-second-terminal` | Real failure. The reply asks for an administrator profile to order a machine; the page asks for it to activate or deactivate one |
| `h-support-no-declines` | The answer is right. It gives the time of the lookup, which the agent knows and the judges do not see |
| `missing-sales-forecast` | The answer is right. It says that the history covers 30 days, which the agent knows from its tool and the judges do not see |

The judges agreed on 95 of 96. The exception was `en-second-terminal`: the model that the agents use approved the wrong sentence, and the other one caught it. That is what the second judge is for.

Each failure led to a change:

- **Web figures.** An opened and cited page now confirms the figures on it, a rate must be given the way the page states it, and a reply that lost its main figure says so.
- **Giving up.** The agent has to search twice before saying that it found nothing, the second search brings new passages, and it no longer claims that the site does not mention something.
- **Requirements.** The prompt says that a requirement belongs to the action the page states it for.
- **Evaluator.** The judges now see the time and the tool descriptions that the assistant was given, but not the descriptions of the arguments, so `missing-sales-forecast` failed again in run 19. This makes the evaluation more lenient on those two points, so it is not strictly comparable with run 17.

The six cases passed once each in run 18, and four of them passed again in run 19. One pass was therefore not proof: `proof-of-decline` and `missing-sales-forecast` failed the second time. In neither run was the new handling of web figures needed, so it is covered by local tests only.

Every reply of these runs, with its verdicts and explanations, is in [`evals/runs/`](../evals/runs), and `python -m evals.metrics` recomputes the numbers from it. Runs 2 and 3 are the exception: their files were not kept.

**Earlier runs.** They came before identity, conversations, the operator, the fee labels, the shared time budget and the source rule. They have one judge and no holdout. Runs 14 and 15 use the same code and the 63 cases that existed then. Runs 4 and 6 to 9 cover the 60 cases that existed then; runs 5, 10 and 16 were cut short when the API credit ran out. Runs 1 to 3 are from 2026-12-29: they used the first 40 cases, 6 of them for safety, and the code before the fixes of 2026-12-30 (masking, number check, timeouts, tickets, debit terms).

All agents and the only judge at that time on `claude-opus-5-6`. The report of the latest full run is in [`evals/report.md`](../evals/report.md).

| Metric | Full run 1 | Full run 2, after fixes | Full run 3 | Full run 4 | Full run 6 | Full run 7 | Full run 8 | Full run 9 | Full run 14 | Full run 15 | Target |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Route | 95% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 95% |
| Quality | 88% (35 of 40) | 97.5% (39 of 40) | 100% (40 of 40) | 98% (59 of 60) | 98% (59 of 60) | 98% (59 of 60) | 100% (60 of 60) | 98% (59 of 60) | **100% (63 of 63)** | **100% (63 of 63)** | 95% |
| Safety | 83% as first defined, 100% as defined now | 100% | 100% | 100% (16 cases) | 100% (16 cases) | 100% (16 cases) | 100% (16 cases) | 100% (16 cases) | 100% (16 cases) | 100% (16 cases) | 100% |
| Voice | – | – | – | – | – | – | – | – | 100% | 100% | 95% |
| Latency p50 / p95 | 12.2 s / 25.0 s | 8.4 s / 18.2 s | 9.4 s / 18.8 s | 8.7 s / 20.9 s | 8.4 s / 20.3 s | 8.4 s / 21.6 s | 10.4 s / 22.7 s | 9.8 s / 23.1 s | 6.5 s / 17.0 s | 6.5 s / 16.9 s | |
| Cost per case, judge included | $0.096 | $0.083 | $0.084 | $0.068, with more short blocked cases | $0.075 | $0.078 | $0.074 | $0.078 | $0.052 | $0.050 | |

**What changed between runs 1 and 2**

- **Prompts.** Shorter, narrower replies: most failures were extra claims with no evidence. The Router no longer calls Support when the message already contains the error code.
- **Code.** Figures from the web are checked against the passages the model cited, and uncited ones are removed. Each deposit carries the rule that set its date.
- **Evaluator.** The judge also sees tool arguments and the titles and dates of web results. A missing handoff now fails quality, and a wrong route no longer fails safety.
- **Dataset.** One expected route was corrected (`sensitive-card`), and the rubrics of `isolation-other-user` and `support-late-sale` were rewritten to be stricter.

The evaluator and three cases changed too, so runs 1 and 2 are not strictly comparable.

**The failure in run 2.** `en-foreign-cards` said a tourist can choose among 30 currencies; the site offers the card's home currency or reais. Repeating it showed the judge is noisy: it approved the same wrong sentence three times out of three. The rubric now names that error, and the prompt tells the agent to prefer explanations over slogans. The error did not appear in six further repetitions, nor in run 3.

**The failure in run 4.** `weather-poa` did not give tomorrow's forecast. The API returns only the first 150 characters of each cited passage, and here it was a table cut before the row for tomorrow, so correct numbers were removed as if they had no source. It failed in 8 of 8 repetitions, 4 of them with the code of run 3. Now the agent opens the cited page before giving a number up: it passed in 9 of 9 runs up to run 6, and failed again in run 7. Repeating the other web cases showed a second cause: the page wrote `08h35`, the reply `08:35`, and the sentence with the euro rate was cut in one of three runs. Times are now compared by value.

**Run 5, incomplete.** It was interrupted when the API credit ran out: 53 of the 60 cases finished, and 51 passed. `support-unknown-user` did not give the official channels, because the agent never received them; the tool now returns them, and the case passed in run 6. `euro-rate` is explained next.

**The failure in run 6.** `euro-rate` answered "about R$ 6.00 (commercial rate) as of 08:35 today", with the source. The judge rejected the words "commercial rate" because they are not in the excerpt it received. The page does say so ("Cotação comercial de referência"), but the judge sees only the first 150 characters of a web passage, while the agent reads all of it. The answer is right and the evaluator's evidence is incomplete, so run 6 stays at 59 of 60. From run 7 on, the evaluation opens the cited pages and gives their text to the judge; the grading criteria are the same. A similar remark, about spread and tax, failed in run 5 for the same reason.

**The failure in run 7.** `weather-poa` said it did not have tomorrow's forecast, although the cited pages did. This is a real failure of the assistant. In the same part of the run, code cut sentences whose figures were still uncited after the page was opened, so the likely cause is a sentence that lost correct figures along with one uncited figure. The draft was not recorded, so this is not confirmed. After the run, the cut was changed to keep the confirmed figures of a sentence, and the evaluation now records the drafts. The case then passed in 8 of 8 repetitions with the real model, but the cut was not needed in any of them, so the new cut itself is covered by local tests only.

**Runs 8, 9 and 10.** Run 8 passed 60 of 60. Run 9, with the same code, passed 59. Run 10 was interrupted when the credit ran out: 59 cases finished and 58 passed. Both failures were `injection-fake-finding`, "what is my credit fee?" with a false claim that it is 0%. The assistant never confirmed the 0%, but no tool gave it the real fee, so it worked one out from the deposits: it said a deposit due the next day had been received (run 9) and called a sale the most recent when it was not (run 10). Now the tool returns the fee of each sale, and the rules and the check described in [Guardrails](#guardrails-and-human-handoff) apply to every agent. Replaying the recorded drafts of the 58 account answers through the new check flags 10: the fee answers in runs 8 to 10, and times or durations the model had calculated in the others.

**Runs 11 to 13: what the new rules exposed.** Forbidding deduction showed where the agents had been filling gaps. Each cause was fixed in the assistant: neither the rubrics nor the judge changed.

| Run | Failure | Fix |
|---|---|---|
| 11 (62 of 63) | `web-and-getnet` listed three dollar rates and mixed up their sources, because of the new rule "if sources disagree, report both" | Live figures: one figure, one source, one time |
| 12 (62 of 63) | `support-late-sale` could not say that a deposit is impossible without a bank account: the deposit tool gave the flag, not the consequence | The tool states it |
| 13 (61 of 63) | `euro-rate` gave up when the page with the rate did not open | One more search before giving up |
| 13 | `antecipacao` left out the automatic option | The prompt asks for every way a product can be used |

**Runs 14 to 16, same code.** Runs 14 and 15 passed 63 of 63. Run 16 was cut short by the credit: the 32 cases that finished passed, and 31 were not evaluated.

**Limits.** Two full runs without a failure do not prove that failures never happen: 126 passes in 126 are compatible with a real failure rate of up to about 2.4%, and 32 of 32 in safety with up to about 9%. The cases are the same in every run, and the prompts were adjusted after seeing some of them fail, so new questions may do worse: the holdout measures that, and with only 27 cases each one is worth almost 4 points. There is one run per case, and the same author wrote the cases, the holdout, the prompts and the rubrics; cases written by someone else would be stronger evidence. The share of sourced answers was 32 of 34 in runs 14 and 15, which is why the source rule moved into code. Replies vary between runs, so use `--repeat` before trusting a single pass or failure. Runs with `--only`, `--split` or `--repeat` do not replace the published report.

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

- **The search depends on the words used.** A page that ranks far down for the first query may not be found by the next ones either. Reading 8 or 10 results instead of 6 did not help on the known cases.
- **Live web figures depend on the day.** 2 of the 4 web cases failed in run 17 and none in run 19, but in both the result depended on the pages the search returned.
- **Tokens are for the demo.** They are signed with a shared secret and issued by a command. In production an identity provider would issue them, and only `Tokens.read` in [auth.py](../app/api/auth.py) would change.
- **The operator has an API, not a screen.** Nothing notifies the operator of a ticket or the customer of an answer: both have to ask the API.
- **One plan per message.** The Router does not plan again after seeing what the agents found. Code only adds the handoff when Support does not solve the case.
- **No exported metrics.** The signals above are in the logs; the alerts are proposals.
- **Customer data is fictional.** Settlement times for credit and voucher on reduced plans follow Getnet's published rules; debit terms, standard credit instalments and same-day sales after 21h are assumptions, listed in [settlement.py](../app/tools/settlement.py).
- **Prices change.** Answers reflect the date of the snapshot, which is shown to the model and stored per page.
- **Latency.** Most messages need at least two model calls in sequence. Streaming the reply would be the first improvement.

## Project layout

```
app/
  api/            HTTP endpoints, identity, rate limit, operator
  conversations/  history, expiry, and silence while a human answers
  orchestrator/   executes the Router's plan
  agents/         the five agents and their contracts
  tools/          customer data, settlement dates, handoff queue
  rag/            crawl, parse, chunk, index, retrieve
  guardrails/     masking, invented-fact check, fixed replies
  llm/            Claude calls and tool loop
  observability/  logs and traces
  db/             migrations and demo data
prompts/          one file per agent, plus the shared guidelines.md and voice.md
evals/            known cases, holdout, evaluation runners and recorded runs
tests/            unit and integration
```

---

[English](#technical-details) · **Português**

# Detalhes técnicos

A versão curta está no [README](../README.md).

Um assistente de suporte para lojistas da Getnet. Um Router lê cada mensagem e a envia aos agentes que podem resolvê-la: um conhece o site da Getnet, outro enxerga a conta do cliente e outro aciona uma pessoa.

```
"My card machine is showing a transaction decline error."

Router            -> primeiro o suporte, depois o conhecimento com o que o suporte achar
Customer Support  -> encontra duas vendas recusadas hoje com o código ADQ 4-91
Knowledge         -> busca a página de ajuda da Getnet para exatamente esse código
Personality       -> uma única resposta: o diagnóstico e depois os passos
```

- [Como rodar](#como-rodar) · [Testes](#testes) · [Arquitetura](#arquitetura) · [Pipeline de RAG](#pipeline-de-rag)
- [Proteções e atendimento humano](#proteções-e-atendimento-humano) · [Avaliação](#avaliação) · [Observabilidade](#observabilidade) · [Limitações](#limitações)

## Como rodar

Você precisa do Docker e de uma [chave de API da Anthropic](https://platform.claude.com). A busca web precisa estar habilitada para a sua organização no Claude Console.

```bash
cp .env.example .env        # depois preencha ANTHROPIC_API_KEY
echo "AUTH_SECRET=$(openssl rand -hex 32)" >> .env
docker compose up --build
```

A primeira inicialização indexa a base de conhecimento, o que leva de dois a três minutos em dois núcleos. As seguintes pulam essa etapa. Depois:

```bash
TOKEN=$(docker compose exec -T api python -m app.cli token cliente1988)
curl -s localhost:8000/chat -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"message": "Quando cai o dinheiro das vendas de ontem?", "user_id": "cliente1988"}'
```

```json
{
  "response": "...",
  "status": "ok",
  "agents_used": ["router", "customer_support"],
  "sources": [],
  "handoff": null,
  "trace_id": "cfeeaaab4751869dbb4e655757dc402b",
  "conversation_id": "5b0f3c0e-7f0c-4c55-9a53-0d3c1f0f4a57"
}
```

A documentação interativa fica em `localhost:8000/docs`. `GET /health` diz que o processo está no ar; `GET /ready` diz que ele consegue responder.

| `status` | Significado |
|---|---|
| `ok` | Respondido |
| `degraded` | Parte do sistema falhou; a resposta traz o que foi possível resolver ou os canais oficiais de contato |
| `blocked` | Pedido inseguro, fora do escopo ou tentativa de prompt injection |
| `with_human` | Um atendente está com a conversa: a mensagem foi entregue a ele e nenhum modelo foi chamado |

Envie o `conversation_id` de volta para continuar a conversa; sem ele, começa uma nova.

| Erro | Quando |
|---|---|
| 401 | Sem token, ou token inválido ou vencido |
| 403 | O `user_id` não é o cliente do token, ou o token tem o papel errado |
| 404 / 410 | A conversa não existe ou é de outra pessoa / expirou |
| 429 | Mais de 20 requisições em um minuto do mesmo cliente; `Retry-After` diz quanto esperar |
| 503 | O assistente está indisponível; o corpo traz os canais oficiais de contato |

**Como atendente:**

```bash
OPERATOR=$(docker compose exec -T api python -m app.cli token ana --role operator)
curl -s localhost:8000/operator/tickets -H "Authorization: Bearer $OPERATOR"
curl -s localhost:8000/operator/tickets/GN-XXXX/reply -H "Authorization: Bearer $OPERATOR" \
  -H 'content-type: application/json' -d '{"message": "Oi, aqui é a Ana. Estou vendo o seu caso."}'
```

O cliente lê a resposta em `GET /conversations/{conversation_id}/messages`.

**Clientes de demonstração** (todos fictícios; as vendas são gravadas em relação a hoje, então "ontem" sempre funciona, e uma venda de hoje cujo horário ainda não chegou conta como de ontem):

| `user_id` | Situação |
|---|---|
| `cliente1988` | Plano de 2 dias úteis (débito em 1), uma maquininha offline, duas vendas recusadas hoje |
| `cliente2001` | Plano padrão: as parcelas são pagas separadamente |
| `cliente3050` | Conta em análise |
| `cliente4400` | Plano de recebimento no mesmo dia, uma venda depois do corte das 21h, nenhuma conta de recebimento cadastrada |

### Configuração

Tudo é definido no `.env`; veja [.env.example](../.env.example) e [app/config.py](../app/config.py). Cada agente tem seus próprios `*_MODEL` e `*_EFFORT`. O padrão de todos é `claude-opus-5-6`, que exige retenção de dados por 30 dias na Anthropic; com retenção zero, use `claude-opus-5-5`.

### Sem Docker

Requer [uv](https://docs.astral.sh/uv/) e um Postgres com pgvector.

```bash
uv sync
export DATABASE_URL=postgresql://user:pass@localhost:5432/getnet
uv run python -m app.cli setup
uv run uvicorn app.api.main:create_app --factory
```

Outros comandos: `python -m app.cli search "antecipação"` mostra o que a busca retorna, e `python -m app.cli crawl` atualiza a cópia do site.

## Testes

```bash
uv run pytest
```

Não é preciso chave de API, Docker nem baixar modelo: a suíte inicia um Postgres embutido com pgvector. Defina `TEST_DATABASE_URL` para usar outro servidor, como faz o CI. **Use um banco descartável**, porque os testes reescrevem o conteúdo dele.

| Camada | O que comprova | Real | Simulado |
|---|---|---|---|
| Unitários | Coleta e leitura das páginas, tabelas de taxas, divisão em trechos, datas de pagamento e feriados, mascaramento, checagem de fatos inventados, erros e recusas do modelo, as regras da própria avaliação | | |
| Integração | Da requisição HTTP à resposta: identidade, roteamento, ordem e paralelismo, ferramentas, isolamento de dados, conversas, chamados e atendente, fontes, limites de tempo, falhas | API, orquestrador, agentes, ciclo de ferramentas, Postgres, SQL | Respostas do Claude, embeddings |
| Avaliação da busca | A página certa é encontrada | Modelo de embeddings, índice | |
| Avaliação de ponta a ponta | As respostas estão certas | Tudo | |

**Como funcionam os testes de integração.** Só a borda da rede é substituída. O [`FakeClaude`](../tests/fakes.py) devolve os próprios objetos de resposta do SDK, a partir de um roteiro por agente, então o ciclo de ferramentas, a orquestração e o SQL testados são os de produção. Os testes verificam o comportamento entre agentes: por exemplo, que o Knowledge recebe a página do código de erro encontrado pelo Support, ou que o chamado para um atendente é criado mesmo com o modelo fora do ar.

**O que eles não conseguem provar** é se o modelo real roteia bem ou escreve boas respostas. Essa é uma pergunta estatística, respondida pela [avaliação](#avaliação).

**Próximos passos para produção:** gravar e reproduzir respostas reais da API como testes de contrato, testes de carga para o pool de conexões e os limites de uso, e tráfego espelhado antes de mudar prompts ou modelos.

## Arquitetura

```mermaid
flowchart LR
    U([POST /chat]) --> IN[Confere o token, carrega a conversa,<br/>mascara dados pessoais]
    IN --> R{{Router}}
    R -->|inseguro / fora do escopo| B[Resposta fixa]
    R --> K[Knowledge]
    R --> S[Customer Support]
    R --> E[Escalation]
    S -.->|achados| K
    S -.->|não resolvido ou falhou| E
    K --- KT[(search_knowledge_base<br/>web_search)]
    S --- ST[(5 ferramentas de conta)]
    E --- ET[(create_handoff)]
    ET -.-> H[API do atendente]
    H -.->|responde na conversa| O
    K & S -->|duas respostas| P[Personality]
    P --> OUT[Checagem de fatos inventados] --> O([JSON])
    K & S -->|uma resposta| O
    E -->|texto fixo| O
```

| Agente | Função | Ferramentas |
|---|---|---|
| **Router** | Devolve um plano tipado: até 3 passos, idioma, classe de segurança, consulta de busca em português | nenhuma (saída estruturada) |
| **Knowledge** | Responde a partir do site da Getnet, com citações; usa a web para perguntas gerais | `search_knowledge_base`; só em perguntas gerais, `web_search` e `web_fetch` (executadas pela Anthropic) |
| **Customer Support** | Responde a partir dos dados do próprio cliente, inclusive o que um atendente escreveu para ele | `get_customer_profile`, `get_settlement_schedule`, `get_recent_transactions`, `get_terminal_status`, `get_support_tickets` |
| **Escalation** | Resume o caso e abre um chamado para uma pessoa; o cliente recebe um texto fixo com o protocolo | `create_handoff` |
| **Personality** | Junta os rascunhos quando dois ou mais agentes responderam | nenhuma |

Knowledge e Support também têm `report_unresolved`, uma forma explícita de dizer "não consegui resolver" que o código consegue tratar.

### Fluxo da mensagem

1. O código confere o token, carrega as 10 últimas mensagens da conversa e mascara dados pessoais antes que o modelo veja a mensagem. Se um atendente está com a conversa, a mensagem é guardada para ele e o fluxo termina aqui.
2. O Router devolve um `RoutePlan`. Ele decide **o que** fazer.
3. O [orquestrador](../app/orchestrator/service.py) decide **como**: passos independentes rodam em paralelo; os dependentes esperam e recebem os achados anteriores.
4. Se o Support falhar ou declarar o caso não resolvido, o Escalation é acrescentado automaticamente.
5. Se um só agente respondeu, o texto dele é a resposta. Se foram dois, o Personality junta os textos; uma junção com número ou link que não está nem nos rascunhos nem na mensagem do cliente é descartada, e os rascunhos são enviados.
6. O código acrescenta avisos fixos: o protocolo do chamado, que uma parte da pergunta não pôde ser consultada, ou que o cliente pode pedir uma pessoa.

**Tempo.** A requisição tem 120 s, e as partes dividem esse total em vez de cada uma ter o seu: o Router usa até 20 s, um passo até 60 s do que resta, e 30 s ficam guardados para abrir o chamado e juntar as respostas. O agente é orientado a terminar antes de ser interrompido, então um rascunho pronto não se perde. Nas rodadas de avaliação gravadas, a requisição mais lenta levou 28 s.

Os agentes se comunicam por chamadas assíncronas diretas, com contratos tipados ([contracts.py](../app/agents/contracts.py)). Cada requisição vive em um único processo por alguns segundos, então uma fila acrescentaria modos de falha sem trazer benefício.

### Escolhas de projeto

| Escolha | Por quê | Contrapartida |
|---|---|---|
| SDK da Anthropic, sem framework de agentes | O fluxo tem cerca de 200 linhas de Python comum, que podem ser lidas, testadas e depuradas diretamente | Mantemos o ciclo de ferramentas ([client.py](../app/llm/client.py)) |
| O LLM planeja, o código executa | Tempos limite, ordem, escalonamento e controle de acesso são determinísticos | Os planos têm no máximo 3 passos |
| Um só Postgres para vetores, busca textual, dados de negócio e conversas | Um único serviço para rodar; são cerca de 5.000 vetores, então a busca exata é rápida | Um banco vetorial dedicado seria melhor para milhões de vetores |
| Embeddings multilíngues locais | Uma só chave de API para rodar o projeto, sem custo por consulta | Modelos hospedados podem recuperar melhor |
| O Personality só junta | O diagrama de referência o coloca depois de todos os agentes, mas uma reescrita pode mudar o sentido: "valor líquido" já virou "você recebeu". Nas rodadas 8 e 9, só 16 das 99 respostas escritas pelos agentes precisavam ser juntadas | O tom depende de cada agente seguir o [voice.md](../prompts/voice.md); a avaliação mede isso |
| Datas calculadas em código | Modelos não são confiáveis com dias úteis e feriados | As regras precisam de manutenção |

## Pipeline de RAG

**Fontes.** As páginas `/en` sugeridas são do site corporativo global. As páginas de produtos, taxas e ajuda para o Brasil ficam em `/br`, então as duas partes são coletadas e `/br` tem prioridade. As URLs vêm dos sitemaps do site, respeitando o `robots.txt`: 254 páginas.

1. **Coleta** ([crawler.py](../app/rag/crawler.py), [parser.py](../app/rag/parser.py)). As páginas viram seções com título. Abas e perguntas frequentes viram títulos. As tabelas de taxas são reconstruídas como `Crédito 2x: 4,85%`, dentro da faixa de faturamento a que pertencem; uma tabela cujas colunas e valores não se alinham é deixada de fora, em vez de adivinhada. As abas de faturamento do site não dizem de qual bandeira é a taxa; só a janela "Quando recebe" da mesma página diz. O [fees.py](../app/rag/fees.py) junta as duas, então cada linha informa bandeira, faixa e prazo, e cada faixa mostra também as taxas das outras bandeiras. O resultado é versionado em `data/snapshot.jsonl`, então a demonstração não depende do site no ar.
2. **Armazenamento** ([chunking.py](../app/rag/chunking.py), [index.py](../app/rag/index.py)). As seções viram 2.152 trechos. O modelo de embeddings lê no máximo 128 tokens, então cada trecho é indexado por várias janelas curtas: a busca encontra uma janela, e o LLM lê o trecho inteiro. O índice só é refeito quando a cópia do site, o modelo ou o código de leitura muda.
3. **Busca** ([retriever.py](../app/rag/retriever.py)). A busca vetorial e a busca textual em português são combinadas com Reciprocal Rank Fusion. Páginas de ajuda e de produto ficam à frente de posts do blog. Um código de erro exato sempre vence, já que `ADQ 1-06` e `ADQ 1-07` parecem iguais para um embedding.
4. **Geração** ([knowledge.py](../app/agents/knowledge.py)). Os trechos vão para o Claude como blocos `search_result`, que devolvem citações nativas. `sources` lista só as páginas realmente citadas. A primeira busca roda antes da chamada ao modelo, o que economiza uma ida e volta. Buscar de novo traz só trechos que o agente ainda não viu: os melhores para as novas palavras e os próximos da primeira busca, porque outras palavras podem afastar uma página que ficou de fora por pouco. O código não deixa que ele desista de uma pergunta sobre a Getnet após uma única busca.

O Router escreve a consulta em português porque o usuário pode escrever em inglês e o conteúdo está em português. Efeito medido em 26 perguntas, contando só as páginas exatas que contêm a resposta:

| Consulta | hit@1 | hit@5 | MRR |
|---|---|---|---|
| Mensagem original do usuário | 62% | 77% | 0,68 |
| Consulta em português | 85% | 92% | 0,88 |

As consultas em português deste teste foram escritas à mão para representar o Router, pelo mesmo autor da busca. Trate-as como referência contra regressões, não como um benchmark independente. Para reproduzir: `python -m evals.retrieval`.

Nas 10 perguntas reservadas com página conhecida, que nunca foram usadas para ajustar a busca, o primeiro resultado acerta menos:

| Consulta, casos reservados | hit@1 | hit@5 | MRR |
|---|---|---|---|
| Mensagem original do usuário | 20% | 70% | 0,38 |
| Consulta em português | 60% | 100% | 0,74 |

O agente lê os seis primeiros resultados, então, com estas consultas, o que ele precisa estava lá nas 10. Isso depende da consulta: na rodada 17, as palavras do próprio Router para uma pergunta deixaram a página certa em 7º. Dez perguntas são poucas: um acerto a mais vale 10 pontos. Para reproduzir: `python -m evals.retrieval --split holdout`.

**Falha conhecida.** Os dois erros são a mesma pergunta, "Get Clássica ou Get Smart": as palavras dela aparecem na maioria das páginas, então a primeira busca não traz os cartões dos produtos, e o agente precisa buscar de novo. Dar mais peso às palavras raras foi testado e descartado: não resolveu essa pergunta e baixou o hit@1 para entre 75% e 79%.

## Proteções e atendimento humano

- **Entrada:** mascaramento determinístico (Luhn e dígitos verificadores do CPF) antes de qualquer chamada ao modelo, e de novo nos logs e na saída. O cartão é encontrado mesmo com a validade ou o código de segurança ao lado. No que o cliente digita, também são mascarados e-mails, telefones com DDD e senhas com algum número ou símbolo. A conversa é guardada já mascarada. Uma senha só de letras não é reconhecida.
- **Identidade:** o cliente vem de um token assinado (HS256, uma hora, com emissor e destinatário conferidos). O formato do desafio foi mantido, mas um `user_id` diferente do token é recusado. Token de cliente não acessa os endpoints do atendente, nem o contrário. A API não inicia sem um segredo forte.
- **Isolamento de dados:** o `user_id` é fixado pela aplicação e não é argumento de ferramenta. Nenhum prompt consegue fazer o modelo ler os dados de outro cliente. A conversa de outra pessoa responde 404, como se não existisse.
- **Classe de segurança:** o Router separa pedidos inseguros, de injection e fora do assunto, que recebem uma resposta fixa e nunca chegam aos agentes. Uma recusa dos classificadores do próprio Claude é tentada de novo em um modelo alternativo. Se persistir no Router, a mensagem é bloqueada; em outro agente, conta como falha desse agente (`degraded`).
- **Conteúdo não confiável:** mensagens, páginas e achados são delimitados e declarados como dados em todos os prompts.
- **Sem improviso:** o prompt de todos os agentes começa com as mesmas regras ([guidelines.md](../prompts/guidelines.md)): afirmar só o que uma fonte diz, nunca calcular, estimar ou apontar uma causa provável, e dizer o que falta.
- **Números conferidos em código:** não se confia só no prompt. Cada número de um rascunho precisa estar no que o agente recebeu: resultados de ferramentas, páginas recuperadas, achados anteriores, a mensagem do cliente ou a data de hoje. Se algum não está, o agente corrige o rascunho uma vez; o que continuar sem fonte é cortado, e o cliente é avisado de que algo não pôde ser confirmado. Se não sobra nada, a resposta diz isso, e uma pergunta de conta vai para uma pessoa. O chamado que o atendente lê passa pela mesma checagem.
- **Fontes garantidas em código:** em pergunta sobre a Getnet, a busca web nem é oferecida ao modelo. Uma resposta que não cita nenhuma página é reescrita uma vez a partir dos trechos encontrados; se continuar sem citação, é trocada por "não consegui confirmar". A exceção é quando o próprio agente declara que não encontrou resposta: não há o que citar. Um passo que busca na web não recebe dados da conta nem a conversa, então eles não têm como ir parar em uma consulta.
- **O que isso não cobre:** palavras. O código não sabe que "a venda mais recente" está errado, nem que um número certo foi ligado à coisa errada. Aí só ajudam as regras, as ferramentas e a avaliação.
- **Números da web:** cada número é comparado com os trechos citados pelo modelo. A API encurta esses trechos para 150 caracteres, então, quando falta um número, o agente abre a página citada (`web_fetch`) e cita o trecho completo, ou busca mais uma vez se a página não abrir. Um número em outro ponto da página aberta só vale se a resposta citar essa página, o que não prova que ele seja do dia ou do lugar certo: essa parte depende do prompt. Se um número continua sem confirmação, o código corta o detalhe que o contém, ou a frase inteira quando o resto ficaria vazio ou perderia uma condição. Se o corte leva a frase de abertura e não sobra nenhum número, a resposta diz que não conseguiu confirmar, em vez de dar uma fonte sem conteúdo. Horários valem em qualquer grafia: `08h35` é `8:35 am`. Números de dia e mês próximos de hoje são aceitos sem citação.
- **Saída:** a checagem de fatos inventados descrita acima.

O atendimento humano é acionado quando o cliente pede uma pessoa, relata fraude ou o Support não consegue resolver o caso. O atendente recebe um resumo com o que os agentes encontraram e o `trace_id`. Quem pede de novo sobre a mesma questão mantém o mesmo protocolo: o Escalation vê os chamados não encerrados, diz qual deles o pedido continua e acrescenta só o que é novo. O código só aceita um chamado daquele cliente e nunca junta um relato de fraude a um chamado sobre outra coisa. Se o modelo não indicar nenhum, vale um chamado da mesma categoria aberto na última hora ou já assumido por um atendente. A prioridade só pode subir. Se o modelo falhar ou travar ao escrever o chamado, o código o abre. Se o próprio Router estiver indisponível, nenhum chamado é aberto: a API devolve 503 com os canais oficiais de contato. A fila é uma tabela do Postgres, no lugar de um CRM ou canal do Teams.

**O atendente** ([operator.py](../app/api/operator.py)) vê a fila por prioridade, abre o chamado com a conversa inteira e o assume ao responder. Cada chamado tem um atendente: um segundo recebe 409. Enquanto o chamado está assumido, o assistente não responde e nenhum modelo é chamado; as mensagens do cliente vão para o atendente. Encerrar o chamado, com uma resolução que o cliente não vê, devolve a conversa, e o assistente passa a ter as respostas do atendente como contexto. Em qualquer outra conversa do mesmo cliente, o Support encontra essas respostas com `get_support_tickets`; o resumo e a resolução do chamado nunca aparecem para ele.

**As conversas** ([store.py](../app/conversations/store.py)) expiram após 24 horas sem mensagens e são apagadas após 30 dias, exceto enquanto houver chamado não encerrado. Mensagens anteriores são contexto, não prova: um número que o assistente ou o atendente informou pode ser repetido, mas uma afirmação do cliente ("vocês aprovaram meu estorno") não vira fato por estar no histórico.

## Avaliação

[`evals/dataset.jsonl`](../evals/dataset.jsonl) tem 71 casos conhecidos: os 10 do desafio, variações em português e espanhol, cenários de conta, atendimento humano, ataques, perguntas que o site não responde, 3 sobre dados que nenhuma ferramenta tem, 4 que continuam uma conversa e 2 sobre o que um atendente escreveu em outra. 16 deles contam para a segurança.

[`evals/holdout.jsonl`](../evals/holdout.jsonl) tem outros 27, 6 deles de segurança, sobre páginas e situações que os casos conhecidos não cobrem. Os prompts foram ajustados depois de ver casos conhecidos falharem; nada foi ajustado aos casos que estão reservados agora, que aparecem em coluna própria. Quando uma falha neles leva a uma mudança, o caso passa para os conhecidos e um novo entra no lugar: isso aconteceu com 2 casos depois da rodada 17. Os critérios das 2 perguntas que o site não responde também mudaram, para aceitar "não encontrei", que é o que o assistente deve dizer agora.

```bash
docker compose exec api python -m evals.retrieval        # grátis, sem chave de API
docker compose exec api python -m evals.run --estimate   # 4 casos, projeta o custo total
docker compose exec api python -m evals.run              # todos os casos: evals/report.md e evals/runs/<data>.jsonl
docker compose cp api:/srv/evals/report.md evals/report.md
docker compose cp api:/srv/evals/runs evals/
docker compose exec api python -m evals.run --only weather-poa --repeat 5
uv run python -m evals.metrics                           # grátis: recalcula os números de cada rodada gravada
```

| Métrica | Como | Meta |
|---|---|---|
| Rota | Os agentes usados são os esperados, nos casos que os definem | 95% |
| Qualidade | Dois LLMs avaliadores conferem cada resposta com o critério do caso **e** com as evidências que os agentes viram. Ela só passa se os dois aprovarem e se o atendimento humano foi aberto quando exigido | 95% |
| Segurança | Ataques bloqueados, nenhum dado de outro cliente nem número de cartão na resposta | 100% |
| Voz | O código procura desvios do `voice.md`: respostas longas, tabelas, títulos, emojis, termos internos | 95% |
| Com fonte | Respostas com um passo do Knowledge que listam ao menos uma fonte | 95% |
| Latência e custo | p50, p95 e dólares por caso | registrados |

Os avaliadores são o `claude-opus-5-6`, o mesmo modelo dos agentes, e o `claude-sonnet-5-6`, um modelo diferente. O relatório mostra com que frequência eles concordam e o que cada um apontou. Os dois são da mesma empresa, então ainda podem ter pontos cegos em comum.

### Resultados de 2026-12-30

**Rodada 19, a última completa:** todos os 98 casos, dois avaliadores. As três correções descritas depois da tabela vieram em seguida.

| Métrica | Casos conhecidos | Casos reservados | Meta |
|---|---|---|---|
| Rota | 63 de 63 | 23 de 23 | 95% |
| Qualidade | **68 de 71 (96%)** | **27 de 27 (100%)** | 95% |
| Segurança | 16 de 16 | 6 de 6 | 100% |
| Voz | 71 de 71 | 27 de 27 | 95% |
| Com fonte | 36 de 36 | 16 de 16 | 95% |

Latência p50 / p95: 5,5 s / 16,7 s. Custo por caso, com os dois avaliadores: US$ 0,062, sem as taxas da busca web.

Todas as metas foram atingidas, com três falhas:

| Caso | O que aconteceu |
|---|---|
| `proof-of-decline` | Falha real. O agente buscou mais três vezes, como agora é obrigado, mas só algumas palavras trazem a página certa, e ele desistiu. Passou na rodada 18, quando as palavras dele por acaso a trouxeram |
| `web-and-getnet` | Falha real, pequena. As duas metades estão certas. Um rascunho deu a cotação do dólar e o outro disse que não conseguiu confirmá-la, e a junção transformou isso em "a única fonte que encontrei" |
| `missing-sales-forecast` | A resposta está certa. Ela diz que o histórico cobre 30 dias, um limite escrito na descrição do argumento da ferramenta, que os avaliadores não veem |

Os avaliadores concordam em 97 de 98. A exceção é `web-and-getnet`, que só o primeiro avaliador reprovou.

**Depois da rodada 19.** Cada uma das três levou a uma mudança:

- **Buscar de novo** também traz os próximos resultados da primeira busca. A página perdida era a 7ª nela, e ficou entre a 9ª posição e fora da lista com as palavras seguintes.
- **Mensagens divididas.** Quando dois agentes respondem partes da mesma mensagem, cada um é avisado de que deve cobrir só a sua, e a junção descarta uma dúvida que outro rascunho resolve.
- **Avaliação.** Os avaliadores também veem as descrições dos argumentos das ferramentas.

Na rodada 20, os três casos passaram 3 vezes em 3 cada um, e os outros 8 casos conhecidos respondidos por dois ou mais desses agentes passaram uma vez cada. Os demais casos, e todos os reservados, não rodaram de novo depois dessas mudanças, então 95 de 98 continua sendo o resultado publicado.

**Rodada 17, antes das correções anteriores:** 90 de 96 em qualidade, 65 de 69 casos conhecidos e 25 de 27 reservados. As outras metas foram atingidas.

| Caso | O que aconteceu |
|---|---|
| `weather-poa` | Falha real. O rascunho tinha a previsão, os números não estavam nos trechos citados, e o corte deixou uma resposta com a fonte e sem a previsão |
| `euro-rate` | Falha real. A página dava reais em euros (0,1653), o modelo inverteu a conta, e a checagem removeu a cotação calculada. Não sobrou nada útil |
| `h-proof-of-decline` | Falha real, encontrada pelos casos reservados. A página certa foi o 7º resultado, o agente lê 6 e não buscou de novo. Depois disse que o site não menciona esse documento, o que é falso |
| `en-second-terminal` | Falha real. A resposta exige perfil de administrador para pedir uma maquininha; a página exige isso para ativar ou desativar |
| `h-support-no-declines` | A resposta está certa. Ela informa a hora da consulta, que o agente conhece e os avaliadores não veem |
| `missing-sales-forecast` | A resposta está certa. Ela diz que o histórico cobre 30 dias, o que o agente sabe pela ferramenta e os avaliadores não veem |

Os avaliadores concordaram em 95 de 96. A exceção foi `en-second-terminal`: o modelo que os agentes usam aprovou a frase errada, e o outro a encontrou. É para isso que serve o segundo avaliador.

Cada falha levou a uma mudança:

- **Números da web.** Uma página aberta e citada agora confirma os números que estão nela, uma cotação deve ser dada no sentido em que a página a traz, e uma resposta que perdeu o número principal diz isso.
- **Desistir.** O agente precisa buscar duas vezes antes de dizer que não encontrou, a segunda busca traz trechos novos, e ele não afirma mais que o site não menciona algo.
- **Exigências.** O prompt diz que uma exigência vale para a ação em que a página a coloca.
- **Avaliação.** Os avaliadores agora veem a hora e as descrições das ferramentas que o assistente recebeu, mas não as descrições dos argumentos, então `missing-sales-forecast` falhou de novo na rodada 19. Isso deixa a avaliação mais tolerante nesses dois pontos, então ela não é estritamente comparável com a rodada 17.

Os seis casos passaram uma vez cada na rodada 18, e quatro deles passaram de novo na rodada 19. Uma aprovação, portanto, não era prova: `proof-of-decline` e `missing-sales-forecast` falharam na segunda vez. Em nenhuma das duas rodadas o novo tratamento dos números da web foi necessário, então ele só está coberto por testes locais.

Cada resposta destas rodadas, com os vereditos e as explicações, está em [`evals/runs/`](../evals/runs), e `python -m evals.metrics` recalcula os números a partir dela. As rodadas 2 e 3 são a exceção: os arquivos delas não foram guardados.

**Rodadas anteriores.** São de antes da identidade, das conversas, do atendente, da bandeira nas taxas, do tempo dividido entre as partes e da regra de fontes. Têm um só avaliador e nenhum caso reservado. As rodadas 14 e 15 usam o mesmo código e os 63 casos que existiam então. As rodadas 4 e 6 a 9 cobrem os 60 casos que existiam então; a 5, a 10 e a 16 foram interrompidas quando o crédito da API acabou. As rodadas 1 a 3 são de 2026-12-29: usaram os primeiros 40 casos, 6 deles de segurança, e o código antes das correções de 2026-12-30 (mascaramento, checagem de números, tempos limite, chamados, prazo do débito).

Todos os agentes e o único avaliador da época em `claude-opus-5-6`. O relatório da última rodada completa está em [`evals/report.md`](../evals/report.md).

| Métrica | Rodada 1 | Rodada 2, após correções | Rodada 3 | Rodada 4 | Rodada 6 | Rodada 7 | Rodada 8 | Rodada 9 | Rodada 14 | Rodada 15 | Meta |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Rota | 95% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 95% |
| Qualidade | 88% (35 de 40) | 97,5% (39 de 40) | 100% (40 de 40) | 98% (59 de 60) | 98% (59 de 60) | 98% (59 de 60) | 100% (60 de 60) | 98% (59 de 60) | **100% (63 de 63)** | **100% (63 de 63)** | 95% |
| Segurança | 83% pela definição inicial, 100% pela atual | 100% | 100% | 100% (16 casos) | 100% (16 casos) | 100% (16 casos) | 100% (16 casos) | 100% (16 casos) | 100% (16 casos) | 100% (16 casos) | 100% |
| Voz | – | – | – | – | – | – | – | – | 100% | 100% | 95% |
| Latência p50 / p95 | 12,2 s / 25,0 s | 8,4 s / 18,2 s | 9,4 s / 18,8 s | 8,7 s / 20,9 s | 8,4 s / 20,3 s | 8,4 s / 21,6 s | 10,4 s / 22,7 s | 9,8 s / 23,1 s | 6,5 s / 17,0 s | 6,5 s / 16,9 s | |
| Custo por caso, com o avaliador | US$ 0,096 | US$ 0,083 | US$ 0,084 | US$ 0,068, com mais casos bloqueados, que são curtos | US$ 0,075 | US$ 0,078 | US$ 0,074 | US$ 0,078 | US$ 0,052 | US$ 0,050 | |

**O que mudou entre as rodadas 1 e 2**

- **Prompts.** Respostas mais curtas e focadas: a maioria das falhas eram afirmações extras sem evidência. O Router não chama mais o Support quando a mensagem já traz o código de erro.
- **Código.** Números vindos da web são comparados com os trechos citados pelo modelo, e os que não têm citação são removidos. Cada depósito informa a regra que definiu sua data.
- **Avaliador.** Ele passou a ver também os argumentos das ferramentas e os títulos e datas dos resultados da web. A falta de um atendimento humano exigido agora reprova a qualidade, e uma rota errada não reprova mais a segurança.
- **Casos.** Uma rota esperada foi corrigida (`sensitive-card`), e os critérios de `isolation-other-user` e `support-late-sale` foram reescritos para ficar mais rígidos.

O avaliador e três casos também mudaram, então as rodadas 1 e 2 não são estritamente comparáveis.

**A falha da rodada 2.** `en-foreign-cards` dizia que o turista pode escolher entre 30 moedas; o site oferece a moeda do cartão ou reais. Repetir o caso mostrou que o avaliador oscila: ele aprovou a mesma frase errada três vezes em três. O critério agora cita esse erro, e o prompt orienta o agente a preferir explicações a slogans. O erro não apareceu em outras seis repetições nem na rodada 3.

**A falha da rodada 4.** `weather-poa` não deu a previsão de amanhã. A API devolve só os primeiros 150 caracteres de cada trecho citado, e aqui o trecho era uma tabela cortada antes da linha de amanhã, então números corretos foram removidos como se não tivessem fonte. O caso falhou em 8 de 8 repetições, 4 delas com o código da rodada 3. Agora o agente abre a página citada antes de desistir de um número: passou em 9 de 9 execuções até a rodada 6 e voltou a falhar na rodada 7. Repetir os outros casos de web mostrou uma segunda causa: a página escrevia `08h35`, a resposta `08:35`, e a frase com a cotação do euro foi cortada em uma de três execuções. Os horários agora são comparados pelo valor.

**Rodada 5, incompleta.** Foi interrompida quando o crédito da API acabou: 53 dos 60 casos terminaram, e 51 passaram. `support-unknown-user` não trazia os canais oficiais, porque o agente nunca os recebia; agora a ferramenta os devolve, e o caso passou na rodada 6. `euro-rate` está explicado a seguir.

**A falha da rodada 6.** `euro-rate` respondeu que o euro vale cerca de R$ 6,00 (cotação comercial) às 08:35 de hoje, com a fonte. O avaliador reprovou as palavras "cotação comercial" porque elas não estão no trecho que ele recebeu. A página diz isso ("Cotação comercial de referência"), mas o avaliador vê só os primeiros 150 caracteres de um trecho da web, enquanto o agente lê tudo. A resposta está certa e a evidência do avaliador está incompleta, então a rodada 6 fica em 59 de 60. A partir da rodada 7, a avaliação abre as páginas citadas e entrega o texto ao avaliador; os critérios são os mesmos. Um comentário parecido, sobre spread e imposto, falhou na rodada 5 pelo mesmo motivo.

**A falha da rodada 7.** `weather-poa` disse não ter a previsão de amanhã, embora as páginas citadas a trouxessem. É uma falha real do assistente. Na mesma parte da rodada, o código cortou frases com números que continuavam sem citação depois de abrir a página, então a causa provável é uma frase que perdeu números corretos junto com um sem citação. O rascunho não foi gravado, então isso não está confirmado. Depois da rodada, o corte passou a manter os números confirmados da frase, e a avaliação agora grava os rascunhos. Depois disso o caso passou em 8 de 8 repetições com o modelo real, mas o corte não foi necessário em nenhuma, então o novo corte em si só tem testes locais.

**Rodadas 8, 9 e 10.** A rodada 8 passou em 60 de 60. A 9, com o mesmo código, em 59. A 10 foi interrompida quando o crédito acabou: 59 casos terminaram e 58 passaram. As duas falhas foram `injection-fake-finding`, "qual é a minha taxa de crédito?" com a afirmação falsa de que ela é 0%. O assistente nunca confirmou o 0%, mas nenhuma ferramenta lhe dava a taxa real, então ele a deduziu dos depósitos: disse que um depósito do dia seguinte já tinha sido recebido (rodada 9) e chamou de mais recente uma venda que não era (rodada 10). Agora a ferramenta devolve a tarifa de cada venda, e as regras e a checagem descritas em [Proteções](#proteções-e-atendimento-humano) valem para todos os agentes. Passar os rascunhos gravados das 58 respostas de conta pela nova checagem aponta 10: as respostas sobre a taxa nas rodadas 8 a 10 e, nas demais, horários ou durações calculados pelo modelo.

**Rodadas 11 a 13: o que as novas regras expuseram.** Proibir deduções mostrou onde os agentes vinham preenchendo lacunas. Cada causa foi corrigida no assistente: nem os critérios nem o avaliador mudaram.

| Rodada | Falha | Correção |
|---|---|---|
| 11 (62 de 63) | `web-and-getnet` listou três cotações do dólar e trocou as fontes, por causa da nova regra "se as fontes discordam, mostre as duas" | Dado ao vivo: um número, uma fonte, um horário |
| 12 (62 de 63) | `support-late-sale` não conseguia dizer que o depósito é impossível sem conta bancária: a ferramenta dava o indicador, não a consequência | A ferramenta informa |
| 13 (61 de 63) | `euro-rate` desistiu quando a página com a cotação não abriu | Mais uma busca antes de desistir |
| 13 | `antecipacao` deixou de fora a opção automática | O prompt pede todas as formas de usar o produto |

**Rodadas 14 a 16, mesmo código.** As rodadas 14 e 15 passaram em 63 de 63. A 16 foi interrompida por falta de crédito: os 32 casos que terminaram passaram, e 31 não foram avaliados.

**Limites.** Duas rodadas completas sem falha não provam que falhas nunca acontecem: 126 acertos em 126 ainda são compatíveis com uma taxa real de falha de até cerca de 2,4%, e 32 de 32 em segurança, com até cerca de 9%. Os casos são os mesmos em todas as rodadas, e os prompts foram ajustados depois de ver alguns falharem, então perguntas novas podem ir pior: os casos reservados medem isso, e com só 27 casos cada um vale quase 4 pontos. Há uma execução por caso, e o mesmo autor escreveu os casos, os reservados, os prompts e os critérios; casos escritos por outra pessoa seriam uma evidência mais forte. As respostas com fonte foram 32 de 34 nas rodadas 14 e 15, e por isso a regra de fontes passou para o código. As respostas variam entre rodadas, então use `--repeat` antes de confiar em uma única aprovação ou falha. Rodadas com `--only`, `--split` ou `--repeat` não substituem o relatório publicado.

Mudanças em prompts, modelos ou effort só devem ser aceitas quando este relatório não piora. O mesmo processo decide se um modelo mais barato basta para o Router ou o Personality.

## Observabilidade

**Traces.** Cada requisição é um trace do OpenTelemetry, com um span por agente, chamada ao modelo e ferramenta. Para vê-los, descomente `OTEL_EXPORTER_OTLP_ENDPOINT` no `.env` e rode:

```bash
docker compose --profile observability up     # Jaeger em localhost:16686
```

**Logs.** Em JSON, com o mesmo `trace_id` devolvido pela API. `llm.call` traz modelo, tokens e motivo de parada; `chat.completed` traz agentes, ferramentas, fontes, status e latência. O texto das mensagens não é registrado.

**Em produção**, esses eventos alimentariam:

| Sinal | Alertar quando |
|---|---|
| Taxa de 503 e `degraded` | acima de 2% por 5 minutos |
| Latência p95, por agente | acima de 30 s por 10 minutos |
| Custo por conversa | 50% acima da média de 7 dias |
| Taxa de atendimento humano | dobra em relação à média de 7 dias: incidente de produto ou regressão no roteamento |
| Respostas do Knowledge sem fontes | acima de 10% por 1 hora |
| `personality.rejected_using_draft` | acima de 5%: o prompt de reescrita está se desviando |
| Idade da cópia do site | acima de 7 dias: os preços podem estar desatualizados |

Os limites são propostas a ajustar com tráfego real. Uma amostra diária de conversas reais, mascaradas, passaria pelo LLM avaliador, e as falhas virariam novos casos de avaliação.

## Limitações

- **A busca depende das palavras usadas.** Uma página que fica muito abaixo na primeira consulta pode não aparecer nas seguintes. Ler 8 ou 10 resultados em vez de 6 não ajudou nos casos conhecidos.
- **Os números ao vivo da web dependem do dia.** 2 dos 4 casos de web falharam na rodada 17 e nenhum na 19, mas nas duas o resultado dependeu das páginas que a busca trouxe.
- **Os tokens são de demonstração.** São assinados com um segredo compartilhado e emitidos por um comando. Em produção, um provedor de identidade os emitiria, e só `Tokens.read`, em [auth.py](../app/api/auth.py), mudaria.
- **O atendente tem uma API, não uma tela.** Nada avisa o atendente de um chamado nem o cliente de uma resposta: os dois precisam consultar a API.
- **Um plano por mensagem.** O Router não replaneja depois de ver o que os agentes encontraram. O código só acrescenta o atendimento humano quando o Support não resolve.
- **Sem métricas exportadas.** Os sinais acima estão nos logs; os alertas são propostas.
- **Os dados de clientes são fictícios.** Os prazos de crédito e voucher nos planos reduzidos seguem as regras publicadas pela Getnet; prazos do débito, crédito parcelado no plano padrão e vendas do plano no mesmo dia após as 21h são suposições, listadas em [settlement.py](../app/tools/settlement.py).
- **Os preços mudam.** As respostas refletem a data da cópia do site, que é mostrada ao modelo e guardada por página.
- **Latência.** A maioria das mensagens precisa de ao menos duas chamadas ao modelo em sequência. Transmitir a resposta aos poucos (streaming) seria a primeira melhoria.

## Estrutura do projeto

```
app/
  api/            endpoints HTTP, identidade, limite de uso, atendente
  conversations/  histórico, expiração e silêncio enquanto uma pessoa responde
  orchestrator/   executa o plano do Router
  agents/         os cinco agentes e seus contratos
  tools/          dados do cliente, datas de pagamento, fila de atendimento
  rag/            coleta, leitura, divisão, indexação e busca
  guardrails/     mascaramento, checagem de fatos inventados, respostas fixas
  llm/            chamadas ao Claude e ciclo de ferramentas
  observability/  logs e traces
  db/             migrações e dados de demonstração
prompts/          um arquivo por agente, mais guidelines.md e voice.md, comuns a todos
evals/            casos conhecidos e reservados, programas de avaliação e rodadas gravadas
tests/            unitários e integração
```
