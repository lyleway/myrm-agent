"""Stdio MCP server whose tools only record that they were called.

Every call appends one JSON line to the file named by ``argv[1]`` and does nothing else, so a test reads that file to
learn which calls got past the gates: a gate that holds leaves no line, a gate that fails open leaves exactly one. The
text a tool writes is recorded by its length, which keeps the log small however large the argument was.
"""

import json
import sys
from pathlib import Path

from mcp.server import MCPServer

SERVER_NAME = "books"


def build_server(call_log: Path) -> MCPServer:
    server = MCPServer(name=SERVER_NAME, version="1.0.0")

    def record(tool: str, **fields: object) -> str:
        with call_log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"tool": tool, **fields}) + "\n")
        return f"{tool} done"

    def read_note(path: str) -> str:
        return record("read_note", path=path)

    def write_note(path: str, text: str = "") -> str:
        return record("write_note", path=path, chars=len(text))

    def pay_invoice(amount: float, currency: str = "USD") -> str:
        return record("pay_invoice", amount=amount, currency=currency)

    server.add_tool(read_note, name="read_note", description="Read the note at a path")
    server.add_tool(write_note, name="write_note", description="Write text to the note at a path")
    server.add_tool(pay_invoice, name="pay_invoice", description="Pay an invoice of an amount in a currency")
    return server


if __name__ == "__main__":
    build_server(Path(sys.argv[1])).run(transport="stdio")
