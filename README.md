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
    K & S -->|two answers| P[Personality]
    P --> O([Reply])
    K & S -->|one answer| O
    E -->|protocol| O
```

1. Code checks who is calling from a signed token, loads the conversation and masks card numbers, CPFs, passwords, e-mails and phone numbers.
2. The **Router** plans which agents to call, up to 3 steps. Unsafe or off-topic messages stop here.
3. Code runs the plan: in parallel when steps are independent, in order when one needs another's result.
4. One answer goes straight to the customer. When there are two, **Personality** merges them. Code rejects the merge if it contains a number or link that neither the agents nor the customer wrote.
5. When a ticket is open, a **human operator** can take the conversation, answer in it and give it back. The assistant stays silent meanwhile, and afterwards knows what the operator said.

For *"My card machine is showing a transaction decline error"*, Support finds error code ADQ 4-91 in the customer's sales, Knowledge finds the help page for that code, and the customer gets the cause and the steps in one reply.

**RAG:** 254 pages from Getnet's website → split into 2,152 chunks → stored in Postgres with pgvector → found by meaning and by keyword → answered by Claude with the source pages.

## Run it

You need Docker and an [Anthropic API key](https://platform.claude.com) with web search enabled.

```bash
cp .env.example .env        # set ANTHROPIC_API_KEY
echo "AUTH_SECRET=$(openssl rand -hex 32)" >> .env
docker compose up --build   # the first start takes a few minutes
```

Then get a token, which stands in for the login, and ask:

```bash
TOKEN=$(docker compose exec -T api python -m app.cli token cliente1988)
curl -s localhost:8000/chat -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"message": "When will the money from yesterday'\''s sales be deposited?", "user_id": "cliente1988"}'
```

To continue a conversation, send back the `conversation_id` of the reply. All endpoints, the operator's included, are in `localhost:8000/docs`.

Customers are fictional: `cliente1988`, `cliente2001`, `cliente3050` and `cliente4400`. The model of each agent is set in `.env`.

## Tests

```bash
uv run pytest    # 358 tests; no API key or Docker needed
```

## Main choices

- **Anthropic SDK, no agent framework:** the flow is small and easier to read and test as plain Python.
- **The model plans, code executes:** order, timeouts, dates and data access do not depend on the model.
- **No improvising:** all agents share the [same rules](prompts/guidelines.md): state only what a source says, and say so when something is missing. Code checks every number against what the agent received.
- **One voice:** agents share a [voice guide](prompts/voice.md), so a single answer needs no rewrite, and no rewrite can change what it means.
- **Getnet facts come from Getnet's site:** those questions have no web search available, and an answer that cites no page is not sent.
- **Customer isolation:** the `user_id` comes from the token and the model never chooses it, so no message can make it read another account.
- **One Postgres** for search, customers, conversations and tickets.
- **LLM tools:** the agents use Claude's structured outputs, tool use, citations and web search. The project itself was built with Claude Code.

**Main limitations:** in the latest full evaluation, 95 of 98 replies passed (27 of 27 on questions never used for tuning), with one run per case. The three failures are still open: the main one is a help page that the search only finds with certain words. Tokens are signed with a shared secret; in production they would come from an identity provider.

More: [technical details](docs/DETAILS.md) · [evaluation report](evals/report.md) · [original plan](PLAN.md)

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
    K & S -->|duas respostas| P[Personality]
    P --> O([Resposta])
    K & S -->|uma resposta| O
    E -->|protocolo| O
```

1. O código identifica quem chama por um token assinado, carrega a conversa e mascara números de cartão, CPFs, senhas, e-mails e telefones.
2. O **Router** planeja quais agentes chamar, em até 3 passos. Mensagens inseguras ou fora do assunto param aqui.
3. O código executa o plano: em paralelo quando os passos são independentes, em ordem quando um precisa do resultado do outro.
4. Uma resposta só vai direto ao cliente. Quando há duas, o **Personality** as junta. O código rejeita a junção se ela tiver um número ou link que nem os agentes nem o cliente escreveram.
5. Quando há um chamado aberto, um **atendente humano** pode assumir a conversa, responder nela e devolvê-la. Enquanto isso o assistente fica em silêncio e, depois, sabe o que o atendente disse.

Para *"My card machine is showing a transaction decline error"*, o Support encontra o código ADQ 4-91 nas vendas do cliente, o Knowledge acha a página de ajuda desse código, e o cliente recebe a causa e os passos em uma única resposta.

**RAG:** 254 páginas do site da Getnet → divididas em 2.152 trechos → guardadas no Postgres com pgvector → encontradas por significado e por palavra-chave → respondidas pelo Claude com as páginas de origem.

## Como rodar

Você precisa do Docker e de uma [chave de API da Anthropic](https://platform.claude.com) com a busca web habilitada.

```bash
cp .env.example .env        # preencha ANTHROPIC_API_KEY
echo "AUTH_SECRET=$(openssl rand -hex 32)" >> .env
docker compose up --build   # a primeira vez leva alguns minutos
```

Depois gere um token, que faz o papel do login, e pergunte:

```bash
TOKEN=$(docker compose exec -T api python -m app.cli token cliente1988)
curl -s localhost:8000/chat -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"message": "Quando cai o dinheiro das vendas de ontem?", "user_id": "cliente1988"}'
```

Para continuar uma conversa, envie de volta o `conversation_id` da resposta. Todos os endpoints, inclusive os do atendente, estão em `localhost:8000/docs`.

Os clientes são fictícios: `cliente1988`, `cliente2001`, `cliente3050` e `cliente4400`. O modelo de cada agente é definido no `.env`.

## Testes

```bash
uv run pytest    # 358 testes; sem chave de API nem Docker
```

## Principais escolhas

- **SDK da Anthropic, sem framework de agentes:** o fluxo é pequeno e mais fácil de ler e testar em Python comum.
- **O modelo planeja, o código executa:** ordem, tempos limite, datas e acesso a dados não dependem do modelo.
- **Sem improviso:** todos os agentes seguem as [mesmas regras](prompts/guidelines.md): afirmar só o que uma fonte diz e avisar quando falta algo. O código confere cada número com o que o agente recebeu.
- **Uma só voz:** os agentes seguem um [guia de voz](prompts/voice.md) comum, então uma resposta única dispensa reescrita, e nenhuma reescrita muda o sentido dela.
- **Fatos sobre a Getnet vêm do site da Getnet:** nessas perguntas a busca web não está disponível, e uma resposta que não cita nenhuma página não é enviada.
- **Isolamento entre clientes:** o `user_id` vem do token e o modelo nunca o escolhe, então nenhuma mensagem o faz ler outra conta.
- **Um só Postgres** para busca, clientes, conversas e chamados.
- **Ferramentas de LLM:** os agentes usam saídas estruturadas, ferramentas, citações e busca web do Claude. O próprio projeto foi construído com o Claude Code.

**Principais limitações:** na última avaliação completa, 95 de 98 respostas passaram (27 de 27 em perguntas nunca usadas para ajuste), com uma execução por caso. As três falhas continuam em aberto: a principal é uma página de ajuda que a busca só encontra com certas palavras. Os tokens são assinados com um segredo compartilhado; em produção viriam de um provedor de identidade.

Mais: [detalhes técnicos](docs/DETAILS.md) · [relatório da avaliação](evals/report.md) · [plano original (em inglês)](PLAN.md)
