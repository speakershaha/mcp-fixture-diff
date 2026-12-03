"""Shared report and trace types."""
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

PROTOCOL_VERSION = "2025-11-25"


class DiffCategory(str, Enum):
    STRUCTURAL = "STRUCTURAL"
    SEMANTIC = "SEMANTIC"
    PROTOCOL = "PROTOCOL"
    INDETERMINATE = "INDETERMINATE"
    COMPATIBLE = "COMPATIBLE"


class Severity(str, Enum):
    BREAKING = "BREAKING"
    WARNING = "WARNING"
    INFO = "INFO"


@dataclass(frozen=True)
class Finding:
    category: DiffCategory
    severity: Severity
    code: str
    path: str
    message: str


@dataclass
class DiffReport:
    findings: list[Finding] = field(default_factory=list)

    def add(self, category: DiffCategory, severity: Severity, code: str,
            path: str, message: str) -> None:
        self.findings.append(Finding(category, severity, code, path, message))

    def exit_code(self, fail_on_indeterminate: bool = False) -> int:
        if any(item.category == DiffCategory.PROTOCOL for item in self.findings):
            return 3
        if any(item.severity == Severity.BREAKING for item in self.findings):
            return 1
        if fail_on_indeterminate and any(
            item.category == DiffCategory.INDETERMINATE for item in self.findings
        ):
            return 2
        return 0


@dataclass(frozen=True)
class Call:
    name: str
    arguments: dict[str, Any]
    response: dict[str, Any]


@dataclass
class Trace:
    source: str
    tools: dict[str, dict[str, Any]] = field(default_factory=dict)
    calls: list[Call] = field(default_factory=list)
