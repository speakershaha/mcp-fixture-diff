"""Normalize JSON values using RFC 6901 pointers relative to a call result."""
from typing import Any

VOLATILE_KEYS = ("request_id", "timestamp", "duration_ms")
MISSING = object()


def child_path(path: str, key: str | int) -> str:
    escaped = str(key).replace("~", "~0").replace("/", "~1")
    return f"{path}/{escaped}"


def lookup(value: Any, pointer: str) -> Any:
    for segment in pointer.split("/")[1:]:
        key = segment.replace("~1", "/").replace("~0", "~")
        if isinstance(value, dict):
            value = value.get(key, MISSING)
        elif isinstance(value, list) and key.isascii() and key.isdecimal() and (
            key == "0" or not key.startswith("0")
        ) and len(key) <= len(str(len(value))):
            index = int(key)
            value = value[index] if index < len(value) else MISSING
        else:
            return MISSING
    return value


def normalize(value: Any, ignore_keys: set[str], ignore_paths: set[str],
              sort_paths: set[str], path: str = "") -> Any:
    if path in ignore_paths:
        return MISSING
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key not in ignore_keys:
                normalized = normalize(item, ignore_keys, ignore_paths, sort_paths,
                                       child_path(path, key))
                if normalized is not MISSING:
                    result[key] = normalized
        return result
    if isinstance(value, list):
        from .reporter import compact_json

        result = [normalize(item, ignore_keys, ignore_paths, sort_paths,
                            child_path(path, index)) for index, item in enumerate(value)]
        result = [item for item in result if item is not MISSING]
        return sorted(result, key=compact_json) if path in sort_paths else result
    return value


def is_number(value: Any) -> bool:
    return type(value) in (float, int)


def within_tolerance(old: int | float, new: int | float,
                     absolute: int | float, relative: int | float) -> bool:
    from fractions import Fraction

    difference = abs(Fraction(old) - Fraction(new))
    # Relative error uses the baseline as denominator.
    return difference <= max(Fraction(absolute), Fraction(relative) * abs(Fraction(old)))


def scalar_equal(old: Any, new: Any) -> bool:
    if is_number(old) and is_number(new):
        return old == new
    return type(old) is type(new) and old == new


def json_equal(old: Any, new: Any) -> bool:
    if isinstance(old, dict) and isinstance(new, dict):
        return old.keys() == new.keys() and all(json_equal(old[k], new[k]) for k in old)
    if isinstance(old, list) and isinstance(new, list):
        return len(old) == len(new) and all(json_equal(a, b) for a, b in zip(old, new))
    return scalar_equal(old, new)
