"""Compare recorded call outcomes and evaluate candidate-side business rules."""
from collections import defaultdict, deque
from pathlib import Path
import re
from typing import Any

from .loader import strict_json
from .models import Call, DiffCategory as Category, DiffReport, Severity
from .normalizer import (
    MISSING, VOLATILE_KEYS, child_path, is_number, json_equal, lookup, normalize,
    within_tolerance,
)
from .reporter import compact_json


def _pointer(value: Any) -> bool:
    return isinstance(value, str) and (value == "" or value.startswith("/")) and not re.search(
        r"~(?![01])", value)


def _nonnegative(value: Any) -> bool:
    return is_number(value) and value >= 0


def _rule(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(f"invalid rules: {message}")


def load_rules(path: str | Path | None) -> dict:
    rules = strict_json(Path(path).read_text(encoding="utf-8")) if path else {}
    _rule(isinstance(rules, dict) and rules.keys() <= {"ignore_keys", "tools"}, "root object")
    _rule(isinstance(rules.get("tools", {}), dict), "tools must be an object")
    keys = rules.get("ignore_keys", list(VOLATILE_KEYS))
    _rule(isinstance(keys, list) and all(isinstance(key, str) for key in keys), "ignore_keys")
    for name, config in rules.get("tools", {}).items():
        _rule(isinstance(config, dict) and config.keys() <= {
            "ignore_paths", "unordered_lists", "tolerances", "invariants"
        }, f"{name}: unknown option")
        for option in ("ignore_paths", "unordered_lists"):
            pointers = config.get(option, [])
            _rule(isinstance(pointers, list) and all(map(_pointer, pointers)), f"{name}: {option}")
        tolerances = config.get("tolerances", {})
        _rule(isinstance(tolerances, dict), f"{name}: tolerances")
        for pointer, tolerance in tolerances.items():
            _rule(_pointer(pointer) and isinstance(tolerance, dict)
                  and tolerance.keys() <= {"absolute", "relative"}
                  and all(map(_nonnegative, tolerance.values())), f"{name}: invalid tolerance")
        invariants = config.get("invariants", [])
        _rule(isinstance(invariants, list), f"{name}: invariants")
        for spec in invariants:
            _rule(isinstance(spec, dict) and _pointer(spec.get("path")), f"{name}: invariant path")
            conditions = spec.keys() - {"path", "when_arguments"}
            _rule(bool(conditions) and conditions <= {
                "equals", "unit", "min", "max", "min_length", "max_length", "sorted"
            }, f"{name}: invariant conditions")
            _rule(isinstance(spec.get("when_arguments", {}), dict),
                  f"{name}: invariant when_arguments")
            _rule("unit" not in spec or isinstance(spec["unit"], str), f"{name}: invariant unit")
            for key in conditions & {"min", "max"}:
                _rule(is_number(spec[key]), f"{name}: invariant {key}")
            for key in conditions & {"min_length", "max_length"}:
                _rule(type(spec[key]) is int and spec[key] >= 0, f"{name}: invariant {key}")
            _rule("sorted" not in spec or spec["sorted"] in ("ascending", "descending"),
                  f"{name}: invariant sorted")
    return rules


def _outcome(call: Call) -> tuple[str, Any]:
    if "error" in call.response:
        return "rpc-error", call.response["error"]
    result = call.response["result"]
    status = "tool-error" if result.get("isError") else "success"
    if "structuredContent" in result:
        return status, result["structuredContent"]
    content = []
    for item in result["content"]:
        if item["type"] == "text":
            try:
                content.append(strict_json(item["text"]))
            except (ValueError, RecursionError):
                content.append(item["text"])
        else:
            content.append(item)
    return status, content[0] if len(content) == 1 else content


def _change(report: DiffReport, path: str, code: str, message: str) -> None:
    report.add(Category.SEMANTIC, Severity.BREAKING, code, path, message)


def _compare(old: Any, new: Any, root: str, pointer: str, tolerances: dict,
             report: DiffReport) -> None:
    path = root + pointer
    if json_equal(old, new):
        return
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(old.keys() | new.keys()):
            field = child_path(pointer, key)
            if key not in new:
                _change(report, root + field, "field-removed", "Result field was removed.")
            elif key not in old:
                report.add(Category.COMPATIBLE, Severity.INFO, "field-added", root + field,
                           "Result field was added.")
            else:
                _compare(old[key], new[key], root, field, tolerances, report)
        return
    if isinstance(old, list) and isinstance(new, list):
        if len(old) != len(new):
            _change(report, path, "list-length", f"List length changed from {len(old)} to {len(new)}.")
            return
        if sorted(map(compact_json, old)) == sorted(map(compact_json, new)):
            _change(report, path, "list-order", "List elements were reordered.")
            return
        for index, (before, after) in enumerate(zip(old, new)):
            _compare(before, after, root, child_path(pointer, index), tolerances, report)
        return
    if is_number(old) and is_number(new):
        tolerance = tolerances.get(pointer, {})
        if not within_tolerance(old, new, tolerance.get("absolute", 0), tolerance.get("relative", 0)):
            _change(report, path, "numeric-drift", f"Value changed from {old} to {new}, outside tolerance.")
    else:
        _change(report, path, "value-changed", "Result value or type changed.")


def _sorted(value: Any, descending: bool) -> bool:
    if not isinstance(value, list):
        return False
    if all(map(is_number, value)) or all(isinstance(item, str) for item in value):
        return value == sorted(value, reverse=descending)
    return False


def _invariants(value: Any, arguments: dict, specs: list, root: str,
                report: DiffReport) -> None:
    for spec in specs:
        if any(not json_equal(arguments.get(key, MISSING), expected)
               for key, expected in spec.get("when_arguments", {}).items()):
            continue
        pointer = spec["path"]
        actual = lookup(value, pointer)
        checks = {
            "equals": lambda expected: json_equal(actual, expected),
            "unit": lambda expected: json_equal(actual, expected),
            "min": lambda expected: is_number(actual) and actual >= expected,
            "max": lambda expected: is_number(actual) and actual <= expected,
            "min_length": lambda expected: isinstance(actual, (list, str)) and len(actual) >= expected,
            "max_length": lambda expected: isinstance(actual, (list, str)) and len(actual) <= expected,
            "sorted": lambda expected: _sorted(actual, expected == "descending"),
        }
        for key in sorted(spec.keys() & checks.keys()):
            if not checks[key](spec[key]):
                _change(report, root + pointer, f"invariant-{key}",
                        f"Candidate violates {key} invariant (expected {compact_json(spec[key])}).")


def compare_calls(old: list[Call], new: list[Call], rules: dict, report: DiffReport) -> None:
    def identity(call: Call) -> tuple[str, str]:
        return call.name, compact_json(call.arguments)

    candidates: dict[tuple[str, str], deque] = defaultdict(deque)
    for index, call in enumerate(new, 1):
        candidates[identity(call)].append((index, call))
    ignore_keys = set(rules.get("ignore_keys", VOLATILE_KEYS))
    remaining = set(range(1, len(new) + 1))
    for index, call in enumerate(old, 1):
        root = child_path(f"/calls/{index}", call.name)
        matches = candidates[identity(call)]
        if not matches:
            report.add(Category.INDETERMINATE, Severity.WARNING, "call-unmatched", root,
                       "No candidate call has the same tool, arguments and occurrence.")
            continue
        candidate_index, candidate = matches.popleft()
        remaining.remove(candidate_index)
        old_status, old_value = _outcome(call)
        new_status, new_value = _outcome(candidate)
        if old_status != new_status:
            _change(report, root, "outcome-changed", f"Call outcome changed from {old_status} to {new_status}.")
            continue
        config = rules.get("tools", {}).get(call.name, {})
        ignored = set(config.get("ignore_paths", []))
        unordered = set(config.get("unordered_lists", []))
        before = normalize(old_value, ignore_keys, ignored, unordered)
        after = normalize(new_value, ignore_keys, ignored, unordered)
        _compare(before, after, root, "", config.get("tolerances", {}), report)
        if new_status == "success":
            _invariants(new_value, call.arguments, config.get("invariants", []), root, report)
    for index in sorted(remaining):
        root = child_path(f"/candidate-calls/{index}", new[index - 1].name)
        report.add(Category.INDETERMINATE, Severity.WARNING, "call-unmatched", root,
                   "No baseline call has the same tool, arguments and occurrence.")
