"""Score a fixed set of labeled, offline baseline/candidate trace pairs."""
from dataclasses import asdict, dataclass
from pathlib import Path

from . import diff_traces
from .loader import strict_json

METHODS = ("schema-only", "mcp-fixture-diff")
OUTCOMES = {0: "compatible", 1: "breaking", 2: "indeterminate", 3: "protocol"}


@dataclass
class Score:
    total: int = 0
    correct: int = 0
    false_positives: int = 0
    false_negatives: int = 0
    indeterminate: int = 0

    def count(self, expected: str, actual: str) -> None:
        self.total += 1
        self.correct += expected == actual
        self.false_positives += expected == "compatible" and actual in ("breaking", "protocol")
        self.false_negatives += expected in ("breaking", "protocol") and actual in (
            "compatible", "indeterminate")
        self.indeterminate += actual == "indeterminate"

    def metrics(self) -> dict:
        return {**asdict(self), "accuracy": self.correct / self.total}


def evaluate(root: Path) -> dict:
    cases = strict_json((root / "manifest.json").read_text(encoding="utf-8"))
    counts = {"dev": 12, "holdout": 6}
    if (not isinstance(cases, list) or len(cases) != sum(counts.values())
            or any(sum(case["split"] == split for case in cases) != size
                   for split, size in counts.items())
            or len({case["id"] for case in cases}) != len(cases)):
        raise ValueError("benchmark manifest requires 12 dev and 6 holdout cases with unique IDs")
    scores = {split: {method: Score() for method in METHODS} for split in counts}
    outcomes = []
    for case in cases:
        split, expected = case["split"], case["expected"]
        baseline = root / split / case["baseline"]
        candidate = root / split / case["candidate"]
        rules = root / case["rules"] if "rules" in case else None
        predictions = {}
        for method in METHODS:
            report = diff_traces(baseline, candidate, rules=rules, schema_only=method == "schema-only")
            actual = OUTCOMES[report.exit_code(fail_on_indeterminate=True)]
            scores[split][method].count(expected, actual)
            predictions[method] = actual
        outcomes.append({"id": case["id"], "split": split, "expected": expected, **predictions})
    return {"scores": {split: {name: score.metrics() for name, score in results.items()}
                       for split, results in scores.items()}, "cases": outcomes}


def format_table(result: dict) -> str:
    rows = ["| Split | Method | Accuracy | False positives | False negatives | Indeterminate |",
            "| --- | --- | ---: | ---: | ---: | ---: |"]
    for split, methods in result["scores"].items():
        for method, score in methods.items():
            rows.append(f"| {split} | {method} | {score['correct']}/{score['total']} "
                        f"({score['accuracy']:.2%}) | {score['false_positives']} | "
                        f"{score['false_negatives']} | {score['indeterminate']} |")
    return "\n".join(rows) + "\n"
