"""Minimal MCP server (stdio) for the WDI assistant.

Speaks JSON-RPC 2.0 over stdin/stdout, one message per line, following
the Model Context Protocol handshake:
    initialize -> tools/list -> tools/call
It exposes two tools from tools.py so another compatible application
can use them: search_indicators and get_indicator_values.

Run:  python mcp_server.py
Test: python test_mcp.py
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tools

EXPOSED = ("search_indicators", "get_indicator_values")


def _tool_spec(name):
    spec = tools.TOOLS[name]
    return {
        "name": name,
        "description": spec["description"],
        "inputSchema": {
            "type": "object",
            "properties": {
                arg: {"type": "string", "description": desc}
                for arg, desc in spec["args"].items()
            },
        },
    }


def handle(request):
    """Handle one JSON-RPC request dict, return a response dict."""
    method = request.get("method")
    req_id = request.get("id")
    params = request.get("params") or {}

    if method == "initialize":
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "wdi-assistant",
                           "version": "1.0.0"}}}
    if method == "notifications/initialized":
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "tools": [_tool_spec(name) for name in EXPOSED]}}
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if name not in EXPOSED:
            return {"jsonrpc": "2.0", "id": req_id, "error": {
                "code": -32602,
                "message": "unknown tool '%s'" % name}}
        try:
            result = tools.TOOLS[name]["function"](**arguments)
        except TypeError as exc:
            return {"jsonrpc": "2.0", "id": req_id, "error": {
                "code": -32602, "message": "bad arguments: %s" % exc}}
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "content": [{"type": "text",
                         "text": json.dumps(result)}]}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    return {"jsonrpc": "2.0", "id": req_id, "error": {
        "code": -32601, "message": "method not found: %s" % method}}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except ValueError:
            sys.stdout.write(json.dumps({
                "jsonrpc": "2.0", "id": None,
                "error": {"code": -32700,
                          "message": "parse error"}}) + "\n")
            sys.stdout.flush()
            continue
        response = handle(request)
        if response is not None:
            sys.stdout.write(json.dumps(response) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
