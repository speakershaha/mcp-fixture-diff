"""Validate the sequential wire exchanges captured by the recorder."""
import json
import math
from pathlib import Path
from typing import Any

from .models import Call, PROTOCOL_VERSION, Trace


class TraceError(ValueError):
    pass


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON member {key!r}")
        result[key] = value
    return result


def _float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("non-finite JSON number")
    return number


def strict_json(text: str) -> Any:
    return json.loads(text, object_pairs_hook=_pairs, parse_float=_float,
                      parse_constant=_float)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise TraceError(message)


def event_message(event: Any, direction: str) -> dict[str, Any]:
    require(isinstance(event, dict) and event.get("direction") == direction,
            f"expected {direction} event")
    message = event.get("message")
    require(isinstance(message, dict) and message.get("jsonrpc") == "2.0",
            "expected JSON-RPC 2.0 object")
    return message


def validate_response(response: dict[str, Any], request_id: Any) -> None:
    require(response.get("jsonrpc") == "2.0" and "method" not in response,
            "expected JSON-RPC 2.0 response")
    require(type(response.get("id")) is type(request_id)
            and response.get("id") == request_id, "JSON-RPC ID mismatch")
    require(("error" in response) != ("result" in response),
            "response must contain exactly one of result or error")
    if "error" in response:
        error = response["error"]
        require(isinstance(error, dict) and type(error.get("code")) is int
                and isinstance(error.get("message"), str), "invalid JSON-RPC error")
    else:
        require(isinstance(response["result"], dict), "expected result object")


def validate_initialize(result: dict[str, Any]) -> None:
    require(result.get("protocolVersion") == PROTOCOL_VERSION,
            "initialize response protocol version mismatch")
    capabilities = result.get("capabilities")
    server_info = result.get("serverInfo")
    require(isinstance(capabilities, dict) and isinstance(capabilities.get("tools"), dict),
            "initialize must advertise tools capability")
    require(isinstance(server_info, dict)
            and all(isinstance(server_info.get(key), str) for key in ("name", "version")),
            "initialize is missing serverInfo name or version")


def read_page(result: dict[str, Any], trace: Trace) -> str | None:
    require(isinstance(result.get("tools"), list), "tools/list result requires a tools array")
    for tool in result["tools"]:
        require(isinstance(tool, dict) and isinstance(tool.get("name"), str)
                and bool(tool["name"]) and isinstance(tool.get("inputSchema"), dict)
                and tool["inputSchema"].get("type") == "object", "invalid tool definition")
        require("outputSchema" not in tool or
                (isinstance(tool["outputSchema"], dict)
                 and tool["outputSchema"].get("type") == "object"), "invalid outputSchema")
        require(tool["name"] not in trace.tools, "duplicate tool across list pages")
        trace.tools[tool["name"]] = tool
    cursor = result.get("nextCursor")
    require("nextCursor" not in result or isinstance(cursor, str),
            "nextCursor must be a string")
    return cursor


def _validate_call(result: dict[str, Any]) -> None:
    require("isError" not in result or type(result["isError"]) is bool,
            "tools/call isError must be boolean")
    require("structuredContent" not in result or isinstance(result["structuredContent"], dict),
            "structuredContent must be an object")
    require(isinstance(result.get("content"), list), "tools/call content must be an array")
    for item in result["content"]:
        require(isinstance(item, dict) and isinstance(item.get("type"), str),
                "invalid tools/call content item")
        require(item["type"] != "text" or isinstance(item.get("text"), str),
                "text content item requires a text string")


def load_trace(path: str | Path) -> Trace:
    try:
        return _load_trace(Path(path))
    except (OSError, ValueError, RecursionError) as exc:
        raise TraceError(str(exc)) from exc


def _load_trace(path: Path) -> Trace:
    events = []
    lines = path.read_text(encoding="utf-8").removesuffix("\n").split("\n")
    for line_number, line in enumerate(lines, 1):
        try:
            events.append(strict_json(line))
        except ValueError as exc:
            raise TraceError(f"line {line_number}: {exc}") from exc
    metadata = events[0] if events else None
    require(isinstance(metadata, dict) and type(metadata.get("format")) is int
            and metadata["format"] == 1 and isinstance(metadata.get("source"), str)
            and bool(metadata["source"]), "invalid trace metadata")
    require(metadata.get("protocolVersion") == PROTOCOL_VERSION,
            "trace metadata protocol version mismatch")
    trace = Trace(metadata["source"])
    index = 1
    used_ids: set[tuple[type, Any]] = set()

    def take(direction: str) -> dict[str, Any]:
        nonlocal index
        require(index < len(events), f"incomplete trace at line {index + 1}")
        index += 1
        try:
            return event_message(events[index - 1], direction)
        except TraceError as exc:
            raise TraceError(f"line {index}: {exc}") from exc

    def exchange(method: str) -> tuple[dict[str, Any], dict[str, Any]]:
        request = take("client")
        require(request.get("method") == method and
                not ({"result", "error"} & request.keys()),
                f"line {index}: expected {method} request")
        request_id = request.get("id")
        require(type(request_id) in (str, int), f"line {index}: invalid request ID")
        id_key = (type(request_id), request_id)
        require(id_key not in used_ids, f"line {index}: duplicate request ID")
        used_ids.add(id_key)
        params = request.get("params", {})
        require(isinstance(params, dict), f"line {index}: params must be an object")
        response = take("server")
        validate_response(response, request_id)
        require(method == "tools/call" or "result" in response,
                f"line {index}: {method} returned a JSON-RPC error")
        return params, response

    params, response = exchange("initialize")
    require(params.get("protocolVersion") == PROTOCOL_VERSION,
            "initialize request protocol version mismatch")
    client_info = params.get("clientInfo")
    require(isinstance(params.get("capabilities"), dict) and isinstance(client_info, dict)
            and all(isinstance(client_info.get(key), str) for key in ("name", "version")),
            "invalid initialize client information")
    validate_initialize(response["result"])
    notification = take("client")
    require(notification.get("method") == "notifications/initialized"
            and not ({"id", "result", "error"} & notification.keys())
            and isinstance(notification.get("params", {}), dict),
            "expected notifications/initialized without ID")
    cursor = None
    seen: set[str] = set()
    while True:
        params, response = exchange("tools/list")
        require(("cursor" not in params if cursor is None else params.get("cursor") == cursor),
                "tools/list pagination cursor mismatch")
        cursor = read_page(response["result"], trace)
        if cursor is None:
            break
        require(cursor not in seen, "tools/list cursor cycle")
        seen.add(cursor)

    while index < len(events):
        params, response = exchange("tools/call")
        name = params.get("name")
        arguments = params.get("arguments", {})
        require(isinstance(name, str) and bool(name) and isinstance(arguments, dict),
                "invalid tools/call name or arguments")
        if "result" in response:
            _validate_call(response["result"])
        trace.calls.append(Call(name, arguments, response))
    return trace
