"""Deterministic Markdown, JSON, and terminal report rendering."""
from dataclasses import asdict
import json

from .models import DiffCategory, DiffReport


def compact_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"),
                      allow_nan=False)


def json_report(report: DiffReport, strict: bool = False) -> str:
    return json.dumps({"exit_code": report.exit_code(strict),
                       "findings": [asdict(item) for item in report.findings]},
                      ensure_ascii=True, sort_keys=True, indent=2) + "\n"


def _escape(value: str) -> str:
    from html import escape

    value = escape(value).replace("\\", "&#92;").replace("|", "&#124;")
    return " ".join(value.splitlines()).replace("`", "&#96;")


def summary(report: DiffReport, strict: bool = False) -> str:
    counts = {category: 0 for category in DiffCategory}
    for finding in report.findings:
        counts[finding.category] += 1
    return f"Exit {report.exit_code(strict)} | " + " | ".join(
        f"{category.value.lower()} {count}" for category, count in counts.items()) + "\n"


def terminal(report: DiffReport, strict: bool = False) -> str:
    return summary(report, strict) + "".join(
        f"{item.severity.value:8} {item.category.value:13} {item.path} {item.message}\n"
        for item in report.findings)


def markdown(report: DiffReport, strict: bool = False) -> str:
    header = "# MCP fixture diff\n\n" + summary(report, strict) + "\n"
    if not report.findings:
        return header + "No differences found.\n"
    rows = ["| Category | Severity | Check | Path | Finding |",
            "| --- | --- | --- | --- | --- |"]
    for item in report.findings:
        values = (item.category.value, item.severity.value, item.code, item.path, item.message)
        rows.append("| " + " | ".join(map(_escape, values)) + " |")
    return header + "\n".join(rows) + "\n"
