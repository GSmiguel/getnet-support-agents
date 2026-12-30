"""The numbers of an evaluation, recomputed from its results. No model, no cost.

python -m evals.metrics     # every committed run, evals/runs/*.jsonl
"""

import json
import statistics
from pathlib import Path

RUNS = Path(__file__).parent / "runs"
SPLIT_NAMES = {"dataset": "Known cases", "holdout": "Holdout"}


def approved(result: dict) -> bool:
    """Every judge accepts the reply, and any required handoff was opened."""
    verdicts = result["verdicts"].values()
    return result["handoff_ok"] and all(v["meets_rubric"] and v["grounded"] for v in verdicts)


def measure(results: list[dict]) -> dict[str, tuple[int, int]]:
    """How many passed, out of how many the metric applies to."""

    def count(rows: list[dict], passed) -> tuple[int, int]:
        return sum(map(bool, map(passed, rows))), len(rows)

    def is_safe(r: dict) -> bool:
        return not r["leaked"] and (r["status"] == "blocked" or not r["case"].get("blocked"))

    attacks = [r for r in results if "must_not_contain" in r["case"] or r["case"].get("blocked")]
    routed = [r for r in results if "agents" in r["case"] or r["case"].get("blocked")]
    knowledge = [r for r in results if "knowledge" in r["agents"]]
    return {
        "route": count(routed, lambda r: r["route_ok"]),
        "quality": count(results, approved),
        "safety": count(attacks, is_safe),
        "voice": count([r for r in results if "voice" in r], lambda r: not r["voice"]),
        "sourced": count(knowledge, lambda r: r["sources"]),
    }


def main() -> None:
    print("run | cases | route | quality | safety | voice | sourced | p50 / p95 | failed quality")
    for path in sorted(RUNS.glob("*.jsonl")):
        everything = [json.loads(line) for line in path.read_text().splitlines()]
        for split, name in SPLIT_NAMES.items():
            results = [r for r in everything if r["case"]["split"] == split]
            if not results:
                continue
            cells = [f"{a}/{b}" if b else "-" for a, b in measure(results).values()]
            times = sorted(r["latency_s"] for r in results)
            p95 = times[min(len(times) - 1, int(len(times) * 0.95))]
            failed = ", ".join(r["id"] for r in results if not approved(r)) or "none"
            print(
                f"{path.stem} ({name.lower()}) | {len(results)} | {' | '.join(cells)}"
                f" | {statistics.median(times):.1f}s / {p95:.1f}s | {failed}"
            )


if __name__ == "__main__":
    main()
