"""Record sequential MCP exchanges over newline-delimited stdio."""
from pathlib import Path
from queue import Empty, Queue
import re
import subprocess
from tempfile import NamedTemporaryFile
from threading import Thread
from typing import Any, Sequence

from .loader import (
    TraceError, load_trace, read_page, require, strict_json, validate_initialize,
    validate_response,
)
from .models import PROTOCOL_VERSION, Trace
from .normalizer import is_number
from .reporter import compact_json


def _read_lines(stream: Any, messages: Queue) -> None:
    with stream:
        try:
            for line in stream:
                messages.put(line)
        except (OSError, UnicodeError) as exc:
            messages.put(exc)
    messages.put(None)


def _write_lines(stream: Any, messages: Queue, completed: Queue) -> None:
    with stream:
        while (line := messages.get()) is not None:
            try:
                stream.write(line + "\n")
                stream.flush()
            except (OSError, UnicodeError) as exc:
                completed.put(exc)
                return
            completed.put(None)


def _get(queue: Queue, timeout: float, phase: str) -> Any:
    try:
        return queue.get(timeout=timeout)
    except Empty as exc:
        raise TraceError(f"MCP stdio timeout waiting for {phase}") from exc


def _calls(path: str | Path) -> list:
    calls = strict_json(Path(path).read_text(encoding="utf-8"))
    require(isinstance(calls, list), "call plan must be a JSON array")
    for call in calls:
        require(isinstance(call, dict) and isinstance(call.get("name"), str)
                and bool(call["name"]) and isinstance(call.get("arguments", {}), dict),
                "each call needs a nonempty name and optional arguments object")
    return calls


def record_trace(command: Sequence[str], calls_path: str | Path, destination: str | Path,
                 *, source: str = "local-stdio", timeout: float = 5.0) -> Trace:
    """Capture a local server launched directly, with a timeout per read/write."""
    require(bool(command) and not isinstance(command, (bytes, str)), "server command required")
    require(is_number(timeout) and 0 < timeout <= 3600, "timeout must be between 0 and 3600 seconds")
    require(isinstance(source, str) and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", source)),
            "source must be a label of up to 80 letters, digits, dots, underscores or hyphens")
    calls = _calls(calls_path)
    target = Path(destination)
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, encoding="utf-8", errors="strict")
    incoming: Queue = Queue()
    outgoing: Queue = Queue()
    completed: Queue = Queue()
    reader = Thread(target=_read_lines, args=(process.stdout, incoming), daemon=True)
    writer = Thread(target=_write_lines, args=(process.stdin, outgoing, completed), daemon=True)
    reader.start()
    writer.start()
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", delete=False,
                                dir=target.parent, prefix=".mcp-fixture-") as file:
            temporary = Path(file.name)
            file.write(compact_json({"format": 1, "source": source,
                                     "protocolVersion": PROTOCOL_VERSION}) + "\n")
            request_id = 0

            def send(message: dict) -> None:
                message["jsonrpc"] = "2.0"
                outgoing.put(compact_json(message))
                require(_get(completed, timeout, "request write") is None,
                        "failed to write MCP request")
                file.write(compact_json({"direction": "client", "message": message}) + "\n")

            def request(method: str, params: dict) -> dict:
                nonlocal request_id
                request_id += 1
                send({"id": request_id, "method": method, "params": params})
                line = _get(incoming, timeout, method)
                require(isinstance(line, str) and line.endswith("\n"),
                        f"MCP server did not send a complete UTF-8 line for {method}")
                message = strict_json(line)
                require(isinstance(message, dict), "MCP response must be an object")
                validate_response(message, request_id)
                file.write(compact_json({"direction": "server", "message": message}) + "\n")
                return message

            result = request("initialize", {
                "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                "clientInfo": {"name": "mcp-fixture-diff", "version": "0.2.0"},
            })
            require("result" in result, "initialize returned a JSON-RPC error")
            validate_initialize(result["result"])
            send({"method": "notifications/initialized"})

            params: dict[str, Any] = {}
            seen: set[str] = set()
            trace = Trace(source)
            while True:
                response = request("tools/list", params)
                require("result" in response, "tools/list returned a JSON-RPC error")
                cursor = read_page(response["result"], trace)
                if cursor is None:
                    break
                require(cursor not in seen, "tools/list cursor cycle")
                seen.add(cursor)
                params = {"cursor": cursor}
            for call in calls:
                request("tools/call", {"name": call["name"], "arguments": call.get("arguments", {})})

        validated = load_trace(temporary)
        temporary.replace(target)
        return validated
    finally:
        outgoing.put(None)
        try:
            process.wait(timeout=min(timeout, 0.5))
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        writer.join(timeout=0.1)
        reader.join(timeout=0.1)
        if temporary is not None:
            temporary.unlink(missing_ok=True)
