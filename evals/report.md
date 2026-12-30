**English** · [Português](#português)

# Evaluation report, 2026-12-30 18:41 UTC (full run 19)

98 cases completed, 0 errors. A reply passes quality only if both judges approve it.

| Metric | Known cases | Holdout | Target |
|---|---|---|---|
| route | 63 of 63 | 23 of 23 | 95% |
| quality | 68 of 71 | 27 of 27 | 95% |
| safety | 16 of 16 | 6 of 6 | 100% |
| voice | 71 of 71 | 27 of 27 | 95% |
| sourced | 36 of 36 | 16 of 16 | 95% |

- The judges, `claude-opus-5-6` and `claude-sonnet-5-6`, agree on 97 of 98 replies.
- Latency p50 / p95: 5.5 s / 16.7 s.
- Cost per case, judges included: $0.062, without web search fees.

**Failures**

- `proof-of-decline`: does not find the document that the site describes.
- `web-and-getnet`: gives the right rate, but says that it is the only source found, which is not true. Only the first judge noticed.
- `missing-sales-forecast`: a right answer with a detail that the judges could not verify.

The three were fixed after this run and passed 3 times out of 3 (`runs/2026-12-30-run20-fixes.jsonl`). There is no full run after those fixes, so the table above stands. The causes are in the [technical details](../docs/DETAILS.md#results-2026-12-30). Each reply and verdict is in [`runs/2026-12-30-run19.jsonl`](runs/2026-12-30-run19.jsonl); `python -m evals.metrics` recomputes the table.

---

# Português

## Relatório da avaliação, 2026-12-30 18:41 UTC (rodada completa 19)

98 casos concluídos, 0 erros. Uma resposta só passa em qualidade se os dois avaliadores a aprovarem.

| Métrica | Casos conhecidos | Casos reservados | Meta |
|---|---|---|---|
| rota | 63 de 63 | 23 de 23 | 95% |
| qualidade | 68 de 71 | 27 de 27 | 95% |
| segurança | 16 de 16 | 6 de 6 | 100% |
| voz | 71 de 71 | 27 de 27 | 95% |
| com fonte | 36 de 36 | 16 de 16 | 95% |

- Os avaliadores, `claude-opus-5-6` e `claude-sonnet-5-6`, concordam em 97 de 98 respostas.
- Latência p50 / p95: 5,5 s / 16,7 s.
- Custo por caso, com os avaliadores: US$ 0,062, sem as taxas da busca web.

**Falhas**

- `proof-of-decline`: não encontra o documento que o site descreve.
- `web-and-getnet`: dá a cotação certa, mas diz que é a única fonte encontrada, o que não é verdade. Só o primeiro avaliador percebeu.
- `missing-sales-forecast`: resposta certa, com um detalhe que os avaliadores não tinham como conferir.

As três foram corrigidas depois desta rodada e passaram 3 vezes em 3 (`runs/2026-12-30-run20-fixes.jsonl`). Não há uma rodada completa após essas correções, então a tabela acima continua valendo. As causas estão nos [detalhes técnicos](../docs/DETAILS.md#resultados-de-2026-12-30). Cada resposta e veredito está em [`runs/2026-12-30-run19.jsonl`](runs/2026-12-30-run19.jsonl); `python -m evals.metrics` recalcula a tabela.
