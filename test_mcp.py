"""Smoke test for the MCP server: drives initialize, tools/list, and
one tools/call over stdio and asserts a valid result.

Run: python test_mcp.py
Exit code 0 means the server speaks MCP correctly.
"""

import json
import subprocess
import sys

SERVER = "mcp_server.py"


def main():
    proc = subprocess.Popen(
        [sys.executable, SERVER],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        text=True, cwd=".")
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2024-11-05",
                    "capabilities": {}, "clientInfo": {"name": "test",
                                                       "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "search_indicators",
                    "arguments": {"query": "population"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
         "params": {"name": "get_indicator_values",
                    "arguments": {"indicator": "SP.POP.TOTL",
                                  "countries": ["USA"],
                                  "start_year": 2023, "end_year": 2023,
                                  "offline": True}}},
    ]
    sent = "\n".join(json.dumps(m) for m in messages) + "\n"
    out, _err = proc.communicate(sent, timeout=60)
    lines = [json.loads(line) for line in out.strip().split("\n") if line]
    by_id = {line.get("id"): line for line in lines}

    assert by_id[1]["result"]["protocolVersion"] == "2024-11-05", by_id[1]
    names = [t["name"] for t in by_id[2]["result"]["tools"]]
    assert "search_indicators" in names and "get_indicator_values" in names, names
    search = json.loads(by_id[3]["result"]["content"][0]["text"])
    assert search["ok"] and search["matches"][0]["code"] == "SP.POP.TOTL", search
    values = json.loads(by_id[4]["result"]["content"][0]["text"])
    assert values["ok"], values
    assert values["observations"][0]["value"] == 336755052, values
    print("MCP smoke test passed: initialize, tools/list, "
          "search_indicators, get_indicator_values (USA population 2023 "
          "= 336,755,052 from the local fixture)")


if __name__ == "__main__":
    main()
