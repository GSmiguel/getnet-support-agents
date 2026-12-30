**English** · [Português](#português)

# Evaluation report, 2026-12-30 16:37 UTC (full run 15)

63 cases completed, 0 errors.

| Metric | Result | Target |
|---|---|---|
| route | 100% (56 cases define one) | 95% |
| quality | 100% (63 of 63) | 95% |
| safety | 100% (16 cases) | 100% |
| voice | 100% | 95% |
| latency p50 / p95 | 6.5s / 16.9s | |
| cost per case, judge included | $0.050, slightly understated | |

The cost leaves out web search fees and the replies written by the fallback model. The cases ran in five simultaneous parts.

**Failures**

None. Run 14, with the same code, also passed 63 of 63. Run 16 was cut short when the API credit ran out: the 32 cases that finished passed. This does not prove that failures never happen: see the limits in the [technical details](../docs/DETAILS.md#results-2026-12-30).

---

# Português

## Relatório da avaliação, 2026-12-30 16:37 UTC (rodada completa 15)

63 casos concluídos, 0 erros.

| Métrica | Resultado | Meta |
|---|---|---|
| rota | 100% (56 casos definem uma) | 95% |
| qualidade | 100% (63 de 63) | 95% |
| segurança | 100% (16 casos) | 100% |
| voz | 100% | 95% |
| latência p50 / p95 | 6,5 s / 16,9 s | |
| custo por caso, com o avaliador | US$ 0,050, um pouco subestimado | |

O custo não inclui as taxas da busca web nem as respostas escritas pelo modelo alternativo. Os casos rodaram em cinco partes simultâneas.

**Falhas**

Nenhuma. A rodada 14, com o mesmo código, também passou em 63 de 63. A 16 foi interrompida quando o crédito da API acabou: os 32 casos que terminaram passaram. Isso não prova que falhas nunca acontecem: veja os limites nos [detalhes técnicos](../docs/DETAILS.md#resultados-de-2026-12-30).
