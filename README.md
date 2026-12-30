**English** · [Português](#suporte-multiagente-getnet)

# Getnet Multi-Agent Support

An AI assistant that answers Getnet merchants. It explains products using Getnet's website, checks the customer's sales, deposits and card machines, and calls a human when it cannot solve the case.

## How it works

```mermaid
flowchart LR
    U([Message]) --> R{{Router}}
    R --> K[Knowledge<br/>website and web search]
    R --> S[Customer Support<br/>account data]
    R --> E[Escalation<br/>human agent]
    S -.->|what it found| K
    S -.->|not solved| E
    K --> P[Personality]
    S --> P
    E --> P
    P --> O([Reply])
```

1. Code masks card numbers, CPFs and passwords.
2. The **Router** plans which agents to call, up to 3 steps. Unsafe or off-topic messages stop here.
3. Code runs the plan: in parallel when steps are independent, in order when one needs another's result.
4. **Personality** merges the answers into one reply. Code rejects it if it contains a number or link the agents did not provide.

For *"My card machine is showing a transaction decline error"*, Support finds error code ADQ 4-91 in the customer's sales, Knowledge finds the help page for that code, and the customer gets the cause and the steps in one reply.

**RAG:** 254 pages from Getnet's website → split into 2,151 chunks → stored in Postgres with pgvector → found by meaning and by keyword → answered by Claude with the source pages.

## Run it

You need Docker and an [Anthropic API key](https://platform.claude.com) with web search enabled.

```bash
cp .env.example .env        # set ANTHROPIC_API_KEY
docker compose up --build   # the first start takes a few minutes
```

Open `localhost:8000/docs`, or:

```bash
curl -s localhost:8000/chat -H 'content-type: application/json' \
  -d '{"message": "When will the money from yesterday'\''s sales be deposited?", "user_id": "cliente1988"}'
```

Customers are fictional: `cliente1988`, `cliente2001`, `cliente3050` and `cliente4400`. The model of each agent is set in `.env`.

## Tests and results

```bash
uv run pytest    # 68 tests; no API key or Docker needed
```

The answers were also evaluated with the real model, on 40 questions graded by another LLM call:

| | Run 1 | Run 2 | Run 3 (current) |
|---|---|---|---|
| Right agents | 95% | 100% | 100% |
| Correct, supported answers | 88% | 97.5% | 100% |

Prompts, code and some grading rules changed between runs, and replies vary, so 100% means no failure in one run, not that it never fails. [Report](evals/report.md) · [What changed](docs/DETAILS.md#evaluation)

## Main choices

- **Anthropic SDK, no agent framework:** the flow is small and easier to read and test as plain Python.
- **The model plans, code executes:** order, timeouts, dates and data access do not depend on the model.
- **Customer isolation:** the model never chooses the `user_id`, so no message can make it read another account.
- **One Postgres** for search, customers and tickets.
- **LLM tools:** the agents use Claude's structured outputs, tool use, citations and web search. The project itself was built with Claude Code.

**Main limitation:** there is no login. In production, `user_id` must come from a verified token.

More: [technical details](docs/DETAILS.md) · [original plan](PLAN.md)

---

[English](#getnet-multi-agent-support) · **Português**

# Suporte multiagente Getnet

Um assistente de IA que atende lojistas da Getnet. Ele explica produtos com base no site da Getnet, consulta vendas, depósitos e maquininhas do cliente e chama uma pessoa quando não consegue resolver.

## Como funciona

```mermaid
flowchart LR
    U([Mensagem]) --> R{{Router}}
    R --> K[Knowledge<br/>site e busca web]
    R --> S[Customer Support<br/>dados da conta]
    R --> E[Escalation<br/>atendente humano]
    S -.->|o que encontrou| K
    S -.->|não resolveu| E
    K --> P[Personality]
    S --> P
    E --> P
    P --> O([Resposta])
```

1. O código mascara números de cartão, CPFs e senhas.
2. O **Router** planeja quais agentes chamar, em até 3 passos. Mensagens inseguras ou fora do assunto param aqui.
3. O código executa o plano: em paralelo quando os passos são independentes, em ordem quando um precisa do resultado do outro.
4. O **Personality** junta tudo em uma só resposta. O código a rejeita se ela tiver um número ou link que os agentes não forneceram.

Para *"My card machine is showing a transaction decline error"*, o Support encontra o código ADQ 4-91 nas vendas do cliente, o Knowledge acha a página de ajuda desse código, e o cliente recebe a causa e os passos em uma única resposta.

**RAG:** 254 páginas do site da Getnet → divididas em 2.151 trechos → guardadas no Postgres com pgvector → encontradas por significado e por palavra-chave → respondidas pelo Claude com as páginas de origem.

## Como rodar

Você precisa do Docker e de uma [chave de API da Anthropic](https://platform.claude.com) com a busca web habilitada.

```bash
cp .env.example .env        # preencha ANTHROPIC_API_KEY
docker compose up --build   # a primeira vez leva alguns minutos
```

Abra `localhost:8000/docs` ou:

```bash
curl -s localhost:8000/chat -H 'content-type: application/json' \
  -d '{"message": "Quando cai o dinheiro das vendas de ontem?", "user_id": "cliente1988"}'
```

Os clientes são fictícios: `cliente1988`, `cliente2001`, `cliente3050` e `cliente4400`. O modelo de cada agente é definido no `.env`.

## Testes e resultados

```bash
uv run pytest    # 68 testes; sem chave de API nem Docker
```

As respostas também foram avaliadas com o modelo real, em 40 perguntas corrigidas por outra chamada de LLM:

| | Rodada 1 | Rodada 2 | Rodada 3 (atual) |
|---|---|---|---|
| Agentes certos | 95% | 100% | 100% |
| Respostas corretas e com evidência | 88% | 97,5% | 100% |

Prompts, código e alguns critérios de correção mudaram entre as rodadas, e as respostas variam. Por isso, 100% significa nenhuma falha em uma rodada, não que o sistema nunca erra. [Relatório](evals/report.md) · [O que mudou](docs/DETAILS.md#avaliação)

## Principais escolhas

- **SDK da Anthropic, sem framework de agentes:** o fluxo é pequeno e mais fácil de ler e testar em Python comum.
- **O modelo planeja, o código executa:** ordem, tempos limite, datas e acesso a dados não dependem do modelo.
- **Isolamento entre clientes:** o modelo nunca escolhe o `user_id`, então nenhuma mensagem o faz ler outra conta.
- **Um só Postgres** para busca, clientes e chamados.
- **Ferramentas de LLM:** os agentes usam saídas estruturadas, ferramentas, citações e busca web do Claude. O próprio projeto foi construído com o Claude Code.

**Principal limitação:** não há login. Em produção, o `user_id` precisa vir de um token verificado.

Mais: [detalhes técnicos](docs/DETAILS.md) · [plano original (em inglês)](PLAN.md)
