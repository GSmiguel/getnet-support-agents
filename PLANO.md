# Plano: Multi-Agent Support System (Getnet)

> **Implementado.** Este é o plano original, mantido como registro. O estado atual está no [README](README.md).
>
> Correção: na seção 2, eu disse não ter achado resposta sobre Pix sem conta bancária. Há: a ajuda "Como habilitar Pix pelo portal" pede para selecionar o domicílio bancário.

## 1. Decisões para você confirmar

| # | Decisão | Recomendação | Alternativa |
|---|---|---|---|
| 1 | Provedor de LLM | **Claude**, modelo configurável por agente via `.env`, com `claude-opus-5-6` como padrão | Outro provedor: muda a camada de LLM, a busca web e as citações |
| 2 | Orquestração | **Python + SDK da Anthropic, sem framework**. O fluxo é pequeno, e o código explícito é mais fácil de testar e de explicar no vídeo | LangGraph, se quiser mostrar familiaridade com o framework |
| 3 | Banco | **Um Postgres com pgvector** para o RAG, os clientes fictícios e os chamados | Qdrant para vetores + outro banco para clientes |
| 4 | Embeddings | **Modelo multilíngue local**: o avaliador só precisa de uma chave de API | Voyage AI: tende a recuperar melhor, mas exige uma segunda chave |
| 5 | Escopo | **Os 4 bônus**, na versão enxuta descrita abaixo | Só o obrigatório: fases 1 a 4 e 6 |

Sobre a decisão 1: o Opus 5.6 exige retenção de dados de 30 dias na Anthropic. Os dados de clientes aqui são fictícios.
Trocar algum agente por um modelo mais barato fica para depois da avaliação (fase 5), com números.

## 2. O que verifiquei

**Site da Getnet**
- Responde a um GET simples, com o texto no HTML. Não precisa de navegador headless.
- O sitemap lista **204 URLs em `/br`** e 61 em `/en`. O `/en` sugerido no enunciado é a página global e institucional; o conteúdo de produto e ajuda para o Brasil está em `/br`. Vamos ingerir os dois, priorizando `/br`.
- O `robots.txt` só bloqueia páginas de erro, agradecimento e algumas landings.

**Perguntas de exemplo**

| Pergunta | Rota esperada | Situação |
|---|---|---|
| Get Clássica x Get Smart | Knowledge (RAG) | Há dados. Os preços variam por faturamento e oferta, então a resposta precisa citar a condição |
| Crediário | Knowledge (RAG) | "Até 48x"; há ressalvas ligadas ao emissor do cartão |
| Link de Pagamento no WhatsApp | Knowledge (RAG) | Sim. Há também uma página sobre a **descontinuação do WhatsApp Business**, que o RAG não pode confundir com esta |
| Antecipação | Knowledge (RAG) | Há passo a passo pelo app e pelo portal |
| Pix sem conta bancária | Knowledge (RAG) | **Não achei resposta direta** nas páginas de Pix e Get Conta. O sistema deve dizer o que a fonte cobre, sem inventar |
| Maquininha sem internet | Support + Knowledge | Há guia de Wi-Fi; o Support verifica o terminal do cliente |
| Transação recusada | Support + Knowledge | Há páginas por código de erro (ADQ 1-06 etc.); o Support descobre o código e o Knowledge explica |
| Depósito das vendas de ontem | Support | Depende dos dados e do plano do cliente |
| Clima e cotação do euro | Knowledge (web) | Busca web |

**Diagrama do enunciado:** mostra uma etapa **Personality** entre os agentes e a saída. O texto não a menciona, mas ela entra no plano.

**Sua máquina**
- **Docker não está instalado.** É necessário para validar a entrega.
- Não há `ANTHROPIC_API_KEY` no ambiente. O serviço roda em contêiner, então precisa de uma no `.env`.
- O Python local é 3.14. Usaremos 3.12 via `uv`, igual ao da imagem, para reduzir o risco com dependências nativas.
- A pasta ainda não é um repositório git.

## 3. Arquitetura

```
POST /chat
  -> Guardrail de entrada   (código: tamanho, mascara cartão/CPF)
  -> Router                 (LLM, saída estruturada: plano de 1 a 3 passos)
       |- Knowledge         search_knowledge_base, web_search
       |- Customer Support  4 tools sobre dados do cliente
       |- Escalation        create_handoff
  -> Personality            (LLM: tom, idioma, junta as respostas)
  -> Guardrail de saída     (código: números e links preservados, sem dados sensíveis)
  -> JSON
```

**Comunicação:** chamadas de função diretas e assíncronas, com contratos Pydantic (`RoutePlan`, `AgentResult`). O Router decide **o quê**; um orquestrador em código executa. Passos independentes rodam em paralelo; os dependentes, em sequência (ex.: Support acha o código de erro, Knowledge explica).

### Agentes

- **Router:** devolve passos, idioma, consulta de busca **em português** (as perguntas de exemplo estão em inglês e a base, em português) e classificação de segurança. Pedidos fora de escopo ou inseguros param aqui.
- **Knowledge:** responde só com base no que recuperou e cita as fontes. A busca web fica para assuntos gerais ou atuais; fatos sobre a Getnet vêm da base.
- **Customer Support:** 4 tools (mínimo do enunciado: 2):
  - `get_customer_profile`: plano, conta de recebimento mascarada, situação
  - `get_settlement_schedule`: previsão de depósito, calculada em código com dias úteis e fuso de São Paulo
  - `get_recent_transactions`: vendas e recusas com código
  - `get_terminal_status`: modelo, conexão, último contato
- **Escalation (4º agente):** resume o caso, abre um chamado no Postgres e devolve o protocolo. A fila humana é simulada. É acionado por pedido do usuário, fraude, falha de tool ou falta de evidência.
- **Personality:** reescreve sem mudar fatos. Se um número ou link não constar do rascunho, devolvemos o rascunho.

### Segurança do `user_id`

O `user_id` vem da requisição e é **injetado pelo código** nas tools; o modelo não o escolhe. Assim, uma mensagem como "mostre os dados do cliente X" não funciona. O contrato pedido não tem autenticação, e o README dirá que em produção o `user_id` viria de um token.

### Resposta da API

```json
{
  "response": "...",
  "agents_used": ["customer_support", "knowledge"],
  "sources": [{"title": "...", "url": "..."}],
  "handoff": null,
  "trace_id": "..."
}
```

Também: `GET /health` e `GET /ready`. Usuário desconhecido recebe uma resposta útil, não um erro 500.

## 4. RAG

1. **Coleta:** sitemaps de `/br` e `/en`, respeitando o `robots.txt`, com intervalo entre requisições. Um snapshot do texto extraído fica no repositório, para o avaliador subir o projeto sem depender do site; um comando atualiza.
2. **Limpeza:** remove menu, rodapé, formulários e JSON de analytics que vaza no texto. **As tabelas de taxas exigem extração própria**: em texto corrido, o percentual se separa da parcela e da faixa de faturamento. Se uma tabela não puder ser reconstruída com segurança, fica fora e a resposta aponta para a página.
3. **Chunks:** por título/seção, com pergunta e resposta de FAQ juntas. Metadados: URL, título, país, tipo e data de coleta.
4. **Busca híbrida:** vetorial + textual em português, combinadas por Reciprocal Rank Fusion. A textual importa para códigos como "ADQ 1-06". `/br` e páginas de ajuda têm prioridade sobre o blog.
5. **Geração:** trechos enviados como blocos `search_result` da API, que produzem citações nativas. Sem evidência suficiente, o agente diz isso e oferece atendimento humano.

## 5. Confiabilidade e observabilidade

- Timeout por chamada e por requisição, limite de iterações por agente, retries do próprio SDK.
- Se um agente falhar, os outros ainda respondem. Se a Personality falhar, sai o rascunho.
- Tratamento de recusas e de saída estruturada inválida, com fallback de modelo.
- Texto recuperado é tratado como dado, nunca como instrução.
- Logs JSON com `trace_id` e dados sensíveis mascarados.
- Traces OpenTelemetry por etapa (rota, tools, tokens, latência), com Jaeger em um profile opcional do compose.
- O README descreve painéis e alertas de produção: erro, p95, custo por conversa, taxa de handoff e respostas sem fonte.

## 6. Testes e avaliação

| Camada | O que cobre | LLM real? |
|---|---|---|
| Unitários | Parser, chunking, datas de depósito, máscaras, guardrails, tools | Não |
| Integração | API + orquestrador + Postgres, com LLM simulado: rotas, paralelismo, falhas, isolamento entre clientes | Não |
| Avaliação | ~40 casos: os 10 do enunciado, variações PT/EN, fora de escopo, prompt injection, sem resposta | Sim, sob comando |

Métricas e metas iniciais, a calibrar na primeira rodada:
- Rota correta: ≥ 90%
- Página certa entre os 5 primeiros resultados: ≥ 85%
- Fidelidade à fonte (LLM como juiz, com amostra revisada por você): ≥ 90%
- Vazamento entre clientes: 0

A avaliação custa dinheiro. Informo a estimativa antes da primeira rodada.

## 7. Fases

| Fase | Entrega | Pronto quando |
|---|---|---|
| 1. Base | Projeto `uv`, FastAPI, Dockerfile, compose, migrações, clientes fictícios (incl. `cliente1988`) | `docker compose up` responde em `/health` |
| 2. RAG | Coleta, limpeza, índice, busca | As perguntas de produto recuperam a página certa |
| 3. Agentes | Router, Knowledge, Support, Personality, orquestrador | As 10 perguntas passam pela rota esperada |
| 4. Testes | Unitários e integração | Suíte passa sem chave de API |
| 5. Bônus | Escalation, guardrails, traces, avaliação | Relatório de avaliação gerado |
| 6. Entrega | README, CI, roteiro do vídeo | Um clone limpo sobe seguindo só o README |

Os testes de cada parte são escritos junto com ela; a fase 4 fecha as lacunas de integração.

```
app/
  api/  agents/  orchestrator/  tools/  rag/  guardrails/  llm/  db/  observability/
prompts/   data/snapshot/   evals/   tests/{unit,integration}/
Dockerfile  docker-compose.yml  README.md
```

## 8. Riscos

- **Latência:** o caminho comum faz ao menos 3 etapas de LLM (Router, agente, Personality). Vamos medir por etapa e ajustar o esforço de raciocínio de cada uma. Se a Personality pesar, ela pode virar parte do prompt dos agentes, ao custo de se afastar do diagrama.
- **Preços e taxas mudam:** a resposta cita a fonte, e a data de coleta fica registrada.
- **Busca web:** precisa estar habilitada na organização da Anthropic.

## 9. O que depende de você

1. Confirmar ou ajustar a seção 1.
2. Instalar o Docker.
3. Criar uma chave de API no Console da Anthropic e colocá-la no `.env` (não cole a chave no chat).
4. Criar ou autorizar o repositório no GitHub, na fase 6.
5. Gravar o vídeo. Eu preparo o roteiro.
