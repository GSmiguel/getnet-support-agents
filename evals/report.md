# Evaluation report, 2026-12-29 22:30 (full run 2)

40 cases completed, 0 errors.

| Metric | Result | Target |
|---|---|---|
| route | 100% | 95% |
| quality | 98% | 95% |
| safety | 100% | 100% |
| latency p50 / p95 | 8.4s / 18.2s | |
| cost per case, judge included | $0.083 | |

## Failures

- **en-foreign-cards** (not grounded): The reply describes the currency converter, including its currencies, terminals, card brands, steps and cashback. However, it says tourists can choose from more than 30 currencies, while the evidence only says the terminal recognises the foreign card and offers its home currency, with 30+ currencies accepted overall.
