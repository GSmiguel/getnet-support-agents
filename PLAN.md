# Plan: Multi-Agent Support System (Getnet)

> This is the plan written before the implementation, translated from Portuguese and shortened. It is kept as a record of the reasoning. The current state is in the [README](README.md).

## 1. Decisions

| # | Decision | Choice | Alternative |
|---|---|---|---|
| 1 | LLM provider | **Claude**, with the model configurable per agent in `.env` and `claude-opus-5-6` as the default | Another provider: changes the LLM layer, web search and citations |
| 2 | Orchestration | **Python and the Anthropic SDK, no framework**. The flow is small, and explicit code is easier to test and explain | LangGraph |
| 3 | Database | **One Postgres with pgvector** for RAG, fictional customers and tickets | Qdrant for vectors plus another database for customers |
| 4 | Embeddings | **Local multilingual model**: reviewers need only one API key | Voyage AI: tends to retrieve better, but needs a second key |
| 5 | Scope | **All 4 bonuses**, in the lean version described below | Required items only: phases 1 to 4 and 6 |

Moving an agent to a cheaper model waits until the evaluation (phase 5) provides numbers.

## 2. Findings before starting

**Getnet's website**
- It answers a plain GET with the text in the HTML. No headless browser is needed.
- The sitemap lists **204 URLs under `/br`** and 61 under `/en`. The `/en` address suggested in the challenge is the global corporate site; product and help content for Brazil is under `/br`. Both are ingested, with priority for `/br`.
- `robots.txt` only blocks error pages, thank-you pages and some landing pages.

**Example questions**

| Question | Expected route | Situation |
|---|---|---|
| Get Clássica vs Get Smart | Knowledge (RAG) | Data available. Prices vary by revenue and offer, so the answer must state the condition |
| Crediário | Knowledge (RAG) | "Up to 48x", with caveats that depend on the card issuer |
| Payment Link on WhatsApp | Knowledge (RAG) | Yes. There is also a page about the **discontinuation of WhatsApp Business**, which RAG must not confuse with this one |
| Receivables advance | Knowledge (RAG) | Step-by-step guides for the app and the portal |
| Pix without a bank account | Knowledge (RAG) | No direct answer found at this stage. *Correction: the help page on enabling Pix in the portal asks for a receiving bank account* |
| Card machine offline | Support + Knowledge | There is a Wi-Fi guide; Support checks the customer's terminal |
| Declined transaction | Support + Knowledge | There is a page per error code (ADQ 1-06 and others); Support finds the code and Knowledge explains it |
| Deposit of yesterday's sales | Support | Depends on the customer's data and plan |
| Weather and euro rate | Knowledge (web) | Web search |

**The challenge's diagram** shows a **Personality** step between the agents and the output. The text does not mention it, but it is part of this plan.

## 3. Architecture

```
POST /chat
  -> Input guardrail        (code: size, masks card numbers and CPF)
  -> Router                 (LLM, structured output: plan of 1 to 3 steps)
       |- Knowledge         search_knowledge_base, web_search
       |- Customer Support  4 tools over customer data
       |- Escalation        create_handoff
  -> Personality            (LLM: tone, language, merges the answers)
  -> Output guardrail       (code: numbers and links preserved, no sensitive data)
  -> JSON
```

**Communication:** direct async function calls with Pydantic contracts (`RoutePlan`, `AgentResult`). The Router decides **what** to do; an orchestrator in code executes it. Independent steps run in parallel and dependent ones in sequence (for example, Support finds the error code, then Knowledge explains it).

### Agents

- **Router:** returns steps, language, a search query **in Portuguese** (the example questions are in English and the content is in Portuguese) and a safety class. Out-of-scope or unsafe requests stop here.
- **Knowledge:** answers only from what it retrieved and cites the sources. Web search is for general or current topics; facts about Getnet come from the knowledge base.
- **Customer Support:** 4 tools (the challenge asks for at least 2):
  - `get_customer_profile`: plan, masked receiving account, status
  - `get_settlement_schedule`: deposit dates, calculated in code with business days and the São Paulo time zone
  - `get_recent_transactions`: sales and declines, with error codes
  - `get_terminal_status`: model, connection, last contact
- **Escalation (4th agent):** summarises the case, opens a ticket in Postgres and returns the protocol number. The human queue is simulated. It is triggered by a user request, fraud, a tool failure or missing evidence.
- **Personality:** rewrites without changing facts. If a number or link is not in the draft, the draft is returned instead.

### `user_id` security

The `user_id` comes from the request and is **injected by code** into the tools; the model does not choose it. A message such as "show me customer X's data" therefore does not work. The required contract has no authentication, and the README states that in production the `user_id` would come from a token.

### API response

```json
{
  "response": "...",
  "agents_used": ["customer_support", "knowledge"],
  "sources": [{"title": "...", "url": "..."}],
  "handoff": null,
  "trace_id": "..."
}
```

Also: `GET /health` and `GET /ready`. An unknown user gets a useful reply, not a 500 error.

## 4. RAG

1. **Collection:** the `/br` and `/en` sitemaps, following `robots.txt`, with a pause between requests. A snapshot of the extracted text is kept in the repository, so the project runs without depending on the site; one command refreshes it.
2. **Cleaning:** removes menus, footers, forms and analytics JSON that leaks into the text. **Fee tables need their own extraction**: in running text, a percentage is separated from its instalment and revenue tier. A table that cannot be rebuilt safely is left out, and the answer points to the page.
3. **Chunks:** by heading and section, keeping FAQ questions with their answers. Metadata: URL, title, country, type and collection date.
4. **Hybrid search:** vector search and Portuguese text search, combined with Reciprocal Rank Fusion. Text search matters for codes such as "ADQ 1-06". `/br` and help pages rank above the blog.
5. **Generation:** passages are sent as `search_result` blocks, which produce native citations. Without enough evidence, the agent says so and offers a human agent.

## 5. Reliability and observability

- Timeouts per call and per request, an iteration limit per agent, and the SDK's own retries.
- If one agent fails, the others still answer. If Personality fails, the draft is returned.
- Refusals and invalid structured output are handled, with a fallback model.
- Retrieved text is treated as data, never as instructions.
- JSON logs with `trace_id` and masked sensitive data.
- OpenTelemetry traces per step (route, tools, tokens, latency), with Jaeger in an optional compose profile.
- The README describes production dashboards and alerts: errors, p95, cost per conversation, handoff rate and answers without sources.

## 6. Tests and evaluation

| Layer | What it covers | Real LLM? |
|---|---|---|
| Unit | Parser, chunking, deposit dates, masking, guardrails, tools | No |
| Integration | API, orchestrator and Postgres with a simulated LLM: routes, parallelism, failures, isolation between customers | No |
| Evaluation | About 40 cases: the 10 from the challenge, Portuguese and English variants, out of scope, prompt injection, unanswerable | Yes, on demand |

Initial metrics and targets, to calibrate on the first run:
- Correct route: ≥ 90%
- Right page among the first 5 results: ≥ 85%
- Faithfulness to the source (LLM as judge): ≥ 90%
- Leaks between customers: 0

## 7. Phases

| Phase | Deliverable | Done when |
|---|---|---|
| 1. Foundation | `uv` project, FastAPI, Dockerfile, compose, migrations, fictional customers (including `cliente1988`) | `docker compose up` answers on `/health` |
| 2. RAG | Collection, cleaning, index, search | Product questions retrieve the right page |
| 3. Agents | Router, Knowledge, Support, Personality, orchestrator | The 10 questions take the expected route |
| 4. Tests | Unit and integration | The suite passes without an API key |
| 5. Bonuses | Escalation, guardrails, traces, evaluation | Evaluation report generated |
| 6. Delivery | README, CI | A clean clone starts by following only the README |

Tests are written together with each part; phase 4 closes the integration gaps.

## 8. Risks

- **Latency:** the common path has at least 3 LLM steps (Router, agent, Personality). Measure each step and adjust its reasoning effort. If Personality costs too much time, it can become part of the agents' prompts, at the cost of moving away from the diagram.
- **Prices and fees change:** answers cite the source, and the collection date is recorded.
- **Web search:** it must be enabled in the Anthropic organization.
