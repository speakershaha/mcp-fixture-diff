"""Conservative comparison of a small, explicitly supported input schema subset."""
from typing import Any

from .models import DiffCategory as Category, DiffReport, Severity
from .normalizer import MISSING, child_path, is_number, json_equal

ANNOTATIONS = {"title", "description", "default", "examples", "$comment", "deprecated"}
BOUNDS = {
    "minimum": 1, "maximum": -1, "exclusiveMinimum": 1, "exclusiveMaximum": -1,
    "minLength": 1, "maxLength": -1,
    "minItems": 1, "maxItems": -1, "minProperties": 1, "maxProperties": -1,
}
SUPPORTED = {"type", "properties", "required", "enum", "additionalProperties", "items"} | BOUNDS.keys()
NUMERIC_BOUNDS = (("minimum", "exclusiveMinimum", 1), ("maximum", "exclusiveMaximum", -1))
NUMERIC_KEYS = {key for first, second, _ in NUMERIC_BOUNDS for key in (first, second)}
TYPES = {"object", "array", "string", "number", "integer", "boolean", "null"}


def _changed(old: Any, new: Any) -> set[str]:
    return {key for key in old.keys() | new.keys()
            if not json_equal(old.get(key, MISSING), new.get(key, MISSING))}


def _structural(report: DiffReport, path: str, code: str, message: str) -> None:
    report.add(Category.STRUCTURAL, Severity.BREAKING, code, path, message)


def _unknown(report: DiffReport, path: str, message: str) -> None:
    report.add(Category.INDETERMINATE, Severity.WARNING, "schema-indeterminate", path, message)


def _simple(schema: dict[str, Any]) -> bool:
    properties = schema.get("properties", {})
    required = schema.get("required", [])
    enum = schema.get("enum", [None])
    kind = schema.get("type")
    return (
        ("type" not in schema or isinstance(kind, str) and kind in TYPES)
        and isinstance(properties, dict)
        and isinstance(required, list) and all(isinstance(item, str) for item in required)
        and isinstance(enum, list) and bool(enum)
        and all(key not in schema or is_number(schema[key]) for key in BOUNDS)
    )


def _numeric_bound(schema: dict, inclusive: str, exclusive: str, direction: int) -> tuple:
    bounds = [(schema[key] * direction, key == exclusive)
              for key in (inclusive, exclusive) if key in schema]
    return max(bounds, default=(float("-inf"), False))


def _input(old: Any, new: Any, path: str, report: DiffReport) -> None:
    if json_equal(old, new):
        return
    if not isinstance(old, dict) or not isinstance(new, dict):
        _unknown(report, path, "Boolean or malformed subschemas require manual review.")
        return
    changes = _changed(old, new) - ANNOTATIONS
    if not changes:
        return
    unsupported = (old.keys() | new.keys()) - SUPPORTED - ANNOTATIONS
    if unsupported:
        _unknown(report, path, f"Cannot establish implication with {', '.join(sorted(unsupported))}.")
        return
    if not (_simple(old) and _simple(new)):
        _unknown(report, path, "Input schema uses an unsupported keyword value.")
        return

    old_type, new_type = old.get("type"), new.get("type")
    if new_type and new_type != old_type and (old_type, new_type) != ("integer", "number"):
        _structural(report, path, "input-type", f"Input type changed from {old_type or 'any'} to {new_type}.")
    for key in sorted(set(new.get("required", [])) - set(old.get("required", []))):
        _structural(report, child_path(path, key), "required-added", "Input is newly required.")

    old_props, new_props = old.get("properties", {}), new.get("properties", {})
    for key in sorted(old_props.keys() - new_props.keys()):
        _structural(report, child_path(path, key), "parameter-removed", "Declared input was removed.")
    for key in sorted(new_props.keys() - old_props.keys()):
        field = child_path(path, key)
        if key not in new.get("required", []):
            report.add(Category.COMPATIBLE, Severity.INFO, "optional-parameter-added", field,
                       "A new optional input is available to callers.")
            # Scope the compatibility claim to callers using documented baseline inputs.
    for key in sorted(old_props.keys() & new_props.keys()):
        _input(old_props[key], new_props[key], child_path(path, key), report)
    if "items" in changes:
        _input(old.get("items", {}), new.get("items", {}), child_path(path, "items"), report)

    if "enum" in changes and "enum" in new:
        if "enum" not in old or any(
            not any(json_equal(value, candidate) for candidate in new["enum"])
            for value in old["enum"]
        ):
            _structural(report, path, "enum-narrowed", "Input enum excludes previously accepted values.")
    for inclusive, exclusive, direction in NUMERIC_BOUNDS:
        if _numeric_bound(new, inclusive, exclusive, direction) > _numeric_bound(
            old, inclusive, exclusive, direction
        ):
            _structural(report, path, f"tightened-{inclusive}",
                        f"Input constraint {inclusive} was tightened.")
    for bound, direction in BOUNDS.items():
        if bound in NUMERIC_KEYS or bound not in changes or bound not in new:
            continue
        default = 0 if bound in {"minLength", "minItems", "minProperties"} else None
        previous = old.get(bound, default)
        if previous is None or (new[bound] > previous if direction == 1 else new[bound] < previous):
            _structural(report, path, f"tightened-{bound}", f"Input constraint {bound} was tightened.")

    if "additionalProperties" in changes:
        before = old.get("additionalProperties", True)
        after = new.get("additionalProperties", True)
        field = child_path(path, "additionalProperties")
        if after is False:
            _structural(report, field, "additional-properties", "Additional inputs are now rejected.")
        elif isinstance(after, dict) and before is not False:
            _input({} if before is True else before, after, field, report)
        elif after is not True and not isinstance(after, dict):
            _unknown(report, field, "Unsupported additionalProperties value.")


def compare_tools(old: dict, new: dict, report: DiffReport) -> None:
    for name in sorted(old.keys() | new.keys()):
        path = child_path("/tools", name)
        if name not in new:
            _structural(report, path, "tool-removed", "Tool was removed.")
        elif name not in old:
            report.add(Category.COMPATIBLE, Severity.INFO, "tool-added", path, "Tool was added.")
        else:
            _input(old[name]["inputSchema"], new[name]["inputSchema"], path + "/inputSchema", report)
            old_output = old[name].get("outputSchema", {})
            new_output = new[name].get("outputSchema", {})
            if _changed(old_output, new_output) - ANNOTATIONS:
                _unknown(report, path + "/outputSchema", "Output schema changed and needs manual review.")
