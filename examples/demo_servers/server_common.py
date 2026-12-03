"""Deterministic read-only MCP demo server, using only the standard library."""
import json
import sys

VERSION = "2025-11-25"


def tools(version):
    metrics = {"name": "query_metrics", "inputSchema": {
        "type": "object", "properties": {"metric": {"type": "string", "enum": ["latency"]}},
        "required": ["metric"], "additionalProperties": False,
    }, "outputSchema": {"type": "object", "properties": {
        "latency": {"type": "number"}, "unit": {"type": "string"},
        "items": {"type": "array"},
    }}}
    inventory = {"name": "search_inventory", "inputSchema": {
        "type": "object", "properties": {"query": {"type": "string"}},
        "required": ["query"], "additionalProperties": False,
    }}
    if version == 2:
        metrics["inputSchema"]["properties"]["host"] = {"type": "string"}
        inventory["inputSchema"]["properties"]["region"] = {"type": "string"}
        inventory["inputSchema"]["required"].append("region")
    return metrics, inventory


def call(params, version):
    name, arguments = params.get("name"), params.get("arguments", {})
    if name == "query_metrics" and arguments.get("metric") == "latency":
        value = {"latency": 250 if version == 1 else 0.25, "unit": "ms"}
        if version == 2:
            if arguments.get("host", "edge-1") != "edge-1":
                return {"result": {"structuredContent": {"items": []}, "content": [
                    {"type": "text", "text": '{"items": []}'}]}}
            value["cache_hit"] = True
        return {"result": {"structuredContent": value, "content": [
            {"type": "text", "text": json.dumps(value, sort_keys=True)}]}}
    if (name == "search_inventory" and isinstance(arguments.get("query"), str)
            and (version == 1 or isinstance(arguments.get("region"), str))):
        value = {"items": ["battery", "bolt"]}
        return {"result": {"content": [{"type": "text", "text": json.dumps(value)}]}}
    if name == "query_metrics" and version == 2:
        return {"result": {"structuredContent": {"items": []}, "content": [
            {"type": "text", "text": '{"items": []}'}]}}
    return {"result": {"isError": True, "content": [
        {"type": "text", "text": "Invalid tool or arguments"}]}}


def serve(version):
    metrics, inventory = tools(version)
    ready = False
    for line in sys.stdin:
        request = json.loads(line)
        method = request.get("method")
        params = request.get("params", {})
        if method == "notifications/initialized":
            ready = True
            continue
        if method == "initialize":
            response = {"result": {
                "protocolVersion": VERSION, "capabilities": {"tools": {}},
                "serverInfo": {"name": "fixture-demo", "version": str(version)},
            }}
        elif not ready:
            response = {"error": {"code": -32002, "message": "Not initialized"}}
        elif method == "tools/list" and "cursor" not in params:
            response = {"result": {"tools": [metrics], "nextCursor": "inventory-page"}}
        elif method == "tools/list" and params["cursor"] == "inventory-page":
            response = {"result": {"tools": [inventory]}}
        elif method == "tools/call":
            response = call(params, version)
        else:
            response = {"error": {"code": -32601, "message": "Unknown method or cursor"}}
        print(json.dumps({"jsonrpc": "2.0", "id": request["id"], **response}), flush=True)
