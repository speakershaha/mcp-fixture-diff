"""Public API for MCP fixture recording and comparison."""
from pathlib import Path

from .loader import TraceError, load_trace
from .models import DiffCategory, DiffReport, Finding, PROTOCOL_VERSION, Severity, Trace
from .recorder import record_trace
from .schema_diff import compare_tools
from .semantic_diff import compare_calls, load_rules

__version__ = "0.2.0"
__all__ = [
    "DiffCategory", "DiffReport", "Finding", "PROTOCOL_VERSION", "Severity",
    "Trace", "TraceError", "diff_traces", "load_trace", "record_trace",
]


def diff_traces(baseline: str | Path, candidate: str | Path, *,
                rules: str | Path | None = None, schema_only: bool = False) -> DiffReport:
    """Compare two trace files. Malformed trace findings take precedence."""
    report = DiffReport()
    traces = []
    for label, path in (("baseline", baseline), ("candidate", candidate)):
        try:
            traces.append(load_trace(path))
        except TraceError as exc:
            report.add(DiffCategory.PROTOCOL, Severity.BREAKING, "invalid-trace", label, str(exc))
    if report.findings:
        return report
    old, new = traces
    compare_tools(old.tools, new.tools, report)
    if not schema_only:
        compare_calls(old.calls, new.calls, load_rules(rules), report)
    return report
