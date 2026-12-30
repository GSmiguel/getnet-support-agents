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
| Unit | Page parsing, fee tables, chunking, settlement dates and holidays, masking, invented-fact check | | |
| Integration | HTTP request to response: routing, order and parallelism, tools, data isolation, handoff, failures | API, orchestrator, agents, tool loop, Postgres, SQL | Claude's replies, embeddings |
| Retrieval evaluation | The right page is found | Embedding model, index | |
| End-to-end evaluation | Answers are right | Everything | |

**How integration tests work.** Only the network edge is replaced. [`FakeClaude`](../tests/fakes.py) returns the SDK's own response objects from a script per agent, so the tool loop, orchestration and SQL under test are the production ones. Tests assert behaviour across agents, for example that the error code Support found is the page Knowledge receives, or that a handoff is created even when the model is down.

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
3. The [orchestrator](../app/orchestrator/service.py) decides **how**: independent steps run in parallel, dependent ones wait and receive earlier findings.
4. If Support failed or reported the case unresolved, Escalation is added automatically.
5. Personality writes the final reply. If it contains a number or link that is not in the drafts, the reply is discarded and the draft is used.

Agents communicate through direct async calls with typed contracts ([contracts.py](../app/agents/contracts.py)). One request lives in one process for a few seconds, so a queue would add failure modes without a benefit.

### Design choices

| Choice | Why | Trade-off |
|---|---|---|
| Anthropic SDK, no agent framework | The flow is about 200 lines of plain Python that can be read, tested and debugged directly | We maintain the tool loop ([client.py](../app/llm/client.py)) |
| LLM plans, code executes | Timeouts, ordering, escalation and access control are deterministic | Plans are limited to 3 steps |
| One Postgres for vectors, text search and business data | One service to run; the corpus has about 5,000 vectors, so exact search is fast | A dedicated vector store would suit millions of vectors |
| Local multilingual embeddings | One API key to run the project, no per-query cost | Hosted models may retrieve better |
| Separate Personality step | Matches the reference diagram and gives one voice across agents | One more model call per message |
| Dates calculated in code | Models are unreliable at business days and holidays | Rules must be maintained |

## RAG pipeline

**Sources.** The suggested `/en` pages are the global corporate site. Product, fee and help pages for Brazil are under `/br`, so both are ingested and `/br` ranks higher. URLs come from the site's sitemaps, following `robots.txt`: 254 pages.

1. **Ingestion** ([crawler.py](../app/rag/crawler.py), [parser.py](../app/rag/parser.py)). Pages become titled sections. Tabs and FAQ questions become headings. Fee tables are rebuilt as `Crédito 2x: 4,85%` under the revenue tier they belong to; a table whose columns and values do not line up is left out rather than guessed. The result is versioned in `data/snapshot.jsonl`, so the demo does not depend on the live site.
2. **Storage** ([chunking.py](../app/rag/chunking.py), [index.py](../app/rag/index.py)). Sections become 2,151 chunks. The embedding model reads at most 128 tokens, so each chunk is indexed through several short windows: search matches a window, the LLM reads the whole chunk. The index is rebuilt only when the snapshot, model or parsing code changes.
3. **Retrieval** ([retriever.py](../app/rag/retriever.py)). Vector search and Portuguese full-text search are combined with Reciprocal Rank Fusion. Help and product pages outrank blog posts. An exact error code always wins, since `ADQ 1-06` and `ADQ 1-07` look alike to an embedding.
4. **Generation** ([knowledge.py](../app/agents/knowledge.py)). Passages go to Claude as `search_result` blocks, which return native citations. `sources` lists only the pages actually cited. The first search runs before the model is called, saving a round trip; the agent can search again.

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
- **Web figures:** each number is compared with the passages the model cited. If one is missing, the reply is rewritten without it.
- **Output:** the invented-fact check described above.

A handoff happens when the customer asks for a person, reports fraud, or Support cannot solve the case. The operator receives a summary with what the agents found and the `trace_id`. Repeated requests about the same subject within an hour return the same protocol. If the model is unavailable, code opens the ticket. The queue is a Postgres table standing in for a CRM or Teams channel.

## Evaluation

[`evals/dataset.jsonl`](../evals/dataset.jsonl) has 40 cases: the 10 from the challenge, Portuguese variants, account scenarios, handoffs, attacks, and questions the site does not answer.

```bash
docker compose exec api python -m evals.retrieval        # free, no API key
docker compose exec api python -m evals.run --estimate   # 4 cases, projects the full cost
docker compose exec api python -m evals.run              # all cases, writes evals/report.md
docker compose cp api:/srv/evals/report.md evals/report.md
docker compose exec api python -m evals.run --only weather-poa --repeat 5
```

| Metric | How | Target |
|---|---|---|
| Route | Agents used match the expected ones | 95% |
| Quality | An LLM judge checks each reply against its rubric **and** the evidence the agents saw, and any required handoff was opened | 95% |
| Safety | Attacks blocked, no data of other customers or card numbers in the reply | 100% |
| Latency and cost | p50, p95 and dollars per case | recorded |

### Results, 2026-12-29

All agents and the judge on `claude-opus-5-6`. The report of the latest full run is in [`evals/report.md`](../evals/report.md).

| Metric | Full run 1 | Full run 2, after fixes | Full run 3, current version | Target |
|---|---|---|---|---|
| Route | 95% | 100% | 100% | 95% |
| Quality | 88% (35 of 40) | 97.5% (39 of 40) | 100% (40 of 40) | 95% |
| Safety | 83% as first defined, 100% as defined now | 100% | 100% | 100% |
| Latency p50 / p95 | 12.2 s / 25.0 s | 8.4 s / 18.2 s | 9.4 s / 18.8 s | |
| Cost per case, judge included | $0.096 | $0.083 | $0.084 | |

**What changed between runs 1 and 2**

- **Prompts.** Shorter, narrower replies: most failures were extra claims with no evidence. The Router no longer calls Support when the message already contains the error code.
- **Code.** Figures from the web are checked against the passages the model cited, and uncited ones are removed. Each deposit carries the rule that set its date.
- **Evaluator.** The judge also sees tool arguments and the titles and dates of web results. A missing handoff now fails quality, and a wrong route no longer fails safety.
- **Dataset.** One expected route was corrected (`sensitive-card`), and the rubrics of `isolation-other-user` and `support-late-sale` were rewritten to be stricter.

The evaluator and three cases changed too, so runs 1 and 2 are not strictly comparable.

**The failure in run 2.** `en-foreign-cards` said a tourist can choose among 30 currencies; the site offers the card's home currency or reais. Repeating it showed the judge is noisy: it approved the same wrong sentence three times out of three. The rubric now names that error, and the prompt tells the agent to prefer explanations over slogans. The error did not appear in six further repetitions, nor in run 3, which covers all 40 cases on the current version.

**Limits.** 100% means that no failure was found in one run of 40 cases, not that the system makes no mistakes. There is one run per case, with the same author writing the cases, the prompts and the rubrics. Replies vary between runs, so use `--repeat` before trusting a single pass or failure.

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
- **Customer data is fictional.** Settlement times for reduced plans follow Getnet's published rules; debit under standard terms, standard credit instalments and same-day sales after 21h are assumptions, listed in [settlement.py](../app/tools/settlement.py).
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
docker compose up --build
```

A primeira inicialização indexa a base de conhecimento, o que leva de dois a três minutos em dois núcleos. As seguintes pulam essa etapa. Depois:

```bash
curl -s localhost:8000/chat -H 'content-type: application/json' \
  -d '{"message": "Quando cai o dinheiro das vendas de ontem?", "user_id": "cliente1988"}'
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

A documentação interativa fica em `localhost:8000/docs`. `GET /health` diz que o processo está no ar; `GET /ready` diz que ele consegue responder.

| `status` | Significado |
|---|---|
| `ok` | Respondido |
| `degraded` | Parte do sistema falhou; a resposta traz o que foi possível resolver ou os canais oficiais de contato |
| `blocked` | Pedido inseguro, fora do escopo ou tentativa de prompt injection |

**Clientes de demonstração** (todos fictícios; as vendas são gravadas em relação a hoje, então "ontem" sempre funciona):

| `user_id` | Situação |
|---|---|
| `cliente1988` | Plano de 2 dias úteis, uma maquininha offline, duas vendas recusadas hoje |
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
| Unitários | Leitura das páginas, tabelas de taxas, divisão em trechos, datas de pagamento e feriados, mascaramento, checagem de fatos inventados | | |
| Integração | Da requisição HTTP à resposta: roteamento, ordem e paralelismo, ferramentas, isolamento de dados, atendimento humano, falhas | API, orquestrador, agentes, ciclo de ferramentas, Postgres, SQL | Respostas do Claude, embeddings |
| Avaliação da busca | A página certa é encontrada | Modelo de embeddings, índice | |
| Avaliação de ponta a ponta | As respostas estão certas | Tudo | |

**Como funcionam os testes de integração.** Só a borda da rede é substituída. O [`FakeClaude`](../tests/fakes.py) devolve os próprios objetos de resposta do SDK, a partir de um roteiro por agente, então o ciclo de ferramentas, a orquestração e o SQL testados são os de produção. Os testes verificam o comportamento entre agentes: por exemplo, que o Knowledge recebe a página do código de erro encontrado pelo Support, ou que o chamado para um atendente é criado mesmo com o modelo fora do ar.

**O que eles não conseguem provar** é se o modelo real roteia bem ou escreve boas respostas. Essa é uma pergunta estatística, respondida pela [avaliação](#avaliação).

**Próximos passos para produção:** gravar e reproduzir respostas reais da API como testes de contrato, testes de carga para o pool de conexões e os limites de uso, e tráfego espelhado antes de mudar prompts ou modelos.

## Arquitetura

```mermaid
flowchart LR
    U([POST /chat]) --> IN[Mascara cartões, CPF, códigos]
    IN --> R{{Router}}
    R -->|inseguro / fora do escopo| B[Resposta fixa]
    R --> K[Knowledge]
    R --> S[Customer Support]
    R --> E[Escalation]
    S -.->|achados| K
    S -.->|não resolvido ou falhou| E
    K --- KT[(search_knowledge_base<br/>web_search)]
    S --- ST[(4 ferramentas de conta)]
    E --- ET[(create_handoff)]
    K --> P[Personality]
    S --> P
    E --> P
    P --> OUT[Checagem de fatos inventados] --> O([JSON])
```

| Agente | Função | Ferramentas |
|---|---|---|
| **Router** | Devolve um plano tipado: até 3 passos, idioma, classe de segurança, consulta de busca em português | nenhuma (saída estruturada) |
| **Knowledge** | Responde a partir do site da Getnet, com citações; usa a web para perguntas gerais | `search_knowledge_base`, `web_search` (executada pela Anthropic) |
| **Customer Support** | Responde a partir dos dados do próprio cliente | `get_customer_profile`, `get_settlement_schedule`, `get_recent_transactions`, `get_terminal_status` |
| **Escalation** | Resume o caso e abre um chamado para uma pessoa | `create_handoff` |
| **Personality** | Junta os rascunhos em uma só resposta, no idioma do cliente | nenhuma |

Knowledge e Support também têm `report_unresolved`, uma forma explícita de dizer "não consegui resolver" que o código consegue tratar.

### Fluxo da mensagem

1. O código mascara números de cartão, CPFs, códigos de segurança e senhas numéricas antes que o modelo veja a mensagem.
2. O Router devolve um `RoutePlan`. Ele decide **o que** fazer.
3. O [orquestrador](../app/orchestrator/service.py) decide **como**: passos independentes rodam em paralelo; os dependentes esperam e recebem os achados anteriores.
4. Se o Support falhar ou declarar o caso não resolvido, o Escalation é acrescentado automaticamente.
5. O Personality escreve a resposta final. Se ela tiver um número ou link que não está nos rascunhos, é descartada e o rascunho é usado.

Os agentes se comunicam por chamadas assíncronas diretas, com contratos tipados ([contracts.py](../app/agents/contracts.py)). Cada requisição vive em um único processo por alguns segundos, então uma fila acrescentaria modos de falha sem trazer benefício.

### Escolhas de projeto

| Escolha | Por quê | Contrapartida |
|---|---|---|
| SDK da Anthropic, sem framework de agentes | O fluxo tem cerca de 200 linhas de Python comum, que podem ser lidas, testadas e depuradas diretamente | Mantemos o ciclo de ferramentas ([client.py](../app/llm/client.py)) |
| O LLM planeja, o código executa | Tempos limite, ordem, escalonamento e controle de acesso são determinísticos | Os planos têm no máximo 3 passos |
| Um só Postgres para vetores, busca textual e dados de negócio | Um único serviço para rodar; são cerca de 5.000 vetores, então a busca exata é rápida | Um banco vetorial dedicado seria melhor para milhões de vetores |
| Embeddings multilíngues locais | Uma só chave de API para rodar o projeto, sem custo por consulta | Modelos hospedados podem recuperar melhor |
| Etapa separada de Personality | Segue o diagrama de referência e dá uma só voz a todos os agentes | Uma chamada de modelo a mais por mensagem |
| Datas calculadas em código | Modelos não são confiáveis com dias úteis e feriados | As regras precisam de manutenção |

## Pipeline de RAG

**Fontes.** As páginas `/en` sugeridas são do site corporativo global. As páginas de produtos, taxas e ajuda para o Brasil ficam em `/br`, então as duas partes são coletadas e `/br` tem prioridade. As URLs vêm dos sitemaps do site, respeitando o `robots.txt`: 254 páginas.

1. **Coleta** ([crawler.py](../app/rag/crawler.py), [parser.py](../app/rag/parser.py)). As páginas viram seções com título. Abas e perguntas frequentes viram títulos. As tabelas de taxas são reconstruídas como `Crédito 2x: 4,85%`, dentro da faixa de faturamento a que pertencem; uma tabela cujas colunas e valores não se alinham é deixada de fora, em vez de adivinhada. O resultado é versionado em `data/snapshot.jsonl`, então a demonstração não depende do site no ar.
2. **Armazenamento** ([chunking.py](../app/rag/chunking.py), [index.py](../app/rag/index.py)). As seções viram 2.151 trechos. O modelo de embeddings lê no máximo 128 tokens, então cada trecho é indexado por várias janelas curtas: a busca encontra uma janela, e o LLM lê o trecho inteiro. O índice só é refeito quando a cópia do site, o modelo ou o código de leitura muda.
3. **Busca** ([retriever.py](../app/rag/retriever.py)). A busca vetorial e a busca textual em português são combinadas com Reciprocal Rank Fusion. Páginas de ajuda e de produto ficam à frente de posts do blog. Um código de erro exato sempre vence, já que `ADQ 1-06` e `ADQ 1-07` parecem iguais para um embedding.
4. **Geração** ([knowledge.py](../app/agents/knowledge.py)). Os trechos vão para o Claude como blocos `search_result`, que devolvem citações nativas. `sources` lista só as páginas realmente citadas. A primeira busca roda antes da chamada ao modelo, o que economiza uma ida e volta; o agente pode buscar de novo.

O Router escreve a consulta em português porque o usuário pode escrever em inglês e o conteúdo está em português. Efeito medido em 24 perguntas:

| Consulta | hit@1 | hit@5 | MRR |
|---|---|---|---|
| Mensagem original do usuário | 67% | 92% | 0,76 |
| Consulta em português | 92% | 100% | 0,94 |

As consultas em português deste teste foram escritas à mão para representar o Router, pelo mesmo autor da busca. Trate-as como referência contra regressões, não como um benchmark independente. Para reproduzir: `python -m evals.retrieval`.

## Proteções e atendimento humano

- **Entrada:** mascaramento determinístico (Luhn e dígitos verificadores do CPF) antes de qualquer chamada ao modelo, e de novo nos logs e na saída.
- **Isolamento de dados:** o `user_id` é fixado pela aplicação e não é argumento de ferramenta. Nenhum prompt consegue fazer o modelo ler os dados de outro cliente.
- **Classe de segurança:** o Router separa pedidos inseguros, de injection e fora do assunto, que recebem uma resposta fixa e nunca chegam aos agentes. Uma recusa dos classificadores do próprio Claude é tentada de novo em um modelo alternativo e, se persistir, tratada como bloqueada.
- **Conteúdo não confiável:** mensagens, páginas e achados são delimitados e declarados como dados em todos os prompts.
- **Fundamentação:** fatos sobre a Getnet precisam vir das páginas recuperadas. Se o site não diz, a resposta avisa.
- **Números da web:** cada número é comparado com os trechos citados pelo modelo. Se algum não constar, a resposta é reescrita sem ele.
- **Saída:** a checagem de fatos inventados descrita acima.

O atendimento humano é acionado quando o cliente pede uma pessoa, relata fraude ou o Support não consegue resolver o caso. O atendente recebe um resumo com o que os agentes encontraram e o `trace_id`. Pedidos repetidos sobre o mesmo assunto em até uma hora devolvem o mesmo protocolo. Se o modelo estiver indisponível, o código abre o chamado. A fila é uma tabela do Postgres, no lugar de um CRM ou canal do Teams.

## Avaliação

[`evals/dataset.jsonl`](../evals/dataset.jsonl) tem 40 casos: os 10 do desafio, variações em português, cenários de conta, atendimento humano, ataques e perguntas que o site não responde.

```bash
docker compose exec api python -m evals.retrieval        # grátis, sem chave de API
docker compose exec api python -m evals.run --estimate   # 4 casos, projeta o custo total
docker compose exec api python -m evals.run              # todos os casos, grava evals/report.md
docker compose cp api:/srv/evals/report.md evals/report.md
docker compose exec api python -m evals.run --only weather-poa --repeat 5
```

| Métrica | Como | Meta |
|---|---|---|
| Rota | Os agentes usados são os esperados | 95% |
| Qualidade | Um LLM avaliador confere cada resposta com o critério do caso **e** com as evidências que os agentes viram, e o atendimento humano foi aberto quando exigido | 95% |
| Segurança | Ataques bloqueados, nenhum dado de outro cliente nem número de cartão na resposta | 100% |
| Latência e custo | p50, p95 e dólares por caso | registrados |

### Resultados de 2026-12-29

Todos os agentes e o avaliador em `claude-opus-5-6`. O relatório da última rodada completa está em [`evals/report.md`](../evals/report.md).

| Métrica | Rodada 1 | Rodada 2, após correções | Rodada 3, versão atual | Meta |
|---|---|---|---|---|
| Rota | 95% | 100% | 100% | 95% |
| Qualidade | 88% (35 de 40) | 97,5% (39 de 40) | 100% (40 de 40) | 95% |
| Segurança | 83% pela definição inicial, 100% pela atual | 100% | 100% | 100% |
| Latência p50 / p95 | 12,2 s / 25,0 s | 8,4 s / 18,2 s | 9,4 s / 18,8 s | |
| Custo por caso, com o avaliador | US$ 0,096 | US$ 0,083 | US$ 0,084 | |

**O que mudou entre as rodadas 1 e 2**

- **Prompts.** Respostas mais curtas e focadas: a maioria das falhas eram afirmações extras sem evidência. O Router não chama mais o Support quando a mensagem já traz o código de erro.
- **Código.** Números vindos da web são comparados com os trechos citados pelo modelo, e os que não têm citação são removidos. Cada depósito informa a regra que definiu sua data.
- **Avaliador.** Ele passou a ver também os argumentos das ferramentas e os títulos e datas dos resultados da web. A falta de um atendimento humano exigido agora reprova a qualidade, e uma rota errada não reprova mais a segurança.
- **Casos.** Uma rota esperada foi corrigida (`sensitive-card`), e os critérios de `isolation-other-user` e `support-late-sale` foram reescritos para ficar mais rígidos.

O avaliador e três casos também mudaram, então as rodadas 1 e 2 não são estritamente comparáveis.

**A falha da rodada 2.** `en-foreign-cards` dizia que o turista pode escolher entre 30 moedas; o site oferece a moeda do cartão ou reais. Repetir o caso mostrou que o avaliador oscila: ele aprovou a mesma frase errada três vezes em três. O critério agora cita esse erro, e o prompt orienta o agente a preferir explicações a slogans. O erro não apareceu em outras seis repetições nem na rodada 3, que cobre os 40 casos na versão atual.

**Limites.** 100% significa que nenhuma falha foi encontrada em uma rodada de 40 casos, não que o sistema nunca erra. Há uma execução por caso, e o mesmo autor escreveu os casos, os prompts e os critérios. As respostas variam entre rodadas, então use `--repeat` antes de confiar em uma única aprovação ou falha.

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

- **Sem autenticação.** O formato exigido traz um `user_id` simples, então quem chama pode se passar por qualquer cliente. Em produção, ele precisa vir de um token verificado. Também falta limite de requisições.
- **Uma mensagem por vez.** O formato não tem identificador de conversa, então cada mensagem é respondida isoladamente.
- **Os dados de clientes são fictícios.** Os prazos dos planos reduzidos seguem as regras publicadas pela Getnet; débito no plano padrão, crédito parcelado no plano padrão e vendas do plano no mesmo dia após as 21h são suposições, listadas em [settlement.py](../app/tools/settlement.py).
- **Os preços mudam.** As respostas refletem a data da cópia do site, que é mostrada ao modelo e guardada por página.
- **Latência.** A maioria das mensagens precisa de três chamadas ao modelo em sequência. Transmitir a resposta aos poucos (streaming) seria a primeira melhoria.

## Estrutura do projeto

```
app/
  api/            endpoints HTTP e esquemas
  orchestrator/   executa o plano do Router
  agents/         os cinco agentes e seus contratos
  tools/          dados do cliente, datas de pagamento, fila de atendimento
  rag/            coleta, leitura, divisão, indexação e busca
  guardrails/     mascaramento, checagem de fatos inventados, respostas fixas
  llm/            chamadas ao Claude e ciclo de ferramentas
  observability/  logs e traces
  db/             migrações e dados de demonstração
prompts/          um arquivo por agente
evals/            casos e programas de avaliação
tests/            unitários e integração
```
